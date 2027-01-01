"""FastAPI backend aligned with API_CONTRACT.md for the Barça Predict React/Vite UI."""

from __future__ import annotations

import logging
import urllib.parse
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import config
from main import simular_partido
from src.analytics.backtest import run_barca_backtest
from src.analytics.ev_calculator import evaluar_cuotas
from src.scrapers.cache_manager import CacheManager
from src.scrapers.football_data import FootballDataClient
from src.scrapers.media_resolver import MediaResolver
from src.scrapers.player_stats import PlayerStatsClient
from src.scrapers.schedule import BarcaScheduleClient

logger = logging.getLogger(__name__)

STATIC_DIR: Path = Path(__file__).resolve().parent / "static"
ASSETS_DIR: Path = STATIC_DIR / "assets"

app = FastAPI(
    title="Barça Predict — Simulador Predictivo FC Barcelona",
    version="0.3.0",
    description="API REST para simulacion Monte Carlo y analitica predictiva del FC Barcelona.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

if ASSETS_DIR.exists():
    app.mount("/assets", StaticFiles(directory=str(ASSETS_DIR)), name="assets")
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

_STATE: dict[str, Any] = {"last_sim": None}

_POS_ORDER: dict[str, int] = {"GK": 0, "DEF": 1, "MID": 2, "FWD": 3}


def _normalize_pos(pos: str) -> str:
    p = (pos or "M").strip().upper()
    if p.startswith("G"):
        return "GK"
    if p.startswith("D"):
        return "DEF"
    if p.startswith("F") or p.startswith("A"):
        return "FWD"
    return "MID"


_COMPOUND_PARTICLES = {
    "de", "del", "da", "di", "do", "du", "la", "las", "los",
    "le", "el", "van", "von", "san", "st", "al",
}
_EAST_ASIAN_SURNAMES = {"lee", "kim", "son", "park", "hwang", "kang", "cho", "jung"}


def _base_short_name(full_name: str) -> str:
    cleaned = " ".join((full_name or "").strip().split())
    parts = cleaned.split()
    if len(parts) <= 1:
        return cleaned
    if parts[0].lower() == "lamine" and len(parts) == 2:
        return cleaned
    if parts[0].lower() in _EAST_ASIAN_SURNAMES or "-" in parts[-1]:
        return " ".join(parts[-2:]) if len(parts) <= 2 else cleaned
    if len(parts) >= 3 and parts[-3].lower() in _COMPOUND_PARTICLES and parts[-2].lower() in _COMPOUND_PARTICLES:
        return " ".join(parts[-3:])
    if len(parts) >= 2 and parts[-2].lower() in _COMPOUND_PARTICLES:
        return " ".join(parts[-2:])
    if len(parts[-1]) <= 3 and len(parts) >= 2:
        return " ".join(parts[-2:])
    return parts[-1]


def _strip_accents_lower(text: str) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFKD", text or "") if not unicodedata.combining(c)).lower()


def format_short_name(full_name: str, team_names: list[str] | None = None) -> str:
    base = _base_short_name(full_name)
    if not team_names:
        return base
    base_lower = _strip_accents_lower(base)
    collisions = sum(1 for n in team_names if _strip_accents_lower(_base_short_name(n)) == base_lower)
    if collisions > 1:
        parts = " ".join((full_name or "").strip().split()).split()
        if len(parts) >= 2:
            if len(full_name.strip()) <= 14:
                return full_name.strip()
            return f"{parts[0][0]}. {base}"
    return base


def _short_name(full_name: str) -> str:
    return format_short_name(full_name)


def _fair_odds(p_0_1: float) -> float | None:
    return round(1.0 / p_0_1, 2) if p_0_1 > 1e-6 else None


def _pct(p_0_1: float) -> float:
    return round(max(0.0, min(100.0, float(p_0_1) * 100.0)), 1)


def _metric(
    titulo: str,
    prob_0_1: float | None,
    cuota: float | None = None,
    media: float | None = None,
) -> dict[str, Any]:
    if prob_0_1 is None:
        return {"titulo": titulo, "probabilidad": None, "cuota": None, "media": media}
    c = cuota if cuota is not None else _fair_odds(prob_0_1)
    return {
        "titulo": titulo,
        "probabilidad": _pct(prob_0_1),
        "cuota": round(c, 2) if c is not None else None,
        "media": round(media, 2) if media is not None else None,
    }


def _gauge_metric(
    key: str,
    titulo: str,
    flat_probs: dict[str, float],
    media: float | None = None,
) -> dict[str, Any]:
    if key not in flat_probs:
        return {"titulo": titulo, "probabilidad": None, "cuota": None, "media": media}
    p = float(flat_probs[key])
    return _metric(titulo, p, media=media)


def _central_foul_metrics(fouls_outcomes: list[Any], rival_name: str) -> list[dict[str, Any]]:
    """Extract the central over/under foul line per team and total for Tiros y Tarjetas."""
    groups = [
        ("Faltas Totales Over ", lambda line: f"+{line} Faltas Totales"),
        ("Barcelona Faltas Over ", lambda line: f"Barça +{line} Faltas"),
        (f"{rival_name} Faltas Over ", lambda line: f"{rival_name} +{line} Faltas"),
    ]
    out: list[dict[str, Any]] = []
    for prefix, fmt_title in groups:
        matches = [m for m in fouls_outcomes if str(getattr(m, "market", "")).startswith(prefix)]
        if not matches:
            continue
        mid = matches[len(matches) // 2]
        line_str = str(mid.market)[len(prefix):]
        out.append(_metric(fmt_title(line_str), mid.probability, mid.fair_odds, mid.expected_mean))
    return out


def _build_fouls_tab_metrics(fouls_outcomes: list[Any], rival_name: str) -> list[dict[str, Any]]:
    """Build full Over/Under and H2H team foul markets for the dedicated Faltas tab."""
    out: list[dict[str, Any]] = []
    specs = [
        ("Faltas Totales Over ", lambda line: f"Más de {line} Faltas Totales"),
        ("Faltas Totales Under ", lambda line: f"Menos de {line} Faltas Totales"),
        ("Barcelona Faltas Over ", lambda line: f"Barça Más de {line} Faltas"),
        ("Barcelona Faltas Under ", lambda line: f"Barça Menos de {line} Faltas"),
        (f"{rival_name} Faltas Over ", lambda line: f"{rival_name} Más de {line} Faltas"),
        (f"{rival_name} Faltas Under ", lambda line: f"{rival_name} Menos de {line} Faltas"),
    ]
    by_prefix: dict[str, list[Any]] = {p: [] for p, _ in specs}
    for m in fouls_outcomes:
        mk = str(getattr(m, "market", ""))
        for prefix, _ in specs:
            if mk.startswith(prefix):
                by_prefix[prefix].append(m)
                break
    # Pair Over/Under cleanly for Total, Barça, Rival
    for over_p, under_p in (
        ("Faltas Totales Over ", "Faltas Totales Under "),
        ("Barcelona Faltas Over ", "Barcelona Faltas Under "),
        (f"{rival_name} Faltas Over ", f"{rival_name} Faltas Under "),
    ):
        over_fmt = dict(specs)[over_p]
        under_fmt = dict(specs)[under_p]
        overs = by_prefix[over_p]
        unders = by_prefix[under_p]
        for idx, m_over in enumerate(overs):
            line_str = str(m_over.market)[len(over_p):]
            out.append(_metric(over_fmt(line_str), m_over.probability, m_over.fair_odds, m_over.expected_mean))
            if idx < len(unders):
                m_under = unders[idx]
                u_line = str(m_under.market)[len(under_p):]
                out.append(_metric(under_fmt(u_line), m_under.probability, m_under.fair_odds, m_under.expected_mean))
    # H2H team fouls
    for mk_name, label in (
        ("Barcelona Mas Faltas", "Barça Más Faltas"),
        (f"{rival_name} Mas Faltas", f"{rival_name} Más Faltas"),
    ):
        m = next((x for x in fouls_outcomes if str(getattr(x, "market", "")) == mk_name), None)
        if m is not None:
            out.append(_metric(label, m.probability, m.fair_odds, m.expected_mean))
    return out


def _player_contract_payload(
    row: Any,
    line_state: str | None,
    resolved_headshots: dict[str, str | None] | None = None,
    tactical_slot: dict[str, Any] | None = None,
    short_name: str | None = None,
) -> dict[str, Any]:
    pos = _normalize_pos(row.position)
    pid = str(getattr(row, "athlete_id", "") or row.name)
    raw_hs = getattr(row, "headshot_url", "") or None
    hs = resolved_headshots.get(row.name, raw_hs) if resolved_headshots is not None else raw_hs
    slot = tactical_slot or {}
    sn = short_name or _short_name(row.name)
    mercados = {
        "+0.5 Gol": _metric("+0.5 Gol", row.anytime_scorer_prob, row.anytime_scorer_odds, row.xg_sim_mean),
        "+1.5 Goles": _metric("+1.5 Goles", row.brace_prob, row.brace_odds),
        "+0.5 Asistencia": _metric("+0.5 Asistencia", row.assist_over_0_5_prob, row.assist_over_0_5_odds),
        "Gol o Asistencia": _metric("Gol o Asistencia", row.goal_or_assist_prob, row.goal_or_assist_odds),
        "+0.5 Tiros Puerta": _metric("+0.5 Tiros Puerta", row.sot_over_0_5_prob, row.sot_over_0_5_odds),
        "+1.5 Tiros Puerta": _metric("+1.5 Tiros Puerta", row.sot_over_1_5_prob, row.sot_over_1_5_odds),
        "+1.5 Tiros": _metric("+1.5 Tiros", row.shots_over_1_5_prob),
        "+0.5 Faltas": _metric("+0.5 Faltas", row.foul_over_0_5_prob, row.foul_over_0_5_odds),
        "+0.5 Tarjeta": _metric("+0.5 Tarjeta", row.card_over_0_5_prob, row.card_over_0_5_odds),
    }
    return {
        "id": pid,
        "nombre": row.name,
        "nombre_corto": sn,
        "short_name": sn,
        "jersey": str(getattr(row, "jersey", "") or slot.get("jersey", "") or ""),
        "posicion": pos,
        "formation_place": slot.get("formation_place"),
        "tactical_role": slot.get("tactical_role") or pos,
        "line_index": slot.get("line_index"),
        "slot_ratio": slot.get("slot_ratio"),
        "headshot_url": hs,
        "minutos": round(float(row.expected_minutes), 0),
        "alineacion_estado": line_state,
        "mercados": mercados,
    }


def _gk_contract_payload(
    entry: dict[str, Any],
    line_state: str | None,
    resolved_headshots: dict[str, str | None] | None = None,
    tactical_slot: dict[str, Any] | None = None,
    short_name: str | None = None,
    gk_markets: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    pid = str(entry.get("athlete_id") or entry["name"])
    raw_hs = entry.get("headshot_url") or None
    hs = resolved_headshots.get(entry["name"], raw_hs) if resolved_headshots is not None else raw_hs
    slot = tactical_slot or entry or {}
    sn = short_name or _short_name(entry["name"])
    gm = gk_markets or {}
    gk_keys = (
        "Portería a cero",
        "+1.5 Paradas",
        "+2.5 Paradas",
        "+3.5 Paradas",
        "+4.5 Paradas",
        "+0.5 Tarjeta",
    )
    mercados = {
        k: _metric(
            k,
            float(gm[k]["prob"]) if k in gm else (0.04 if k == "+0.5 Tarjeta" else 0.0),
            gm[k].get("odds") if k in gm else None,
            gm[k].get("mean") if k in gm else None,
        )
        for k in gk_keys
    }
    return {
        "id": pid,
        "nombre": entry["name"],
        "nombre_corto": sn,
        "short_name": sn,
        "jersey": str(entry.get("jersey", "") or ""),
        "posicion": "GK",
        "formation_place": slot.get("formation_place"),
        "tactical_role": slot.get("tactical_role") or "G",
        "line_index": slot.get("line_index", 0),
        "slot_ratio": slot.get("slot_ratio", 0.5),
        "headshot_url": hs,
        "minutos": round(float(entry.get("minutes", 90.0)), 0),
        "alineacion_estado": line_state,
        "mercados": mercados,
    }


def _sort_starters_gk_to_fwd(starters: list[dict[str, Any]]) -> list[dict[str, Any]]:
    deduped: list[dict[str, Any]] = []
    seen: set[str] = set()
    for p in starters:
        if p["nombre"] in seen:
            continue
        seen.add(p["nombre"])
        deduped.append(p)
        if len(deduped) == 11:
            break
    return sorted(
        deduped,
        key=lambda p: (
            p.get("line_index") if p.get("line_index") is not None else _POS_ORDER.get(p["posicion"], 2),
            p.get("slot_ratio") if p.get("slot_ratio") is not None else 0.5,
        ),
    )


def _validated_formation_for_starters(titulares: list[dict[str, Any]], declared: str) -> str:
    counts: dict[int, int] = {}
    for p in titulares:
        li = p.get("line_index")
        if isinstance(li, int) and li >= 1:
            counts[li] = counts.get(li, 0) + 1
    outfield = [counts[li] for li in sorted(counts)]
    if sum(outfield) == 10 and len(outfield) >= 2:
        return "-".join(str(c) for c in outfield)
    parts = [s.strip() for s in (declared or "").split("-") if s.strip()]
    if len(parts) >= 2 and all(s.isdigit() and int(s) > 0 for s in parts) and sum(int(s) for s in parts) == 10:
        return "-".join(parts)
    return "4-3-3"


def _get_cached_backtest_metrics(cache: CacheManager) -> list[dict[str, Any]]:
    cached = cache.load_json("backtest_summary_25", ttl_hours=12.0, allow_stale=False)
    if cached.is_hit and isinstance(cached.data, list):
        return cached.data

    try:
        fd = FootballDataClient(cache=cache)
        df, _ = fd.fetch_seasons(
            [config.PREVIOUS_TEMPORADA, config.DEFAULT_TEMPORADA],
            competicion=config.DEFAULT_COMPETICION,
        )
        summary = run_barca_backtest(df, temporada=None, last_n=25, n_simulations=15_000)
        # Convert calibration rates into 0-100 accuracy/hit metrics for circular gauges
        hit_1x2 = sum(
            1
            for m in summary.matches
            if (
                (m.actual_1x2 == "1" and m.p_home >= max(m.p_draw, m.p_away))
                or (m.actual_1x2 == "X" and m.p_draw >= max(m.p_home, m.p_away))
                or (m.actual_1x2 == "2" and m.p_away >= max(m.p_home, m.p_draw))
            )
        ) / max(1, summary.n_matches)
        hit_o25 = sum(
            1
            for m in summary.matches
            if ((m.p_over_2_5 >= 0.5) == m.actual_over_2_5)
        ) / max(1, summary.n_matches)
        hit_btts = sum(
            1
            for m in summary.matches
            if ((m.p_btts >= 0.5) == m.actual_btts)
        ) / max(1, summary.n_matches)

        metrics = [
            _metric(f"Acierto 1X2 ({summary.n_matches}p)", hit_1x2, media=summary.mean_brier_1x2),
            _metric(f"Acierto Over 2.5 ({summary.n_matches}p)", hit_o25, media=summary.mean_brier_over_2_5),
            _metric(f"Acierto BTTS ({summary.n_matches}p)", hit_btts, media=summary.mean_brier_btts),
            _metric("Calibracion Log-Loss", max(0.0, 1.0 - summary.mean_log_loss_1x2 / 1.5), media=summary.mean_log_loss_1x2),
        ]
        cache.save_json("backtest_summary_25", metrics)
        return metrics
    except Exception as exc:
        logger.warning("Failed computing backtest metrics: %s", exc)
        return []


class ManualExclusion(BaseModel):
    equipo_id: str
    jugador_id: str


class SimulateRequest(BaseModel):
    rival_id: str = "Deportivo La Coruna"
    barca_local: bool = False
    simulaciones: int = Field(default=100_000, ge=1_000, le=2_000_000)
    factor_arbitro: float | None = Field(default=None, ge=0.5, le=2.0)
    bajas_manuales: list[ManualExclusion | str] = Field(default_factory=list)
    altas_manuales: list[ManualExclusion | str] = Field(default_factory=list)
    barca_xi_override: list[dict[str, Any]] = Field(default_factory=list)
    rival_xi_override: list[dict[str, Any]] = Field(default_factory=list)
    alineacion_barca: list[str] | None = None
    event_id: str | None = None
    competition_slug: str = "esp.1"
    forzar_actualizacion: bool = False


class EVRequest(BaseModel):
    cuotas: dict[str, float]
    flat_probs: dict[str, float] | None = None


class BacktestRequest(BaseModel):
    n_partidos: int = Field(default=25, ge=5, le=50)


@app.get("/", include_in_schema=False)
def serve_index() -> FileResponse:
    index_path = STATIC_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="Frontend index.html not found")
    return FileResponse(
        index_path,
        headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
    )


@app.get("/favicon.png", include_in_schema=False)
def serve_favicon() -> FileResponse:
    fav = STATIC_DIR / "favicon.png"
    if not fav.exists():
        raise HTTPException(status_code=404, detail="favicon.png not found")
    return FileResponse(fav)


_ALLOWED_IMAGE_HOSTS = (
    "espncdn.com",
    "thesportsdb.com",
    "futbolfantasy.com",
    "media.futbolfantasy.com",
    "images.fotmob.com",
)


@app.get("/api/image-proxy", include_in_schema=False)
def image_proxy(url: str = Query(..., min_length=10)) -> Response:
    """Allowlisted image proxy for sports CDNs that block direct browser hotlinking."""
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or not any(
        host == d or host.endswith(f".{d}") for d in _ALLOWED_IMAGE_HOSTS
    ):
        raise HTTPException(status_code=403, detail="Image host not allowlisted")

    try:
        with httpx.Client(timeout=5.0, follow_redirects=True) as client:
            resp = client.get(url, headers={"User-Agent": config.DEFAULT_USER_AGENTS[0]})
            if resp.status_code != 200:
                raise HTTPException(status_code=404, detail="Image not found")
            ctype = resp.headers.get("content-type", "image/png")
            return Response(
                content=resp.content,
                media_type=ctype,
                headers={"Cache-Control": "public, max-age=86400"},
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Image proxy error: {exc}") from exc


@app.get("/api/schedule")
def get_schedule(forzar_actualizacion: bool = False) -> dict[str, Any]:
    cache = CacheManager()
    client = BarcaScheduleClient(cache=cache)
    data = client.fetch_schedule(force_refresh=forzar_actualizacion)

    # Validate competition logos via MediaResolver so broken URLs become None
    resolver = MediaResolver(cache=cache)
    comp_logo_cache: dict[str, str | None] = {}
    for comp in data.get("competitions", []):
        slug = comp["slug"]
        resolved = resolver.resolve_competition_logo(slug, comp.get("logo"))
        comp["logo"] = resolved
        comp_logo_cache[slug] = resolved

    for lst_key in ("upcoming", "played"):
        for m in data.get(lst_key, []):
            m["competition_logo"] = comp_logo_cache.get(m["competition_slug"])
    if data.get("next_match"):
        data["next_match"]["competition_logo"] = comp_logo_cache.get(
            data["next_match"]["competition_slug"]
        )
    for blk in data.get("by_competition", {}).values():
        blk["logo"] = comp_logo_cache.get(blk["slug"])
        for m in blk.get("upcoming", []) + blk.get("played", []):
            m["competition_logo"] = comp_logo_cache.get(m["competition_slug"])

    return data


def _fetch_played_match_stats(
    event_id: str,
    competition_slug: str,
    cache: CacheManager,
) -> dict[str, Any]:
    """Fetch complete real boxscore and key events for a played match from ESPN."""
    clean_event = str(event_id).strip()
    clean_comp = (competition_slug or "esp.1").strip() or "esp.1"
    cache_key = f"played_match_stats_{clean_comp}_{clean_event}"
    cached = cache.load_json(cache_key, ttl_hours=24.0, allow_stale=False)
    if cached.is_hit and isinstance(cached.data, dict):
        return cached.data

    url = (
        f"https://site.api.espn.com/apis/site/v2/sports/soccer/"
        f"{clean_comp}/summary?event={clean_event}"
    )
    try:
        with httpx.Client(
            timeout=10.0,
            follow_redirects=True,
            headers={"User-Agent": config.DEFAULT_USER_AGENTS[0], "Accept": "application/json"},
        ) as client:
            resp = client.get(url)
            resp.raise_for_status()
            summary = resp.json()
    except Exception as exc:
        stale = cache.load_json(cache_key, allow_stale=True)
        if stale.is_hit and isinstance(stale.data, dict):
            return stale.data
        raise HTTPException(status_code=502, detail=f"No se pudieron obtener estadísticas del partido: {exc}") from exc

    header_comp = (summary.get("header", {}).get("competitions", []) or [{}])[0]
    competitors = header_comp.get("competitors", []) or []
    home_comp = next((c for c in competitors if c.get("homeAway") == "home"), competitors[0] if competitors else {})
    away_comp = next((c for c in competitors if c.get("homeAway") == "away"), competitors[1] if len(competitors) > 1 else {})

    resolver = MediaResolver(cache=cache)

    def _team_hdr(comp_obj: dict[str, Any]) -> dict[str, Any]:
        t = comp_obj.get("team", {}) or {}
        name = str(t.get("displayName") or t.get("name") or "")
        logos = t.get("logos", []) or []
        raw_logo = str(logos[0]["href"]) if logos and logos[0].get("href") else None
        logo_url = resolver.resolve_team_logo(name, raw_logo) or raw_logo or ""
        score_raw = comp_obj.get("score")
        try:
            score = int(float(score_raw)) if score_raw is not None else None
        except Exception:
            score = None
        return {
            "id": str(t.get("id") or ""),
            "nombre": name,
            "logo_url": logo_url,
            "score": score,
        }

    home_info = _team_hdr(home_comp)
    away_info = _team_hdr(away_comp)

    box_teams = summary.get("boxscore", {}).get("teams", []) or []
    home_stats_raw: dict[str, str] = {}
    away_stats_raw: dict[str, str] = {}
    for bt in box_teams:
        tid = str((bt.get("team") or {}).get("id") or "")
        ha = str(bt.get("homeAway") or "")
        s_map = {
            str(s.get("name") or ""): str(s.get("displayValue") or "")
            for s in (bt.get("statistics") or [])
            if s.get("name")
        }
        if (home_info["id"] and tid == home_info["id"]) or ha == "home":
            home_stats_raw = s_map
        elif (away_info["id"] and tid == away_info["id"]) or ha == "away":
            away_stats_raw = s_map

    def _to_num(raw_val: str, scale_pct: bool = False) -> float:
        try:
            v = float(str(raw_val).replace("%", "").strip())
            if scale_pct and 0.0 <= v <= 1.0:
                v *= 100.0
            return round(v, 1)
        except Exception:
            return 0.0

    stat_specs: list[tuple[str, str, str | None, bool]] = [
        ("Posesión", "possessionPct", None, True),
        ("Tiros totales", "totalShots", None, False),
        ("Tiros a puerta", "shotsOnTarget", None, False),
        ("Tiros bloqueados", "blockedShots", None, False),
        ("Córners", "wonCorners", None, False),
        ("Faltas cometidas", "foulsCommitted", None, False),
        ("Tarjetas amarillas", "yellowCards", None, False),
        ("Tarjetas rojas", "redCards", None, False),
        ("Paradas", "saves", None, False),
        ("Fueras de juego", "offsides", None, False),
        ("Pases precisos", "accuratePasses", "totalPasses", False),
        ("Precisión de pase", "passPct", None, True),
        ("Centros precisos", "accurateCrosses", "totalCrosses", False),
        ("Balones largos", "accurateLongBalls", "totalLongBalls", False),
        ("Entradas ganadas", "effectiveTackles", "totalTackles", False),
        ("Intercepciones", "interceptions", None, False),
        ("Despejes", "effectiveClearance", None, False),
    ]
    stats_rows: list[dict[str, Any]] = []
    for label, key, denom_key, is_pct in stat_specs:
        if key not in home_stats_raw and key not in away_stats_raw:
            continue
        hv_raw = home_stats_raw.get(key, "0")
        av_raw = away_stats_raw.get(key, "0")
        h_num = _to_num(hv_raw, scale_pct=(is_pct and key != "possessionPct"))
        a_num = _to_num(av_raw, scale_pct=(is_pct and key != "possessionPct"))
        if is_pct:
            h_disp = f"{h_num:.1f}%"
            a_disp = f"{a_num:.1f}%"
        elif denom_key and denom_key in home_stats_raw and denom_key in away_stats_raw:
            h_disp = f"{hv_raw} / {home_stats_raw[denom_key]}"
            a_disp = f"{av_raw} / {away_stats_raw[denom_key]}"
        else:
            h_disp = hv_raw
            a_disp = av_raw
        stats_rows.append({
            "label": label,
            "home": h_disp,
            "away": a_disp,
            "home_num": h_num,
            "away_num": a_num,
            "is_pct": is_pct,
        })

    events: list[dict[str, Any]] = []
    for ev in (summary.get("keyEvents") or []):
        ev_type = str((ev.get("type") or {}).get("text") or "")
        is_goal = bool(ev.get("scoringPlay"))
        low_t = ev_type.lower()
        is_red = "red card" in low_t or "tarjeta roja" in low_t
        is_yellow = ("yellow" in low_t or "card" in low_t or "amarilla" in low_t) and not is_red
        if not (is_goal or is_red or is_yellow):
            continue
        ev_team = str((ev.get("team") or {}).get("displayName") or "")
        kind = "goal" if is_goal else ("red" if is_red else "yellow")
        events.append({
            "minute": str((ev.get("clock") or {}).get("displayValue") or ""),
            "type": ev_type or ("Gol" if is_goal else "Tarjeta"),
            "kind": kind,
            "team": ev_team,
            "is_home": ev_team.lower() == home_info["nombre"].lower(),
            "text": str(ev.get("text") or ""),
        })

    game_info = summary.get("gameInfo", {}) or {}
    officials = game_info.get("officials", []) or []
    comp_name = str((summary.get("header", {}).get("league") or {}).get("name") or clean_comp)
    payload = {
        "event_id": clean_event,
        "competition_name": comp_name,
        "date_iso": str(header_comp.get("date") or ""),
        "venue": str((game_info.get("venue") or {}).get("fullName") or ""),
        "referee": str(officials[0].get("displayName") or "") if officials else "",
        "status": str((header_comp.get("status") or {}).get("type", {}).get("state") or "post"),
        "home": {"nombre": home_info["nombre"], "logo_url": home_info["logo_url"], "score": home_info["score"]},
        "away": {"nombre": away_info["nombre"], "logo_url": away_info["logo_url"], "score": away_info["score"]},
        "stats": stats_rows,
        "events": events,
    }
    if stats_rows:
        cache.save_json(cache_key, payload)
    return payload


@app.get("/api/match-stats")
def get_match_stats(
    event_id: str = Query(..., min_length=2),
    competition_slug: str = Query("esp.1"),
) -> dict[str, Any]:
    cache = CacheManager()
    return _fetch_played_match_stats(event_id, competition_slug, cache)


@app.get("/api/scout-analysis")
def get_scout_analysis(
    rival_id: str = Query(..., min_length=2),
    barca_local: bool = Query(True),
) -> dict[str, Any]:
    from src.analytics.scout_analysis import build_scout_analysis

    cache = CacheManager()
    fd_client = FootballDataClient(cache=cache)
    matches_df, _ = fd_client.fetch_seasons(
        [config.PREVIOUS_TEMPORADA, config.DEFAULT_TEMPORADA],
        competicion=config.DEFAULT_COMPETICION,
    )

    cached_logos = cache.load_json("scout_team_logos_v1", ttl_hours=24.0, allow_stale=False)
    team_logos: dict[str, str] = (
        dict(cached_logos.data)
        if cached_logos.is_hit and isinstance(cached_logos.data, dict)
        else {}
    )
    if not team_logos and not matches_df.empty:
        ps_client = PlayerStatsClient(cache=cache)
        all_teams = sorted({str(t) for t in matches_df["HomeTeam"].unique()} | {str(t) for t in matches_df["AwayTeam"].unique()})
        for name in all_teams:
            try:
                _, logo = ps_client.get_espn_team_id_and_logo(name)
                if logo:
                    team_logos[name] = logo
            except Exception:
                continue
        if team_logos:
            cache.save_json("scout_team_logos_v1", team_logos)

    return build_scout_analysis(
        matches_df=matches_df,
        rival=rival_id,
        barca_local=barca_local,
        team_logos=team_logos,
    )


@app.get("/api/lineup")
def get_match_lineup(
    rival_id: str = Query(..., min_length=2),
    barca_local: bool = Query(True),
    event_id: str | None = Query(None),
    competition_slug: str = Query("esp.1"),
    forzar_actualizacion: bool = Query(False),
) -> dict[str, Any]:
    """Return confirmed/probable XIs, benches, injuries and season stats for both clubs without running Monte Carlo."""
    from concurrent.futures import ThreadPoolExecutor
    from src.scrapers.match_context import MatchContextClient
    from src.scrapers.media_resolver import MediaResolver

    cache = CacheManager()
    ps_client = PlayerStatsClient(cache=cache)
    rival_name = rival_id

    rival_slug = _strip_accents_lower(rival_name).replace(" ", "_")
    comp_slug = (competition_slug or "esp.1").lower().replace(".", "_")
    loc_tag = "h" if barca_local else "a"
    ev_tag = (event_id or "auto").strip()
    lineup_cache_key = f"lineup_api_v1_{rival_slug}_{loc_tag}_{ev_tag}_{comp_slug}"

    if not forzar_actualizacion:
        cached_payload = cache.load_json(lineup_cache_key, ttl_hours=0.25, allow_stale=False)
        if cached_payload.is_hit and isinstance(cached_payload.data, dict) and cached_payload.data.get("barca"):
            return cached_payload.data

    def _fetch_barca() -> list[Any]:
        sq, _ = ps_client.fetch_team_players(
            "Barcelona",
            temporada=config.DEFAULT_TEMPORADA,
            force_refresh=forzar_actualizacion,
        )
        return sq

    def _fetch_rival() -> list[Any]:
        try:
            sq, _ = ps_client.fetch_team_players(
                rival_name,
                temporada=config.DEFAULT_TEMPORADA,
                force_refresh=forzar_actualizacion,
            )
            return sq
        except Exception:
            return []

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_barca = pool.submit(_fetch_barca)
        f_rival = pool.submit(_fetch_rival)
        barca_squad = f_barca.result()
        rival_squad = f_rival.result()

    builder = MatchContextClient(cache=cache, player_client=ps_client)
    ctx = builder.fetch_match_context(
        rival=rival_name,
        barca_es_local=barca_local,
        barca_squad=barca_squad,
        rival_squad=rival_squad,
        event_id=event_id,
        competition_slug=competition_slug,
        force_refresh=forzar_actualizacion,
    )

    b_lu = ctx.barca_lineup
    r_lu = ctx.rival_lineup

    resolver = MediaResolver(cache=cache)
    barca_raw = [
        {"name": p.name, "headshot_url": getattr(p, "headshot_url", None)}
        for p in barca_squad
    ] + [
        {"name": p.name, "headshot_url": getattr(p, "headshot_url", None)}
        for p, _ in (b_lu.starters or []) + (b_lu.subs or [])
    ]
    rival_raw = [
        {"name": p.name, "headshot_url": getattr(p, "headshot_url", None)}
        for p in rival_squad
    ] + [
        {"name": p.name, "headshot_url": getattr(p, "headshot_url", None)}
        for p, _ in (r_lu.starters or []) + (r_lu.subs or [])
    ]
    barca_headshots = resolver.resolve_player_headshots(barca_raw, team_name="Barcelona")
    rival_headshots = resolver.resolve_player_headshots(rival_raw, team_name=rival_name)
    barca_logo = resolver.resolve_team_logo("Barcelona", b_lu.logo_url) or ""
    rival_logo = resolver.resolve_team_logo(rival_name, r_lu.logo_url) or ""

    def _pack_profile(
        player_obj: Any | None,
        fallback_name: str,
        team_id: str,
        team_name: str,
        team_logo: str,
        headshots: dict[str, str | None],
        all_names: list[str],
        estado: str,
        es_titular: bool,
        slot_info: dict[str, Any] | None = None,
        injury_reason: str = "",
        expected_minutes: float | None = None,
    ) -> dict[str, Any]:
        slot = slot_info or {}
        name = str(getattr(player_obj, "name", "") or fallback_name).strip()
        sn = format_short_name(name, all_names)
        hs = headshots[name] if name in headshots else (getattr(player_obj, "headshot_url", "") or None)
        raw_pos = str(slot.get("pos") or slot.get("position") or getattr(player_obj, "position", "M") or "M")
        pos = _normalize_pos(raw_pos)
        jersey = str(slot.get("jersey") or getattr(player_obj, "jersey", "") or "")
        pid = str(slot.get("athlete_id") or getattr(player_obj, "athlete_id", "") or name)

        return {
            "id": pid,
            "nombre": name,
            "short_name": sn,
            "team_id": team_id,
            "team_name": team_name,
            "team_logo": team_logo,
            "jersey": jersey,
            "posicion": pos,
            "posicion_raw": raw_pos,
            "headshot_url": hs,
            "es_titular": es_titular,
            "estado": estado,
            "motivo_baja": injury_reason,
            "minutos_esperados": round(float(expected_minutes), 0) if expected_minutes is not None else None,
            "formation_place": slot.get("formation_place"),
            "line_index": slot.get("line_index"),
            "slot_ratio": slot.get("slot_ratio"),
            "slot_index": slot.get("slot_index"),
            "stats": {
                "minutes": round(float(getattr(player_obj, "minutes", 0.0) or 0.0), 0),
                "appearances": int(getattr(player_obj, "appearances", 0) or 0),
                "starts": int(getattr(player_obj, "starts", 0) or 0),
                "sub_ins": int(getattr(player_obj, "sub_ins", 0) or 0),
                "goals": round(float(getattr(player_obj, "goals", 0.0) or 0.0), 1),
                "assists": round(float(getattr(player_obj, "assists", 0.0) or 0.0), 1),
                "xg": round(float(getattr(player_obj, "xg", 0.0) or 0.0), 2),
                "xa": round(float(getattr(player_obj, "xa", 0.0) or 0.0), 2),
                "shots": round(float(getattr(player_obj, "shots", 0.0) or 0.0), 1),
                "shots_on_target": round(float(getattr(player_obj, "shots_on_target", 0.0) or 0.0), 1),
                "fouls_committed": round(float(getattr(player_obj, "fouls_committed", 0.0) or 0.0), 1),
                "yellow_cards": round(float(getattr(player_obj, "yellow_cards", 0.0) or 0.0), 1),
                "red_cards": round(float(getattr(player_obj, "red_cards", 0.0) or 0.0), 1),
                "xg_per_90": round(float(getattr(player_obj, "xg_per_90", 0.0) or 0.0), 2),
                "xa_per_90": round(float(getattr(player_obj, "xa_per_90", 0.0) or 0.0), 2),
                "shots_per_90": round(float(getattr(player_obj, "shots_per_90", 0.0) or 0.0), 2),
                "sot_per_90": round(float(getattr(player_obj, "sot_per_90", 0.0) or 0.0), 2),
                "fouls_per_90": round(float(getattr(player_obj, "fouls_per_90", 0.0) or 0.0), 2),
                "yellow_per_90": round(float(getattr(player_obj, "yellow_per_90", 0.0) or 0.0), 2),
                "source": str(getattr(player_obj, "source", "sin_datos") if player_obj else "sin_datos"),
                "xg_is_pure": bool(getattr(player_obj, "xg_is_pure", False) if player_obj else False),
            },
        }

    def _build_team(
        team_id: str,
        team_name: str,
        team_logo: str,
        team_lu: Any,
        squad: list[Any],
        headshots: dict[str, str | None],
    ) -> dict[str, Any]:
        by_name = {p.name: p for p in squad}
        by_norm = {_strip_accents_lower(p.name): p for p in squad}
        slots = team_lu.tactical_slots or {}
        slots_norm = {_strip_accents_lower(k): v for k, v in slots.items()}
        all_names = [p.name for p, _ in (team_lu.starters or []) + (team_lu.subs or [])] + [p.name for p in squad]

        def _find_stats(nm: str) -> Any | None:
            return by_name.get(nm) or by_norm.get(_strip_accents_lower(nm))

        def _find_slot(nm: str) -> dict[str, Any] | None:
            return slots.get(nm) or slots_norm.get(_strip_accents_lower(nm))

        tit_list = _sort_starters_gk_to_fwd([
            _pack_profile(
                p,
                p.name,
                team_id,
                team_name,
                team_logo,
                headshots,
                all_names,
                estado="titular",
                es_titular=True,
                slot_info=_find_slot(p.name),
                expected_minutes=mins,
            )
            for p, mins in (team_lu.starters or [])
        ])
        sup_list = [
            _pack_profile(
                p,
                p.name,
                team_id,
                team_name,
                team_logo,
                headshots,
                all_names,
                estado="suplente",
                es_titular=False,
                slot_info=_find_slot(p.name),
                expected_minutes=mins,
            )
            for p, mins in (team_lu.subs or [])
        ]
        used_norms = {_strip_accents_lower(p["nombre"]) for p in tit_list + sup_list}
        bajas_profiles: list[dict[str, Any]] = []
        for b in team_lu.bajas_detectadas or []:
            bn = str(b.get("nombre") or b.get("name") or "").strip()
            if not bn:
                continue
            bn_low = _strip_accents_lower(bn)
            if bn_low in used_norms:
                continue
            used_norms.add(bn_low)
            bajas_profiles.append(
                _pack_profile(
                    _find_stats(bn),
                    bn,
                    team_id,
                    team_name,
                    team_logo,
                    headshots,
                    all_names,
                    estado=str(b.get("estado") or "lesionado"),
                    es_titular=False,
                    injury_reason=str(b.get("motivo") or "Baja"),
                )
            )
        rest_profiles: list[dict[str, Any]] = []
        for p in squad:
            pn_low = _strip_accents_lower(p.name)
            if pn_low in used_norms:
                continue
            used_norms.add(pn_low)
            rest_profiles.append(
                _pack_profile(
                    p,
                    p.name,
                    team_id,
                    team_name,
                    team_logo,
                    headshots,
                    all_names,
                    estado="plantilla",
                    es_titular=False,
                )
            )
        return {
            "id": team_id,
            "nombre": team_name,
            "logo_url": team_logo,
            "formacion": team_lu.formation or "",
            "titulares": tit_list,
            "suplentes": sup_list,
            "bajas": bajas_profiles,
            "plantilla": tit_list + sup_list + bajas_profiles + rest_profiles,
        }

    barca_team = _build_team(
        "Barcelona",
        "FC Barcelona",
        barca_logo,
        b_lu,
        barca_squad,
        barca_headshots,
    )
    rival_team = _build_team(
        rival_name,
        rival_name,
        rival_logo,
        r_lu,
        rival_squad,
        rival_headshots,
    )

    payload = {
        "competition_name": str(ctx.competicion or "LaLiga"),
        "alineacion_estado": str(ctx.alineacion_estado or "probable"),
        "alineacion_fuente": str(ctx.alineacion_fuente or ""),
        "barca_local": barca_local,
        "barca": barca_team,
        "rival": rival_team,
        "all_players": barca_team["plantilla"] + rival_team["plantilla"],
    }
    cache.save_json(lineup_cache_key, payload)
    return payload


@app.get("/api/player-analysis")
def get_player_analysis(
    team_id: str = Query(..., min_length=2),
    player_name: str = Query(..., min_length=2),
    athlete_id: str = Query(""),
    competition_slug: str = Query("esp.1"),
) -> dict[str, Any]:
    """Return real match-by-match ESPN boxscore logs for an individual player."""
    from src.analytics.player_analysis import get_player_match_analysis

    cache = CacheManager()
    return get_player_match_analysis(
        team_name=team_id,
        player_name=player_name,
        athlete_id=athlete_id,
        competition_slug=competition_slug,
        cache=cache,
    )


@app.get("/api/odds")
def get_live_odds(
    rival_id: str = Query(..., min_length=2),
    barca_local: bool = Query(True),
    competition_slug: str = Query("esp.1"),
    forzar_actualizacion: bool = Query(False),
    match_date: str | None = Query(None),
) -> dict[str, Any]:
    """Return live bookmaker odds (Winamax via The Odds API) and PokerStars availability status."""
    from src.scrapers.odds_client import LiveOddsClient

    cache = CacheManager()
    client = LiveOddsClient(cache=cache)
    return client.fetch_match_odds(
        rival_id=rival_id,
        barca_local=barca_local,
        competition_slug=competition_slug,
        force_refresh=forzar_actualizacion,
        match_date=match_date,
    )


@app.get("/api/meta")
def get_meta() -> dict[str, Any]:
    cache = CacheManager()
    fd_client = FootballDataClient(cache=cache)
    ps_client = PlayerStatsClient(cache=cache)

    matches_df, _ = fd_client.fetch_seasons(
        [config.PREVIOUS_TEMPORADA, config.DEFAULT_TEMPORADA],
        competicion=config.DEFAULT_COMPETICION,
    )
    curr = matches_df[matches_df["Season"] == config.DEFAULT_TEMPORADA]
    if curr.empty:
        curr = matches_df

    team_logos: dict[str, str] = {}
    team_names = sorted({str(t) for t in curr["HomeTeam"].unique()})
    if "Barcelona" not in team_names:
        team_names.insert(0, "Barcelona")

    # Include non-LaLiga rivals from official schedule (UCL, Copa, Supercopa)
    try:
        sched = BarcaScheduleClient(cache=cache).fetch_schedule(force_refresh=False)
        for m in sched.get("upcoming", []) + sched.get("played", []):
            r_name = m.get("rival_name")
            if r_name and r_name not in team_names:
                team_names.append(r_name)
                if m.get("rival_logo"):
                    team_logos[r_name] = m["rival_logo"]
    except Exception as exc:
        logger.warning("Could not merge schedule rivals into /api/meta: %s", exc)

    equipos: list[dict[str, str]] = []
    for name in team_names:
        logo = team_logos.get(name, "")
        if not logo:
            try:
                _, logo = ps_client.get_espn_team_id_and_logo(name)
            except Exception:
                logo = ""
        equipos.append({"id": name, "nombre": name, "logo_url": logo})

    from src.simulation.monte_carlo import detect_compute_backend

    compute_backend, gpu_available = detect_compute_backend()
    return {
        "barca_id": "Barcelona",
        "equipos": equipos,
        "compute_backend": compute_backend,
        "gpu_available": gpu_available,
    }


@app.post("/api/simulate")
def simulate_endpoint(req: SimulateRequest) -> dict[str, Any]:
    cache = CacheManager()
    ps_client = PlayerStatsClient(cache=cache)

    # Resolve manual exclusions and recoveries sent as {equipo_id, jugador_id} or plain strings
    def _split_team_overrides(items: list[ManualExclusion | str]) -> tuple[list[str], list[str]]:
        b_list: list[str] = []
        r_list: list[str] = []
        id_map_b: dict[str, str] = {}
        if any(isinstance(x, ManualExclusion) for x in items):
            try:
                b_sq, _ = ps_client.fetch_team_players("Barcelona", temporada=config.DEFAULT_TEMPORADA)
                id_map_b = {p.athlete_id: p.name for p in b_sq if p.athlete_id}
            except Exception:
                id_map_b = {}
        for item in items:
            if isinstance(item, str):
                if item.strip():
                    b_list.append(item.strip())
            elif item.equipo_id == "Barcelona":
                b_list.append(id_map_b.get(item.jugador_id, item.jugador_id))
            else:
                r_list.append(item.jugador_id)
        return b_list, r_list

    barca_exclusions, rival_exclusions = _split_team_overrides(req.bajas_manuales)
    altas_barca, altas_rival = _split_team_overrides(req.altas_manuales)

    try:
        resultados = simular_partido(
            rival=req.rival_id,
            barca_es_local=req.barca_local,
            competicion=config.DEFAULT_COMPETICION,
            temporada=config.DEFAULT_TEMPORADA,
            arbitro=req.factor_arbitro,
            alineacion_barca=req.alineacion_barca,
            excluir_jugadores=barca_exclusions or None,
            event_id=req.event_id,
            competition_slug=req.competition_slug,
            n_simulaciones=req.simulaciones,
            mostrar_reporte=False,
            force_refresh=req.forzar_actualizacion,
            rival_exclusions=rival_exclusions or None,
            altas_barca=altas_barca or None,
            altas_rival=altas_rival or None,
            barca_xi_override=req.barca_xi_override or None,
            rival_xi_override=req.rival_xi_override or None,
        )
    except Exception as exc:
        logger.exception("Simulation failed")
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    _STATE["last_sim"] = resultados

    meta = resultados["meta"]
    mi = resultados.get("match_info", {})
    lu = resultados.get("lineup_summary", {})
    flat = resultados["flat_probs"]

    home = meta["home_team"]
    away = meta["away_team"]
    barca_local = bool(meta["barca_is_home"])
    rival_name = away if barca_local else home
    alineacion_estado = mi.get("alineacion_estado")

    # Resolve & validate current-kit player headshots scoped strictly to each club
    resolver = MediaResolver(cache=cache)
    barca_raw = [
        {"name": p.name, "headshot_url": getattr(p, "headshot_url", None)}
        for p in resultados["barca_players"]
    ] + [
        {"name": s["name"], "headshot_url": s.get("headshot_url")}
        for s in lu.get("starters", []) + lu.get("subs", [])
    ]
    rival_raw = [
        {"name": p.name, "headshot_url": getattr(p, "headshot_url", None)}
        for p in resultados.get("rival_players", [])
    ] + [
        {"name": s["name"], "headshot_url": s.get("headshot_url")}
        for s in lu.get("rival_starters", []) + lu.get("rival_subs", [])
    ]
    barca_headshots = resolver.resolve_player_headshots(barca_raw, team_name="Barcelona")
    rival_headshots = resolver.resolve_player_headshots(rival_raw, team_name=rival_name)

    gk_markets_all = resultados.get("gk_markets", {}) or {}
    barca_logo = resolver.resolve_team_logo("Barcelona", mi.get("barca_logo")) or ""
    rival_logo = resolver.resolve_team_logo(rival_name, mi.get("rival_logo")) or ""

    # Build Barcelona Team payload
    barca_map = {
        p.name: _player_contract_payload(p, alineacion_estado, barca_headshots)
        for p in resultados["barca_players"]
    }
    barca_starter_names = [s["name"] for s in lu.get("starters", [])]
    barca_sub_names = [s["name"] for s in lu.get("subs", [])]
    barca_all_names = barca_starter_names + barca_sub_names
    barca_titulares = _sort_starters_gk_to_fwd([
        _player_contract_payload(
            next(p for p in resultados["barca_players"] if p.name == s["name"]),
            alineacion_estado,
            barca_headshots,
            tactical_slot=s,
            short_name=format_short_name(s["name"], barca_all_names),
        )
        if any(p.name == s["name"] for p in resultados["barca_players"])
        else _gk_contract_payload(
            s,
            alineacion_estado,
            barca_headshots,
            tactical_slot=s,
            short_name=format_short_name(s["name"], barca_all_names),
            gk_markets=gk_markets_all.get("barca"),
        )
        for s in lu.get("starters", [])
    ])
    barca_map = {
        p.name: _player_contract_payload(
            p,
            alineacion_estado,
            barca_headshots,
            short_name=format_short_name(p.name, barca_all_names),
        )
        for p in resultados["barca_players"]
    }
    barca_suplentes = [
        barca_map[s["name"]]
        for s in lu.get("subs", [])
        if s["name"] in barca_map
    ]
    barca_bajas = [
        {
            "id": b.get("nombre") or b.get("name", ""),
            "nombre": b.get("nombre") or b.get("name", ""),
            "estado": b.get("estado", "lesionado"),
            "motivo": b.get("motivo", "Baja"),
            "fuente": b.get("fuente", "FútbolFantasy"),
        }
        for b in lu.get("bajas_detectadas", [])
    ]

    # Build Rival Team payload
    rival_starter_names = [s["name"] for s in lu.get("rival_starters", [])]
    rival_sub_names = [s["name"] for s in lu.get("rival_subs", [])]
    rival_all_names = rival_starter_names + rival_sub_names
    rival_players_by_name = {p.name: p for p in resultados.get("rival_players", [])}
    rival_titulares = _sort_starters_gk_to_fwd([
        _player_contract_payload(
            rival_players_by_name[s["name"]],
            alineacion_estado,
            rival_headshots,
            tactical_slot=s,
            short_name=format_short_name(s["name"], rival_all_names),
        )
        if s["name"] in rival_players_by_name
        else _gk_contract_payload(
            s,
            alineacion_estado,
            rival_headshots,
            tactical_slot=s,
            short_name=format_short_name(s["name"], rival_all_names),
            gk_markets=gk_markets_all.get("rival"),
        )
        for s in lu.get("rival_starters", [])
    ])
    rival_map = {
        p.name: _player_contract_payload(
            p,
            alineacion_estado,
            rival_headshots,
            short_name=format_short_name(p.name, rival_all_names),
        )
        for p in resultados.get("rival_players", [])
    }
    rival_suplentes = [
        rival_map[s["name"]]
        for s in lu.get("rival_subs", [])
        if s["name"] in rival_map
    ]
    rival_bajas = [
        {
            "id": b.get("nombre") or b.get("name", ""),
            "nombre": b.get("nombre") or b.get("name", ""),
            "estado": b.get("estado", "lesionado"),
            "motivo": b.get("motivo", "Baja"),
            "fuente": b.get("fuente", "FútbolFantasy"),
        }
        for b in lu.get("rival_bajas_detectadas", [])
    ]

    def _build_plantilla(
        raw_squad: list[dict[str, Any]],
        titulares_list: list[dict[str, Any]],
        suplentes_list: list[dict[str, Any]],
        bajas_list: list[dict[str, Any]],
        headshots_map: dict[str, str | None],
        all_names: list[str],
    ) -> list[dict[str, Any]]:
        by_name: dict[str, dict[str, Any]] = {}
        for p in titulares_list + suplentes_list:
            by_name[p["nombre"]] = p
        baja_names = {b["nombre"].lower() for b in bajas_list if b.get("nombre")}
        for raw in raw_squad:
            nm = raw["name"]
            if nm in by_name or nm.lower() in baja_names:
                continue
            sn = format_short_name(nm, all_names + [r["name"] for r in raw_squad])
            pid = str(raw.get("athlete_id") or nm)
            pos = _normalize_pos(raw.get("position", "M"))
            hs = headshots_map.get(nm, raw.get("headshot_url") or None)
            by_name[nm] = {
                "id": pid,
                "nombre": nm,
                "nombre_corto": sn,
                "short_name": sn,
                "jersey": str(raw.get("jersey", "") or ""),
                "posicion": pos,
                "headshot_url": hs,
                "minutos": 0.0,
                "alineacion_estado": alineacion_estado,
                "mercados": {},
            }
        return list(by_name.values())

    barca_plantilla = _build_plantilla(
        lu.get("barca_squad_raw", []),
        barca_titulares,
        barca_suplentes,
        barca_bajas,
        barca_headshots,
        barca_all_names,
    )
    rival_plantilla = _build_plantilla(
        lu.get("rival_squad_raw", []),
        rival_titulares,
        rival_suplentes,
        rival_bajas,
        rival_headshots,
        rival_all_names,
    )

    res_1x2 = resultados["result_markets"][:3]
    p_home_01 = res_1x2[0].probability
    p_draw_01 = res_1x2[1].probability
    p_away_01 = res_1x2[2].probability

    barca_xg = meta["expected_goals_home"] if barca_local else meta["expected_goals_away"]
    rival_xg = meta["expected_goals_away"] if barca_local else meta["expected_goals_home"]
    tot_xg = barca_xg + rival_xg

    barca_corners = meta["expected_corners_home"] if barca_local else meta["expected_corners_away"]
    rival_corners = meta["expected_corners_away"] if barca_local else meta["expected_corners_home"]
    tot_corners = barca_corners + rival_corners

    barca_sot = meta["expected_sot_home"] if barca_local else meta["expected_sot_away"]
    rival_sot = meta["expected_sot_away"] if barca_local else meta["expected_sot_home"]
    tot_sot = barca_sot + rival_sot
    barca_shots = meta["expected_shots_home"] if barca_local else meta["expected_shots_away"]
    rival_shots = meta["expected_shots_away"] if barca_local else meta["expected_shots_home"]
    tot_shots = barca_shots + rival_shots
    barca_cards = meta["expected_cards_home"] if barca_local else meta["expected_cards_away"]
    rival_cards = meta["expected_cards_away"] if barca_local else meta["expected_cards_home"]
    tot_cards = barca_cards + rival_cards

    barca_win_key = f"1 ({home})" if barca_local else f"2 ({away})"
    rival_win_key = f"2 ({away})" if barca_local else f"1 ({home})"
    dc_barca_key = "1X" if barca_local else "X2"
    dnb_barca_key = f"DNB {home}" if barca_local else f"DNB {away}"
    ht_barca_win_key = f"1T 1 ({home})" if barca_local else f"1T 2 ({away})"
    barca_corners_win_key = f"Ganador Corners 1 ({home})" if barca_local else f"Ganador Corners 2 ({away})"
    rival_corners_win_key = f"Ganador Corners 2 ({away})" if barca_local else f"Ganador Corners 1 ({home})"

    estadisticas = {
        "Goles y Partido": [
            _gauge_metric(barca_win_key, "Victoria Barça", flat, barca_xg),
            _gauge_metric("X (Empate)", "Empate", flat),
            _gauge_metric(rival_win_key, f"Victoria {rival_name}", flat, rival_xg),
            _gauge_metric(dc_barca_key, f"Doble Oportunidad {dc_barca_key}", flat),
            _gauge_metric(dnb_barca_key, "DNB Barça (Sin Empate)", flat),
            _gauge_metric("Total Over 0.5", "+0.5 Goles Totales", flat, tot_xg),
            _gauge_metric("Total Over 1.5", "+1.5 Goles Totales", flat, tot_xg),
            _gauge_metric("Total Over 2.5", "+2.5 Goles Totales", flat, tot_xg),
            _gauge_metric("Total Under 2.5", "-2.5 Goles Totales", flat, tot_xg),
            _gauge_metric("Total Over 3.5", "+3.5 Goles Totales", flat, tot_xg),
            _gauge_metric("Total Under 3.5", "-3.5 Goles Totales", flat, tot_xg),
            _gauge_metric("BTTS Si", "Ambos Marcan (BTTS)", flat),
            _gauge_metric("Barcelona Over 1.5", "Barça +1.5 Goles", flat, barca_xg),
            _gauge_metric("Barcelona Over 2.5", "Barça +2.5 Goles", flat, barca_xg),
            _gauge_metric(f"{rival_name} Over 0.5", f"{rival_name} +0.5 Goles", flat, rival_xg),
            _gauge_metric("Barcelona Porteria a Cero", "Barça Portería a Cero", flat),
            _gauge_metric("Barcelona Gana a Cero", "Barça Gana a Cero", flat),
            _gauge_metric("Barcelona Marca Ambas Mitades", "Barça Marca Ambas Mitades", flat),
            _gauge_metric(ht_barca_win_key, "1ª Mitad Victoria Barça", flat),
            _gauge_metric("1T Over 0.5", "1a Mitad +0.5 Goles", flat),
            _gauge_metric("1T Over 1.5", "1a Mitad +1.5 Goles", flat),
            _gauge_metric("1T BTTS Si", "1ª Mitad Ambos Marcan", flat),
            _gauge_metric("2T Over 0.5", "2ª Mitad +0.5 Goles", flat),
            _gauge_metric("2T Over 1.5", "2ª Mitad +1.5 Goles", flat),
            _gauge_metric("Mas goles en 2T", "Más Goles en 2ª Mitad", flat),
            _gauge_metric("Barcelona AH -1.5", "Handicap Barça -1.5", flat),
            _gauge_metric("Barcelona AH -0.5", "Handicap Barça -0.5", flat),
        ],
        "Córners": [
            _gauge_metric("Corners Over 7.5", "+7.5 Córners Totales", flat, tot_corners),
            _gauge_metric("Corners Over 8.5", "+8.5 Córners Totales", flat, tot_corners),
            _gauge_metric("Corners Under 8.5", "-8.5 Córners Totales", flat, tot_corners),
            _gauge_metric("Corners Over 9.5", "+9.5 Córners Totales", flat, tot_corners),
            _gauge_metric("Corners Under 9.5", "-9.5 Córners Totales", flat, tot_corners),
            _gauge_metric("Corners Over 10.5", "+10.5 Córners Totales", flat, tot_corners),
            _gauge_metric("Corners Under 10.5", "-10.5 Córners Totales", flat, tot_corners),
            _gauge_metric("Barcelona Corners Over 3.5", "Barça +3.5 Córners", flat, barca_corners),
            _gauge_metric("Barcelona Corners Over 4.5", "Barça +4.5 Córners", flat, barca_corners),
            _gauge_metric("Barcelona Corners Over 5.5", "Barça +5.5 Córners", flat, barca_corners),
            _gauge_metric("Barcelona Corners Over 6.5", "Barça +6.5 Córners", flat, barca_corners),
            _gauge_metric("Barcelona Corners Over 7.5", "Barça +7.5 Córners", flat, barca_corners),
            _gauge_metric("Barcelona Corners Under 5.5", "Barça -5.5 Córners", flat, barca_corners),
            _gauge_metric(f"{rival_name} Corners Over 2.5", f"{rival_name} +2.5 Córners", flat, rival_corners),
            _gauge_metric(f"{rival_name} Corners Over 3.5", f"{rival_name} +3.5 Córners", flat, rival_corners),
            _gauge_metric(f"{rival_name} Corners Over 4.5", f"{rival_name} +4.5 Córners", flat, rival_corners),
            _gauge_metric(f"{rival_name} Corners Under 4.5", f"{rival_name} -4.5 Córners", flat, rival_corners),
            _gauge_metric("1T Corners Over 3.5", "1ª Mitad +3.5 Córners", flat),
            _gauge_metric("1T Corners Over 4.5", "1ª Mitad +4.5 Córners", flat),
            _gauge_metric("1T Barcelona Corners Over 2.5", "1ª Mitad Barça +2.5 Córners", flat),
            _gauge_metric(barca_corners_win_key, "Barça Más Córners", flat),
            _gauge_metric(rival_corners_win_key, f"{rival_name} Más Córners", flat),
            _gauge_metric("Barcelona Corners AH -1.5", "Barça Córners -1.5", flat),
            _gauge_metric("Barcelona Corners AH -2.5", "Barça Córners -2.5", flat),
        ],
        "Tiros y Tarjetas": [
            _gauge_metric("Penalti en el Partido", "Habrá Penalti (+0.5)", flat),
            _gauge_metric("Penalti a Favor Barcelona", "Penalti a Favor Barça", flat),
            _gauge_metric(f"Penalti a Favor {rival_name}", f"Penalti a Favor {rival_name}", flat),
            _gauge_metric("Tarjeta Roja en el Partido", "Habrá Tarjeta Roja (+0.5)", flat),
            _gauge_metric("Tarjeta Roja Barcelona", "Tarjeta Roja Barça", flat),
            _gauge_metric(f"Tarjeta Roja {rival_name}", f"Tarjeta Roja {rival_name}", flat),
            _gauge_metric("Tarjetas Totales Over 3.5", "+3.5 Tarjetas Totales", flat, tot_cards),
            _gauge_metric("Tarjetas Totales Over 4.5", "+4.5 Tarjetas Totales", flat, tot_cards),
            _gauge_metric("Tarjetas Totales Under 4.5", "-4.5 Tarjetas Totales", flat, tot_cards),
            _gauge_metric("Tarjetas Totales Over 5.5", "+5.5 Tarjetas Totales", flat, tot_cards),
            _gauge_metric("Barcelona Tarjetas Over 1.5", "Barça +1.5 Tarjetas", flat, barca_cards),
            _gauge_metric("Barcelona Tarjetas Under 1.5", "Barça -1.5 Tarjetas", flat, barca_cards),
            _gauge_metric(f"{rival_name} Tarjetas Over 2.5", f"{rival_name} +2.5 Tarjetas", flat, rival_cards),
            _gauge_metric(f"{rival_name} Tarjetas Under 2.5", f"{rival_name} -2.5 Tarjetas", flat, rival_cards),
            _gauge_metric("Ambos Equipos +1.5 Tarjetas", "Ambos +1.5 Tarjetas", flat),
            _gauge_metric("Barcelona Mas Tarjetas", "Barça Más Tarjetas", flat, barca_cards),
            _gauge_metric(f"{rival_name} Mas Tarjetas", f"{rival_name} Más Tarjetas", flat, rival_cards),
            _gauge_metric("Tiros Totales Over 22.5", "+22.5 Tiros Totales", flat, tot_shots),
            _gauge_metric("Tiros Totales Over 24.5", "+24.5 Tiros Totales", flat, tot_shots),
            _gauge_metric("Tiros Totales Over 26.5", "+26.5 Tiros Totales", flat, tot_shots),
            _gauge_metric("Barcelona Tiros Over 13.5", "Barça +13.5 Tiros", flat, barca_shots),
            _gauge_metric("Barcelona Tiros Over 15.5", "Barça +15.5 Tiros", flat, barca_shots),
            _gauge_metric(f"{rival_name} Tiros Over 7.5", f"{rival_name} +7.5 Tiros", flat, rival_shots),
            _gauge_metric(f"{rival_name} Tiros Over 9.5", f"{rival_name} +9.5 Tiros", flat, rival_shots),
            _gauge_metric("Tiros a Puerta Totales Over 7.5", "+7.5 Tiros a Puerta Totales", flat, tot_sot),
            _gauge_metric("Tiros a Puerta Totales Over 8.5", "+8.5 Tiros a Puerta Totales", flat, tot_sot),
            _gauge_metric("Tiros a Puerta Totales Over 9.5", "+9.5 Tiros a Puerta Totales", flat, tot_sot),
            _gauge_metric("Barcelona Tiros a Puerta Over 4.5", "Barça +4.5 Tiros a Puerta", flat, barca_sot),
            _gauge_metric("Barcelona Tiros a Puerta Over 5.5", "Barça +5.5 Tiros a Puerta", flat, barca_sot),
            _gauge_metric("Barcelona Tiros a Puerta Over 6.5", "Barça +6.5 Tiros a Puerta", flat, barca_sot),
            _gauge_metric(f"{rival_name} Tiros a Puerta Over 2.5", f"{rival_name} +2.5 Tiros a Puerta", flat, rival_sot),
            _gauge_metric(f"{rival_name} Tiros a Puerta Over 3.5", f"{rival_name} +3.5 Tiros a Puerta", flat, rival_sot),
            _gauge_metric(f"{rival_name} Tiros a Puerta Over 4.5", f"{rival_name} +4.5 Tiros a Puerta", flat, rival_sot),
            _gauge_metric("Barcelona Mas Tiros a Puerta", "Barça Más Tiros a Puerta", flat),
            *_central_foul_metrics(resultados.get("fouls", []), rival_name),
        ],
        "Faltas": _build_fouls_tab_metrics(resultados.get("fouls", []), rival_name),
        "Marcadores Exactos": [
            _metric(f"Marcador {m.market}", m.probability, m.fair_odds)
            for m in resultados["exact_scores"]
        ],
    }

    ds = resultados["data_sources"]
    fuentes = [
        f"Equipo: {ds['equipo']}",
        f"Jugadores Barça: {ds['jugadores_barca']}",
        f"Jugadores Rival: {ds['jugadores_rival']}",
    ]
    if ds.get("rival_dataset"):
        fuentes.append(f"Dataset Rival: {ds['rival_dataset']}")

    arbitro_obj = mi.get("arbitro") or {}
    arbitro_estado = arbitro_obj.get("estado", mi.get("arbitro_estado", "sin_confirmar"))
    arbitro_nombre = arbitro_obj.get("nombre") or (
        mi.get("arbitro_nombre")
        if arbitro_estado == "confirmado" and mi.get("arbitro_nombre")
        else "Árbitro sin confirmar"
    )
    arbitro_fuente = arbitro_obj.get("fuente_designacion", mi.get("arbitro_fuente", "none"))

    alineacion_fuente = mi.get("alineacion_fuente", "ESPN")
    if arbitro_estado == "confirmado":
        fuentes.append(
            f"Árbitro ({arbitro_fuente} / {arbitro_obj.get('fuente_estadisticas', 'N/A')}): "
            f"{arbitro_nombre} (factor {arbitro_obj.get('factor_tarjetas', 1.0)}x)"
        )
    fuentes.append(f"Alineación ({alineacion_estado}): {alineacion_fuente}")

    return {
        "event_id": mi.get("event_id"),
        "competition_name": mi.get("competicion", "LaLiga"),
        "competition_slug": mi.get("competition_slug", req.competition_slug),
        "match_status": mi.get("status", "upcoming"),
        "real_home_score": mi.get("real_home_score"),
        "real_away_score": mi.get("real_away_score"),
        "match_date": mi.get("fecha"),
        "arbitro_estado": arbitro_estado,
        "arbitro_nombre": arbitro_nombre,
        "arbitro_fuente": arbitro_fuente,
        "arbitro": arbitro_obj,
        "alineacion_fuente": alineacion_fuente,
        "match_info": {
            "event_id": mi.get("event_id"),
            "competicion": mi.get("competicion", "LaLiga"),
            "status": mi.get("status", "upcoming"),
            "arbitro": arbitro_obj,
        },
        "arbitro_media_tarjetas": None,
        "barca": {
            "id": "Barcelona",
            "nombre": "Barcelona",
            "logo_url": barca_logo,
            "formacion": _validated_formation_for_starters(barca_titulares, mi.get("barca_formacion", "4-3-3")),
            "alineacion_estado": alineacion_estado,
            "titulares": barca_titulares,
            "suplentes": barca_suplentes,
            "bajas": barca_bajas,
            "plantilla": barca_plantilla,
        },
        "rival": {
            "id": rival_name,
            "nombre": rival_name,
            "logo_url": rival_logo,
            "formacion": _validated_formation_for_starters(rival_titulares, mi.get("rival_formacion", "4-4-2")),
            "alineacion_estado": alineacion_estado,
            "titulares": rival_titulares,
            "suplentes": rival_suplentes,
            "bajas": rival_bajas,
            "plantilla": rival_plantilla,
        },
        "barca_local": barca_local,
        "barca_logo": barca_logo,
        "rival_logo": rival_logo,
        "alineacion_estado": alineacion_estado,
        "factor_arbitro": mi.get("factor_arbitro_usado", 1.0),
        "xg": {
            "local": round(meta["expected_goals_home"], 2),
            "visitante": round(meta["expected_goals_away"], 2),
        },
        "probabilidades": {
            "local": _pct(p_home_01),
            "empate": _pct(p_draw_01),
            "visitante": _pct(p_away_01),
        },
        "simulaciones": meta["n_simulations"],
        "tiempo_ejecucion": round(meta["elapsed_seconds"], 3),
        "compute_backend": mi.get("compute_backend", "CPU (NumPy)"),
        "xi_impact": mi.get(
            "xi_impact",
            {
                "barca": {"attack_pct": 0.0, "defense_pct": 0.0, "shots_pct": 0.0, "cards_pct": 0.0},
                "rival": {"attack_pct": 0.0, "defense_pct": 0.0, "shots_pct": 0.0, "cards_pct": 0.0},
            },
        ),
        "fuentes": fuentes,
        "estadisticas": estadisticas,
        "backtest": _get_cached_backtest_metrics(cache),
    }


@app.post("/api/ev")
def ev_endpoint(req: EVRequest) -> dict[str, Any]:
    flat = req.flat_probs
    if flat is None:
        last = _STATE.get("last_sim")
        if last is None:
            raise HTTPException(
                status_code=400,
                detail="No hay simulacion previa ni flat_probs en la peticion.",
            )
        flat = last["flat_probs"]

    try:
        evals = evaluar_cuotas({"flat_probs": flat}, req.cuotas)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "results": [
            {
                "market": e.market,
                "model_prob": round(e.model_prob, 4),
                "fair_odds": round(e.fair_odds, 2) if e.fair_odds else None,
                "bookie_odds": round(e.bookie_odds, 2),
                "edge_pct": round(e.edge_pct, 2),
                "ev_pct": round(e.ev_pct, 2),
                "is_value": e.is_value,
            }
            for e in evals
        ]
    }


@app.post("/api/backtest")
def backtest_endpoint(req: BacktestRequest) -> dict[str, Any]:
    fd = FootballDataClient(cache=CacheManager())
    df, _ = fd.fetch_seasons(
        [config.PREVIOUS_TEMPORADA, config.DEFAULT_TEMPORADA],
        competicion=config.DEFAULT_COMPETICION,
    )
    summary = run_barca_backtest(
        df,
        temporada=None,
        last_n=req.n_partidos,
        n_simulations=25_000,
    )
    return {
        "n_matches": summary.n_matches,
        "mean_brier_1x2": round(summary.mean_brier_1x2, 4),
        "mean_log_loss_1x2": round(summary.mean_log_loss_1x2, 4),
        "mean_brier_over_2_5": round(summary.mean_brier_over_2_5, 4),
        "mean_brier_btts": round(summary.mean_brier_btts, 4),
        "mean_goal_bias": round(summary.mean_goal_bias, 4),
        "mean_barca_goal_bias": round(summary.mean_barca_goal_bias, 4),
        "matches": [
            {
                "date": m.date,
                "home_team": m.home_team,
                "away_team": m.away_team,
                "actual_score": m.actual_score,
                "actual_1x2": m.actual_1x2,
                "p_home": round(m.p_home, 4),
                "p_draw": round(m.p_draw, 4),
                "p_away": round(m.p_away, 4),
                "brier_1x2": round(m.brier_1x2, 4),
                "log_loss_1x2": round(m.log_loss_1x2, 4),
                "brier_over_2_5": round(m.brier_over_2_5, 4),
                "brier_btts": round(m.brier_btts, 4),
                "goal_bias": round(m.goal_bias, 2),
            }
            for m in summary.matches
        ],
    }
