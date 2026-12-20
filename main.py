"""Main entry point: Python API (`simular_partido`) and CLI for the FC Barcelona Match Simulator."""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path
from typing import Any

import config
from src.analytics.backtest import run_barca_backtest
from src.analytics.ev_calculator import evaluar_cuotas
from src.analytics.markets import compute_all_markets
from src.models.dispersion import estimate_league_dispersions
from src.models.team_strength import estimate_match_expectations
from src.reporting.console_report import (
    export_json_report,
    export_markdown_report,
    print_backtest_report,
    print_simulation_report,
)
from src.scrapers.cache_manager import CacheManager
from src.scrapers.football_data import (
    FootballDataClient,
    describe_team_source,
    normalize_team_name,
)
from src.scrapers.match_context import MatchContextClient
from src.scrapers.player_stats import (
    PlayerStatsClient,
    describe_player_source,
)
from src.scrapers.referee_stats import RefereeStatsClient
from src.simulation.monte_carlo import simulate_match_vectorized
from src.simulation.player_sim import simulate_team_players_vectorized

logger = logging.getLogger(__name__)


def _resolve_referee_factor(arbitro: str | float | None) -> float:
    """Resolve referee card multiplier (1.0 neutral if unknown or None)."""
    if arbitro is None:
        return 1.0
    if isinstance(arbitro, (int, float)):
        return max(0.5, min(2.0, float(arbitro)))
    try:
        return max(0.5, min(2.0, float(arbitro)))
    except ValueError:
        logger.info("Referee '%s' provided without explicit card rate; using neutral 1.0 factor.", arbitro)
        return 1.0


def simular_partido(
    rival: str,
    barca_es_local: bool = False,
    competicion: str = config.DEFAULT_COMPETICION,
    temporada: str = config.DEFAULT_TEMPORADA,
    arbitro: str | float | None = None,
    alineacion_barca: list[str] | str | None = None,
    excluir_jugadores: list[str] | str | None = None,
    event_id: str | None = None,
    competition_slug: str = "esp.1",
    n_simulaciones: int = config.DEFAULT_N_SIMULACIONES,
    seed: int | None = config.DEFAULT_SEED,
    cuotas_casa: dict[str, float] | None = None,
    mostrar_reporte: bool = True,
    export_md: str | Path | None = None,
    export_json: str | Path | None = None,
    force_refresh: bool = False,
    cache_dir: str | Path | None = None,
    rival_exclusions: list[str] | None = None,
    altas_barca: list[str] | None = None,
    altas_rival: list[str] | None = None,
    barca_xi_override: list[dict[str, Any]] | None = None,
    rival_xi_override: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Simulate a match for FC Barcelona and return all computed markets and metadata."""
    cache = CacheManager(cache_dir=cache_dir)
    fd_client = FootballDataClient(cache=cache)
    ps_client = PlayerStatsClient(cache=cache)

    seasons_to_load = [config.PREVIOUS_TEMPORADA, temporada] if temporada != config.PREVIOUS_TEMPORADA else [temporada]
    matches_df, fd_status = fd_client.fetch_seasons(
        temporadas=seasons_to_load,
        competicion=competicion,
        force_refresh=force_refresh,
    )

    rival_canon = normalize_team_name(rival)
    home_team = "Barcelona" if barca_es_local else rival_canon
    away_team = rival_canon if barca_es_local else "Barcelona"

    # Fetch player stats for Barcelona and rival
    barca_players, barca_src = ps_client.fetch_team_players(
        "Barcelona", temporada=temporada, force_refresh=force_refresh, competition_slug=competition_slug
    )
    try:
        rival_players, rival_src = ps_client.fetch_team_players(
            rival_canon, temporada=temporada, force_refresh=force_refresh, competition_slug=competition_slug
        )
    except Exception as exc:
        logger.warning("Could not load player stats for %s: %s", rival_canon, exc)
        rival_players, rival_src = [], "unavailable"

    # Fetch real-world match context (event, referee, injuries, confirmed/probable XI for BOTH teams)
    ctx_client = MatchContextClient(cache=cache, player_client=ps_client)
    match_ctx = ctx_client.fetch_match_context(
        rival=rival_canon,
        barca_es_local=barca_es_local,
        barca_squad=barca_players,
        rival_squad=rival_players,
        excluir_jugadores=excluir_jugadores,
        alineacion_barca=alineacion_barca,
        event_id=event_id,
        competition_slug=competition_slug,
        force_refresh=force_refresh,
        rival_exclusions=rival_exclusions,
        altas_barca=altas_barca,
        altas_rival=altas_rival,
        barca_xi_override=barca_xi_override,
        rival_xi_override=rival_xi_override,
    )

    # Ensure rival has historical match data (SP1 -> European domestic league -> ESPN schedule fallback)
    rival_dataset_note: str | None = None
    has_rival_in_sp1 = (matches_df["HomeTeam"] == rival_canon).any() or (matches_df["AwayTeam"] == rival_canon).any()
    if not has_rival_in_sp1:
        import pandas as pd

        dom_df, dom_src = fd_client.find_rival_domestic_matches(
            rival_canon, seasons_to_load, force_refresh=force_refresh
        )
        if dom_df is not None:
            rival_only = dom_df[(dom_df["HomeTeam"] == rival_canon) | (dom_df["AwayTeam"] == rival_canon)]
            matches_df = pd.concat([matches_df, rival_only], ignore_index=True)
            rival_dataset_note = f"{rival_canon}: {dom_src}"
        elif match_ctx.rival_lineup.team_id:
            espn_df = ctx_client.fetch_espn_team_matches_df(
                match_ctx.rival_lineup.team_id,
                rival_canon,
                competition_slug=competition_slug,
            )
            if not espn_df.empty:
                matches_df = pd.concat([matches_df, espn_df], ignore_index=True)
                rival_dataset_note = f"{rival_canon}: ESPN schedule ({competition_slug}, {len(espn_df)} partidos)"
            else:
                rival_dataset_note = f"{rival_canon}: prior bayesiano de liga (sin historial)"
        else:
            rival_dataset_note = f"{rival_canon}: prior bayesiano de liga (sin historial)"

    # Out-of-sample pre-match cutoff when simulating an already-played match
    ref_date = None
    if match_ctx.match_status == "played" and match_ctx.fecha:
        import pandas as pd

        parsed_dt = pd.to_datetime(match_ctx.fecha, errors="coerce")
        if not pd.isna(parsed_dt):
            ref_date = parsed_dt.tz_localize(None) if parsed_dt.tzinfo else parsed_dt

    ref_client = RefereeStatsClient(cache=cache)
    referee_profile = ref_client.get_referee_profile(
        arbitro_estado=match_ctx.arbitro_estado,
        arbitro_nombre=match_ctx.arbitro_nombre,
        arbitro_fuente=match_ctx.arbitro_fuente,
        competition_slug=competition_slug,
        matches_df=matches_df,
        force_refresh=force_refresh,
    )

    referee_factor = (
        referee_profile.factor_tarjetas
        if arbitro is None
        else _resolve_referee_factor(arbitro)
    )
    referee_fouls_factor = referee_profile.factor_faltas if arbitro is None else 1.0

    expectations = estimate_match_expectations(
        matches_df=matches_df,
        home_team=home_team,
        away_team=away_team,
        current_season=temporada,
        ref_date=ref_date,
        referee_factor=referee_factor,
        referee_fouls_factor=referee_fouls_factor,
    )
    from dataclasses import replace as _dc_replace
    from src.models.team_strength import compute_xi_impact

    barca_xi = compute_xi_impact(
        match_ctx.barca_lineup.starters,
        barca_players,
        match_ctx.barca_lineup.tactical_slots,
    )
    rival_xi = compute_xi_impact(
        match_ctx.rival_lineup.starters,
        rival_players,
        match_ctx.rival_lineup.tactical_slots,
    )
    home_xi = barca_xi if barca_es_local else rival_xi
    away_xi = rival_xi if barca_es_local else barca_xi
    adj_cards_h = expectations.cards_home * home_xi.cards_factor
    adj_cards_a = expectations.cards_away * away_xi.cards_factor
    adj_lam_h = expectations.lambda_home * home_xi.attack_factor * away_xi.defense_factor
    adj_lam_a = expectations.lambda_away * away_xi.attack_factor * home_xi.defense_factor

    sample_w = min(1.0, float(referee_profile.partidos_muestra) / 20.0) if referee_profile.partidos_muestra > 0 else 0.0
    ref_red_raw = referee_profile.rojas_por_partido if referee_profile.rojas_por_partido is not None else 0.22
    tot_red_exp = max(0.12, min(0.45, (sample_w * ref_red_raw + (1.0 - sample_w) * 0.22) * referee_factor))
    card_denom = max(1e-6, adj_cards_h + adj_cards_a)
    red_h_exp = tot_red_exp * (adj_cards_h / card_denom)
    red_a_exp = tot_red_exp * (adj_cards_a / card_denom)

    ref_pen_raw = referee_profile.penaltis_por_partido if referee_profile.penaltis_por_partido is not None else 0.28
    tot_pen_exp = max(0.14, min(0.55, sample_w * ref_pen_raw + (1.0 - sample_w) * 0.28))
    lh_pow = max(0.2, adj_lam_h) ** 0.85
    la_pow = max(0.2, adj_lam_a) ** 0.85
    pen_denom = lh_pow + la_pow
    pen_h_exp = tot_pen_exp * (lh_pow / pen_denom)
    pen_a_exp = tot_pen_exp * (la_pow / pen_denom)

    expectations = _dc_replace(
        expectations,
        lambda_home=adj_lam_h,
        lambda_away=adj_lam_a,
        lambda_ht_home=expectations.lambda_ht_home * home_xi.attack_factor * away_xi.defense_factor,
        lambda_ht_away=expectations.lambda_ht_away * away_xi.attack_factor * home_xi.defense_factor,
        lambda_2h_home=expectations.lambda_2h_home * home_xi.attack_factor * away_xi.defense_factor,
        lambda_2h_away=expectations.lambda_2h_away * away_xi.attack_factor * home_xi.defense_factor,
        corners_home=expectations.corners_home * home_xi.attack_factor,
        corners_away=expectations.corners_away * away_xi.attack_factor,
        shots_home=expectations.shots_home * home_xi.shots_factor * away_xi.defense_factor,
        shots_away=expectations.shots_away * away_xi.shots_factor * home_xi.defense_factor,
        sot_home=expectations.sot_home * home_xi.shots_factor * away_xi.defense_factor,
        sot_away=expectations.sot_away * away_xi.shots_factor * home_xi.defense_factor,
        cards_home=adj_cards_h,
        cards_away=adj_cards_a,
        red_cards_home=red_h_exp,
        red_cards_away=red_a_exp,
        penalties_home=pen_h_exp,
        penalties_away=pen_a_exp,
    )

    dispersions = estimate_league_dispersions(matches_df)

    # Run match simulation
    match_sim = simulate_match_vectorized(
        expectations=expectations,
        dispersions=dispersions,
        barca_is_home=barca_es_local,
        n_simulations=n_simulaciones,
        seed=seed,
    )

    # Run correlated player simulations for BOTH teams (Multinomial goals, SOT, and shots)
    barca_starters = match_ctx.barca_lineup.starters
    barca_subs = match_ctx.barca_lineup.subs
    barca_goals_sim = match_sim.goals_ft_home if barca_es_local else match_sim.goals_ft_away
    barca_sot_sim = match_sim.sot_home if barca_es_local else match_sim.sot_away
    barca_shots_sim = match_sim.shots_home if barca_es_local else match_sim.shots_away
    barca_fouls_sim = match_sim.fouls_home if barca_es_local else match_sim.fouls_away
    rival_conceded_factor = (
        expectations.away_shots_conceded_factor
        if barca_es_local
        else expectations.home_shots_conceded_factor
    )
    barca_roles = {k: str(v.get("tactical_role", "")) for k, v in (match_ctx.barca_lineup.tactical_slots or {}).items()}
    barca_players_sim = simulate_team_players_vectorized(
        team_name="Barcelona",
        team_goals_sim=barca_goals_sim,
        starters_with_mins=barca_starters,
        subs_with_mins=barca_subs,
        team_sot_sim=barca_sot_sim,
        team_shots_sim=barca_shots_sim,
        opponent_shots_conceded_factor=rival_conceded_factor,
        referee_factor=referee_factor,
        seed=seed,
        tactical_roles=barca_roles,
        team_fouls_sim=barca_fouls_sim,
    )

    rival_players_sim = None
    rival_starters = match_ctx.rival_lineup.starters
    rival_subs = match_ctx.rival_lineup.subs
    if rival_starters:
        rival_goals_sim = match_sim.goals_ft_away if barca_es_local else match_sim.goals_ft_home
        rival_sot_sim = match_sim.sot_away if barca_es_local else match_sim.sot_home
        rival_shots_sim = match_sim.shots_away if barca_es_local else match_sim.shots_home
        rival_fouls_sim = match_sim.fouls_away if barca_es_local else match_sim.fouls_home
        barca_conceded_factor = (
            expectations.home_shots_conceded_factor
            if barca_es_local
            else expectations.away_shots_conceded_factor
        )
        rival_roles = {k: str(v.get("tactical_role", "")) for k, v in (match_ctx.rival_lineup.tactical_slots or {}).items()}
        rival_players_sim = simulate_team_players_vectorized(
            team_name=rival_canon,
            team_goals_sim=rival_goals_sim,
            starters_with_mins=rival_starters,
            subs_with_mins=rival_subs,
            team_sot_sim=rival_sot_sim,
            team_shots_sim=rival_shots_sim,
            opponent_shots_conceded_factor=barca_conceded_factor,
            referee_factor=referee_factor,
            seed=(seed + 1) if seed is not None else None,
            tactical_roles=rival_roles,
            team_fouls_sim=rival_fouls_sim,
        )

    resultados = compute_all_markets(
        sim=match_sim,
        barca_players_sim=barca_players_sim,
        rival_players_sim=rival_players_sim,
    )

    data_sources = {
        "equipo": describe_team_source(matches_df, fd_status),
        "jugadores_barca": describe_player_source(barca_src, barca_players),
        "jugadores_rival": describe_player_source(rival_src, rival_players),
    }
    if rival_dataset_note:
        data_sources["rival_dataset"] = rival_dataset_note
    resultados["data_sources"] = data_sources
    resultados["match_info"] = {
        "event_id": match_ctx.event_id,
        "fecha": match_ctx.fecha,
        "competicion": match_ctx.competicion,
        "competition_slug": match_ctx.competition_slug,
        "status": match_ctx.match_status,
        "real_home_score": match_ctx.real_home_score,
        "real_away_score": match_ctx.real_away_score,
        "arbitro_estado": match_ctx.arbitro_estado,
        "arbitro_nombre": match_ctx.arbitro_nombre,
        "arbitro_fuente": match_ctx.arbitro_fuente,
        "arbitro": referee_profile.to_dict(),
        "factor_arbitro_usado": referee_factor,
        "alineacion_estado": match_ctx.alineacion_estado,
        "alineacion_fuente": match_ctx.alineacion_fuente,
        "barca_logo": match_ctx.barca_lineup.logo_url,
        "rival_logo": match_ctx.rival_lineup.logo_url,
        "barca_formacion": match_ctx.barca_lineup.formation,
        "rival_formacion": match_ctx.rival_lineup.formation,
        "xi_impact": {"barca": barca_xi.to_dict(), "rival": rival_xi.to_dict()},
        "compute_backend": match_sim.compute_backend,
    }
    barca_slots = getattr(match_ctx.barca_lineup, "tactical_slots", {}) or {}
    rival_slots = getattr(match_ctx.rival_lineup, "tactical_slots", {}) or {}
    resultados["lineup_summary"] = {
        "starters": [
            {
                "name": p.name,
                "position": p.position,
                "minutes": m,
                "jersey": p.jersey,
                "headshot_url": p.headshot_url,
                "athlete_id": p.athlete_id,
                **(barca_slots.get(p.name) or {}),
            }
            for p, m in barca_starters
        ],
        "subs": [
            {
                "name": p.name,
                "position": p.position,
                "minutes": m,
                "jersey": p.jersey,
                "headshot_url": p.headshot_url,
                "athlete_id": p.athlete_id,
            }
            for p, m in barca_subs
        ],
        "excluded": match_ctx.barca_lineup.bajas_manuales
        + [b.get("nombre") or b.get("name", "") for b in match_ctx.barca_lineup.bajas_detectadas],
        "bajas_detectadas": match_ctx.barca_lineup.bajas_detectadas,
        "bajas_manuales": match_ctx.barca_lineup.bajas_manuales,
        "rival_starters": [
            {
                "name": p.name,
                "position": p.position,
                "minutes": m,
                "jersey": p.jersey,
                "headshot_url": p.headshot_url,
                "athlete_id": p.athlete_id,
                **(rival_slots.get(p.name) or {}),
            }
            for p, m in rival_starters
        ],
        "rival_subs": [
            {
                "name": p.name,
                "position": p.position,
                "minutes": m,
                "jersey": p.jersey,
                "headshot_url": p.headshot_url,
                "athlete_id": p.athlete_id,
            }
            for p, m in rival_subs
        ],
        "rival_bajas_detectadas": match_ctx.rival_lineup.bajas_detectadas,
        "barca_squad_raw": [
            {
                "name": p.name,
                "position": p.position,
                "minutes": round(float(p.minutes), 1),
                "jersey": p.jersey,
                "headshot_url": p.headshot_url,
                "athlete_id": p.athlete_id,
            }
            for p in barca_players
        ],
        "rival_squad_raw": [
            {
                "name": p.name,
                "position": p.position,
                "minutes": round(float(p.minutes), 1),
                "jersey": p.jersey,
                "headshot_url": p.headshot_url,
                "athlete_id": p.athlete_id,
            }
            for p in rival_players
        ],
    }

    ev_results = evaluar_cuotas(resultados, cuotas_casa) if cuotas_casa else None
    if ev_results is not None:
        resultados["ev_evaluations"] = ev_results

    if mostrar_reporte:
        print_simulation_report(resultados, data_sources=data_sources, ev_results=ev_results)

    if export_md:
        export_markdown_report(resultados, export_md, data_sources=data_sources)
    if export_json:
        export_json_report(resultados, export_json)

    return resultados


def _build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Simulador Predictivo de Partidos del FC Barcelona (Monte Carlo)"
    )
    parser.add_argument("--rival", type=str, default="Deportivo La Coruna", help="Nombre del equipo rival")
    venue = parser.add_mutually_exclusive_group()
    venue.add_argument("--local", action="store_true", help="El FC Barcelona juega como local")
    venue.add_argument("--visitante", action="store_true", help="El FC Barcelona juega como visitante")
    parser.add_argument("--competicion", type=str, default=config.DEFAULT_COMPETICION)
    parser.add_argument("--temporada", type=str, default=config.DEFAULT_TEMPORADA)
    parser.add_argument("--arbitro", type=str, default=None, help="Nombre o multiplicador numerico del arbitro")
    parser.add_argument("--excluir", "--bajas", dest="excluir", type=str, default=None, help="Jugadores del Barca a excluir separados por coma")
    parser.add_argument("--alineacion", type=str, default=None, help="Titulares del Barca separados por coma")
    parser.add_argument("--n-sim", type=int, default=config.DEFAULT_N_SIMULACIONES, help="Numero de simulaciones")
    parser.add_argument("--seed", type=int, default=config.DEFAULT_SEED, help="Semilla aleatoria")
    parser.add_argument("--backtest", type=int, default=0, help="Ejecutar backtest en ultimos N partidos del Barca")
    parser.add_argument("--export-md", type=str, default=None, help="Ruta para exportar reporte Markdown")
    parser.add_argument("--export-json", type=str, default=None, help="Ruta para exportar reporte JSON")
    parser.add_argument("--cuotas", type=str, default=None, help="JSON con cuotas de casa para evaluar EV")
    parser.add_argument("--refresh", action="store_true", help="Forzar descarga ignorando cache fresco")
    return parser


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    parser = _build_cli_parser()
    args = parser.parse_args()

    if args.backtest > 0:
        fd = FootballDataClient()
        df, _ = fd.fetch_seasons([config.PREVIOUS_TEMPORADA, args.temporada], competicion=args.competicion)
        summary = run_barca_backtest(df, temporada=None, last_n=args.backtest, seed=args.seed)
        print_backtest_report(summary)
        return

    cuotas_dict: dict[str, float] | None = None
    if args.cuotas:
        p = Path(args.cuotas)
        cuotas_dict = json.loads(p.read_text(encoding="utf-8")) if p.exists() else json.loads(args.cuotas)

    barca_es_local = True if args.local else False
    simular_partido(
        rival=args.rival,
        barca_es_local=barca_es_local,
        competicion=args.competicion,
        temporada=args.temporada,
        arbitro=args.arbitro,
        alineacion_barca=args.alineacion,
        excluir_jugadores=args.excluir,
        n_simulaciones=args.n_sim,
        seed=args.seed,
        cuotas_casa=cuotas_dict,
        mostrar_reporte=True,
        export_md=args.export_md,
        export_json=args.export_json,
        force_refresh=args.refresh,
    )


if __name__ == "__main__":
    main()
