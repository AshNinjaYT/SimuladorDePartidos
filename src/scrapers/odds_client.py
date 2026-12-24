"""Live bookmaker odds client (The Odds API for Winamax; transparent status for PokerStars)."""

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
ODDS_CACHE_TTL_HOURS = 60.0 / 3600.0  # 60 seconds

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
    ) -> dict[str, Any]:
        """Return live odds snapshot for Winamax and transparent status for PokerStars."""
        now_iso = datetime.now(timezone.utc).isoformat()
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

        api_key = _read_odds_api_key()
        if not api_key:
            return {
                "status": "missing_key",
                "provider": "The Odds API",
                "message": "Configura ODDS_API_KEY en el entorno o en .env para activar cuotas reales de Winamax.",
                "updated_at": now_iso,
                "home_team": home_label,
                "away_team": away_label,
                "winamax": {
                    "label": "Winamax",
                    "status": "missing_key",
                    "reason": "Requiere ODDS_API_KEY.",
                    "odds": {},
                },
                "pokerstars": pokerstars_block,
            }

        sport_key = _COMP_TO_SPORT_KEY.get((competition_slug or "").lower(), "soccer_spain_la_liga")
        cache_key = f"odds_v1_{sport_key}"
        events: list[dict[str, Any]] | None = None

        if not force_refresh:
            cached = self.cache.load_json(cache_key, ttl_hours=ODDS_CACHE_TTL_HOURS, allow_stale=False)
            if cached.is_hit and isinstance(cached.data, list):
                events = cached.data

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
                    return {
                        "status": "error",
                        "provider": "The Odds API",
                        "message": f"The Odds API respondió HTTP {resp.status_code}.",
                        "updated_at": now_iso,
                        "home_team": home_label,
                        "away_team": away_label,
                        "winamax": {
                            "label": "Winamax",
                            "status": "error",
                            "reason": f"HTTP {resp.status_code} del proveedor.",
                            "odds": {},
                        },
                        "pokerstars": pokerstars_block,
                    }
                data = resp.json()
                events = data if isinstance(data, list) else []
                self.cache.save_json(cache_key, events)
            except Exception as exc:
                logger.warning("Failed fetching live odds: %s", exc)
                return {
                    "status": "error",
                    "provider": "The Odds API",
                    "message": "Error de red al consultar The Odds API.",
                    "updated_at": now_iso,
                    "home_team": home_label,
                    "away_team": away_label,
                    "winamax": {
                        "label": "Winamax",
                        "status": "error",
                        "reason": str(exc),
                        "odds": {},
                    },
                    "pokerstars": pokerstars_block,
                }

        matched_event: dict[str, Any] | None = None
        for ev in events:
            eh = str(ev.get("home_team") or "")
            ea = str(ev.get("away_team") or "")
            if _team_matches(eh, home_team) and _team_matches(ea, away_team):
                matched_event = ev
                break

        if not matched_event:
            return {
                "status": "not_found",
                "provider": "The Odds API",
                "message": f"No se encontró el partido {home_label} vs {away_label} en Winamax ahora mismo.",
                "updated_at": now_iso,
                "home_team": home_label,
                "away_team": away_label,
                "winamax": {
                    "label": "Winamax",
                    "status": "not_found",
                    "reason": "Partido aún sin cuotas publicadas en Winamax.",
                    "odds": {},
                },
                "pokerstars": pokerstars_block,
            }

        bookmakers = matched_event.get("bookmakers") or []
        winamax_bm = next(
            (b for b in bookmakers if str(b.get("key") or "") == "winamax_fr"),
            None,
        ) or next(
            (b for b in bookmakers if str(b.get("key") or "") == "winamax_de"),
            None,
        )

        if not winamax_bm:
            return {
                "status": "not_found",
                "provider": "The Odds API",
                "message": "Winamax no tiene cuotas activas para este partido en este momento.",
                "updated_at": now_iso,
                "home_team": home_label,
                "away_team": away_label,
                "winamax": {
                    "label": "Winamax",
                    "status": "not_found",
                    "reason": "Sin cuotas activas en Winamax.",
                    "odds": {},
                },
                "pokerstars": pokerstars_block,
            }

        w_odds = _extract_bookmaker_markets(
            winamax_bm,
            str(matched_event.get("home_team") or home_team),
            str(matched_event.get("away_team") or away_team),
            home_label,
            away_label,
        )
        return {
            "status": "connected",
            "provider": f"The Odds API ({winamax_bm.get('key')})",
            "message": "Cuotas reales de Winamax actualizadas.",
            "updated_at": str(winamax_bm.get("last_update") or now_iso),
            "home_team": home_label,
            "away_team": away_label,
            "winamax": {
                "label": "Winamax",
                "status": "connected",
                "reason": "",
                "odds": w_odds,
            },
            "pokerstars": pokerstars_block,
        }
