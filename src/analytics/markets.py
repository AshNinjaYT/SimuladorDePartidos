"""Aggregates vectorized Monte Carlo arrays into probabilities, expected values, and fair odds."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

import numpy as np

from src.simulation.monte_carlo import MatchSimulationResult
from src.simulation.player_sim import PlayerSimResult, TeamPlayersSimResult


@dataclass(frozen=True)
class MarketOutcome:
    """Single market line with expected mean, probability, and fair decimal odds."""

    market: str
    probability: float
    fair_odds: float | None
    expected_mean: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PlayerMarketRow:
    """Aggregated player prop probabilities and fair odds."""

    name: str
    team: str
    position: str
    expected_minutes: float
    is_starter: bool
    xg_sim_mean: float
    anytime_scorer_prob: float
    anytime_scorer_odds: float | None
    brace_prob: float
    brace_odds: float | None
    sot_over_0_5_prob: float
    sot_over_0_5_odds: float | None
    sot_over_1_5_prob: float
    sot_over_1_5_odds: float | None
    shots_over_1_5_prob: float
    shots_over_2_5_prob: float
    shots_over_3_5_prob: float
    card_over_0_5_prob: float
    card_over_0_5_odds: float | None
    assist_over_0_5_prob: float
    assist_over_0_5_odds: float | None
    goal_or_assist_prob: float = 0.0
    goal_or_assist_odds: float | None = None
    foul_over_0_5_prob: float = 0.0
    foul_over_0_5_odds: float | None = None
    foul_over_1_5_prob: float = 0.0
    foul_over_1_5_odds: float | None = None
    jersey: str = ""
    headshot_url: str = ""
    athlete_id: str = ""


def _prob(mask: np.ndarray) -> float:
    val = float(np.mean(mask))
    if np.isnan(val):
        return 0.0
    return float(np.clip(val, 0.0, 1.0))


def _fair_odds(p: float) -> float | None:
    if p <= 1e-6:
        return None
    return round(1.0 / p, 3)


def _outcome(market: str, mask: np.ndarray, expected_mean: float | None = None) -> MarketOutcome:
    p = _prob(mask)
    return MarketOutcome(
        market=market,
        probability=p,
        fair_odds=_fair_odds(p),
        expected_mean=expected_mean,
    )


def _dynamic_lines(arr: np.ndarray, count: int = 3) -> list[float]:
    """Generate half-integer lines centered around the empirical mean."""
    mean_val = float(np.mean(arr))
    center = round(mean_val) - 0.5
    offsets = [i - (count // 2) for i in range(count)]
    lines = sorted({max(0.5, center + off) for off in offsets})
    return lines


def _aggregate_player(p: PlayerSimResult) -> PlayerMarketRow:
    p_any = _prob(p.goals >= 1)
    p_brace = _prob(p.goals >= 2)
    p_sot05 = _prob(p.shots_on_target >= 1)
    p_sot15 = _prob(p.shots_on_target >= 2)
    p_card = _prob(p.cards >= 1)
    p_ast = _prob(p.assists >= 1)
    p_ga = _prob((p.goals >= 1) | (p.assists >= 1))
    p_f05 = _prob(p.fouls >= 1) if getattr(p, "fouls", None) is not None else 0.0
    p_f15 = _prob(p.fouls >= 2) if getattr(p, "fouls", None) is not None else 0.0
    return PlayerMarketRow(
        name=p.name,
        team=p.team,
        position=p.position,
        expected_minutes=p.expected_minutes,
        is_starter=p.is_starter,
        xg_sim_mean=float(np.mean(p.goals)),
        anytime_scorer_prob=p_any,
        anytime_scorer_odds=_fair_odds(p_any),
        brace_prob=p_brace,
        brace_odds=_fair_odds(p_brace),
        sot_over_0_5_prob=p_sot05,
        sot_over_0_5_odds=_fair_odds(p_sot05),
        sot_over_1_5_prob=p_sot15,
        sot_over_1_5_odds=_fair_odds(p_sot15),
        shots_over_1_5_prob=_prob(p.shots >= 2),
        shots_over_2_5_prob=_prob(p.shots >= 3),
        shots_over_3_5_prob=_prob(p.shots >= 4),
        card_over_0_5_prob=p_card,
        card_over_0_5_odds=_fair_odds(p_card),
        assist_over_0_5_prob=p_ast,
        assist_over_0_5_odds=_fair_odds(p_ast),
        goal_or_assist_prob=p_ga,
        goal_or_assist_odds=_fair_odds(p_ga),
        foul_over_0_5_prob=p_f05,
        foul_over_0_5_odds=_fair_odds(p_f05),
        foul_over_1_5_prob=p_f15,
        foul_over_1_5_odds=_fair_odds(p_f15),
        jersey=p.jersey,
        headshot_url=p.headshot_url,
        athlete_id=p.athlete_id,
    )


def compute_all_markets(
    sim: MatchSimulationResult,
    barca_players_sim: TeamPlayersSimResult | None = None,
    rival_players_sim: TeamPlayersSimResult | None = None,
) -> dict[str, Any]:
    """Compute all team, match, and player markets from simulation arrays."""
    hg = sim.goals_ft_home
    ag = sim.goals_ft_away
    tot_g = hg + ag

    ht_hg = sim.goals_ht_home
    ht_ag = sim.goals_ht_away
    ht_tot = ht_hg + ht_ag

    barca_g = hg if sim.barca_is_home else ag
    rival_g = ag if sim.barca_is_home else hg
    barca_ht = ht_hg if sim.barca_is_home else ht_ag
    barca_2h = sim.goals_2h_home if sim.barca_is_home else sim.goals_2h_away
    h2_tot = sim.goals_2h_home + sim.goals_2h_away
    rival_name = sim.away_team if sim.barca_is_home else sim.home_team

    # 1X2 & Double Chance & DNB
    p_home = _prob(hg > ag)
    p_draw = _prob(hg == ag)
    p_away = _prob(hg < ag)
    non_draw = max(1e-9, p_home + p_away)
    dnb_home = p_home / non_draw
    dnb_away = p_away / non_draw

    result_markets = [
        MarketOutcome(f"1 ({sim.home_team})", p_home, _fair_odds(p_home), float(np.mean(hg))),
        MarketOutcome("X (Empate)", p_draw, _fair_odds(p_draw), None),
        MarketOutcome(f"2 ({sim.away_team})", p_away, _fair_odds(p_away), float(np.mean(ag))),
        MarketOutcome("1X", p_home + p_draw, _fair_odds(p_home + p_draw)),
        MarketOutcome("X2", p_draw + p_away, _fair_odds(p_draw + p_away)),
        MarketOutcome("12", p_home + p_away, _fair_odds(p_home + p_away)),
        MarketOutcome(f"DNB {sim.home_team}", dnb_home, _fair_odds(dnb_home)),
        MarketOutcome(f"DNB {sim.away_team}", dnb_away, _fair_odds(dnb_away)),
    ]

    # Goals Over/Under (Total + Team)
    goals_ou = []
    for line in (0.5, 1.5, 2.5, 3.5, 4.5):
        goals_ou.append(_outcome(f"Total Over {line}", tot_g > line, float(np.mean(tot_g))))
        goals_ou.append(_outcome(f"Total Under {line}", tot_g < line, float(np.mean(tot_g))))

    for line in (0.5, 1.5, 2.5):
        goals_ou.append(_outcome(f"Barcelona Over {line}", barca_g > line, float(np.mean(barca_g))))
        goals_ou.append(_outcome(f"{rival_name} Over {line}", rival_g > line, float(np.mean(rival_g))))

    goals_ou.extend([
        _outcome("Barcelona Porteria a Cero", rival_g == 0),
        _outcome("Barcelona Gana a Cero", (barca_g > 0) & (rival_g == 0)),
        _outcome("Barcelona Marca Ambas Mitades", (barca_ht >= 1) & (barca_2h >= 1)),
    ])

    btts_yes = _outcome("BTTS Si", (hg >= 1) & (ag >= 1))
    btts_no = _outcome("BTTS No", (hg == 0) | (ag == 0))

    # Asian Handicap for Barcelona
    diff_barca = barca_g - rival_g
    asian_handicap: list[MarketOutcome] = []
    for ah in (-0.5, -1.0, -1.5, -2.0):
        # Conditioned on non-push for fair odds when ah is integer
        win_mask = diff_barca + ah > 0
        loss_mask = diff_barca + ah < 0
        p_w = _prob(win_mask)
        p_l = _prob(loss_mask)
        denom = p_w + p_l
        p_eff = p_w / denom if denom > 1e-9 else 0.0
        asian_handicap.append(
            MarketOutcome(
                market=f"Barcelona AH {ah:+.1f}",
                probability=p_eff,
                fair_odds=_fair_odds(p_eff),
                expected_mean=float(np.mean(diff_barca)),
            )
        )

    # First Half Markets
    first_half = [
        _outcome(f"1T 1 ({sim.home_team})", ht_hg > ht_ag, float(np.mean(ht_hg))),
        _outcome("1T X (Empate)", ht_hg == ht_ag),
        _outcome(f"1T 2 ({sim.away_team})", ht_hg < ht_ag, float(np.mean(ht_ag))),
        _outcome("1T Over 0.5", ht_tot > 0.5, float(np.mean(ht_tot))),
        _outcome("1T Over 1.5", ht_tot > 1.5, float(np.mean(ht_tot))),
        _outcome("1T BTTS Si", (ht_hg >= 1) & (ht_ag >= 1)),
        _outcome("2T Over 0.5", h2_tot > 0.5, float(np.mean(h2_tot))),
        _outcome("2T Over 1.5", h2_tot > 1.5, float(np.mean(h2_tot))),
        _outcome("Mas goles en 2T", h2_tot > ht_tot),
    ]

    # Top 8 Exact Scores
    pairs = np.stack([hg, ag], axis=1)
    unique_scores, counts = np.unique(pairs, axis=0, return_counts=True)
    order = np.argsort(-counts)[:8]
    exact_scores: list[MarketOutcome] = []
    for idx in order:
        sh, sa = int(unique_scores[idx, 0]), int(unique_scores[idx, 1])
        p_sc = float(counts[idx] / sim.n_simulations)
        exact_scores.append(
            MarketOutcome(f"{sh}-{sa}", p_sc, _fair_odds(p_sc))
        )

    # Corners
    tot_corners = sim.corners_home + sim.corners_away
    barca_corners = sim.corners_home if sim.barca_is_home else sim.corners_away
    rival_corners = sim.corners_away if sim.barca_is_home else sim.corners_home
    corners_markets = [
        _outcome(f"Corners Over {line}", tot_corners > line, float(np.mean(tot_corners)))
        for line in (7.5, 8.5, 9.5, 10.5)
    ]
    for line in (8.5, 9.5, 10.5):
        corners_markets.append(_outcome(f"Corners Under {line}", tot_corners < line, float(np.mean(tot_corners))))
    for line in (2.5, 3.5, 4.5, 5.5, 6.5, 7.5):
        if line >= 3.5:
            corners_markets.append(
                _outcome(f"Barcelona Corners Over {line}", barca_corners > line, float(np.mean(barca_corners)))
            )
        if line <= 6.5:
            corners_markets.append(
                _outcome(f"{rival_name} Corners Over {line}", rival_corners > line, float(np.mean(rival_corners)))
            )
    corners_markets.extend([
        _outcome("Barcelona Corners Under 5.5", barca_corners < 5.5, float(np.mean(barca_corners))),
        _outcome(f"{rival_name} Corners Under 4.5", rival_corners < 4.5, float(np.mean(rival_corners))),
        _outcome(f"Ganador Corners 1 ({sim.home_team})", sim.corners_home > sim.corners_away),
        _outcome("Ganador Corners X", sim.corners_home == sim.corners_away),
        _outcome(f"Ganador Corners 2 ({sim.away_team})", sim.corners_home < sim.corners_away),
        _outcome(f"{rival_name} Mas Corners", rival_corners > barca_corners),
        _outcome("Barcelona Corners AH -1.5", (barca_corners - rival_corners) > 1.5),
        _outcome("Barcelona Corners AH -2.5", (barca_corners - rival_corners) > 2.5),
    ])
    if sim.corners_ht_home is not None and sim.corners_ht_away is not None:
        tot_c_ht = sim.corners_ht_home + sim.corners_ht_away
        barca_c_ht = sim.corners_ht_home if sim.barca_is_home else sim.corners_ht_away
        corners_markets.extend([
            _outcome("1T Corners Over 3.5", tot_c_ht > 3.5, float(np.mean(tot_c_ht))),
            _outcome("1T Corners Over 4.5", tot_c_ht > 4.5, float(np.mean(tot_c_ht))),
            _outcome("1T Barcelona Corners Over 2.5", barca_c_ht > 2.5, float(np.mean(barca_c_ht))),
        ])

    # Shots & Shots on Target (dynamic lines + fixed anchor lines)
    tot_shots = sim.shots_home + sim.shots_away
    barca_shots = sim.shots_home if sim.barca_is_home else sim.shots_away
    rival_shots = sim.shots_away if sim.barca_is_home else sim.shots_home

    tot_sot = sim.sot_home + sim.sot_away
    barca_sot = sim.sot_home if sim.barca_is_home else sim.sot_away
    rival_sot = sim.sot_away if sim.barca_is_home else sim.sot_home

    def _append_unique(lst: list[MarketOutcome], item: MarketOutcome) -> None:
        if not any(m.market == item.market for m in lst):
            lst.append(item)

    shots_markets: list[MarketOutcome] = []
    for line in _dynamic_lines(tot_shots):
        shots_markets.append(_outcome(f"Tiros Totales Over {line}", tot_shots > line, float(np.mean(tot_shots))))
    for line in (22.5, 24.5, 26.5):
        _append_unique(shots_markets, _outcome(f"Tiros Totales Over {line}", tot_shots > line, float(np.mean(tot_shots))))
    for line in _dynamic_lines(barca_shots):
        shots_markets.append(_outcome(f"Barcelona Tiros Over {line}", barca_shots > line, float(np.mean(barca_shots))))
    for line in (13.5, 15.5):
        _append_unique(shots_markets, _outcome(f"Barcelona Tiros Over {line}", barca_shots > line, float(np.mean(barca_shots))))
    for line in _dynamic_lines(rival_shots):
        shots_markets.append(_outcome(f"{rival_name} Tiros Over {line}", rival_shots > line, float(np.mean(rival_shots))))
    for line in (7.5, 9.5):
        _append_unique(shots_markets, _outcome(f"{rival_name} Tiros Over {line}", rival_shots > line, float(np.mean(rival_shots))))

    sot_markets: list[MarketOutcome] = []
    for line in _dynamic_lines(tot_sot):
        sot_markets.append(_outcome(f"Tiros a Puerta Totales Over {line}", tot_sot > line, float(np.mean(tot_sot))))
    for line in (7.5, 8.5, 9.5):
        _append_unique(sot_markets, _outcome(f"Tiros a Puerta Totales Over {line}", tot_sot > line, float(np.mean(tot_sot))))
    for line in _dynamic_lines(barca_sot):
        sot_markets.append(_outcome(f"Barcelona Tiros a Puerta Over {line}", barca_sot > line, float(np.mean(barca_sot))))
    for line in (4.5, 5.5, 6.5):
        _append_unique(sot_markets, _outcome(f"Barcelona Tiros a Puerta Over {line}", barca_sot > line, float(np.mean(barca_sot))))
    for line in _dynamic_lines(rival_sot):
        sot_markets.append(_outcome(f"{rival_name} Tiros a Puerta Over {line}", rival_sot > line, float(np.mean(rival_sot))))
    for line in (2.5, 3.5, 4.5):
        _append_unique(sot_markets, _outcome(f"{rival_name} Tiros a Puerta Over {line}", rival_sot > line, float(np.mean(rival_sot))))
    sot_markets.append(_outcome("Barcelona Mas Tiros a Puerta", barca_sot > rival_sot))

    # Cards, Red Cards, Penalties & Fouls
    tot_cards = sim.cards_home + sim.cards_away
    barca_cards = sim.cards_home if sim.barca_is_home else sim.cards_away
    rival_cards = sim.cards_away if sim.barca_is_home else sim.cards_home

    cards_markets = [
        _outcome(f"Tarjetas Totales Over {line}", tot_cards > line, float(np.mean(tot_cards)))
        for line in (3.5, 4.5, 5.5)
    ]
    cards_markets.append(_outcome("Tarjetas Totales Under 4.5", tot_cards < 4.5, float(np.mean(tot_cards))))
    for line in (1.5, 2.5):
        cards_markets.append(_outcome(f"Barcelona Tarjetas Over {line}", barca_cards > line, float(np.mean(barca_cards))))
        cards_markets.append(_outcome(f"{rival_name} Tarjetas Over {line}", rival_cards > line, float(np.mean(rival_cards))))
    cards_markets.extend([
        _outcome("Barcelona Tarjetas Under 1.5", barca_cards < 1.5, float(np.mean(barca_cards))),
        _outcome(f"{rival_name} Tarjetas Under 2.5", rival_cards < 2.5, float(np.mean(rival_cards))),
        _outcome("Ambos Equipos +1.5 Tarjetas", (barca_cards >= 2) & (rival_cards >= 2)),
        _outcome("Barcelona Mas Tarjetas", barca_cards > rival_cards),
        _outcome(f"{rival_name} Mas Tarjetas", rival_cards > barca_cards),
    ])
    if sim.red_cards_home is not None and sim.red_cards_away is not None:
        barca_reds = sim.red_cards_home if sim.barca_is_home else sim.red_cards_away
        rival_reds = sim.red_cards_away if sim.barca_is_home else sim.red_cards_home
        tot_reds = barca_reds + rival_reds
        cards_markets.extend([
            _outcome("Tarjeta Roja en el Partido", tot_reds >= 1, float(np.mean(tot_reds))),
            _outcome("Tarjeta Roja Barcelona", barca_reds >= 1, float(np.mean(barca_reds))),
            _outcome(f"Tarjeta Roja {rival_name}", rival_reds >= 1, float(np.mean(rival_reds))),
        ])
    if sim.penalties_home is not None and sim.penalties_away is not None:
        barca_pens = sim.penalties_home if sim.barca_is_home else sim.penalties_away
        rival_pens = sim.penalties_away if sim.barca_is_home else sim.penalties_home
        tot_pens = barca_pens + rival_pens
        cards_markets.extend([
            _outcome("Penalti en el Partido", tot_pens >= 1, float(np.mean(tot_pens))),
            _outcome("Penalti a Favor Barcelona", barca_pens >= 1, float(np.mean(barca_pens))),
            _outcome(f"Penalti a Favor {rival_name}", rival_pens >= 1, float(np.mean(rival_pens))),
        ])

    tot_fouls = sim.fouls_home + sim.fouls_away
    barca_fouls = sim.fouls_home if sim.barca_is_home else sim.fouls_away
    rival_fouls = sim.fouls_away if sim.barca_is_home else sim.fouls_home
    fouls_markets: list[MarketOutcome] = []
    for line in _dynamic_lines(tot_fouls):
        fouls_markets.append(_outcome(f"Faltas Totales Over {line}", tot_fouls > line, float(np.mean(tot_fouls))))
        fouls_markets.append(_outcome(f"Faltas Totales Under {line}", tot_fouls < line, float(np.mean(tot_fouls))))
    for line in _dynamic_lines(barca_fouls):
        fouls_markets.append(_outcome(f"Barcelona Faltas Over {line}", barca_fouls > line, float(np.mean(barca_fouls))))
        fouls_markets.append(_outcome(f"Barcelona Faltas Under {line}", barca_fouls < line, float(np.mean(barca_fouls))))
    for line in _dynamic_lines(rival_fouls):
        fouls_markets.append(_outcome(f"{rival_name} Faltas Over {line}", rival_fouls > line, float(np.mean(rival_fouls))))
        fouls_markets.append(_outcome(f"{rival_name} Faltas Under {line}", rival_fouls < line, float(np.mean(rival_fouls))))
    fouls_markets.append(_outcome("Barcelona Mas Faltas", barca_fouls > rival_fouls, float(np.mean(barca_fouls))))
    fouls_markets.append(_outcome(f"{rival_name} Mas Faltas", rival_fouls > barca_fouls, float(np.mean(rival_fouls))))

    # Player Markets
    barca_player_rows = (
        [_aggregate_player(p) for p in barca_players_sim.players if p.position != "G"]
        if barca_players_sim
        else []
    )
    rival_player_rows = (
        [_aggregate_player(p) for p in rival_players_sim.players if p.position != "G"]
        if rival_players_sim
        else []
    )

    def _build_gk_markets(
        opp_goals: np.ndarray,
        opp_sot: np.ndarray,
        players_sim: TeamPlayersSimResult | None,
    ) -> dict[str, dict[str, float | None]]:
        saves = np.maximum(0, opp_sot - opp_goals)
        saves_mean = float(np.mean(saves))
        opp_g_mean = float(np.mean(opp_goals))
        p_cs = _prob(opp_goals == 0)
        p_s15 = _prob(saves > 1.5)
        p_s25 = _prob(saves > 2.5)
        p_s35 = _prob(saves > 3.5)
        p_s45 = _prob(saves > 4.5)
        gk_sim = next((p for p in (players_sim.players if players_sim else []) if p.position == "G"), None)
        p_card = float(np.mean(gk_sim.cards >= 1)) if gk_sim is not None else 0.04
        return {
            "Portería a cero": {"prob": p_cs, "odds": _fair_odds(p_cs), "mean": opp_g_mean},
            "+1.5 Paradas": {"prob": p_s15, "odds": _fair_odds(p_s15), "mean": saves_mean},
            "+2.5 Paradas": {"prob": p_s25, "odds": _fair_odds(p_s25), "mean": saves_mean},
            "+3.5 Paradas": {"prob": p_s35, "odds": _fair_odds(p_s35), "mean": saves_mean},
            "+4.5 Paradas": {"prob": p_s45, "odds": _fair_odds(p_s45), "mean": saves_mean},
            "+0.5 Tarjeta": {"prob": p_card, "odds": _fair_odds(p_card), "mean": None},
        }

    barca_sot = sim.sot_home if sim.barca_is_home else sim.sot_away
    rival_sot = sim.sot_away if sim.barca_is_home else sim.sot_home
    gk_markets = {
        "barca": _build_gk_markets(rival_g, rival_sot, barca_players_sim),
        "rival": _build_gk_markets(barca_g, barca_sot, rival_players_sim),
    }

    # Flat lookup dictionary for EV calculator
    flat_probs: dict[str, float] = {}
    for group in (
        result_markets,
        goals_ou,
        [btts_yes, btts_no],
        asian_handicap,
        first_half,
        exact_scores,
        corners_markets,
        shots_markets,
        sot_markets,
        cards_markets,
        fouls_markets,
    ):
        for item in group:
            flat_probs[item.market] = item.probability

    for pr in barca_player_rows + rival_player_rows:
        flat_probs[f"{pr.name} Gol +0.5"] = pr.anytime_scorer_prob
        flat_probs[f"{pr.name} Gol +1.5"] = pr.brace_prob
        flat_probs[f"{pr.name} Tiros Puerta +0.5"] = pr.sot_over_0_5_prob
        flat_probs[f"{pr.name} Tiros Puerta +1.5"] = pr.sot_over_1_5_prob
        flat_probs[f"{pr.name} Tarjeta +0.5"] = pr.card_over_0_5_prob
        flat_probs[f"{pr.name} Asistencia +0.5"] = pr.assist_over_0_5_prob
        flat_probs[f"{pr.name} Gol o Asistencia"] = pr.goal_or_assist_prob
        flat_probs[f"{pr.name} Falta +0.5"] = pr.foul_over_0_5_prob

    # Score matrix 0..4 x 0..4 and count histograms for visualization
    score_matrix = np.zeros((5, 5), dtype=float)
    for sh in range(5):
        for sa in range(5):
            score_matrix[sh, sa] = float(np.mean((hg == sh) & (ag == sa)))

    tot_g_hist = {int(k): float(np.mean(tot_g == k)) for k in range(0, 9)}
    tot_c_hist = {int(k): float(np.mean(tot_corners == k)) for k in range(0, 19)}

    return {
        "meta": {
            "home_team": sim.home_team,
            "away_team": sim.away_team,
            "barca_is_home": sim.barca_is_home,
            "n_simulations": sim.n_simulations,
            "elapsed_seconds": sim.elapsed_seconds,
            "expected_goals_home": float(np.mean(hg)),
            "expected_goals_away": float(np.mean(ag)),
            "expected_corners_home": float(np.mean(sim.corners_home)),
            "expected_corners_away": float(np.mean(sim.corners_away)),
            "expected_shots_home": float(np.mean(sim.shots_home)),
            "expected_shots_away": float(np.mean(sim.shots_away)),
            "expected_sot_home": float(np.mean(sim.sot_home)),
            "expected_sot_away": float(np.mean(sim.sot_away)),
            "expected_cards_home": float(np.mean(sim.cards_home)),
            "expected_cards_away": float(np.mean(sim.cards_away)),
            "expected_fouls_home": float(np.mean(sim.fouls_home)),
            "expected_fouls_away": float(np.mean(sim.fouls_away)),
        },
        "result_markets": result_markets,
        "goals_ou": goals_ou,
        "btts": [btts_yes, btts_no],
        "asian_handicap": asian_handicap,
        "first_half": first_half,
        "exact_scores": exact_scores,
        "corners": corners_markets,
        "shots": shots_markets,
        "shots_on_target": sot_markets,
        "cards": cards_markets,
        "fouls": fouls_markets,
        "barca_players": barca_player_rows,
        "rival_players": rival_player_rows,
        "gk_markets": gk_markets,
        "flat_probs": flat_probs,
        "distributions": {
            "score_matrix_0_4": score_matrix.tolist(),
            "total_goals_hist": tot_g_hist,
            "total_corners_hist": tot_c_hist,
        },
    }
