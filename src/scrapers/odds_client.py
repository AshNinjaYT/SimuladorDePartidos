"""Live bookmaker odds client (The Odds API for Winamax; transparent status for PokerStars).

Credit-saving design for the 500 credits/month free tier:
- Shared league-level cache (`odds_v2_{sport_key}`) so switching rivals costs 0 extra credits.
- Dynamic TTL: 6 hours when >24h from kickoff (or date unknown), 30 minutes on matchday.
- 2-minute cooldown on manual refreshes to prevent accidental double clicks.
- Low-credits safety brake: below 20 remaining credits, automatic fetches reuse stale cache.
- Tracks `x-requests-remaining` and `x-requests-used` headers for transparent UI display.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

import config
from src.scrapers.cache_manager import CacheManager
from src.scrapers.football_data import normalize_team_name

logger = logging.getLogger(__name__)

THE_ODDS_API_BASE = "https://api.the-odds-api.com/v4"
ODDS_DEFAULT_TTL_HOURS = 6.0
ODDS_MATCHDAY_TTL_HOURS = 0.5  # 30 minutes
ODDS_MANUAL_COOLDOWN_SECONDS = 120.0  # 2 minutes
ODDS_LOW_CREDITS_BRAKE = 20

_COMP_TO_SPORT_KEY: dict[str, str] = {
    "esp.1": "soccer_spain_la_liga",
    "laliga": "soccer_spain_la_liga",
    "uefa.champions": "soccer_uefa_champs_league",
    "esp.copa_del_rey": "soccer_spain_copa_del_rey",
    "esp.super_cup": "soccer_spain_la_liga",
}


def _read_odds_api_key() -> str:
    """Read ODDS_API_KEY from env or optional project-root .env file."""
    env_key = os.getenv("ODDS_API_KEY", "").strip()
    if env_key:
        return env_key
    env_path = Path(config.ROOT_DIR) / ".env"
    if env_path.is_file():
        try:
            for raw in env_path.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                if k.strip() == "ODDS_API_KEY":
                    return v.strip().strip('"').strip("'")
        except Exception:
            pass
    return ""


def _parse_int_header(headers: Any, key: str) -> int | None:
    try:
        raw = headers.get(key)
        if raw is None or str(raw).strip() == "":
            return None
        return int(float(str(raw).strip()))
    except Exception:
        return None


def _parse_iso_utc(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _compute_effective_ttl_hours(match_date: str | None, now_utc: datetime) -> float:
    """Return 30m TTL on matchday ([-6h, +24h] around kickoff), else 6h."""
    kickoff = _parse_iso_utc(match_date)
    if kickoff is None:
        return ODDS_DEFAULT_TTL_HOURS
    hours_until = (kickoff - now_utc).total_seconds() / 3600.0
    if -6.0 <= hours_until <= 24.0:
        return ODDS_MATCHDAY_TTL_HOURS
    return ODDS_DEFAULT_TTL_HOURS


def _team_matches(api_name: str, target_name: str) -> bool:
    a = normalize_team_name(api_name).lower()
    t = normalize_team_name(target_name).lower()
    if not a or not t:
        return False
    return a == t or a in t or t in a


def _extract_bookmaker_markets(
    bookmaker: dict[str, Any],
    home_api: str,
    away_api: str,
    home_label: str,
    away_label: str,
) -> dict[str, float]:
    """Map The Odds API outcomes to UI market titles."""
    out: dict[str, float] = {}
    for market in bookmaker.get("markets") or []:
        mkey = str(market.get("key") or "")
        outcomes = market.get("outcomes") or []
        if mkey == "h2h":
            for oc in outcomes:
                name = str(oc.get("name") or "")
                price = oc.get("price")
                if not isinstance(price, (int, float)) or price <= 1.0:
                    continue
                val = round(float(price), 2)
                if name.lower() == "draw":
                    out["X (Empate)"] = val
                    out["Empate"] = val
                elif _team_matches(name, home_api):
                    out[f"1 ({home_label})"] = val
                    out["1"] = val
                elif _team_matches(name, away_api):
                    out[f"2 ({away_label})"] = val
                    out["2"] = val
        elif mkey == "totals":
            for oc in outcomes:
                name = str(oc.get("name") or "").lower()
                point = oc.get("point")
                price = oc.get("price")
                if not isinstance(price, (int, float)) or price <= 1.0 or point is None:
                    continue
                pt_str = f"{float(point):.1f}"
                val = round(float(price), 2)
                if name == "over":
                    out[f"Más de {pt_str} Goles"] = val
                    out[f"+{pt_str} Goles"] = val
                    out[f"Over {pt_str}"] = val
                elif name == "under":
                    out[f"Menos de {pt_str} Goles"] = val
                    out[f"-{pt_str} Goles"] = val
                    out[f"Under {pt_str}"] = val
    return out


class LiveOddsClient:
    """Fetches real decimal odds from The Odds API when ODDS_API_KEY is configured."""

    def __init__(self, cache: CacheManager | None = None, timeout: float = 8.0) -> None:
        self.cache = cache or CacheManager()
        self.timeout = timeout

    def fetch_match_odds(
        self,
        rival_id: str,
        barca_local: bool = True,
        competition_slug: str = "esp.1",
        force_refresh: bool = False,
        match_date: str | None = None,
    ) -> dict[str, Any]:
        """Return live odds snapshot for Winamax and transparent status for PokerStars."""
        now_utc = datetime.now(timezone.utc)
        now_iso = now_utc.isoformat()
        rival_canon = normalize_team_name(rival_id)
        home_team = "Barcelona" if barca_local else rival_canon
        away_team = rival_canon if barca_local else "Barcelona"
        home_label = "FC Barcelona" if barca_local else rival_canon
        away_label = rival_canon if barca_local else "FC Barcelona"

        pokerstars_block: dict[str, Any] = {
            "label": "PokerStars",
            "status": "unsupported",
            "reason": "PokerStars Sports no está disponible en The Odds API ni ofrece API pública gratuita.",
            "odds": {},
        }

        def _base_payload(
            status: str,
            provider: str,
            message: str,
            winamax: dict[str, Any],
            *,
            updated_at: str = now_iso,
            credits_remaining: int | None = None,
            credits_used: int | None = None,
            from_cache: bool = False,
            fetched_at: str = "",
        ) -> dict[str, Any]:
            return {
                "status": status,
                "provider": provider,
                "message": message,
                "updated_at": updated_at,
                "fetched_at": fetched_at,
                "from_cache": from_cache,
                "credits_remaining": credits_remaining,
                "credits_used": credits_used,
                "home_team": home_label,
                "away_team": away_label,
                "winamax": winamax,
                "pokerstars": pokerstars_block,
            }

        api_key = _read_odds_api_key()
        if not api_key:
            return _base_payload(
                "missing_key",
                "The Odds API",
                "Configura ODDS_API_KEY en el entorno o en .env para activar cuotas reales de Winamax.",
                {
                    "label": "Winamax",
                    "status": "missing_key",
                    "reason": "Requiere ODDS_API_KEY.",
                    "odds": {},
                },
            )

        sport_key = _COMP_TO_SPORT_KEY.get((competition_slug or "").lower(), "soccer_spain_la_liga")
        cache_key = f"odds_v2_{sport_key}"
        effective_ttl_hours = _compute_effective_ttl_hours(match_date, now_utc)

        cached = self.cache.load_json(cache_key, ttl_hours=effective_ttl_hours, allow_stale=True)
        env_data: dict[str, Any] | None = (
            cached.data if cached.is_hit and isinstance(cached.data, dict) and isinstance(cached.data.get("events"), list) else None
        )
        cached_fetched_at = str(env_data.get("fetched_at") or "") if env_data else ""
        cached_credits_rem: int | None = env_data.get("credits_remaining") if env_data else None
        cached_credits_used: int | None = env_data.get("credits_used") if env_data else None
        cached_dt = _parse_iso_utc(cached_fetched_at)
        cache_age_seconds = (now_utc - cached_dt).total_seconds() if cached_dt is not None else float("inf")

        events: list[dict[str, Any]] | None = None
        from_cache = False
        credits_remaining = cached_credits_rem
        credits_used = cached_credits_used
        fetched_at = cached_fetched_at

        if env_data is not None:
            if force_refresh and cache_age_seconds < ODDS_MANUAL_COOLDOWN_SECONDS:
                events = env_data["events"]
                from_cache = True
            elif not force_refresh:
                if cache_age_seconds <= effective_ttl_hours * 3600.0:
                    events = env_data["events"]
                    from_cache = True
                elif cached_credits_rem is not None and cached_credits_rem < ODDS_LOW_CREDITS_BRAKE:
                    events = env_data["events"]
                    from_cache = True

        if events is None:
            url = f"{THE_ODDS_API_BASE}/sports/{sport_key}/odds"
            params = {
                "apiKey": api_key,
                "regions": "eu",
                "markets": "h2h,totals",
                "oddsFormat": "decimal",
                "bookmakers": "winamax_fr,winamax_de",
            }
            try:
                resp = httpx.get(url, params=params, timeout=self.timeout)
                if resp.status_code != 200:
                    return _base_payload(
                        "error",
                        "The Odds API",
                        f"The Odds API respondió HTTP {resp.status_code}.",
                        {
                            "label": "Winamax",
                            "status": "error",
                            "reason": f"HTTP {resp.status_code} del proveedor.",
                            "odds": {},
                        },
                        credits_remaining=credits_remaining,
                        credits_used=credits_used,
                        fetched_at=fetched_at,
                    )
                data = resp.json()
                events = data if isinstance(data, list) else []
                hdr_rem = _parse_int_header(resp.headers, "x-requests-remaining")
                hdr_used = _parse_int_header(resp.headers, "x-requests-used")
                if hdr_rem is not None:
                    credits_remaining = hdr_rem
                if hdr_used is not None:
                    credits_used = hdr_used
                fetched_at = now_iso
                from_cache = False
                self.cache.save_json(
                    cache_key,
                    {
                        "events": events,
                        "fetched_at": fetched_at,
                        "credits_remaining": credits_remaining,
                        "credits_used": credits_used,
                    },
                )
            except Exception as exc:
                logger.warning("Failed fetching live odds: %s", exc)
                if env_data is not None:
                    events = env_data["events"]
                    from_cache = True
                else:
                    return _base_payload(
                        "error",
                        "The Odds API",
                        "Error de red al consultar The Odds API.",
                        {
                            "label": "Winamax",
                            "status": "error",
                            "reason": str(exc),
                            "odds": {},
                        },
                        credits_remaining=credits_remaining,
                        credits_used=credits_used,
                        fetched_at=fetched_at,
                    )

        matched_event: dict[str, Any] | None = None
        for ev in events:
            eh = str(ev.get("home_team") or "")
            ea = str(ev.get("away_team") or "")
            if _team_matches(eh, home_team) and _team_matches(ea, away_team):
                matched_event = ev
                break

        if not matched_event:
            return _base_payload(
                "not_found",
                "The Odds API",
                f"No se encontró el partido {home_label} vs {away_label} en Winamax ahora mismo.",
                {
                    "label": "Winamax",
                    "status": "not_found",
                    "reason": "Partido aún sin cuotas publicadas en Winamax.",
                    "odds": {},
                },
                credits_remaining=credits_remaining,
                credits_used=credits_used,
                from_cache=from_cache,
                fetched_at=fetched_at,
            )

        bookmakers = matched_event.get("bookmakers") or []
        winamax_bm = next(
            (b for b in bookmakers if str(b.get("key") or "") == "winamax_fr"),
            None,
        ) or next(
            (b for b in bookmakers if str(b.get("key") or "") == "winamax_de"),
            None,
        )

        if not winamax_bm:
            return _base_payload(
                "not_found",
                "The Odds API",
                "Winamax no tiene cuotas activas para este partido en este momento.",
                {
                    "label": "Winamax",
                    "status": "not_found",
                    "reason": "Sin cuotas activas en Winamax.",
                    "odds": {},
                },
                credits_remaining=credits_remaining,
                credits_used=credits_used,
                from_cache=from_cache,
                fetched_at=fetched_at,
            )

        w_odds = _extract_bookmaker_markets(
            winamax_bm,
            str(matched_event.get("home_team") or home_team),
            str(matched_event.get("away_team") or away_team),
            home_label,
            away_label,
        )
        return _base_payload(
            "connected",
            f"The Odds API ({winamax_bm.get('key')})",
            "Cuotas reales de Winamax actualizadas." if not from_cache else "Cuotas de Winamax desde caché (ahorro de créditos).",
            {
                "label": "Winamax",
                "status": "connected",
                "reason": "",
                "odds": w_odds,
            },
            updated_at=str(winamax_bm.get("last_update") or fetched_at or now_iso),
            credits_remaining=credits_remaining,
            credits_used=credits_used,
            from_cache=from_cache,
            fetched_at=fetched_at,
        )
