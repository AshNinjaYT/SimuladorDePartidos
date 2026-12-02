"""Persistent media resolver & validator for player headshots, team badges, and competition logos."""

from __future__ import annotations

import logging
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

import httpx

import config
from src.scrapers.cache_manager import CacheManager

logger = logging.getLogger(__name__)

MEDIA_CACHE_KEY = "media_cache"
MEDIA_TTL_HOURS = 24.0 * 7.0  # 7 days

THESPORTSDB_SEARCH_PLAYER = "https://www.thesportsdb.com/api/v1/json/123/searchplayers.php?p={query}"
THESPORTSDB_SEARCH_TEAM = "https://www.thesportsdb.com/api/v1/json/123/searchteams.php?t={query}"
WIKIPEDIA_ES_SUMMARY = "https://es.wikipedia.org/api/rest_v1/page/summary/{title}"
WIKIPEDIA_EN_SUMMARY = "https://en.wikipedia.org/api/rest_v1/page/summary/{title}"
WIKI_USER_AGENT = "BarcaPredictBot/1.0 (https://github.com/AshNinjaYT/SimuladorDePartidos)"

_FOOTBALL_KEYWORDS = ("futbol", "fútbol", "football", "soccer", "delantero", "centrocampista", "defensa", "portero", "guardameta")


class MediaResolver:
    """Validates and resolves real image URLs with 7-day persistent JSON caching."""

    def __init__(self, cache: CacheManager | None = None, timeout: float = 4.0) -> None:
        self.cache = cache or CacheManager()
        self.timeout = timeout
        self._store: dict[str, str | None] = self._load_store()

    def _load_store(self) -> dict[str, str | None]:
        res = self.cache.load_json(MEDIA_CACHE_KEY, ttl_hours=MEDIA_TTL_HOURS, allow_stale=True)
        if res.is_hit and isinstance(res.data, dict):
            return dict(res.data)
        return {}

    def _save_store(self) -> None:
        try:
            self.cache.save_json(MEDIA_CACHE_KEY, self._store)
        except Exception as exc:
            logger.warning("Failed saving media_cache.json: %s", exc)

    def _headers(self) -> dict[str, str]:
        return {
            "User-Agent": config.DEFAULT_USER_AGENTS[0],
            "Accept": "image/*,application/json;q=0.9,*/*;q=0.8",
        }

    def _is_valid_image_url(self, client: httpx.Client, url: str) -> bool:
        if not url or not url.startswith("http"):
            return False
        req_headers = (
            {"User-Agent": WIKI_USER_AGENT, "Accept": "image/*,*/*;q=0.8"}
            if ("wikimedia.org" in url or "wikipedia.org" in url)
            else self._headers()
        )
        try:
            resp = client.head(url, headers=req_headers, timeout=self.timeout, follow_redirects=True)
            if resp.status_code in (403, 405):
                resp = client.get(url, headers=req_headers, timeout=self.timeout, follow_redirects=True)
            if resp.status_code != 200:
                return False
            ctype = resp.headers.get("content-type", "").lower()
            return "image/" in ctype or ctype == ""
        except Exception:
            return False

    def _fallback_thesportsdb_player(self, client: httpx.Client, name: str) -> str | None:
        try:
            q = urllib.parse.quote(name)
            resp = client.get(THESPORTSDB_SEARCH_PLAYER.format(query=q), timeout=self.timeout)
            if resp.status_code != 200:
                return None
            players = resp.json().get("player") or []
            for p in players:
                if "soccer" not in str(p.get("strSport", "")).lower():
                    continue
                for field in ("strCutout", "strThumb", "strRender"):
                    cand = str(p.get(field) or "").strip()
                    if cand and self._is_valid_image_url(client, cand):
                        return cand
        except Exception:
            pass
        return None

    def _fallback_wikipedia_player(self, client: httpx.Client, name: str) -> str | None:
        wiki_headers = {"User-Agent": WIKI_USER_AGENT, "Accept": "application/json"}
        candidates = [
            WIKIPEDIA_ES_SUMMARY.format(title=urllib.parse.quote(name.replace(" ", "_"))),
            WIKIPEDIA_ES_SUMMARY.format(title=urllib.parse.quote(name.replace(" ", "_") + "_(futbolista)")),
            WIKIPEDIA_EN_SUMMARY.format(title=urllib.parse.quote(name.replace(" ", "_"))),
            WIKIPEDIA_EN_SUMMARY.format(title=urllib.parse.quote(name.replace(" ", "_") + "_(footballer)")),
        ]
        for url in candidates:
            try:
                resp = client.get(url, headers=wiki_headers, timeout=self.timeout, follow_redirects=True)
                if resp.status_code != 200:
                    continue
                data = resp.json()
                desc = (str(data.get("description", "")) + " " + str(data.get("extract", ""))).lower()
                if not any(kw in desc for kw in _FOOTBALL_KEYWORDS):
                    continue
                thumb = str((data.get("thumbnail") or {}).get("source", "")).strip()
                if thumb and self._is_valid_image_url(client, thumb):
                    return thumb
            except Exception:
                continue
        return None

    def _resolve_single_player(self, name: str, candidate_url: str | None) -> str | None:
        with httpx.Client(headers=self._headers(), follow_redirects=True) as client:
            if candidate_url and self._is_valid_image_url(client, candidate_url):
                return candidate_url
            wiki = self._fallback_wikipedia_player(client, name)
            if wiki:
                return wiki
            tsdb = self._fallback_thesportsdb_player(client, name)
            if tsdb:
                return tsdb
        return None

    def resolve_player_headshots(
        self,
        players: list[dict[str, Any]],
        max_workers: int = 8,
    ) -> dict[str, str | None]:
        """Resolve & validate headshots for a list of {'name': str, 'headshot_url': str | None}.

        Uses 7-day disk cache so repeated calls take < 1ms.
        """
        out: dict[str, str | None] = {}
        to_resolve: list[tuple[str, str | None]] = []

        for p in players:
            name = str(p.get("name", "")).strip()
            if not name:
                continue
            cache_key = f"player:{name.lower()}"
            if cache_key in self._store:
                out[name] = self._store[cache_key]
            else:
                to_resolve.append((name, p.get("headshot_url")))

        if to_resolve:
            with ThreadPoolExecutor(max_workers=max_workers) as pool:
                futures = {
                    pool.submit(self._resolve_single_player, name, cand): name
                    for name, cand in to_resolve
                }
                for fut in as_completed(futures):
                    name = futures[fut]
                    try:
                        resolved = fut.result()
                    except Exception:
                        resolved = None
                    self._store[f"player:{name.lower()}"] = resolved
                    out[name] = resolved
            self._save_store()

        return out

    def resolve_team_logo(self, team_name: str, candidate_url: str | None) -> str | None:
        """Validate team badge URL with fallback to TheSportsDB."""
        cache_key = f"team:{team_name.lower()}"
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
        cache_key = f"comp:{slug}"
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
