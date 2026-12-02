"""Player statistics scraper with multi-source fallback (Understat -> FotMob -> ESPN -> Stale Cache)."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import asdict, dataclass
from typing import Any

import httpx

import config
from src.scrapers.cache_manager import CacheManager
from src.scrapers.football_data import _strip_accents, normalize_team_name

logger = logging.getLogger(__name__)

ESPN_LEAGUE_TEAMS_URL = "https://site.api.espn.com/apis/site/v2/sports/soccer/{league_slug}/teams"
ESPN_TEAMS_URL = "https://site.api.espn.com/apis/site/v2/sports/soccer/esp.1/teams"
ESPN_ROSTER_URL = "https://site.api.espn.com/apis/site/v2/sports/soccer/{league_slug}/teams/{team_id}/roster"
UNDERSTAT_TEAM_URL = "https://understat.com/team/{team_slug}/{year}"
FOTMOB_TEAM_URL = "https://www.fotmob.com/api/data/teams?id={team_id}"

FOTMOB_TEAM_IDS: dict[str, int] = {
    "Barcelona": 8634,
    "Real Madrid": 8633,
    "Atletico Madrid": 9906,
    "Athletic Bilbao": 8315,
    "Real Sociedad": 8560,
    "Real Betis": 8603,
    "Sevilla": 8302,
    "Villarreal": 10205,
    "Valencia": 10267,
    "Celta Vigo": 9910,
    "Osasuna": 8371,
    "Getafe": 8305,
    "Mallorca": 8661,
    "Girona": 7732,
    "Rayo Vallecano": 8370,
    "Espanyol": 8558,
    "Alaves": 9866,
    "Las Palmas": 8306,
    "Leganes": 7854,
    "Valladolid": 10281,
    "Deportivo La Coruna": 9783,
    "Elche": 10268,
    "Levante": 8581,
    "Real Oviedo": 8670,
    "Malaga": 9864,
    "Racing Santander": 8696,
}

UNDERSTAT_SLUGS: dict[str, str] = {
    "Barcelona": "Barcelona",
    "Real Madrid": "Real_Madrid",
    "Atletico Madrid": "Atletico_Madrid",
    "Athletic Bilbao": "Athletic_Club",
    "Real Sociedad": "Real_Sociedad",
    "Real Betis": "Real_Betis",
    "Sevilla": "Sevilla",
    "Villarreal": "Villarreal",
    "Valencia": "Valencia",
    "Celta Vigo": "Celta_Vigo",
    "Osasuna": "Osasuna",
    "Getafe": "Getafe",
    "Mallorca": "Mallorca",
    "Girona": "Girona",
    "Rayo Vallecano": "Rayo_Vallecano",
    "Espanyol": "Espanyol",
    "Alaves": "Alaves",
    "Las Palmas": "Las_Palmas",
    "Leganes": "Leganes",
    "Valladolid": "Valladolid",
    "Deportivo La Coruna": "Deportivo_La_Coruna",
    "Elche": "Elche",
    "Levante": "Levante",
    "Real Oviedo": "Real_Oviedo",
}


@dataclass
class PlayerStats:
    """Normalized per-player season and per-90 statistics."""

    name: str
    team: str
    position: str
    minutes: float
    appearances: int
    starts: int
    sub_ins: int
    goals: float
    assists: float
    xg: float
    xa: float
    shots: float
    shots_on_target: float
    fouls_committed: float
    yellow_cards: float
    red_cards: float
    xg_per_90: float
    xa_per_90: float
    shots_per_90: float
    sot_per_90: float
    fouls_per_90: float
    yellow_per_90: float
    injured: bool = False
    source: str = "unknown"
    xg_is_pure: bool = False
    athlete_id: str = ""
    jersey: str = ""
    headshot_url: str = ""
    injury_status: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PlayerStats:
        valid_keys = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in data.items() if k in valid_keys}
        return cls(**filtered)


def describe_player_source(source: str, players: list[PlayerStats] | None = None) -> str:
    """Return a human-readable, transparent description of the player stats source and xG nature."""
    base = source
    if source == "cache_fresh" and players:
        base = players[0].source
    elif source == "cache_stale_fallback" and players:
        base = f"{players[0].source} (cache expirado)"

    if "understat" in base:
        return f"Understat ({base}: xG/xA puro y minutos reales)"
    if "fotmob" in base:
        return f"FotMob ({base}: goles/minutos reales, sin xG puro)"
    if "espn" in base:
        return f"ESPN Open API ({base}: tiros/goles reales, xG proxy derivado de tiros, sin xG puro)"
    return f"{source} (fuente no verificada)"


def _season_to_start_year(temporada: str) -> int:
    """Convert '2627' -> 2026."""
    if len(temporada) == 4 and temporada.isdigit():
        return 2000 + int(temporada[:2])
    return 2026


def _shrunk_per_90(total: float, minutes: float, prior_per_90: float, prior_mins: float = 180.0) -> float:
    """Compute per-90 rate with Bayesian shrinkage toward position prior for low-minute players."""
    if minutes <= 0:
        return 0.0
    effective_mins = minutes + prior_mins
    effective_total = total + (prior_per_90 * prior_mins / 90.0)
    return float((effective_total / effective_mins) * 90.0)


def _position_prior_xg(pos: str) -> float:
    pos_u = pos.upper()
    if pos_u.startswith("F"):
        return 0.35
    if pos_u.startswith("M"):
        return 0.14
    if pos_u.startswith("D"):
        return 0.04
    return 0.0


def _position_prior_xa(pos: str) -> float:
    pos_u = pos.upper()
    if pos_u.startswith("F"):
        return 0.18
    if pos_u.startswith("M"):
        return 0.16
    if pos_u.startswith("D"):
        return 0.05
    return 0.0


class PlayerStatsClient:
    """Fetches squad and per-90 player metrics with resilient multi-source fallbacks."""

    def __init__(
        self,
        cache: CacheManager | None = None,
        timeout: float = config.HTTP_TIMEOUT_SECONDS,
    ) -> None:
        self.cache = cache or CacheManager()
        self.timeout = timeout
        self._espn_team_map: dict[str, str] | None = None
        self._espn_logo_map: dict[str, str] = {}

    def _headers(self) -> dict[str, str]:
        return {
            "User-Agent": config.DEFAULT_USER_AGENTS[0],
            "Accept": "application/json, text/html;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9,es;q=0.8",
        }

    def _fetch_understat(self, canonical_team: str, temporada: str) -> list[PlayerStats]:
        slug = UNDERSTAT_SLUGS.get(canonical_team, canonical_team.replace(" ", "_"))
        year = _season_to_start_year(temporada)
        url = UNDERSTAT_TEAM_URL.format(team_slug=slug, year=year)

        with httpx.Client(timeout=self.timeout, follow_redirects=True, headers=self._headers()) as client:
            resp = client.get(url)
            resp.raise_for_status()

        match = re.search(r"playersData\s*=\s*JSON\.parse\('([^']+)'\)", resp.text)
        if not match:
            raise ValueError("Understat HTML did not contain playersData (possible anti-bot/error page)")

        raw_json = match.group(1).encode("utf-8").decode("unicode_escape")
        players_raw: list[dict[str, Any]] = json.loads(raw_json)
        if not players_raw:
            raise ValueError("Understat returned empty playersData")

        results: list[PlayerStats] = []
        for p in players_raw:
            mins = float(p.get("time", 0) or 0)
            apps = int(p.get("games", 0) or 0)
            goals = float(p.get("goals", 0) or 0)
            assists = float(p.get("assists", 0) or 0)
            xg = float(p.get("xG", 0) or 0)
            xa = float(p.get("xA", 0) or 0)
            shots = float(p.get("shots", 0) or 0)
            sot = shots * 0.36
            yc = float(p.get("yellow_cards", 0) or 0)
            rc = float(p.get("red_cards", 0) or 0)
            pos = str(p.get("position", "M"))[:1].upper() or "M"

            results.append(
                PlayerStats(
                    name=str(p.get("player_name", "Unknown")),
                    team=canonical_team,
                    position=pos,
                    minutes=mins,
                    appearances=apps,
                    starts=apps,
                    sub_ins=0,
                    goals=goals,
                    assists=assists,
                    xg=xg,
                    xa=xa,
                    shots=shots,
                    shots_on_target=sot,
                    fouls_committed=0.0,
                    yellow_cards=yc,
                    red_cards=rc,
                    xg_per_90=_shrunk_per_90(xg, mins, _position_prior_xg(pos)),
                    xa_per_90=_shrunk_per_90(xa, mins, _position_prior_xa(pos)),
                    shots_per_90=_shrunk_per_90(shots, mins, 1.0),
                    sot_per_90=_shrunk_per_90(sot, mins, 0.35),
                    fouls_per_90=0.8 if pos != "G" else 0.0,
                    yellow_per_90=_shrunk_per_90(yc, mins, 0.15),
                    injured=False,
                    source="understat",
                    xg_is_pure=True,
                )
            )
        return results

    def _fetch_fotmob(self, canonical_team: str) -> list[PlayerStats]:
        team_id = FOTMOB_TEAM_IDS.get(canonical_team)
        if team_id is None:
            raise ValueError(f"No FotMob team id mapped for {canonical_team}")

        url = FOTMOB_TEAM_URL.format(team_id=team_id)
        with httpx.Client(timeout=self.timeout, follow_redirects=True, headers=self._headers()) as client:
            resp = client.get(url)
            resp.raise_for_status()
            payload = resp.json()

        squad_sections = payload.get("squad", {}).get("squad", [])
        if not squad_sections:
            raise ValueError("FotMob response missing squad data")

        results: list[PlayerStats] = []
        for section in squad_sections:
            role = str(section.get("title", "midfielders")).lower()
            pos = "G" if "keep" in role else "D" if "def" in role else "F" if "att" in role else "M"
            for m in section.get("members", []):
                name = str(m.get("name", "Unknown"))
                if pos == "G" and m.get("role", {}).get("fallback") == "Coach":
                    continue
                mins = float(m.get("minutesPlayed", 0) or 0)
                apps = int(m.get("appearances", 0) or 0)
                goals = float(m.get("goals", 0) or 0)
                assists = float(m.get("assists", 0) or 0)
                yc = float(m.get("yellowCards", 0) or 0)
                rc = float(m.get("redCards", 0) or 0)
                xg = goals
                xa = assists
                results.append(
                    PlayerStats(
                        name=name,
                        team=canonical_team,
                        position=pos,
                        minutes=mins,
                        appearances=apps,
                        starts=apps,
                        sub_ins=0,
                        goals=goals,
                        assists=assists,
                        xg=xg,
                        xa=xa,
                        shots=goals * 3.5,
                        shots_on_target=goals * 1.5,
                        fouls_committed=0.0,
                        yellow_cards=yc,
                        red_cards=rc,
                        xg_per_90=_shrunk_per_90(xg, mins, _position_prior_xg(pos)),
                        xa_per_90=_shrunk_per_90(xa, mins, _position_prior_xa(pos)),
                        shots_per_90=_shrunk_per_90(goals * 3.5, mins, 1.0),
                        sot_per_90=_shrunk_per_90(goals * 1.5, mins, 0.35),
                        fouls_per_90=0.8 if pos != "G" else 0.0,
                        yellow_per_90=_shrunk_per_90(yc, mins, 0.15),
                        injured=bool(m.get("injured", False)),
                        source="fotmob",
                    )
                )
        if not results:
            raise ValueError("FotMob parsed zero squad players")
        return results

    def _load_espn_league_teams(self, league_slug: str) -> None:
        if self._espn_team_map is None:
            self._espn_team_map = {}
        try:
            with httpx.Client(timeout=self.timeout, follow_redirects=True, headers=self._headers()) as client:
                resp = client.get(ESPN_LEAGUE_TEAMS_URL.format(league_slug=league_slug))
                if resp.status_code != 200:
                    return
                data = resp.json()
        except Exception:
            return

        leagues = data.get("sports", [{}])[0].get("leagues", [{}])
        teams = leagues[0].get("teams", []) if leagues else []
        for entry in teams:
            t = entry.get("team", {})
            tid = str(t.get("id", ""))
            logos = t.get("logos", []) or []
            logo_href = str(logos[0].get("href", "")) if logos else (
                f"https://a.espncdn.com/i/teamlogos/soccer/500/{tid}.png" if tid else ""
            )
            if tid and logo_href:
                self._espn_logo_map[tid] = logo_href
            for candidate in (
                t.get("displayName", ""),
                t.get("shortDisplayName", ""),
                t.get("name", ""),
                t.get("location", ""),
            ):
                if candidate:
                    norm = normalize_team_name(candidate)
                    self._espn_team_map.setdefault(norm.lower(), tid)
                    self._espn_team_map.setdefault(candidate.lower(), tid)

    def _resolve_espn_team_id(
        self, canonical_team: str, competition_slug: str = "esp.1"
    ) -> str:
        if self._espn_team_map is None:
            self._load_espn_league_teams("esp.1")

        key = canonical_team.lower()
        if key in self._espn_team_map:
            return self._espn_team_map[key]

        # Probe competition & major European leagues if team not in esp.1
        for slug in (competition_slug, "uefa.champions", "eng.1", "ger.1", "ita.1", "fra.1", "ned.1", "por.1", "esp.2"):
            if slug and slug != "esp.1":
                self._load_espn_league_teams(slug)
                if key in self._espn_team_map:
                    return self._espn_team_map[key]

        for k, v in self._espn_team_map.items():
            if key in k or k in key:
                return v
        raise ValueError(f"Team '{canonical_team}' not found in ESPN teams list")

    def get_espn_team_id_and_logo(
        self, team: str, competition_slug: str = "esp.1"
    ) -> tuple[str, str]:
        """Return (espn_team_id, logo_url) for a canonical or raw team name."""
        canonical = normalize_team_name(team)
        tid = self._resolve_espn_team_id(canonical, competition_slug=competition_slug)
        logo = self._espn_logo_map.get(
            tid, f"https://a.espncdn.com/i/teamlogos/soccer/500/{tid}.png"
        )
        return tid, logo

    def _fetch_espn(
        self,
        canonical_team: str,
        competition_slug: str = "esp.1",
        team_id_override: str | None = None,
    ) -> list[PlayerStats]:
        team_id = team_id_override or self._resolve_espn_team_id(
            canonical_team, competition_slug=competition_slug
        )
        data: dict[str, Any] = {}
        with httpx.Client(timeout=self.timeout, follow_redirects=True, headers=self._headers()) as client:
            for slug in (competition_slug, "esp.1", "uefa.champions", "eng.1", "ger.1", "ita.1", "fra.1"):
                url = ESPN_ROSTER_URL.format(league_slug=slug, team_id=team_id)
                resp = client.get(url)
                if resp.status_code == 200:
                    payload = resp.json()
                    if payload.get("athletes"):
                        data = payload
                        break

        athletes = data.get("athletes", [])
        if not athletes:
            raise ValueError(f"ESPN roster empty for team {canonical_team} (id={team_id})")

        results: list[PlayerStats] = []
        for a in athletes:
            name = str(a.get("displayName", "Unknown"))
            pos = str(a.get("position", {}).get("abbreviation", "M"))[:1].upper() or "M"
            athlete_id = str(a.get("id", "") or "")
            jersey = str(a.get("jersey", "") or "")
            headshot_obj = a.get("headshot") or {}
            headshot_url = str(headshot_obj.get("href", "") or "")
            if not headshot_url and athlete_id:
                headshot_url = f"https://a.espncdn.com/i/headshots/soccer/players/full/{athlete_id}.png"

            injuries = a.get("injuries", []) or []
            injured = any(
                str(inj.get("status", "")).lower() in ("out", "injured", "doubtful", "suspended")
                for inj in injuries
            )
            injury_status = (
                "; ".join(str(inj.get("status", "")) for inj in injuries if inj.get("status"))
                if injuries
                else ""
            )

            cats = {
                c.get("name"): {s.get("name"): float(s.get("value", 0) or 0) for s in c.get("stats", [])}
                for c in a.get("statistics", {}).get("splits", {}).get("categories", [])
            }
            gen = cats.get("general", {})
            off = cats.get("offensive", {})

            apps = int(gen.get("appearances", 0))
            sub_ins = int(gen.get("subIns", 0))
            starts = max(0, apps - sub_ins)
            # Estimate minutes from starts and substitute appearances
            mins = float(min(apps * 90, starts * 80 + sub_ins * 22))
            if apps > 0 and mins == 0:
                mins = float(apps * 20)

            goals = float(off.get("totalGoals", 0))
            assists = float(off.get("goalAssists", 0))
            shots = float(off.get("totalShots", 0))
            sot = float(off.get("shotsOnTarget", 0))
            fouls = float(gen.get("foulsCommitted", 0))
            yc = float(gen.get("yellowCards", 0))
            rc = float(gen.get("redCards", 0))

            # Shot-based empirical xG proxy when Understat/FotMob are unavailable
            non_sot_shots = max(0.0, shots - sot)
            shot_xg = 0.28 * sot + 0.06 * non_sot_shots
            xg = 0.55 * shot_xg + 0.45 * goals if (shots > 0 or goals > 0) else 0.0
            xa = assists * 0.85 + (0.04 * shots if pos in ("M", "F") else 0.0)

            results.append(
                PlayerStats(
                    name=name,
                    team=canonical_team,
                    position=pos,
                    minutes=mins,
                    appearances=apps,
                    starts=starts,
                    sub_ins=sub_ins,
                    goals=goals,
                    assists=assists,
                    xg=xg,
                    xa=xa,
                    shots=shots,
                    shots_on_target=sot,
                    fouls_committed=fouls,
                    yellow_cards=yc,
                    red_cards=rc,
                    xg_per_90=_shrunk_per_90(xg, mins, _position_prior_xg(pos)) if mins > 0 else 0.0,
                    xa_per_90=_shrunk_per_90(xa, mins, _position_prior_xa(pos)) if mins > 0 else 0.0,
                    shots_per_90=_shrunk_per_90(shots, mins, 0.8 if pos != "G" else 0.0) if mins > 0 else 0.0,
                    sot_per_90=_shrunk_per_90(sot, mins, 0.25 if pos != "G" else 0.0) if mins > 0 else 0.0,
                    fouls_per_90=_shrunk_per_90(fouls, mins, 0.8 if pos != "G" else 0.0) if mins > 0 else 0.0,
                    yellow_per_90=_shrunk_per_90(yc, mins, 0.14 if pos != "G" else 0.02) if mins > 0 else 0.0,
                    injured=injured,
                    source="espn_api",
                    xg_is_pure=False,
                    athlete_id=athlete_id,
                    jersey=jersey,
                    headshot_url=headshot_url,
                    injury_status=injury_status,
                )
            )

        results.sort(key=lambda p: (p.minutes, p.starts, p.goals), reverse=True)
        return results

    def fetch_team_players(
        self,
        team: str,
        temporada: str = config.DEFAULT_TEMPORADA,
        force_refresh: bool = False,
        competition_slug: str = "esp.1",
        team_id_override: str | None = None,
    ) -> tuple[list[PlayerStats], str]:
        """Fetch player stats for a team with Understat -> FotMob -> ESPN -> Stale Cache fallback."""
        canonical = normalize_team_name(team)
        cache_key = f"players_{canonical.lower().replace(' ', '_')}_{temporada}"

        if not force_refresh:
            cached = self.cache.load_json(cache_key, allow_stale=False)
            if cached.is_hit and isinstance(cached.data, list) and cached.data:
                logger.info("Loaded player stats for %s from fresh cache", canonical)
                return [PlayerStats.from_dict(d) for d in cached.data], "cache_fresh"

        errors: list[str] = []

        # Layer 1: Understat
        try:
            players = self._fetch_understat(canonical, temporada)
            self.cache.save_json(cache_key, [p.to_dict() for p in players])
            logger.info("Fetched %d players for %s from Understat", len(players), canonical)
            return players, "understat"
        except Exception as exc:
            errors.append(f"Understat: {exc}")
            logger.warning("Understat failed for %s (%s); trying FotMob fallback", canonical, exc)

        # Layer 2: FotMob
        try:
            players = self._fetch_fotmob(canonical)
            self.cache.save_json(cache_key, [p.to_dict() for p in players])
            logger.info("Fetched %d players for %s from FotMob", len(players), canonical)
            return players, "fotmob_fallback"
        except Exception as exc:
            errors.append(f"FotMob: {exc}")
            logger.warning("FotMob failed for %s (%s); trying ESPN API fallback", canonical, exc)

        # Layer 3: ESPN Open API
        try:
            players = self._fetch_espn(
                canonical,
                competition_slug=competition_slug,
                team_id_override=team_id_override,
            )
            self.cache.save_json(cache_key, [p.to_dict() for p in players])
            logger.info("Fetched %d players for %s from ESPN API fallback", len(players), canonical)
            return players, "espn_api_fallback"
        except Exception as exc:
            errors.append(f"ESPN: {exc}")
            logger.warning("ESPN API failed for %s (%s); trying stale cache", canonical, exc)

        # Layer 4: Stale Cache
        stale = self.cache.load_json(cache_key, allow_stale=True)
        if stale.is_hit and isinstance(stale.data, list) and stale.data:
            logger.warning("Using stale cache fallback for %s players", canonical)
            return [PlayerStats.from_dict(d) for d in stale.data], "cache_stale_fallback"

        raise RuntimeError(
            f"All player stats sources failed for '{canonical}': {'; '.join(errors)}"
        )


def _parse_exclusion_list(excluir_jugadores: list[str] | str | None) -> list[str]:
    if not excluir_jugadores:
        return []
    if isinstance(excluir_jugadores, str):
        items = [x.strip() for x in excluir_jugadores.split(",") if x.strip()]
    else:
        items = [str(x).strip() for x in excluir_jugadores if str(x).strip()]
    return [_strip_accents(x).lower() for x in items]


def select_probable_lineup(
    players: list[PlayerStats],
    alineacion_barca: list[str] | str | None = None,
    excluir_jugadores: list[str] | str | None = None,
    n_subs: int = 4,
) -> tuple[list[tuple[PlayerStats, float]], list[tuple[PlayerStats, float]], list[str]]:
    """Select 11 probable starters and n_subs impact substitutes with expected minutes.

    Supports flexible (case/accent-insensitive) exclusion of injured/suspended players
    and optional manual starting XI list.
    Returns (starters_with_min_esp, subs_with_min_esp, excluded_names).
    """
    excluded_tokens = _parse_exclusion_list(excluir_jugadores)
    excluded_names: list[str] = []
    available: list[PlayerStats] = []

    for p in players:
        p_norm = _strip_accents(p.name).lower()
        is_manual_excluded = any(tok in p_norm for tok in excluded_tokens)
        if is_manual_excluded or p.injured:
            excluded_names.append(p.name)
            continue
        available.append(p)

    if len(available) < 11:
        # Fallback only if exclusions leave fewer than 11 players
        already = {p.name for p in available}
        for p in players:
            if p.name not in already and p.name not in excluded_names:
                available.append(p)

    manual_lineup: list[str] = []
    if alineacion_barca:
        if isinstance(alineacion_barca, str):
            manual_lineup = [_strip_accents(x).lower() for x in alineacion_barca.split(",") if x.strip()]
        else:
            manual_lineup = [_strip_accents(str(x)).lower() for x in alineacion_barca if str(x).strip()]

    if manual_lineup:
        starters: list[PlayerStats] = []
        used_names: set[str] = set()
        for w in manual_lineup:
            match = next(
                (p for p in available if w in _strip_accents(p.name).lower() and p.name not in used_names),
                None,
            )
            if match is not None:
                starters.append(match)
                used_names.add(match.name)
        if len(starters) < 11:
            remaining = sorted(
                [p for p in available if p.name not in used_names],
                key=lambda p: (p.minutes, p.starts),
                reverse=True,
            )
            starters.extend(remaining[: 11 - len(starters)])
        starters = starters[:11]
    else:
        gks = sorted(
            [p for p in available if p.position == "G"],
            key=lambda p: (p.minutes, p.starts),
            reverse=True,
        )
        outfield = sorted(
            [p for p in available if p.position != "G"],
            key=lambda p: (p.minutes, p.starts, p.goals),
            reverse=True,
        )
        starters = (gks[:1] + outfield[:10])[:11]

    starter_names = {p.name for p in starters}
    subs_pool = sorted(
        [p for p in available if p.name not in starter_names and p.position != "G"],
        key=lambda p: (p.minutes, p.appearances),
        reverse=True,
    )[:n_subs]

    starters_with_mins = [
        (p, 90.0 if p.position == "G" else 80.0) for p in starters
    ]
    subs_with_mins = [(p, 22.0) for p in subs_pool]
    return starters_with_mins, subs_with_mins, excluded_names
