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
    fouls: np.ndarray | None = None


@dataclass
class TeamPlayersSimResult:
    """Simulated results for a team's players plus residual own-goal/other bucket."""

    team: str
    players: list[PlayerSimResult]
    residual_goals: np.ndarray


_ROLE_PRIORS: dict[str, tuple[float, float, float, float, float]] = {
    # (xg_per_90, xa_per_90, shots_per_90, sot_per_90, yellow_per_90)
    "ST": (0.22, 0.07, 1.45, 0.58, 0.14),
    "AM_W": (0.14, 0.12, 1.15, 0.45, 0.14),
    "CM_DM": (0.06, 0.08, 0.65, 0.22, 0.20),
    "DEF": (0.03, 0.05, 0.35, 0.11, 0.22),
    "GK": (0.00, 0.00, 0.00, 0.00, 0.04),
}

_ROLE_FOUL_PRIORS: dict[str, float] = {
    "ST": 0.90,
    "AM_W": 0.75,
    "CM_DM": 1.25,
    "DEF": 1.05,
    "GK": 0.04,
}


def effective_player_fouls_per_90(player: PlayerStats, tactical_role: str = "") -> float:
    """Return Bayesian-shrunk fouls_per_90 with positional prior."""
    bucket = _classify_role_prior(player.position, tactical_role)
    p_fl = _ROLE_FOUL_PRIORS[bucket]
    if bucket == "GK":
        return max(0.02, float(getattr(player, "fouls_per_90", 0.0)) or p_fl)
    mins = max(0.0, float(getattr(player, "minutes", 0.0)))
    weight = min(1.0, mins / 450.0)
    obs = max(0.0, float(getattr(player, "fouls_per_90", 0.0)))
    return weight * obs + (1.0 - weight) * p_fl


def _classify_role_prior(position: str, tactical_role: str = "") -> str:
    r = (tactical_role or "").upper()
    p = (position or "M").upper()
    if r == "GK" or p.startswith("G"):
        return "GK"
    if r in ("ST", "LST", "RST", "CF") or p.startswith("F"):
        return "ST"
    if r in ("LAM", "RAM", "CAM", "LW", "RW", "LM", "RM"):
        return "AM_W"
    if r in ("LB", "RB", "LWB", "RWB", "LCB", "RCB", "CB") or p.startswith("D"):
        return "DEF"
    return "CM_DM"


def effective_player_rates(
    player: PlayerStats,
    tactical_role: str = "",
) -> tuple[float, float, float, float, float]:
    """Return Bayesian-shrunk (xg_90, xa_90, shots_90, sot_90, yellow_90) with positional priors."""
    bucket = _classify_role_prior(player.position, tactical_role)
    p_xg, p_xa, p_sh, p_sot, p_yc = _ROLE_PRIORS[bucket]
    if bucket == "GK":
        return 0.0, 0.0, 0.0, 0.0, max(0.02, float(player.yellow_per_90) or p_yc)

    mins = max(0.0, float(getattr(player, "minutes", 0.0)))
    weight = min(1.0, mins / 450.0)
    obs_xg = max(0.0, float(player.xg_per_90))
    obs_xa = max(0.0, float(player.xa_per_90))
    obs_sh = max(0.0, float(player.shots_per_90))
    obs_sot = max(0.0, float(player.sot_per_90))
    obs_yc = max(0.0, float(player.yellow_per_90))

    return (
        weight * obs_xg + (1.0 - weight) * p_xg,
        weight * obs_xa + (1.0 - weight) * p_xa,
        weight * obs_sh + (1.0 - weight) * p_sh,
        weight * obs_sot + (1.0 - weight) * p_sot,
        weight * obs_yc + (1.0 - weight) * p_yc,
    )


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
    tactical_roles: dict[str, str] | None = None,
    team_fouls_sim: np.ndarray | None = None,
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
    roles_map = tactical_roles or {}
    eff_rates = [effective_player_rates(p, roles_map.get(p.name, "")) for p, _, _ in roster]
    eff_fouls = [effective_player_fouls_per_90(p, roles_map.get(p.name, "")) for p, _, _ in roster]

    # 1. Multinomial goals conditioned on team_goals_sim
    goal_weights = np.array(
        [r[0] * mf for r, mf in zip(eff_rates, min_fracs)],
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
            [r[3] * mf for r, mf in zip(eff_rates, min_fracs)],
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
            [r[2] * mf for r, mf in zip(eff_rates, min_fracs)],
            dtype=float,
        )
        shot_pvals = _normalized_pvals(shot_weights, is_gk, residual_share=0.05)
        shots_draws = rng.multinomial(rem_shots, shot_pvals)

    # 3b. Multinomial Assists conditioned on assisted team goals (~72% of team goals have an assist)
    assisted_goals = rng.binomial(team_goals_sim, 0.72)
    assist_weights = np.array(
        [r[1] * mf for r, mf in zip(eff_rates, min_fracs)],
        dtype=float,
    )
    assist_pvals = _normalized_pvals(assist_weights, is_gk, residual_share=0.06)
    assist_draws = rng.multinomial(assisted_goals, assist_pvals)

    # 3c. Multinomial Fouls conditioned on team_fouls_sim (if provided)
    foul_draws: np.ndarray | None = None
    if team_fouls_sim is not None:
        foul_weights = np.array(
            [rf * mf for rf, mf in zip(eff_fouls, min_fracs)],
            dtype=float,
        )
        foul_pvals = _normalized_pvals(foul_weights, is_gk, residual_share=0.04)
        foul_draws = rng.multinomial(team_fouls_sim, foul_pvals)

    # 4. Assemble per-player arrays
    results: list[PlayerSimResult] = []
    for idx, (p, min_esp, is_starter) in enumerate(roster):
        min_frac = min_fracs[idx]
        _, r_xa, r_sh, r_sot, r_yc = eff_rates[idx]
        p_goals = goal_draws[:, idx]

        if sot_draws is not None:
            p_sot = p_goals + sot_draws[:, idx]
        else:
            lam_sot = max(0.0, r_sot * min_frac * opponent_shots_conceded_factor)
            p_sot = np.maximum(rng.poisson(lam_sot, size=n_sim), p_goals)

        if shots_draws is not None:
            p_shots = p_sot + shots_draws[:, idx]
        else:
            lam_shots = max(0.0, r_sh * min_frac * opponent_shots_conceded_factor)
            p_shots = np.maximum(rng.poisson(lam_shots, size=n_sim), p_sot)

        lam_cards = max(0.0, r_yc * min_frac * referee_factor)
        p_cards = rng.poisson(lam_cards, size=n_sim)
        p_assists = np.minimum(assist_draws[:, idx], np.maximum(0, team_goals_sim - p_goals))
        if foul_draws is not None:
            p_fouls = foul_draws[:, idx]
        else:
            lam_fouls = max(0.0, eff_fouls[idx] * min_frac * referee_factor)
            p_fouls = rng.poisson(lam_fouls, size=n_sim)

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
                fouls=p_fouls,
            )
        )

    return TeamPlayersSimResult(
        team=team_name,
        players=results,
        residual_goals=residual_goals,
    )
