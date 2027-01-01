"""Real per-player match-by-match stats from ESPN completed match summaries."""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any

import httpx

from src.scrapers.cache_manager import CacheManager
from src.scrapers.football_data import _strip_accents, normalize_team_name
from src.scrapers.media_resolver import match_player_name_strict
from src.scrapers.player_stats import PlayerStatsClient
from src.scrapers.schedule import BarcaScheduleClient

logger = logging.getLogger(__name__)

PLAYER_LOGS_TTL_HOURS = 6.0
SUMMARY_CACHE_TTL_HOURS = 24.0
ESPN_SUMMARY_URL = "https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/summary"
ESPN_TEAM_SCHED_URL = "https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/teams/{team_id}/schedule"

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json",
}


def _norm_key(text: str) -> str:
    return " ".join(_strip_accents(text or "").lower().split())


def _safe_float(val: Any) -> float:
    try:
        return float(val)
    except Exception:
        return 0.0


def _short_date(date_iso: str) -> str:
    if not date_iso:
        return ""
    try:
        dt = datetime.fromisoformat(date_iso.replace("Z", "+00:00"))
        return dt.strftime("%d/%m")
    except Exception:
        return date_iso[8:10] + "/" + date_iso[5:7] if len(date_iso) >= 10 else date_iso[:5]


def _team_matches(espn_name: str, target_canon: str) -> bool:
    a = _norm_key(normalize_team_name(espn_name))
    b = _norm_key(target_canon)
    if not a or not b:
        return False
    return a == b or a in b or b in a


def _fetch_summary_cached(
    cache: CacheManager,
    event_id: str,
    competition_slug: str,
    timeout: float = 8.0,
) -> dict[str, Any] | None:
    ckey = f"espn_summary_v1_{event_id}"
    cached = cache.load_json(ckey, ttl_hours=SUMMARY_CACHE_TTL_HOURS, allow_stale=True)
    if cached.is_hit and isinstance(cached.data, dict) and cached.data.get("rosters"):
        return cached.data
    try:
        resp = httpx.get(
            ESPN_SUMMARY_URL.format(slug=competition_slug or "esp.1"),
            params={"event": event_id},
            headers=_HEADERS,
            timeout=timeout,
        )
        if resp.status_code != 200:
            return None
        data = resp.json()
        if isinstance(data, dict) and data.get("rosters"):
            cache.save_json(ckey, data)
            return data
    except Exception as exc:
        logger.debug("ESPN summary fetch failed for %s: %s", event_id, exc)
    return None


def _collect_completed_events(
    team_name: str,
    competition_slug: str,
    cache: CacheManager,
    max_matches: int = 15,
) -> list[dict[str, str]]:
    canon = normalize_team_name(team_name)
    events: list[dict[str, str]] = []

    if canon == "Barcelona":
        try:
            sched = BarcaScheduleClient(cache=cache).fetch_schedule(force_refresh=False)
            played = sorted(
                sched.get("played") or [],
                key=lambda x: str(x.get("date_iso") or ""),
                reverse=True,
            )
            for m in played[:max_matches]:
                eid = str(m.get("event_id") or "").strip()
                if not eid:
                    continue
                events.append({
                    "event_id": eid,
                    "competition_slug": str(m.get("competition_slug") or "esp.1"),
                    "competition_name": str(m.get("competition_name") or "LaLiga"),
                    "date_iso": str(m.get("date_iso") or ""),
                })
        except Exception as exc:
            logger.warning("Barca schedule load failed: %s", exc)
        return events

    # Rival team: query ESPN team schedule for the competition
    try:
        ps = PlayerStatsClient(cache=cache)
        espn_id, _ = ps.get_espn_team_id_and_logo(canon, competition_slug=competition_slug)
        if not espn_id:
            return []
        resp = httpx.get(
            ESPN_TEAM_SCHED_URL.format(slug=competition_slug or "esp.1", team_id=espn_id),
            headers=_HEADERS,
            timeout=10.0,
        )
        if resp.status_code != 200:
            return []
        payload = resp.json()
        raw_events = payload.get("events") or []
        completed: list[dict[str, str]] = []
        for ev in raw_events:
            comps = ev.get("competitions") or []
            if not comps:
                continue
            comp = comps[0]
            st_type = ((comp.get("status") or {}).get("type") or {})
            if not st_type.get("completed"):
                continue
            eid = str(ev.get("id") or "").strip()
            if not eid:
                continue
            league_slug = competition_slug or "esp.1"
            completed.append({
                "event_id": eid,
                "competition_slug": league_slug,
                "competition_name": str(((payload.get("team") or {}).get("defaultLeague") or {}).get("name") or "LaLiga"),
                "date_iso": str(ev.get("date") or ""),
            })
        completed.sort(key=lambda x: x["date_iso"], reverse=True)
        events = completed[:max_matches]
    except Exception as exc:
        logger.warning("Rival schedule load failed for %s: %s", team_name, exc)
    return events


def fetch_team_player_logs(
    team_name: str,
    competition_slug: str = "esp.1",
    cache: CacheManager | None = None,
    max_matches: int = 15,
) -> dict[str, Any]:
    """Fetch & cache real match-by-match player logs for a team from ESPN summaries."""
    cache = cache or CacheManager()
    canon = normalize_team_name(team_name)
    team_slug = _norm_key(canon).replace(" ", "_")
    comp_slug = (competition_slug or "esp.1").lower().replace(".", "_")
    ckey = f"player_logs_v1_{team_slug}_{comp_slug}"

    cached = cache.load_json(ckey, ttl_hours=PLAYER_LOGS_TTL_HOURS, allow_stale=False)
    if cached.is_hit and isinstance(cached.data, dict) and "by_name" in cached.data:
        return cached.data

    events = _collect_completed_events(canon, competition_slug, cache, max_matches=max_matches)
    if not events:
        return {"team_name": canon, "by_id": {}, "by_name": {}, "matches_scanned": 0}

    summaries: list[tuple[dict[str, str], dict[str, Any]]] = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        futs = [
            (ev, pool.submit(_fetch_summary_cached, cache, ev["event_id"], ev["competition_slug"]))
            for ev in events
        ]
        for ev, fut in futs:
            try:
                sd = fut.result()
                if sd:
                    summaries.append((ev, sd))
            except Exception:
                continue

    by_id: dict[str, list[dict[str, Any]]] = {}
    by_name: dict[str, list[dict[str, Any]]] = {}

    for ev, sd in summaries:
        header_comp = ((sd.get("header") or {}).get("competitions") or [{}])[0]
        competitors = header_comp.get("competitors") or []
        home_c = next((c for c in competitors if c.get("homeAway") == "home"), {})
        away_c = next((c for c in competitors if c.get("homeAway") == "away"), {})
        home_name = str(((home_c.get("team") or {}).get("displayName")) or "")
        away_name = str(((away_c.get("team") or {}).get("displayName")) or "")
        home_logo = str(((home_c.get("team") or {}).get("logo")) or "")
        if not home_logo and (home_c.get("team") or {}).get("logos"):
            home_logo = str(home_c["team"]["logos"][0].get("href") or "")
        away_logo = str(((away_c.get("team") or {}).get("logo")) or "")
        if not away_logo and (away_c.get("team") or {}).get("logos"):
            away_logo = str(away_c["team"]["logos"][0].get("href") or "")
        home_score = str(home_c.get("score") or "0")
        away_score = str(away_c.get("score") or "0")
        date_iso = str(ev.get("date_iso") or header_comp.get("date") or "")

        is_home = _team_matches(home_name, canon)
        target_roster = None
        for r in sd.get("rosters") or []:
            r_name = str(((r.get("team") or {}).get("displayName")) or "")
            if _team_matches(r_name, canon):
                target_roster = r
                break
        if not target_roster:
            continue

        if target_roster.get("homeAway") in ("home", "away"):
            is_home = target_roster["homeAway"] == "home"

        opp_name = normalize_team_name(away_name if is_home else home_name)
        opp_logo = away_logo if is_home else home_logo
        score_str = f"{home_score}-{away_score}" if is_home else f"{away_score}-{home_score}"

        for entry in target_roster.get("roster") or []:
            ath = entry.get("athlete") or {}
            p_name = str(ath.get("displayName") or "").strip()
            p_id = str(ath.get("id") or "").strip()
            if not p_name:
                continue

            stats_map: dict[str, float] = {}
            for s in entry.get("stats") or []:
                sn = str(s.get("name") or "")
                if sn:
                    stats_map[sn] = _safe_float(s.get("value"))

            is_starter = bool(entry.get("starter"))
            apps = stats_map.get("appearances", 0.0)
            sub_ins = stats_map.get("subIns", 0.0)
            if not is_starter and apps <= 0.0 and sub_ins <= 0.0:
                continue

            goals = int(round(stats_map.get("totalGoals", 0.0)))
            assists = int(round(stats_map.get("goalAssists", 0.0)))
            shots = int(round(stats_map.get("totalShots", 0.0)))
            sot = int(round(stats_map.get("shotsOnTarget", 0.0)))
            fouls_c = int(round(stats_map.get("foulsCommitted", 0.0)))
            fouls_s = int(round(stats_map.get("foulsSuffered", 0.0)))
            offsides = int(round(stats_map.get("offsides", 0.0)))
            yc = int(round(stats_map.get("yellowCards", 0.0)))
            rc = int(round(stats_map.get("redCards", 0.0)))
            saves = int(round(stats_map.get("saves", 0.0)))
            conceded = int(round(stats_map.get("goalsConceded", 0.0)))

            log_item = {
                "event_id": ev["event_id"],
                "date": _short_date(date_iso),
                "date_iso": date_iso[:10],
                "opponent": opp_name,
                "opponent_logo": opp_logo,
                "competition": ev.get("competition_name") or "LaLiga",
                "is_home": is_home,
                "score": score_str,
                "starter": is_starter,
                "goals": goals,
                "assists": assists,
                "goal_or_assist": goals + assists,
                "shots": shots,
                "shots_on_target": sot,
                "fouls_committed": fouls_c,
                "fouls_suffered": fouls_s,
                "offsides": offsides,
                "yellow_cards": yc,
                "red_cards": rc,
                "saves": saves,
                "goals_conceded": conceded,
                "clean_sheet": 1 if conceded == 0 else 0,
            }

            if p_id:
                by_id.setdefault(p_id, []).append(log_item)
            nkey = _norm_key(p_name)
            if nkey:
                by_name.setdefault(nkey, []).append(log_item)

    result = {
        "team_name": canon,
        "by_id": by_id,
        "by_name": by_name,
        "matches_scanned": len(summaries),
    }
    cache.save_json(ckey, result)
    return result


def get_player_match_analysis(
    team_name: str,
    player_name: str,
    athlete_id: str = "",
    competition_slug: str = "esp.1",
    cache: CacheManager | None = None,
) -> dict[str, Any]:
    """Return chronological real match-by-match stats for a single player."""
    data = fetch_team_player_logs(
        team_name=team_name,
        competition_slug=competition_slug,
        cache=cache,
    )
    by_id: dict[str, list[dict[str, Any]]] = data.get("by_id") or {}
    by_name: dict[str, list[dict[str, Any]]] = data.get("by_name") or {}

    logs: list[dict[str, Any]] = []
    if athlete_id and athlete_id in by_id:
        logs = by_id[athlete_id]
    else:
        target_key = _norm_key(player_name)
        if target_key in by_name:
            logs = by_name[target_key]
        else:
            for k, items in by_name.items():
                if match_player_name_strict(player_name, k):
                    logs = items
                    break

    ordered = sorted(logs, key=lambda x: str(x.get("date_iso") or ""))
    return {
        "team_name": data.get("team_name") or normalize_team_name(team_name),
        "player_name": player_name,
        "athlete_id": athlete_id,
        "matches_scanned": int(data.get("matches_scanned") or 0),
        "matches_count": len(ordered),
        "logs": ordered,
    }
