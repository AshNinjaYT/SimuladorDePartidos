"""Real-time match context from ESPN: event detection, official referee, injuries, and confirmed/probable lineups."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import httpx
from bs4 import BeautifulSoup

import config
from src.scrapers.cache_manager import CacheManager
from src.scrapers.football_data import _strip_accents, normalize_team_name
from src.scrapers.player_stats import PlayerStats, PlayerStatsClient, _parse_exclusion_list

logger = logging.getLogger(__name__)

ESPN_SCOREBOARD_URL = "https://site.api.espn.com/apis/site/v2/sports/soccer/{league_slug}/scoreboard"
ESPN_SCHEDULE_URL = "https://site.api.espn.com/apis/site/v2/sports/soccer/{league_slug}/teams/{team_id}/schedule"
ESPN_SUMMARY_URL = "https://site.api.espn.com/apis/site/v2/sports/soccer/{league_slug}/summary?event={event_id}"
FF_CALENDAR_URL = "https://www.futbolfantasy.com/laliga/calendario"

BARCELONA_ESPN_ID = "83"

_FF_TEAM_SLUG_TOKENS: dict[str, str] = {
    "barcelona": "barcelona",
    "atletico madrid": "atletico",
    "real madrid": "real-madrid",
    "athletic bilbao": "athletic",
    "real sociedad": "real-sociedad",
    "real betis": "betis",
    "sevilla": "sevilla",
    "villarreal": "villarreal",
    "valencia": "valencia",
    "celta vigo": "celta",
    "osasuna": "osasuna",
    "getafe": "getafe",
    "mallorca": "mallorca",
    "girona": "girona",
    "rayo vallecano": "rayo",
    "espanyol": "espanyol",
    "alaves": "alaves",
    "deportivo la coruna": "deportivo",
    "elche": "elche",
    "levante": "levante",
    "malaga": "malaga",
    "racing santander": "racing",
    "real oviedo": "oviedo",
}


@dataclass
class TeamLineupContext:
    """Lineup context (confirmed or probable) for a single team."""

    team: str
    team_id: str
    logo_url: str
    formation: str
    starters: list[tuple[PlayerStats, float]]
    subs: list[tuple[PlayerStats, float]]
    bajas_detectadas: list[dict[str, str]] = field(default_factory=list)
    bajas_manuales: list[str] = field(default_factory=list)


@dataclass
class MatchContext:
    """Complete real-world context for a Barcelona match."""

    event_id: str | None
    fecha: str | None
    competicion: str
    competition_slug: str
    match_status: str  # "played" | "live" | "upcoming"
    real_home_score: int | None
    real_away_score: int | None
    arbitro_estado: str  # "confirmado" | "sin_confirmar"
    arbitro_nombre: str
    arbitro_fuente: str
    factor_arbitro_auto: float
    alineacion_estado: str  # "confirmada" | "probable"
    barca_lineup: TeamLineupContext
    rival_lineup: TeamLineupContext


def _norm_pos_short(pos_abbr: str) -> str:
    p = (pos_abbr or "M").strip().upper()
    if p.startswith("G"):
        return "G"
    if p.startswith("D"):
        return "D"
    if p.startswith("F") or p.startswith("A"):
        return "F"
    return "M"


def _match_player(
    athlete_id: str,
    display_name: str,
    squad: list[PlayerStats],
    team_name: str,
    pos_abbr: str = "M",
    jersey: str = "",
) -> PlayerStats:
    """Match an ESPN summary athlete against the team's PlayerStats list, or synthesize a clean entry."""
    if athlete_id:
        by_id = next((p for p in squad if p.athlete_id == athlete_id), None)
        if by_id is not None:
            if jersey and not by_id.jersey:
                by_id.jersey = jersey
            return by_id

    norm_target = _strip_accents(display_name).lower()
    by_name = next(
        (
            p
            for p in squad
            if _strip_accents(p.name).lower() == norm_target
            or norm_target in _strip_accents(p.name).lower()
            or _strip_accents(p.name).lower() in norm_target
        ),
        None,
    )
    if by_name is not None:
        if jersey and not by_name.jersey:
            by_name.jersey = jersey
        if athlete_id and not by_name.athlete_id:
            by_name.athlete_id = athlete_id
            by_name.headshot_url = f"https://a.espncdn.com/i/headshots/soccer/players/full/{athlete_id}.png"
        return by_name

    pos = _norm_pos_short(pos_abbr)
    headshot = (
        f"https://a.espncdn.com/i/headshots/soccer/players/full/{athlete_id}.png"
        if athlete_id
        else ""
    )
    return PlayerStats(
        name=display_name,
        team=team_name,
        position=pos,
        minutes=180.0,
        appearances=2,
        starts=2,
        sub_ins=0,
        goals=0.0,
        assists=0.0,
        xg=0.2 if pos in ("M", "F") else 0.04,
        xa=0.1 if pos in ("M", "F") else 0.02,
        shots=2.0 if pos != "G" else 0.0,
        shots_on_target=0.7 if pos != "G" else 0.0,
        fouls_committed=1.5 if pos != "G" else 0.0,
        yellow_cards=0.2,
        red_cards=0.0,
        xg_per_90=0.22 if pos == "F" else 0.10 if pos == "M" else 0.03 if pos == "D" else 0.0,
        xa_per_90=0.12 if pos in ("M", "F") else 0.04,
        shots_per_90=1.2 if pos == "F" else 0.7 if pos == "M" else 0.3 if pos == "D" else 0.0,
        sot_per_90=0.45 if pos == "F" else 0.25 if pos == "M" else 0.1 if pos == "D" else 0.0,
        fouls_per_90=0.8 if pos != "G" else 0.0,
        yellow_per_90=0.12 if pos != "G" else 0.02,
        injured=False,
        source="espn_summary",
        xg_is_pure=False,
        athlete_id=athlete_id,
        jersey=jersey,
        headshot_url=headshot,
    )


class MatchContextClient:
    """Fetches real match event, referee, injuries, and confirmed/probable lineups from ESPN."""

    def __init__(
        self,
        cache: CacheManager | None = None,
        player_client: PlayerStatsClient | None = None,
        timeout: float = config.HTTP_TIMEOUT_SECONDS,
    ) -> None:
        self.cache = cache or CacheManager()
        self.player_client = player_client or PlayerStatsClient(cache=self.cache)
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        return {
            "User-Agent": config.DEFAULT_USER_AGENTS[0],
            "Accept": "application/json",
        }

    def _fetch_json_cached(
        self,
        url: str,
        cache_key: str,
        ttl_hours: float,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        if not force_refresh:
            cached = self.cache.load_json(cache_key, ttl_hours=ttl_hours, allow_stale=False)
            if cached.is_hit and isinstance(cached.data, dict):
                return cached.data

        try:
            with httpx.Client(timeout=self.timeout, follow_redirects=True, headers=self._headers()) as client:
                resp = client.get(url)
                resp.raise_for_status()
                payload = resp.json()
            self.cache.save_json(cache_key, payload)
            return payload
        except Exception as exc:
            logger.warning("ESPN fetch failed for %s: %s", url, exc)
            stale = self.cache.load_json(cache_key, allow_stale=True)
            if stale.is_hit and isinstance(stale.data, dict):
                return stale.data
            return {}

    def _find_event(
        self,
        rival_canon: str,
        barca_es_local: bool,
        competition_slug: str = "esp.1",
        force_refresh: bool = False,
    ) -> tuple[str | None, str | None, bool]:
        """Locate the real ESPN event_id between Barcelona and rival.

        Returns (event_id, iso_date, is_today).
        """
        candidates: list[dict[str, Any]] = []

        # 1. Check live/today scoreboard
        sb = self._fetch_json_cached(
            ESPN_SCOREBOARD_URL.format(league_slug=competition_slug),
            f"espn_scoreboard_{competition_slug}",
            ttl_hours=0.25,
            force_refresh=force_refresh,
        )
        candidates.extend(sb.get("events", []) or [])

        # 2. Check upcoming fixtures for Barcelona
        fix = self._fetch_json_cached(
            ESPN_SCHEDULE_URL.format(league_slug=competition_slug, team_id=BARCELONA_ESPN_ID) + "?fixture=true",
            f"espn_barca_fixtures_{competition_slug}",
            ttl_hours=2.0,
            force_refresh=force_refresh,
        )
        candidates.extend(fix.get("events", []) or [])

        # 3. Check already played Barcelona matches as fallback
        played = self._fetch_json_cached(
            ESPN_SCHEDULE_URL.format(league_slug=competition_slug, team_id=BARCELONA_ESPN_ID),
            f"espn_barca_schedule_played_{competition_slug}",
            ttl_hours=6.0,
            force_refresh=force_refresh,
        )
        candidates.extend(played.get("events", []) or [])

        now_date = datetime.now(timezone.utc).date()
        exact_matches: list[tuple[int, str, str, bool]] = []
        venue_agnostic_matches: list[tuple[int, str, str, bool]] = []

        for ev in candidates:
            comps = ev.get("competitions", []) or []
            if not comps:
                continue
            comp = comps[0]
            competitors = comp.get("competitors", []) or []
            home_comp = next((c for c in competitors if c.get("homeAway") == "home"), None)
            away_comp = next((c for c in competitors if c.get("homeAway") == "away"), None)
            if not home_comp or not away_comp:
                continue

            h_name = normalize_team_name(str(home_comp.get("team", {}).get("displayName", "")))
            a_name = normalize_team_name(str(away_comp.get("team", {}).get("displayName", "")))
            if {h_name, a_name} != {"Barcelona", rival_canon}:
                continue

            ev_id = str(ev.get("id", ""))
            ev_date = str(ev.get("date", ""))
            st_name = str(comp.get("status", {}).get("type", {}).get("name", ""))
            is_scheduled = st_name != "STATUS_FULL_TIME"
            priority = 0 if is_scheduled else 1

            is_today = False
            try:
                dt = datetime.fromisoformat(ev_date.replace("Z", "+00:00"))
                is_today = dt.date() == now_date
            except Exception:
                pass

            venue_matches = (barca_es_local and h_name == "Barcelona") or (
                not barca_es_local and a_name == "Barcelona"
            )
            if venue_matches:
                exact_matches.append((priority, ev_id, ev_date, is_today))
            else:
                venue_agnostic_matches.append((priority, ev_id, ev_date, is_today))

        chosen = exact_matches or venue_agnostic_matches
        if not chosen:
            return None, None, False

        chosen.sort(key=lambda x: (x[0], x[2]))
        _, ev_id, ev_date, is_today = chosen[0]
        return ev_id, ev_date, is_today

    def _extract_official(self, summary: dict[str, Any]) -> tuple[str, str, float]:
        header_comp = (summary.get("header", {}).get("competitions") or [{}])[0]
        officials = (
            summary.get("gameInfo", {}).get("officials")
            or header_comp.get("officials")
            or summary.get("boxscore", {}).get("officials")
            or []
        )
        if not officials:
            return "sin_confirmar", "Árbitro sin confirmar", 1.0

        main_ref = next(
            (
                o
                for o in officials
                if "referee" in str(o.get("position", {}).get("name", "")).lower()
            ),
            officials[0],
        )
        name = str(main_ref.get("displayName") or main_ref.get("fullName") or "").strip()
        if not name:
            return "sin_confirmar", "Árbitro sin confirmar", 1.0
        return "confirmado", name, 1.0

    def _fetch_official_from_futbolfantasy(
        self,
        home_team: str,
        away_team: str,
        ev_date: str | None,
    ) -> str | None:
        """Query FutbolFantasy LaLiga calendar & match page for designated CTA referee."""
        h_tok = _FF_TEAM_SLUG_TOKENS.get(home_team.lower(), home_team.lower().split()[0])
        a_tok = _FF_TEAM_SLUG_TOKENS.get(away_team.lower(), away_team.lower().split()[0])
        cache_key = f"ff_referee_{h_tok}_{a_tok}_{(ev_date or '')[:10]}"
        cached = self.cache.load_json(cache_key, ttl_hours=1.0, allow_stale=False)
        if cached.is_hit and isinstance(cached.data, dict):
            return cached.data.get("referee")

        referee_name: str | None = None
        try:
            with httpx.Client(timeout=8.0, follow_redirects=True, headers=self._headers()) as client:
                cal_resp = client.get(FF_CALENDAR_URL)
                if cal_resp.status_code != 200:
                    return None
                soup = BeautifulSoup(cal_resp.text, "lxml")
                candidate_urls: list[str] = []
                for a in soup.find_all("a", href=True):
                    href = str(a["href"])
                    h_low = href.lower()
                    if "/partidos/" in h_low and h_tok in h_low and a_tok in h_low:
                        full = href if href.startswith("http") else f"https://www.futbolfantasy.com{href}"
                        if full not in candidate_urls:
                            candidate_urls.append(full)

                # Prefer exact home-away order in URL slug (e.g. barcelona-atletico)
                candidate_urls.sort(
                    key=lambda u: 0 if f"-{h_tok}-{a_tok}" in u.lower() else 1
                )

                for match_url in candidate_urls[:2]:
                    mr = client.get(match_url)
                    if mr.status_code != 200:
                        continue
                    msoup = BeautifulSoup(mr.text, "lxml")
                    # Optional date window check (±3 days) if ev_date is available
                    page_text = msoup.get_text(" | ", strip=True)
                    for el in msoup.find_all(string=lambda t: t and "rbitro:" in t.lower()):
                        parent_txt = el.parent.parent.get_text(" | ", strip=True)
                        parts = [p.strip() for p in parent_txt.split("|") if p.strip()]
                        for i, part in enumerate(parts):
                            if "rbitro:" in part.lower() and i + 1 < len(parts):
                                cand = parts[i + 1]
                                if cand and cand.lower() not in ("cronica", "crónica", "previa", "-", "por confirmar"):
                                    referee_name = cand
                                    break
                        if referee_name:
                            break
                    if referee_name:
                        break
        except Exception as exc:
            logger.debug("FutbolFantasy referee lookup failed: %s", exc)

        self.cache.save_json(cache_key, {"referee": referee_name})
        return referee_name

    def _extract_injuries_from_summary(
        self, summary: dict[str, Any], team_id: str, squad: list[PlayerStats]
    ) -> list[dict[str, str]]:
        bajas: list[dict[str, str]] = []
        seen: set[str] = set()

        for grp in summary.get("injuries", []) or []:
            grp_tid = str(grp.get("team", {}).get("id", ""))
            if grp_tid and grp_tid != str(team_id):
                continue
            for inj in grp.get("injuries", []) or []:
                ath = inj.get("athlete", {}) or {}
                name = str(ath.get("displayName", "")).strip()
                status = str(inj.get("status", "Baja"))
                if name and name not in seen:
                    bajas.append({"name": name, "motivo": status})
                    seen.add(name)

        for p in squad:
            if p.injured and p.name not in seen:
                bajas.append({"name": p.name, "motivo": p.injury_status or "Lesion/Sancion"})
                seen.add(p.name)

        return bajas

    def _build_confirmed_lineup(
        self,
        roster_block: dict[str, Any],
        team_name: str,
        team_id: str,
        logo_url: str,
        squad: list[PlayerStats],
        bajas_detectadas: list[dict[str, str]],
        manual_exclusions: list[str],
    ) -> TeamLineupContext:
        formation = str(roster_block.get("formation") or "4-3-3")
        raw_players = roster_block.get("roster", []) or []
        excluded_tokens = _parse_exclusion_list(manual_exclusions)
        starters: list[tuple[PlayerStats, float]] = []
        subs: list[tuple[PlayerStats, float]] = []

        for entry in raw_players:
            ath = entry.get("athlete", {}) or {}
            aid = str(ath.get("id", "") or "")
            dname = str(ath.get("displayName", "Unknown"))
            pos_abbr = str(entry.get("position", {}).get("abbreviation", "M"))
            jersey = str(entry.get("jersey", "") or "")
            p_obj = _match_player(aid, dname, squad, team_name, pos_abbr=pos_abbr, jersey=jersey)
            p_norm = _strip_accents(p_obj.name).lower()
            if any(tok in p_norm for tok in excluded_tokens):
                continue
            if entry.get("starter"):
                avg_min = min(90.0, max(65.0, p_obj.minutes / max(1, p_obj.appearances)))
                starters.append((p_obj, 90.0 if p_obj.position == "G" else avg_min))
            else:
                subs.append((p_obj, 22.0))

        # If manual exclusions removed a starter, promote from subs/squad
        used_names = {p.name for p, _ in starters}
        while len(starters) < 11 and subs:
            sub_p, _ = subs.pop(0)
            if sub_p.name not in used_names:
                starters.append((sub_p, 75.0 if sub_p.position != "G" else 90.0))
                used_names.add(sub_p.name)
        if len(starters) < 11:
            for p in squad:
                if len(starters) >= 11:
                    break
                p_norm = _strip_accents(p.name).lower()
                if p.name not in used_names and not any(tok in p_norm for tok in excluded_tokens):
                    starters.append((p, 75.0 if p.position != "G" else 90.0))
                    used_names.add(p.name)

        return TeamLineupContext(
            team=team_name,
            team_id=team_id,
            logo_url=logo_url,
            formation=formation,
            starters=starters[:11],
            subs=subs[:7],
            bajas_detectadas=bajas_detectadas,
            bajas_manuales=manual_exclusions,
        )

    def _build_probable_lineup(
        self,
        team_name: str,
        team_id: str,
        logo_url: str,
        squad: list[PlayerStats],
        bajas_detectadas: list[dict[str, str]],
        manual_exclusions: list[str],
        manual_lineup: list[str] | str | None = None,
        competition_slug: str = "esp.1",
        force_refresh: bool = False,
    ) -> TeamLineupContext:
        """Build probable XI from the team's last 3-5 real played matches on ESPN."""
        sched = self._fetch_json_cached(
            ESPN_SCHEDULE_URL.format(league_slug=competition_slug, team_id=team_id),
            f"espn_schedule_played_{competition_slug}_{team_id}",
            ttl_hours=6.0,
            force_refresh=force_refresh,
        )
        played_events = [
            e
            for e in (sched.get("events", []) or [])
            if e.get("competitions", [{}])[0].get("status", {}).get("type", {}).get("name") == "STATUS_FULL_TIME"
        ]
        # Sort newest first and take last 5 matches
        played_events.sort(key=lambda e: str(e.get("date", "")), reverse=True)
        recent_events = played_events[:5]

        start_scores: dict[str, float] = {}
        recent_apps: dict[str, float] = {}
        detected_formation = "4-3-3"

        for idx, ev in enumerate(recent_events):
            ev_id = str(ev.get("id", ""))
            if not ev_id:
                continue
            sm = self._fetch_json_cached(
                ESPN_SUMMARY_URL.format(league_slug=competition_slug, event_id=ev_id),
                f"espn_summary_{competition_slug}_{ev_id}",
                ttl_hours=24.0,
                force_refresh=False,
            )
            weight = 0.85**idx
            for r_blk in sm.get("rosters", []) or []:
                if str(r_blk.get("team", {}).get("id", "")) != str(team_id):
                    continue
                if idx == 0 and r_blk.get("formation"):
                    detected_formation = str(r_blk.get("formation"))
                for entry in r_blk.get("roster", []) or []:
                    ath = entry.get("athlete", {}) or {}
                    aid = str(ath.get("id", "") or "")
                    dname = str(ath.get("displayName", ""))
                    pos_abbr = str(entry.get("position", {}).get("abbreviation", "M"))
                    jersey = str(entry.get("jersey", "") or "")
                    p_obj = _match_player(aid, dname, squad, team_name, pos_abbr=pos_abbr, jersey=jersey)
                    key = p_obj.name
                    if entry.get("starter"):
                        start_scores[key] = start_scores.get(key, 0.0) + weight
                    if entry.get("starter") or entry.get("subbedIn"):
                        recent_apps[key] = recent_apps.get(key, 0.0) + weight

        excluded_tokens = _parse_exclusion_list(manual_exclusions)
        auto_excluded_norms = {_strip_accents(b["name"]).lower() for b in bajas_detectadas}

        available: list[PlayerStats] = []
        for p in squad:
            p_norm = _strip_accents(p.name).lower()
            if p_norm in auto_excluded_norms or any(tok in p_norm for tok in excluded_tokens):
                continue
            available.append(p)

        def _rank_key(p: PlayerStats) -> tuple[float, float, float, int]:
            return (
                start_scores.get(p.name, 0.0),
                recent_apps.get(p.name, 0.0),
                p.minutes,
                p.starts,
            )

        manual_tokens: list[str] = []
        if manual_lineup:
            if isinstance(manual_lineup, str):
                manual_tokens = [_strip_accents(x).lower() for x in manual_lineup.split(",") if x.strip()]
            else:
                manual_tokens = [_strip_accents(str(x)).lower() for x in manual_lineup if str(x).strip()]

        starters: list[PlayerStats] = []
        used: set[str] = set()

        if manual_tokens:
            for tok in manual_tokens:
                match = next(
                    (p for p in available if tok in _strip_accents(p.name).lower() and p.name not in used),
                    None,
                )
                if match is not None:
                    starters.append(match)
                    used.add(match.name)

        if len(starters) < 11:
            gks = sorted([p for p in available if p.position == "G" and p.name not in used], key=_rank_key, reverse=True)
            defs = sorted([p for p in available if p.position == "D" and p.name not in used], key=_rank_key, reverse=True)
            mids = sorted([p for p in available if p.position == "M" and p.name not in used], key=_rank_key, reverse=True)
            fwds = sorted([p for p in available if p.position == "F" and p.name not in used], key=_rank_key, reverse=True)

            # Ensure 1 GK + balanced outfield lines (at least 3 DEF, 2 MID, 1 FWD)
            if gks and not any(p.position == "G" for p in starters):
                starters.append(gks[0])
                used.add(gks[0].name)

            for pool, min_cnt in ((defs, 3), (mids, 2), (fwds, 1)):
                curr_cnt = sum(1 for p in starters if p.position == pool[0].position) if pool else 0
                for p in pool:
                    if curr_cnt >= min_cnt or len(starters) >= 11:
                        break
                    if p.name not in used:
                        starters.append(p)
                        used.add(p.name)
                        curr_cnt += 1

            if len(starters) < 11:
                rest = sorted([p for p in available if p.name not in used and p.position != "G"], key=_rank_key, reverse=True)
                for p in rest:
                    if len(starters) >= 11:
                        break
                    starters.append(p)
                    used.add(p.name)

        starters = starters[:11]
        subs_pool = sorted(
            [p for p in available if p.name not in used and p.position != "G"],
            key=_rank_key,
            reverse=True,
        )[:6]

        def _est_starter_mins(p: PlayerStats) -> float:
            if p.position == "G":
                return 90.0
            if p.appearances > 0 and p.minutes > 0:
                return float(min(88.0, max(68.0, p.minutes / p.appearances)))
            return 78.0

        def _est_sub_mins(p: PlayerStats) -> float:
            if p.appearances > 0 and p.minutes > 0:
                avg = p.minutes / p.appearances
                return float(min(32.0, max(14.0, avg * 0.45)))
            return 22.0

        return TeamLineupContext(
            team=team_name,
            team_id=team_id,
            logo_url=logo_url,
            formation=detected_formation,
            starters=[(p, _est_starter_mins(p)) for p in starters],
            subs=[(p, _est_sub_mins(p)) for p in subs_pool],
            bajas_detectadas=bajas_detectadas,
            bajas_manuales=manual_exclusions,
        )

    def fetch_espn_team_matches_df(
        self,
        team_id: str,
        team_name: str,
        competition_slug: str = "uefa.champions",
    ) -> Any:
        """Build a minimal historical match DataFrame from ESPN schedule for rivals outside football-data."""
        import pandas as pd

        rows: list[dict[str, Any]] = []
        for slug in (competition_slug, "uefa.champions", "eng.1", "ger.1", "ita.1", "fra.1"):
            if not slug or not team_id:
                continue
            sched = self._fetch_json_cached(
                ESPN_SCHEDULE_URL.format(league_slug=slug, team_id=team_id),
                f"espn_schedule_played_{slug}_{team_id}",
                ttl_hours=6.0,
            )
            for ev in sched.get("events", []) or []:
                comp = (ev.get("competitions") or [{}])[0]
                if comp.get("status", {}).get("type", {}).get("name") != "STATUS_FULL_TIME":
                    continue
                comps = comp.get("competitors", []) or []
                hc = next((c for c in comps if c.get("homeAway") == "home"), None)
                ac = next((c for c in comps if c.get("homeAway") == "away"), None)
                if not hc or not ac:
                    continue
                try:
                    hg = int(float((hc.get("score") or {}).get("value", 0)))
                    ag = int(float((ac.get("score") or {}).get("value", 0)))
                except Exception:
                    continue
                h_t = team_name if str(hc.get("team", {}).get("id", "")) == str(team_id) else normalize_team_name(
                    str(hc.get("team", {}).get("displayName", "Opp"))
                )
                a_t = team_name if str(ac.get("team", {}).get("id", "")) == str(team_id) else normalize_team_name(
                    str(ac.get("team", {}).get("displayName", "Opp"))
                )
                dt = pd.to_datetime(ev.get("date", ""), errors="coerce")
                if pd.isna(dt):
                    continue
                rows.append({
                    "Season": config.DEFAULT_TEMPORADA,
                    "Date": dt.tz_localize(None) if dt.tzinfo else dt,
                    "HomeTeam": h_t,
                    "AwayTeam": a_t,
                    "FTHG": hg,
                    "FTAG": ag,
                    "HTHG": round(hg * 0.45),
                    "HTAG": round(ag * 0.45),
                    "HS": 12,
                    "AS": 11,
                    "HST": 4,
                    "AST": 4,
                    "HC": 5,
                    "AC": 4,
                    "HF": 12,
                    "AF": 12,
                    "HY": 2,
                    "AY": 2,
                    "HR": 0,
                    "AR": 0,
                })
            if rows:
                break
        return pd.DataFrame(rows)

    def fetch_match_context(
        self,
        rival: str,
        barca_es_local: bool,
        barca_squad: list[PlayerStats],
        rival_squad: list[PlayerStats],
        excluir_jugadores: list[str] | str | None = None,
        alineacion_barca: list[str] | str | None = None,
        event_id: str | None = None,
        competition_slug: str = "esp.1",
        force_refresh: bool = False,
    ) -> MatchContext:
        """Build complete real-world match context for Barcelona vs Rival."""
        rival_canon = normalize_team_name(rival)
        barca_id, barca_logo = self.player_client.get_espn_team_id_and_logo("Barcelona")
        try:
            rival_id, rival_logo = self.player_client.get_espn_team_id_and_logo(
                rival_canon, competition_slug=competition_slug
            )
        except Exception:
            rival_id, rival_logo = "", ""

        ev_id = event_id
        ev_date: str | None = None
        is_today = False
        if not ev_id:
            ev_id, ev_date, is_today = self._find_event(
                rival_canon,
                barca_es_local=barca_es_local,
                competition_slug=competition_slug,
                force_refresh=force_refresh,
            )

        summary: dict[str, Any] = {}
        if ev_id:
            ttl = (10.0 / 60.0) if is_today else 6.0
            summary = self._fetch_json_cached(
                ESPN_SUMMARY_URL.format(league_slug=competition_slug, event_id=ev_id),
                f"espn_summary_{competition_slug}_{ev_id}",
                ttl_hours=ttl,
                force_refresh=force_refresh,
            )

        # Extract date, status, real scores, and rival_id/logo from summary header if available
        match_status = "upcoming"
        real_home_score: int | None = None
        real_away_score: int | None = None
        header_comp = (summary.get("header", {}).get("competitions") or [{}])[0]
        if header_comp:
            if not ev_date and header_comp.get("date"):
                ev_date = str(header_comp.get("date"))
            st_type = header_comp.get("status", {}).get("type", {})
            st_name = str(st_type.get("name", "")).upper()
            st_state = str(st_type.get("state", "")).lower()
            if st_name == "STATUS_FULL_TIME" or st_state == "post":
                match_status = "played"
            elif st_state == "in":
                match_status = "live"
            for comp_entry in header_comp.get("competitors", []) or []:
                tid = str(comp_entry.get("team", {}).get("id", ""))
                ha = comp_entry.get("homeAway")
                if tid and tid != barca_id and not rival_id:
                    rival_id = tid
                logos = comp_entry.get("team", {}).get("logos", []) or []
                if tid and tid != barca_id and logos and logos[0].get("href"):
                    rival_logo = str(logos[0]["href"])
                if match_status in ("played", "live"):
                    sc_raw = comp_entry.get("score")
                    try:
                        sc_val = int(float(sc_raw)) if sc_raw is not None else None
                    except Exception:
                        sc_val = None
                    if ha == "home":
                        real_home_score = sc_val
                    elif ha == "away":
                        real_away_score = sc_val

        arbitro_estado, arbitro_nombre, factor_arbitro_auto = self._extract_official(summary)
        arbitro_fuente = "ESPN" if arbitro_estado == "confirmado" else "none"
        if arbitro_estado == "sin_confirmar" and competition_slug == "esp.1":
            h_team = "Barcelona" if barca_es_local else rival_canon
            a_team = rival_canon if barca_es_local else "Barcelona"
            ff_ref = self._fetch_official_from_futbolfantasy(h_team, a_team, ev_date)
            if ff_ref:
                arbitro_estado = "confirmado"
                arbitro_nombre = ff_ref
                arbitro_fuente = "FutbolFantasy (CTA)"

        barca_bajas_auto = self._extract_injuries_from_summary(summary, barca_id, barca_squad)
        rival_bajas_auto = (
            self._extract_injuries_from_summary(summary, rival_id, rival_squad)
            if rival_id
            else []
        )

        manual_display = (
            [x.strip() for x in excluir_jugadores.split(",") if x.strip()]
            if isinstance(excluir_jugadores, str)
            else [str(x).strip() for x in (excluir_jugadores or []) if str(x).strip()]
        )

        rosters = summary.get("rosters", []) or []
        barca_roster_blk = next(
            (r for r in rosters if str(r.get("team", {}).get("id", "")) == str(barca_id)), None
        )
        rival_roster_blk = next(
            (r for r in rosters if str(r.get("team", {}).get("id", "")) == str(rival_id)), None
        )

        barca_confirmed_starters = (
            sum(1 for p in (barca_roster_blk or {}).get("roster", []) if p.get("starter"))
        )
        rival_confirmed_starters = (
            sum(1 for p in (rival_roster_blk or {}).get("roster", []) if p.get("starter"))
        )

        if barca_confirmed_starters == 11 and rival_confirmed_starters == 11 and not alineacion_barca:
            alineacion_estado = "confirmada"
            barca_lu = self._build_confirmed_lineup(
                barca_roster_blk,  # type: ignore[arg-type]
                "Barcelona",
                barca_id,
                barca_logo,
                barca_squad,
                barca_bajas_auto,
                manual_display,
            )
            rival_lu = self._build_confirmed_lineup(
                rival_roster_blk,  # type: ignore[arg-type]
                rival_canon,
                rival_id,
                rival_logo,
                rival_squad,
                rival_bajas_auto,
                [],
            )
        else:
            alineacion_estado = "probable"
            barca_lu = self._build_probable_lineup(
                "Barcelona",
                barca_id,
                barca_logo,
                barca_squad,
                barca_bajas_auto,
                manual_display,
                manual_lineup=alineacion_barca,
                competition_slug=competition_slug,
                force_refresh=force_refresh,
            )
            if rival_id and rival_squad:
                rival_lu = self._build_probable_lineup(
                    rival_canon,
                    rival_id,
                    rival_logo,
                    rival_squad,
                    rival_bajas_auto,
                    [],
                    competition_slug=competition_slug,
                    force_refresh=force_refresh,
                )
            else:
                rival_lu = TeamLineupContext(
                    team=rival_canon,
                    team_id=rival_id,
                    logo_url=rival_logo,
                    formation="4-4-2",
                    starters=[],
                    subs=[],
                    bajas_detectadas=rival_bajas_auto,
                )

        comp_name_map = {
            "esp.1": "LaLiga",
            "uefa.champions": "Champions League",
            "esp.copa_del_rey": "Copa del Rey",
            "esp.super_cup": "Supercopa de España",
        }

        return MatchContext(
            event_id=ev_id,
            fecha=ev_date,
            competicion=comp_name_map.get(competition_slug, "LaLiga"),
            competition_slug=competition_slug,
            match_status=match_status,
            real_home_score=real_home_score,
            real_away_score=real_away_score,
            arbitro_estado=arbitro_estado,
            arbitro_nombre=arbitro_nombre,
            arbitro_fuente=arbitro_fuente,
            factor_arbitro_auto=factor_arbitro_auto,
            alineacion_estado=alineacion_estado,
            barca_lineup=barca_lu,
            rival_lineup=rival_lu,
        )
