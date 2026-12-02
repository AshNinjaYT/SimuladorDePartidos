"""Real referee statistics scraper (FutbolFantasy LaLiga) and Bayesian impact calculator."""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass
from typing import Any

import httpx
import pandas as pd
from bs4 import BeautifulSoup

import config
from src.scrapers.cache_manager import CacheManager
from src.scrapers.football_data import _strip_accents

logger = logging.getLogger(__name__)

REFEREE_CACHE_KEY = "referee_stats_cache"
REFEREE_TTL_HOURS = 24.0 * 7.0  # 7 days
FF_REFEREES_URL = "https://www.futbolfantasy.com/laliga/arbitros"

PRIOR_MATCHES_K = 8.0


@dataclass(frozen=True)
class RefereeProfile:
    """Complete referee statistics and automatic simulation impact."""

    estado: str  # "confirmado" | "sin_confirmar"
    nombre: str
    fuente_designacion: str
    fuente_estadisticas: str
    comite: str | None
    foto_url: str | None
    perfil: str  # "Tarjetero / Estricto" | "Permisivo" | "Equilibrado" | "Sin datos"
    partidos_muestra: int
    amarillas_por_partido: float | None
    rojas_por_partido: float | None
    tarjetas_totales_por_partido: float | None
    tarjetas_media_liga: float
    faltas_por_partido: float | None
    faltas_media_liga: float
    penaltis_por_partido: float | None
    factor_tarjetas: float
    factor_faltas: float
    impacto_tarjetas_pct: float
    delta_tarjetas_partido: float
    explicacion_impacto: str
    balance_barca: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(val)))


def _norm_tokens(name: str) -> list[str]:
    return [t for t in _strip_accents(name).lower().replace("-", " ").split() if len(t) > 1]


def compute_bayesian_referee_factors(
    tarjetas_por_partido: float | None,
    n_matches: int,
    tarjetas_media_liga: float,
    faltas_por_partido: float | None = None,
    faltas_media_liga: float = 24.5,
    prior_k: float = PRIOR_MATCHES_K,
) -> tuple[float, float, str]:
    """Compute Bayesian-shrunk (factor_tarjetas, factor_faltas, perfil) for a referee."""
    if n_matches <= 0 or tarjetas_por_partido is None or tarjetas_media_liga <= 0:
        return 1.0, 1.0, "Sin datos"

    smoothed_cards = (tarjetas_por_partido * n_matches + tarjetas_media_liga * prior_k) / (
        n_matches + prior_k
    )
    factor_cards = round(_clamp(smoothed_cards / tarjetas_media_liga, 0.78, 1.28), 3)

    if faltas_por_partido is not None and faltas_media_liga > 0:
        smoothed_fouls = (faltas_por_partido * n_matches + faltas_media_liga * prior_k) / (
            n_matches + prior_k
        )
        factor_fouls = round(_clamp(smoothed_fouls / faltas_media_liga, 0.85, 1.18), 3)
    else:
        factor_fouls = 1.0

    if factor_cards >= 1.08:
        perfil = "Tarjetero / Estricto"
    elif factor_cards <= 0.92:
        perfil = "Permisivo"
    else:
        perfil = "Equilibrado"

    return factor_cards, factor_fouls, perfil


class RefereeStatsClient:
    """Scrapes and caches LaLiga referee statistics and computes automatic simulation factors."""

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

    def _fetch_all_laliga_referees(self, force_refresh: bool = False) -> list[dict[str, Any]]:
        if not force_refresh:
            cached = self.cache.load_json(
                REFEREE_CACHE_KEY, ttl_hours=REFEREE_TTL_HOURS, allow_stale=False
            )
            if cached.is_hit and isinstance(cached.data, dict) and cached.data.get("referees"):
                return cached.data["referees"]

        referees: list[dict[str, Any]] = []
        try:
            with httpx.Client(timeout=self.timeout, follow_redirects=True, headers=self._headers()) as client:
                resp = client.get(FF_REFEREES_URL)
                resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "lxml")
            tables = soup.find_all("table")
            if tables:
                t0 = tables[0]
                for tr in t0.find_all("tr")[1:]:
                    tds = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
                    # Columns: ['Árbitro', 'P', 'F', 'F/P', 'F/T', 'Pen', 'Pen/P', 'A', 'A/P', 'R', 'RD', 'R/P']
                    if len(tds) < 12:
                        continue
                    try:
                        p = int(float(tds[1]))
                        f_tot = float(tds[2])
                        pen_tot = float(tds[5])
                        a_tot = float(tds[7])
                        r_tot = float(tds[9])
                    except ValueError:
                        continue
                    if p <= 0:
                        continue
                    referees.append(
                        {
                            "nombre": tds[0],
                            "partidos": p,
                            "faltas_tot": f_tot,
                            "faltas_por_partido": round(f_tot / p, 2),
                            "penaltis_tot": pen_tot,
                            "penaltis_por_partido": round(pen_tot / p, 2),
                            "amarillas_tot": a_tot,
                            "amarillas_por_partido": round(a_tot / p, 2),
                            "rojas_tot": r_tot,
                            "rojas_por_partido": round(r_tot / p, 2),
                            "tarjetas_totales_por_partido": round((a_tot + r_tot) / p, 2),
                        }
                    )
            if referees:
                self.cache.save_json(REFEREE_CACHE_KEY, {"referees": referees})
                return referees
        except Exception as exc:
            logger.warning("Failed fetching FutbolFantasy referee table: %s", exc)

        stale = self.cache.load_json(REFEREE_CACHE_KEY, allow_stale=True)
        if stale.is_hit and isinstance(stale.data, dict):
            return stale.data.get("referees", [])
        return []

    def _match_referee(self, target_name: str, referees: list[dict[str, Any]]) -> dict[str, Any] | None:
        t_tokens = set(_norm_tokens(target_name))
        if not t_tokens:
            return None

        best_row: dict[str, Any] | None = None
        best_overlap = 0
        for row in referees:
            r_tokens = set(_norm_tokens(row["nombre"]))
            if not r_tokens:
                continue
            # All tokens of the table name (e.g. {'munuera', 'montero'}) should appear in target_name
            overlap = len(t_tokens & r_tokens)
            if r_tokens.issubset(t_tokens) and overlap > best_overlap:
                best_overlap = overlap
                best_row = row
        return best_row

    def _compute_league_baselines(self, matches_df: pd.DataFrame | None) -> tuple[float, float]:
        if matches_df is None or matches_df.empty:
            return config.DEFAULT_LEAGUE_CARDS_PER_MATCH, 24.5

        curr = (
            matches_df[matches_df["Season"] == config.DEFAULT_TEMPORADA]
            if "Season" in matches_df.columns
            else matches_df
        )
        base = curr if len(curr) >= 15 else matches_df

        cards_series = (
            base["HY"].fillna(0)
            + base["AY"].fillna(0)
            + base["HR"].fillna(0)
            + base["AR"].fillna(0)
        )
        fouls_series = base["HF"].fillna(0) + base["AF"].fillna(0)
        cards_avg = float(cards_series.mean()) if len(cards_series) > 0 else config.DEFAULT_LEAGUE_CARDS_PER_MATCH
        fouls_avg = float(fouls_series.mean()) if len(fouls_series) > 0 else 24.5
        return round(cards_avg, 2), round(fouls_avg, 2)

    def get_referee_profile(
        self,
        arbitro_estado: str,
        arbitro_nombre: str,
        arbitro_fuente: str = "none",
        competition_slug: str = "esp.1",
        matches_df: pd.DataFrame | None = None,
        force_refresh: bool = False,
    ) -> RefereeProfile:
        """Build complete RefereeProfile with automatic Bayesian simulation factors."""
        cards_league, fouls_league = self._compute_league_baselines(matches_df)

        if arbitro_estado != "confirmado" or not arbitro_nombre or "sin confirmar" in arbitro_nombre.lower():
            return RefereeProfile(
                estado="sin_confirmar",
                nombre="Árbitro sin confirmar",
                fuente_designacion="none",
                fuente_estadisticas="Media de LaLiga (neutro)",
                comite=None,
                foto_url=None,
                perfil="Sin datos",
                partidos_muestra=0,
                amarillas_por_partido=None,
                rojas_por_partido=None,
                tarjetas_totales_por_partido=None,
                tarjetas_media_liga=cards_league,
                faltas_por_partido=None,
                faltas_media_liga=fouls_league,
                penaltis_por_partido=None,
                factor_tarjetas=1.0,
                factor_faltas=1.0,
                impacto_tarjetas_pct=0.0,
                delta_tarjetas_partido=0.0,
                explicacion_impacto=(
                    "La designación arbitral aún no es oficial. La simulación aplica "
                    f"el factor neutro (1.00x) basado en la media de LaLiga ({cards_league:.2f} tarjetas/partido)."
                ),
                balance_barca=None,
            )

        all_refs = self._fetch_all_laliga_referees(force_refresh=force_refresh)
        matched = self._match_referee(arbitro_nombre, all_refs)

        if not matched:
            return RefereeProfile(
                estado="confirmado",
                nombre=arbitro_nombre,
                fuente_designacion=arbitro_fuente,
                fuente_estadisticas="Sin muestra suficiente en LaLiga 2026-27",
                comite="Comité Técnico de Árbitros (RFEF)" if competition_slug.startswith("esp") else "UEFA",
                foto_url=None,
                perfil="Equilibrado",
                partidos_muestra=0,
                amarillas_por_partido=None,
                rojas_por_partido=None,
                tarjetas_totales_por_partido=None,
                tarjetas_media_liga=cards_league,
                faltas_por_partido=None,
                faltas_media_liga=fouls_league,
                penaltis_por_partido=None,
                factor_tarjetas=1.0,
                factor_faltas=1.0,
                impacto_tarjetas_pct=0.0,
                delta_tarjetas_partido=0.0,
                explicacion_impacto=(
                    f"{arbitro_nombre} está confirmado, pero sin muestra suficiente esta temporada; "
                    f"se aplica factor neutro (1.00x) sobre la media de la liga ({cards_league:.2f}/partido)."
                ),
                balance_barca=None,
            )

        n_m = int(matched["partidos"])
        cards_ref = float(matched["tarjetas_totales_por_partido"])
        fouls_ref = float(matched["faltas_por_partido"])
        factor_cards, factor_fouls, perfil = compute_bayesian_referee_factors(
            tarjetas_por_partido=cards_ref,
            n_matches=n_m,
            tarjetas_media_liga=cards_league,
            faltas_por_partido=fouls_ref,
            faltas_media_liga=fouls_league,
        )
        pct = round((factor_cards - 1.0) * 100.0, 1)
        delta_cards = round((factor_cards - 1.0) * cards_league, 2)
        sign_pct = "+" if pct >= 0 else ""
        sign_d = "+" if delta_cards >= 0 else ""
        explicacion = (
            f"Ajusta {sign_pct}{pct:.1f}% las tarjetas esperadas ({sign_d}{delta_cards:.2f} tarjetas) "
            f"respecto a la media de LaLiga ({cards_league:.2f}/partido) tras suavizado bayesiano (n={n_m})."
        )

        return RefereeProfile(
            estado="confirmado",
            nombre=arbitro_nombre,
            fuente_designacion=arbitro_fuente,
            fuente_estadisticas="FutbolFantasy LaLiga 2026-27",
            comite="Comité Técnico de Árbitros (RFEF)" if competition_slug.startswith("esp") else "UEFA",
            foto_url=None,
            perfil=perfil,
            partidos_muestra=n_m,
            amarillas_por_partido=float(matched["amarillas_por_partido"]),
            rojas_por_partido=float(matched["rojas_por_partido"]),
            tarjetas_totales_por_partido=cards_ref,
            tarjetas_media_liga=cards_league,
            faltas_por_partido=fouls_ref,
            faltas_media_liga=fouls_league,
            penaltis_por_partido=float(matched["penaltis_por_partido"]),
            factor_tarjetas=factor_cards,
            factor_faltas=factor_fouls,
            impacto_tarjetas_pct=pct,
            delta_tarjetas_partido=delta_cards,
            explicacion_impacto=explicacion,
            balance_barca=None,
        )
