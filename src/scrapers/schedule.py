"""Multi-competition official FC Barcelona schedule scraper from ESPN (LaLiga, UCL, Copa, Supercopa)."""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass
from typing import Any

import httpx

import config
from src.scrapers.cache_manager import CacheManager
from src.scrapers.football_data import normalize_team_name

logger = logging.getLogger(__name__)

BARCELONA_ESPN_ID = "83"
SCHEDULE_CACHE_KEY = "barca_schedule"
SCHEDULE_TTL_HOURS = 0.5  # 30 minutes

COMPETITIONS: tuple[tuple[str, str], ...] = (
    ("esp.1", "LaLiga"),
    ("uefa.champions", "Champions League"),
    ("esp.copa_del_rey", "Copa del Rey"),
    ("esp.super_cup", "Supercopa de España"),
)

COMPETITION_LOGOS: dict[str, str] = {
    "esp.1": "https://a.espncdn.com/i/leaguelogos/soccer/500/740.png",
    "uefa.champions": "https://a.espncdn.com/i/leaguelogos/soccer/500/2.png",
    "esp.copa_del_rey": "https://a.espncdn.com/i/leaguelogos/soccer/500/80.png",
    "esp.super_cup": "https://a.espncdn.com/i/leaguelogos/soccer/500/431.png",
}

ESPN_TEAM_SCHEDULE_URL = (
    "https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/teams/83/schedule{suffix}"
)


@dataclass(frozen=True)
class ScheduleMatch:
    """Normalized official FC Barcelona match from ESPN."""

    event_id: str
    competition_slug: str
    competition_name: str
    competition_logo: str
    round_label: str
    date_iso: str
    status: str  # "played" | "live" | "upcoming"
    barca_es_local: bool
    home_team: str
    away_team: str
    home_logo: str
    away_logo: str
    rival_name: str
    rival_id: str
    rival_logo: str
    venue: str
    home_score: int | None
    away_score: int | None
    barca_result: str | None  # "W" | "D" | "L" | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _parse_score(comp_entry: dict[str, Any]) -> int | None:
    raw = comp_entry.get("score")
    if raw is None:
        return None
    if isinstance(raw, dict):
        val = raw.get("value")
        if val is not None:
            return int(float(val))
        disp = raw.get("displayValue")
        if disp is not None and str(disp).isdigit():
            return int(disp)
        return None
    if isinstance(raw, (int, float)):
        return int(raw)
    if isinstance(raw, str) and raw.isdigit():
        return int(raw)
    return None


def _parse_status(status_type: dict[str, Any]) -> str:
    name = str(status_type.get("name", "")).upper()
    state = str(status_type.get("state", "")).lower()
    if name == "STATUS_FULL_TIME" or state == "post":
        return "played"
    if state == "in" or "IN_PROGRESS" in name or "HALFTIME" in name:
        return "live"
    return "upcoming"


def _translate_round(slug: str, season_type_name: str, chrono_idx: int) -> str:
    st = (season_type_name or "").strip()
    st_low = st.lower()
    if slug == "esp.1":
        return f"Jornada {chrono_idx}"
    if slug == "uefa.champions":
        if "league phase" in st_low or "group" in st_low:
            return f"Fase Liga · J{chrono_idx}"
        if "round of 16" in st_low:
            return "Octavos"
        if "quarter" in st_low:
            return "Cuartos"
        if "semi" in st_low:
            return "Semifinal"
        if "final" in st_low:
            return "Final"
        return st or f"UCL · P{chrono_idx}"
    if "semi" in st_low:
        return "Semifinal"
    if "quarter" in st_low:
        return "Cuartos"
    if "round of 16" in st_low:
        return "Octavos"
    if "round of 32" in st_low:
        return "Dieciseisavos"
    if "final" in st_low:
        return "Final"
    return st or f"Ronda {chrono_idx}"


class BarcaScheduleClient:
    """Fetches and caches FC Barcelona's official multi-competition schedule."""

    def __init__(
        self,
        cache: CacheManager | None = None,
        timeout: float = config.HTTP_TIMEOUT_SECONDS,
    ) -> None:
        self.cache = cache or CacheManager()
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        return {
            "User-Agent": config.DEFAULT_USER_AGENTS[0],
            "Accept": "application/json",
        }

    def fetch_schedule(self, force_refresh: bool = False) -> dict[str, Any]:
        """Return full multi-competition schedule structured for /api/schedule."""
        if not force_refresh:
            cached = self.cache.load_json(
                SCHEDULE_CACHE_KEY, ttl_hours=SCHEDULE_TTL_HOURS, allow_stale=False
            )
            if cached.is_hit and isinstance(cached.data, dict) and cached.data.get("competitions"):
                return cached.data

        raw_by_slug: dict[str, list[dict[str, Any]]] = {}
        network_ok = False

        try:
            with httpx.Client(
                timeout=self.timeout, follow_redirects=True, headers=self._headers()
            ) as client:
                for slug, _ in COMPETITIONS:
                    dedup: dict[str, dict[str, Any]] = {}
                    for suffix in ("", "?fixture=true"):
                        url = ESPN_TEAM_SCHEDULE_URL.format(slug=slug, suffix=suffix)
                        try:
                            resp = client.get(url)
                            if resp.status_code == 200:
                                network_ok = True
                                payload = resp.json()
                                for ev in payload.get("events", []) or []:
                                    eid = str(ev.get("id", ""))
                                    if eid:
                                        dedup[eid] = ev
                        except Exception as exc:
                            logger.warning("Failed fetching schedule %s%s: %s", slug, suffix, exc)
                    raw_by_slug[slug] = list(dedup.values())
        except Exception as exc:
            logger.warning("Schedule HTTP client failed: %s", exc)

        if not network_ok:
            stale = self.cache.load_json(SCHEDULE_CACHE_KEY, allow_stale=True)
            if stale.is_hit and isinstance(stale.data, dict):
                logger.warning("Using stale schedule cache fallback")
                return stale.data

        all_matches: list[ScheduleMatch] = []
        seen_ids: set[str] = set()

        for slug, comp_name in COMPETITIONS:
            events = sorted(
                raw_by_slug.get(slug, []),
                key=lambda e: str(e.get("date", "")),
            )
            comp_logo = COMPETITION_LOGOS.get(slug, "")

            for idx, ev in enumerate(events, start=1):
                eid = str(ev.get("id", ""))
                if not eid or eid in seen_ids:
                    continue
                comps = ev.get("competitions", []) or []
                if not comps:
                    continue
                comp = comps[0]
                competitors = comp.get("competitors", []) or []
                home_c = next((c for c in competitors if c.get("homeAway") == "home"), None)
                away_c = next((c for c in competitors if c.get("homeAway") == "away"), None)
                if not home_c or not away_c:
                    continue

                seen_ids.add(eid)
                h_team_raw = str(home_c.get("team", {}).get("displayName", "Local"))
                a_team_raw = str(away_c.get("team", {}).get("displayName", "Visitante"))
                h_id = str(home_c.get("team", {}).get("id", ""))
                a_id = str(away_c.get("team", {}).get("id", ""))

                h_name = normalize_team_name(h_team_raw)
                a_name = normalize_team_name(a_team_raw)
                barca_es_local = h_id == BARCELONA_ESPN_ID or h_name == "Barcelona"

                def _logo(c: dict[str, Any], tid: str) -> str:
                    logos = c.get("team", {}).get("logos", []) or []
                    if logos and logos[0].get("href"):
                        return str(logos[0]["href"])
                    return f"https://a.espncdn.com/i/teamlogos/soccer/500/{tid}.png" if tid else ""

                h_logo = _logo(home_c, h_id)
                a_logo = _logo(away_c, a_id)

                rival_name = a_name if barca_es_local else h_name
                rival_id = a_id if barca_es_local else h_id
                rival_logo = a_logo if barca_es_local else h_logo

                status = _parse_status(comp.get("status", {}).get("type", {}))
                h_score = _parse_score(home_c) if status in ("played", "live") else None
                a_score = _parse_score(away_c) if status in ("played", "live") else None

                barca_result: str | None = None
                if status == "played" and h_score is not None and a_score is not None:
                    b_s = h_score if barca_es_local else a_score
                    r_s = a_score if barca_es_local else h_score
                    barca_result = "W" if b_s > r_s else "D" if b_s == r_s else "L"

                ev_league_logos = ev.get("league", {}).get("logos", []) or []
                if ev_league_logos and ev_league_logos[0].get("href"):
                    comp_logo = str(ev_league_logos[0]["href"])

                season_type_name = str(ev.get("seasonType", {}).get("name", ""))
                round_label = _translate_round(slug, season_type_name, idx)
                venue = str(comp.get("venue", {}).get("fullName", "") or "")

                all_matches.append(
                    ScheduleMatch(
                        event_id=eid,
                        competition_slug=slug,
                        competition_name=comp_name,
                        competition_logo=comp_logo,
                        round_label=round_label,
                        date_iso=str(ev.get("date", "")),
                        status=status,
                        barca_es_local=barca_es_local,
                        home_team=h_name,
                        away_team=a_name,
                        home_logo=h_logo,
                        away_logo=a_logo,
                        rival_name=rival_name,
                        rival_id=rival_id,
                        rival_logo=rival_logo,
                        venue=venue,
                        home_score=h_score,
                        away_score=a_score,
                        barca_result=barca_result,
                    )
                )

        upcoming = sorted(
            [m.to_dict() for m in all_matches if m.status in ("upcoming", "live")],
            key=lambda m: m["date_iso"],
        )
        played = sorted(
            [m.to_dict() for m in all_matches if m.status == "played"],
            key=lambda m: m["date_iso"],
            reverse=True,
        )

        next_match = upcoming[0] if upcoming else (played[0] if played else None)

        competitions_out: list[dict[str, Any]] = []
        by_competition: dict[str, dict[str, Any]] = {}
        for slug, comp_name in COMPETITIONS:
            c_up = [m for m in upcoming if m["competition_slug"] == slug]
            c_pl = [m for m in played if m["competition_slug"] == slug]
            if not c_up and not c_pl:
                continue
            c_logo = (c_up[0] if c_up else c_pl[0])["competition_logo"]
            competitions_out.append(
                {
                    "slug": slug,
                    "name": comp_name,
                    "logo": c_logo,
                    "played_count": len(c_pl),
                    "upcoming_count": len(c_up),
                }
            )
            by_competition[slug] = {
                "slug": slug,
                "name": comp_name,
                "logo": c_logo,
                "upcoming": c_up,
                "played": c_pl,
            }

        result = {
            "competitions": competitions_out,
            "next_match": next_match,
            "upcoming": upcoming,
            "played": played,
            "by_competition": by_competition,
        }
        self.cache.save_json(SCHEDULE_CACHE_KEY, result)
        return result
