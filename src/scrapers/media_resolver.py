"""Persistent current-kit media resolver & validator (FutbolFantasy LaLiga squads + ESPN/TSDB club-scoped)."""

from __future__ import annotations

import logging
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

import httpx
from bs4 import BeautifulSoup

import config
from src.scrapers.cache_manager import CacheManager
from src.scrapers.football_data import _strip_accents, normalize_team_name

logger = logging.getLogger(__name__)

MEDIA_CACHE_KEY = "media_cache_v3"
MEDIA_TTL_HOURS = 24.0 * 7.0  # 7 days
SCHEMA_VERSION = 3

FF_STANDINGS_URL = "https://www.futbolfantasy.com/laliga/clasificacion"
THESPORTSDB_SEARCH_TEAM = "https://www.thesportsdb.com/api/v1/json/123/searchteams.php?t={query}"
THESPORTSDB_TEAM_PLAYERS = "https://www.thesportsdb.com/api/v1/json/123/lookup_all_players.php?id={team_id}"

_FF_SLUG_ALIASES: dict[str, str] = {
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
    "las palmas": "las-palmas",
    "leganes": "leganes",
    "valladolid": "valladolid",
    "real zaragoza": "zaragoza",
    "sporting gijon": "sporting",
}


def _norm_person(name: str) -> str:
    return " ".join(_strip_accents(name).lower().replace("-", " ").split())


def match_player_name_strict(target_name: str, candidate_name: str) -> bool:
    """Strict full-name match; if surname-only match, requires first-name initial match."""
    t_norm = _norm_person(target_name)
    c_norm = _norm_person(candidate_name)
    if not t_norm or not c_norm:
        return False
    if t_norm == c_norm:
        return True

    t_parts = t_norm.split()
    c_parts = c_norm.split()

    # Exact subset match (e.g. "Fermin Lopez" vs "Fermin Lopez Marin", or "Pedri" vs "Pedri Gonzalez")
    if len(t_parts) == 1 and len(c_parts) == 1:
        return t_parts[0] == c_parts[0]

    # If one is a mononym (e.g. "Pedri", "Raphinha", "Koke")
    if len(t_parts) == 1:
        return t_parts[0] == c_parts[0]
    if len(c_parts) == 1:
        return c_parts[0] == t_parts[0]

    # Multi-word: require exact first name (or initial if 1-char) AND overlapping surname token
    first_match = (
        t_parts[0] == c_parts[0]
        or (len(t_parts[0]) == 1 and c_parts[0].startswith(t_parts[0]))
        or (len(c_parts[0]) == 1 and t_parts[0].startswith(c_parts[0]))
    )
    if not first_match:
        return False

    t_surnames = set(t_parts[1:])
    c_surnames = set(c_parts[1:])
    if t_surnames & c_surnames:
        return True
    return False


class MediaResolver:
    """Resolves current-season club-kit photos, team badges, and competition logos."""

    def __init__(self, cache: CacheManager | None = None, timeout: float = 6.0) -> None:
        self.cache = cache or CacheManager()
        self.timeout = timeout
        self._store: dict[str, Any] = self._load_store()
        self._ff_team_urls: dict[str, str] | None = None

    def _load_store(self) -> dict[str, Any]:
        res = self.cache.load_json(MEDIA_CACHE_KEY, ttl_hours=MEDIA_TTL_HOURS, allow_stale=True)
        if res.is_hit and isinstance(res.data, dict) and res.data.get("schema_version") == SCHEMA_VERSION:
            return dict(res.data)
        return {"schema_version": SCHEMA_VERSION}

    def _save_store(self) -> None:
        try:
            self._store["schema_version"] = SCHEMA_VERSION
            self.cache.save_json(MEDIA_CACHE_KEY, self._store)
        except Exception as exc:
            logger.warning("Failed saving %s.json: %s", MEDIA_CACHE_KEY, exc)

    def _headers(self) -> dict[str, str]:
        return {
            "User-Agent": config.DEFAULT_USER_AGENTS[0],
            "Accept": "text/html,application/json,image/*;q=0.9,*/*;q=0.8",
        }

    def _is_valid_image_url(self, client: httpx.Client, url: str) -> bool:
        if not url or not url.startswith("http"):
            return False
        try:
            resp = client.head(url, headers=self._headers(), timeout=self.timeout, follow_redirects=True)
            if resp.status_code in (403, 405):
                resp = client.get(url, headers=self._headers(), timeout=self.timeout, follow_redirects=True)
            if resp.status_code != 200:
                return False
            ctype = resp.headers.get("content-type", "").lower()
            return "image/" in ctype or ctype == ""
        except Exception:
            return False

    def _get_ff_team_url(self, client: httpx.Client, team_name: str) -> str | None:
        canon = normalize_team_name(team_name).lower()
        if canon in _FF_SLUG_ALIASES:
            return f"https://www.futbolfantasy.com/laliga/equipos/{_FF_SLUG_ALIASES[canon]}"

        if self._ff_team_urls is None:
            self._ff_team_urls = {}
            try:
                r = client.get(FF_STANDINGS_URL, headers=self._headers(), timeout=self.timeout, follow_redirects=True)
                if r.status_code == 200:
                    soup = BeautifulSoup(r.text, "lxml")
                    for a in soup.find_all("a", href=True):
                        href = str(a["href"])
                        if "/laliga/equipos/" in href:
                            slug = href.rstrip("/").split("/")[-1]
                            self._ff_team_urls[slug] = href if href.startswith("http") else f"https://www.futbolfantasy.com{href}"
            except Exception:
                pass

        for slug, url in (self._ff_team_urls or {}).items():
            if slug in canon or canon.replace(" ", "-") in slug:
                return url
        return None

    def _fetch_ff_squad_photos(self, team_name: str) -> dict[str, str]:
        """Fetch current 2026-27 club-kit player cutouts from FutbolFantasy squad page."""
        canon = normalize_team_name(team_name)
        cache_key = f"ff_squad:{canon.lower()}"
        if cache_key in self._store and isinstance(self._store[cache_key], dict):
            return self._store[cache_key]

        squad_photos: dict[str, str] = {}
        with httpx.Client(headers=self._headers(), follow_redirects=True) as client:
            team_url = self._get_ff_team_url(client, canon)
            if team_url:
                try:
                    resp = client.get(team_url, timeout=self.timeout)
                    if resp.status_code == 200:
                        soup = BeautifulSoup(resp.text, "lxml")
                        for img in soup.find_all("img"):
                            src = str(img.get("data-src") or img.get("src") or "").strip()
                            alt = str(img.get("alt") or "").strip()
                            if alt and "jugadores" in src and src.startswith("http"):
                                squad_photos.setdefault(alt, src)
                except Exception as exc:
                    logger.debug("FF squad fetch failed for %s: %s", canon, exc)

        if squad_photos:
            self._store[cache_key] = squad_photos
            self._save_store()
        return squad_photos

    def _fetch_tsdb_club_photos(self, team_name: str) -> dict[str, str]:
        """Fetch club-scoped cutout photos from TheSportsDB lookup_all_players (never global search)."""
        canon = normalize_team_name(team_name)
        cache_key = f"tsdb_squad:{canon.lower()}"
        if cache_key in self._store and isinstance(self._store[cache_key], dict):
            return self._store[cache_key]

        squad_photos: dict[str, str] = {}
        with httpx.Client(headers=self._headers(), follow_redirects=True) as client:
            try:
                r = client.get(THESPORTSDB_SEARCH_TEAM.format(query=urllib.parse.quote(canon)), timeout=self.timeout)
                if r.status_code == 200:
                    teams = r.json().get("teams") or []
                    team_obj = next(
                        (t for t in teams if "soccer" in str(t.get("strSport", "")).lower()),
                        None,
                    )
                    if team_obj and team_obj.get("idTeam"):
                        r_pl = client.get(
                            THESPORTSDB_TEAM_PLAYERS.format(team_id=team_obj["idTeam"]),
                            timeout=self.timeout,
                        )
                        if r_pl.status_code == 200:
                            for p in r_pl.json().get("player") or []:
                                pname = str(p.get("strPlayer") or "").strip()
                                pteam = normalize_team_name(str(p.get("strTeam") or ""))
                                if pname and (pteam.lower() == canon.lower() or canon.lower() in pteam.lower()):
                                    cut = str(p.get("strCutout") or p.get("strThumb") or "").strip()
                                    if cut.startswith("http"):
                                        squad_photos[pname] = cut
            except Exception:
                pass

        if squad_photos:
            self._store[cache_key] = squad_photos
            self._save_store()
        return squad_photos

    def _fetch_fotmob_player_photo(self, client: httpx.Client, player_name: str, canon_team: str) -> str | None:
        """Resolve player headshot from FotMob search/suggest + images.fotmob.com CDN (LaLiga & UCL)."""
        queries = [player_name]
        parts = [tok for tok in player_name.split() if tok]
        if len(parts) >= 3:
            queries.append(f"{parts[0]} {parts[1]}")
            queries.append(f"{parts[0]} {parts[-1]}")
        team_low = canon_team.lower()
        team_tokens = {t for t in _norm_person(canon_team).split() if len(t) >= 3}

        for query in queries:
            try:
                r = client.get(
                    "https://www.fotmob.com/api/data/search/suggest",
                    params={"term": query},
                    headers=self._headers(),
                    timeout=self.timeout,
                )
                if r.status_code != 200:
                    continue
                groups = r.json()
                if not isinstance(groups, list):
                    continue
                candidates: list[dict[str, Any]] = []
                for grp in groups:
                    for s in grp.get("suggestions", []) or []:
                        if s.get("type") == "player" and s.get("id"):
                            candidates.append(s)

                # Prefer exact team + name match first, then strict name match
                ordered = sorted(
                    candidates,
                    key=lambda s: (
                        0
                        if (
                            team_low in _norm_person(str(s.get("teamName", "")))
                            or bool(team_tokens & set(_norm_person(str(s.get("teamName", ""))).split()))
                            or (team_low == "barcelona" and "barca" in _norm_person(str(s.get("teamName", ""))))
                        )
                        else 1
                    ),
                )
                for s in ordered[:5]:
                    sname = str(s.get("name", ""))
                    if not match_player_name_strict(player_name, sname):
                        continue
                    url = f"https://images.fotmob.com/image_resources/playerimages/{s['id']}.png"
                    if self._is_valid_image_url(client, url):
                        return url
            except Exception:
                continue
        return None

    def resolve_player_headshots(
        self,
        players: list[dict[str, Any]],
        team_name: str = "Barcelona",
        max_workers: int = 6,
        retry_missing: bool = False,
    ) -> dict[str, str | None]:
        """Resolve current-kit club photos for a team's players without Wikipedia or surname collisions."""
        canon_team = normalize_team_name(team_name)
        out: dict[str, str | None] = {}
        pending: list[dict[str, Any]] = []

        for p in players:
            name = str(p.get("name", "")).strip()
            if not name:
                continue
            ckey = f"player_v2:{canon_team.lower()}:{name.lower()}"
            if ckey in self._store and (self._store[ckey] or not retry_missing):
                out[name] = self._store[ckey]
            else:
                pending.append(p)

        if not pending:
            return out

        # Priority 1: FutbolFantasy current-season LaLiga club squad photos
        ff_photos = self._fetch_ff_squad_photos(canon_team)
        still_missing: list[dict[str, Any]] = []

        for p in pending:
            name = str(p["name"]).strip()
            matched_url: str | None = None
            for ff_name, ff_url in ff_photos.items():
                if match_player_name_strict(name, ff_name):
                    matched_url = ff_url
                    break
            if matched_url:
                self._store[f"player_v2:{canon_team.lower()}:{name.lower()}"] = matched_url
                out[name] = matched_url
            else:
                still_missing.append(p)

        # Priority 2: FotMob playerimages CDN (works across LaLiga, Champions League, Copa, Supercopa & youth)
        if still_missing:
            def _check_fotmob(p_item: dict[str, Any]) -> tuple[str, str | None]:
                pname = str(p_item["name"]).strip()
                with httpx.Client(headers=self._headers(), follow_redirects=True) as client:
                    f_url = self._fetch_fotmob_player_photo(client, pname, canon_team)
                return pname, f_url

            next_missing: list[dict[str, Any]] = []
            found_fm: dict[str, str] = {}
            with ThreadPoolExecutor(max_workers=max_workers) as pool:
                futures = [pool.submit(_check_fotmob, p) for p in still_missing]
                for fut in as_completed(futures):
                    try:
                        pname, url = fut.result()
                        if url:
                            found_fm[pname] = url
                    except Exception:
                        continue
            for p in still_missing:
                pname = str(p["name"]).strip()
                if pname in found_fm:
                    self._store[f"player_v2:{canon_team.lower()}:{pname.lower()}"] = found_fm[pname]
                    out[pname] = found_fm[pname]
                else:
                    next_missing.append(p)
            still_missing = next_missing

        # Priority 3: Club-scoped TheSportsDB squad lookup (for European/non-LaLiga clubs)
        if still_missing:
            tsdb_photos = self._fetch_tsdb_club_photos(canon_team)
            next_missing: list[dict[str, Any]] = []
            for p in still_missing:
                name = str(p["name"]).strip()
                matched_url = None
                for t_name, t_url in tsdb_photos.items():
                    if match_player_name_strict(name, t_name):
                        matched_url = t_url
                        break
                if matched_url:
                    self._store[f"player_v2:{canon_team.lower()}:{name.lower()}"] = matched_url
                    out[name] = matched_url
                else:
                    next_missing.append(p)
            still_missing = next_missing

        # Priority 3: Validate ESPN roster headshot_url (only if HTTP 200)
        if still_missing:
            def _check_espn(p_item: dict[str, Any]) -> tuple[str, str | None]:
                cand = p_item.get("headshot_url")
                if not cand:
                    return str(p_item["name"]).strip(), None
                with httpx.Client(headers=self._headers(), follow_redirects=True) as client:
                    ok = self._is_valid_image_url(client, str(cand))
                return str(p_item["name"]).strip(), str(cand) if ok else None

            with ThreadPoolExecutor(max_workers=max_workers) as pool:
                futures = [pool.submit(_check_espn, p) for p in still_missing]
                for fut in as_completed(futures):
                    try:
                        pname, url = fut.result()
                    except Exception:
                        continue
                    self._store[f"player_v2:{canon_team.lower()}:{pname.lower()}"] = url
                    out[pname] = url

        self._save_store()
        return out

    def resolve_team_logo(self, team_name: str, candidate_url: str | None) -> str | None:
        """Validate team badge URL with fallback to TheSportsDB."""
        cache_key = f"team_v2:{team_name.lower()}"
        if cache_key in self._store:
            return self._store[cache_key]

        resolved: str | None = None
        with httpx.Client(headers=self._headers(), follow_redirects=True) as client:
            if candidate_url and self._is_valid_image_url(client, candidate_url):
                resolved = candidate_url
            else:
                try:
                    q = urllib.parse.quote(team_name)
                    resp = client.get(THESPORTSDB_SEARCH_TEAM.format(query=q), timeout=self.timeout)
                    if resp.status_code == 200:
                        teams = resp.json().get("teams") or []
                        for t in teams:
                            if "soccer" in str(t.get("strSport", "")).lower():
                                badge = str(t.get("strBadge") or t.get("strTeamBadge") or "").strip()
                                if badge and self._is_valid_image_url(client, badge):
                                    resolved = badge
                                    break
                except Exception:
                    pass

        self._store[cache_key] = resolved
        self._save_store()
        return resolved

    def resolve_competition_logo(self, slug: str, candidate_url: str | None) -> str | None:
        """Validate competition logo URL; returns None if unavailable/404."""
        cache_key = f"comp_v2:{slug}"
        if cache_key in self._store:
            return self._store[cache_key]

        resolved: str | None = None
        if candidate_url:
            with httpx.Client(headers=self._headers(), follow_redirects=True) as client:
                if self._is_valid_image_url(client, candidate_url):
                    resolved = candidate_url

        self._store[cache_key] = resolved
        self._save_store()
        return resolved
