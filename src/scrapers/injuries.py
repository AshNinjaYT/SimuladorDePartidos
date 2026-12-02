"""Real-time injury, suspension, and doubt scraper (FutbolFantasy + ESPN fallback)."""

from __future__ import annotations

import logging
from typing import Any

import httpx
from bs4 import BeautifulSoup

import config
from src.scrapers.cache_manager import CacheManager
from src.scrapers.football_data import normalize_team_name
from src.scrapers.media_resolver import _FF_SLUG_ALIASES
from src.scrapers.player_stats import PlayerStats

logger = logging.getLogger(__name__)

INJURIES_TTL_HOURS = 0.5  # 30 minutes


class InjuriesClient:
    """Fetches real injured, suspended, and doubtful players for LaLiga & European clubs."""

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
            "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
        }

    def _fetch_ff_team_injuries(self, canonical_team: str) -> list[dict[str, str]]:
        slug = _FF_SLUG_ALIASES.get(canonical_team.lower())
        if not slug:
            return []

        url = f"https://www.futbolfantasy.com/laliga/equipos/{slug}"
        bajas: list[dict[str, str]] = []
        seen: set[str] = set()

        with httpx.Client(timeout=self.timeout, follow_redirects=True, headers=self._headers()) as client:
            resp = client.get(url)
            if resp.status_code != 200:
                return []

        soup = BeautifulSoup(resp.text, "lxml")

        # 1. Suspended players (.mod.sancionados[data-prioridad-plantilla=inicio])
        sanc_box = soup.select_one(".mod.sancionados[data-prioridad-plantilla=inicio]")
        if sanc_box:
            for a in sanc_box.select("a[href*='/jugadores/']"):
                name = a.get_text(strip=True)
                if not name or name in seen:
                    continue
                parent_txt = a.parent.get_text(" | ", strip=True)
                parts = [p.strip() for p in parent_txt.split("|") if p.strip()]
                motivo = parts[1] if len(parts) > 1 else "Sancionado"
                seen.add(name)
                bajas.append(
                    {
                        "nombre": name,
                        "estado": "sancionado",
                        "motivo": motivo,
                        "fuente": "FútbolFantasy",
                    }
                )

        # 2. Injured & doubtful players (.physical-status-widget)
        les_box = soup.select_one(".physical-status-widget")
        if les_box:
            for a in les_box.select("a[href*='/jugadores/']"):
                name = a.get_text(strip=True)
                if not name or name in seen:
                    continue
                row_txt = a.parent.parent.get_text(" | ", strip=True)
                parts = [p.strip() for p in row_txt.split("|") if p.strip()]
                low_txt = row_txt.lower()
                estado = "duda" if ("duda" in low_txt or "pendiente pruebas" in low_txt) else "lesionado"
                motivo = parts[1] if len(parts) > 1 else "Lesión"
                if len(parts) > 3 and "baja" in parts[3].lower():
                    motivo = f"{motivo} · {parts[3]}"
                seen.add(name)
                bajas.append(
                    {
                        "nombre": name,
                        "estado": estado,
                        "motivo": motivo,
                        "fuente": "FútbolFantasy",
                    }
                )

        return bajas

    def fetch_team_injuries(
        self,
        team_name: str,
        equipo_role: str = "barca",  # "barca" | "rival"
        squad: list[PlayerStats] | None = None,
        espn_summary: dict[str, Any] | None = None,
        team_id: str = "",
        force_refresh: bool = False,
    ) -> list[dict[str, str]]:
        """Return structured injuries/suspensions/doubts with 30-min cache (bypassed if force_refresh)."""
        canon = normalize_team_name(team_name)
        cache_key = f"injuries_{canon.lower().replace(' ', '_')}"

        if not force_refresh:
            cached = self.cache.load_json(
                cache_key, ttl_hours=INJURIES_TTL_HOURS, allow_stale=False
            )
            if cached.is_hit and isinstance(cached.data, list):
                return [{**item, "equipo": equipo_role} for item in cached.data]

        results: list[dict[str, str]] = []
        seen: set[str] = set()

        # Priority 1: FutbolFantasy real injuries & suspensions
        try:
            ff_bajas = self._fetch_ff_team_injuries(canon)
            for item in ff_bajas:
                if item["nombre"] not in seen:
                    seen.add(item["nombre"])
                    results.append({**item, "equipo": equipo_role})
        except Exception as exc:
            logger.warning("FutbolFantasy injuries failed for %s: %s", canon, exc)

        # Priority 2: ESPN summary injuries / squad injured flags (for European clubs or fallback)
        if espn_summary:
            for grp in espn_summary.get("injuries", []) or []:
                grp_tid = str(grp.get("team", {}).get("id", ""))
                if team_id and grp_tid and grp_tid != str(team_id):
                    continue
                for inj in grp.get("injuries", []) or []:
                    ath = inj.get("athlete", {}) or {}
                    name = str(ath.get("displayName", "")).strip()
                    st_raw = str(inj.get("status", "Lesión")).strip()
                    st_low = st_raw.lower()
                    estado = "sancionado" if "suspend" in st_low else "duda" if "doubt" in st_low else "lesionado"
                    if name and name not in seen:
                        seen.add(name)
                        results.append(
                            {
                                "nombre": name,
                                "equipo": equipo_role,
                                "estado": estado,
                                "motivo": st_raw,
                                "fuente": "ESPN",
                            }
                        )

        if squad:
            for p in squad:
                if p.injured and p.name not in seen:
                    seen.add(p.name)
                    st_low = (p.injury_status or "").lower()
                    estado = "sancionado" if "suspend" in st_low else "duda" if "doubt" in st_low else "lesionado"
                    results.append(
                        {
                            "nombre": p.name,
                            "equipo": equipo_role,
                            "estado": estado,
                            "motivo": p.injury_status or "Lesión/Sanción",
                            "fuente": "ESPN",
                        }
                    )

        self.cache.save_json(cache_key, results)
        return results
