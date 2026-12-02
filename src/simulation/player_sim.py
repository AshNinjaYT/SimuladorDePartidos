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


@dataclass
class TeamPlayersSimResult:
    """Simulated results for a team's players plus residual own-goal/other bucket."""

    team: str
    players: list[PlayerSimResult]
    residual_goals: np.ndarray


def simulate_team_players_vectorized(
    team_name: str,
    team_goals_sim: np.ndarray,
    starters_with_mins: list[tuple[PlayerStats, float]],
    subs_with_mins: list[tuple[PlayerStats, float]],
    opponent_shots_conceded_factor: float = 1.0,
    referee_factor: float = 1.0,
    seed: int | None = config.DEFAULT_SEED,
    residual_share: float = 0.06,
) -> TeamPlayersSimResult:
    """Simulate player goals (Multinomial conditioned on team goals), shots, SOT, cards, and assists.

    Guarantees:
      - sum(player.goals[i] for all players) + residual_goals[i] == team_goals_sim[i]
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

    # 1. Multinomial weights for goals conditioned on team_goals_sim
    raw_weights = np.array(
        [max(0.0, p.xg_per_90) * (min_esp / 90.0) for p, min_esp, _ in roster],
        dtype=float,
    )
    weight_sum = float(np.sum(raw_weights))
    if weight_sum <= 1e-9:
        # Uniform fallback among outfield players if no xG data
        raw_weights = np.array(
            [1.0 if p.position != "G" else 0.0 for p, _, _ in roster],
            dtype=float,
        )
        weight_sum = float(np.sum(raw_weights))

    player_probs = (raw_weights / max(1e-9, weight_sum)) * (1.0 - residual_share)
    pvals = np.append(player_probs, residual_share)
    pvals = pvals / np.sum(pvals)

    # Vectorized multinomial draw across all simulations at once
    goal_draws = rng.multinomial(team_goals_sim, pvals)
    residual_goals = goal_draws[:, -1]

    # 2. Vectorized shots, SOT, cards, and assists
    results: list[PlayerSimResult] = []
    for idx, (p, min_esp, is_starter) in enumerate(roster):
        min_frac = max(0.0, min_esp / 90.0)
        p_goals = goal_draws[:, idx]

        lam_sot = max(0.0, p.sot_per_90 * min_frac * opponent_shots_conceded_factor)
        lam_shots = max(lam_sot, p.shots_per_90 * min_frac * opponent_shots_conceded_factor)
        lam_cards = max(0.0, p.yellow_per_90 * min_frac * referee_factor)
        lam_assists = max(0.0, p.xa_per_90 * min_frac)

        p_sot = rng.poisson(lam_sot, size=n_sim)
        p_sot = np.maximum(p_sot, p_goals)

        p_shots = rng.poisson(lam_shots, size=n_sim)
        p_shots = np.maximum(p_shots, p_sot)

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
            )
        )

    return TeamPlayersSimResult(
        team=team_name,
        players=results,
        residual_goals=residual_goals,
    )
