"""Vectorized correlated player-level Monte Carlo simulation."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

import config
from src.scrapers.player_stats import PlayerStats


@dataclass
class PlayerSimResult:
    """Simulated arrays (length n_simulations) for a single player."""

    name: str
    team: str
    position: str
    expected_minutes: float
    is_starter: bool
    goals: np.ndarray
    assists: np.ndarray
    shots: np.ndarray
    shots_on_target: np.ndarray
    cards: np.ndarray
    jersey: str = ""
    headshot_url: str = ""
    athlete_id: str = ""


@dataclass
class TeamPlayersSimResult:
    """Simulated results for a team's players plus residual own-goal/other bucket."""

    team: str
    players: list[PlayerSimResult]
    residual_goals: np.ndarray


def _normalized_pvals(
    raw_weights: np.ndarray,
    is_gk: np.ndarray,
    residual_share: float,
) -> np.ndarray:
    w = np.where(is_gk, 0.0, np.maximum(0.0, raw_weights))
    w_sum = float(np.sum(w))
    if w_sum <= 1e-9:
        w = np.where(is_gk, 0.0, 1.0)
        w_sum = max(1.0, float(np.sum(w)))
    player_probs = (w / w_sum) * (1.0 - residual_share)
    pvals = np.append(player_probs, residual_share)
    return pvals / np.sum(pvals)


def simulate_team_players_vectorized(
    team_name: str,
    team_goals_sim: np.ndarray,
    starters_with_mins: list[tuple[PlayerStats, float]],
    subs_with_mins: list[tuple[PlayerStats, float]],
    team_sot_sim: np.ndarray | None = None,
    team_shots_sim: np.ndarray | None = None,
    opponent_shots_conceded_factor: float = 1.0,
    referee_factor: float = 1.0,
    seed: int | None = config.DEFAULT_SEED,
    residual_share: float = 0.06,
) -> TeamPlayersSimResult:
    """Simulate player goals, SOT, and total shots conditioned on team totals via Multinomial.

    Guarantees:
      - sum(player.goals[i]) + residual_goals[i] == team_goals_sim[i]
      - player.shots[i] >= player.shots_on_target[i] >= player.goals[i]
    """
    rng = np.random.default_rng(seed)
    n_sim = len(team_goals_sim)

    roster: list[tuple[PlayerStats, float, bool]] = [
        (p, m, True) for p, m in starters_with_mins
    ] + [(p, m, False) for p, m in subs_with_mins]

    if not roster:
        return TeamPlayersSimResult(
            team=team_name,
            players=[],
            residual_goals=team_goals_sim.copy(),
        )

    is_gk = np.array([p.position == "G" for p, _, _ in roster], dtype=bool)
    min_fracs = np.array([max(0.0, m / 90.0) for _, m, _ in roster], dtype=float)

    # 1. Multinomial goals conditioned on team_goals_sim
    goal_weights = np.array(
        [max(0.0, p.xg_per_90) * mf for (p, _, _), mf in zip(roster, min_fracs)],
        dtype=float,
    )
    goal_pvals = _normalized_pvals(goal_weights, is_gk, residual_share=residual_share)
    goal_draws = rng.multinomial(team_goals_sim, goal_pvals)
    residual_goals = goal_draws[:, -1]

    # 2. Multinomial Shots on Target conditioned on team_sot_sim (if provided)
    sot_draws: np.ndarray | None = None
    if team_sot_sim is not None:
        rem_sot = np.maximum(0, team_sot_sim - team_goals_sim)
        sot_weights = np.array(
            [max(0.0, p.sot_per_90) * mf for (p, _, _), mf in zip(roster, min_fracs)],
            dtype=float,
        )
        sot_pvals = _normalized_pvals(sot_weights, is_gk, residual_share=0.05)
        sot_draws = rng.multinomial(rem_sot, sot_pvals)

    # 3. Multinomial Total Shots conditioned on team_shots_sim (if provided)
    shots_draws: np.ndarray | None = None
    if team_shots_sim is not None:
        base_sot = team_sot_sim if team_sot_sim is not None else team_goals_sim
        rem_shots = np.maximum(0, team_shots_sim - np.maximum(base_sot, team_goals_sim))
        shot_weights = np.array(
            [max(0.0, p.shots_per_90) * mf for (p, _, _), mf in zip(roster, min_fracs)],
            dtype=float,
        )
        shot_pvals = _normalized_pvals(shot_weights, is_gk, residual_share=0.05)
        shots_draws = rng.multinomial(rem_shots, shot_pvals)

    # 4. Assemble per-player arrays
    results: list[PlayerSimResult] = []
    for idx, (p, min_esp, is_starter) in enumerate(roster):
        min_frac = min_fracs[idx]
        p_goals = goal_draws[:, idx]

        if sot_draws is not None:
            p_sot = p_goals + sot_draws[:, idx]
        else:
            lam_sot = max(0.0, p.sot_per_90 * min_frac * opponent_shots_conceded_factor)
            p_sot = np.maximum(rng.poisson(lam_sot, size=n_sim), p_goals)

        if shots_draws is not None:
            p_shots = p_sot + shots_draws[:, idx]
        else:
            lam_shots = max(0.0, p.shots_per_90 * min_frac * opponent_shots_conceded_factor)
            p_shots = np.maximum(rng.poisson(lam_shots, size=n_sim), p_sot)

        lam_cards = max(0.0, p.yellow_per_90 * min_frac * referee_factor)
        lam_assists = max(0.0, p.xa_per_90 * min_frac)
        p_cards = rng.poisson(lam_cards, size=n_sim)
        p_assists = rng.poisson(lam_assists, size=n_sim)

        results.append(
            PlayerSimResult(
                name=p.name,
                team=team_name,
                position=p.position,
                expected_minutes=min_esp,
                is_starter=is_starter,
                goals=p_goals,
                assists=p_assists,
                shots=p_shots,
                shots_on_target=p_sot,
                cards=p_cards,
                jersey=p.jersey,
                headshot_url=p.headshot_url,
                athlete_id=p.athlete_id,
            )
        )

    return TeamPlayersSimResult(
        team=team_name,
        players=results,
        residual_goals=residual_goals,
    )
