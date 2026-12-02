"""Vectorized Monte Carlo match simulation engine (NumPy/SciPy)."""

from __future__ import annotations

import time
from dataclasses import dataclass

import numpy as np

import config
from src.models.dispersion import LeagueDispersions
from src.models.team_strength import MatchExpectations, dixon_coles_tau


@dataclass
class MatchSimulationResult:
    """Raw vectorized arrays of length n_simulations for all team/match markets."""

    n_simulations: int
    elapsed_seconds: float
    home_team: str
    away_team: str
    barca_is_home: bool
    goals_ht_home: np.ndarray
    goals_ht_away: np.ndarray
    goals_2h_home: np.ndarray
    goals_2h_away: np.ndarray
    goals_ft_home: np.ndarray
    goals_ft_away: np.ndarray
    corners_home: np.ndarray
    corners_away: np.ndarray
    shots_home: np.ndarray
    shots_away: np.ndarray
    sot_home: np.ndarray
    sot_away: np.ndarray
    fouls_home: np.ndarray
    fouls_away: np.ndarray
    cards_home: np.ndarray
    cards_away: np.ndarray


def simulate_match_vectorized(
    expectations: MatchExpectations,
    dispersions: LeagueDispersions,
    barca_is_home: bool,
    n_simulations: int = config.DEFAULT_N_SIMULACIONES,
    seed: int | None = config.DEFAULT_SEED,
) -> MatchSimulationResult:
    """Run a fully vectorized Monte Carlo simulation of a football match."""
    t0 = time.perf_counter()
    rng = np.random.default_rng(seed)

    # 1. Simulate 1st half and 2nd half goals independently
    ht_h = rng.poisson(expectations.lambda_ht_home, size=n_simulations)
    ht_a = rng.poisson(expectations.lambda_ht_away, size=n_simulations)
    h2_h = rng.poisson(expectations.lambda_2h_home, size=n_simulations)
    h2_a = rng.poisson(expectations.lambda_2h_away, size=n_simulations)

    ft_h = ht_h + h2_h
    ft_a = ht_a + h2_a

    # 2. Apply Dixon-Coles low-score calibration via vectorized importance resampling
    # Preserves exact identity ft == ht + h2 across all 100k+ simulations
    if abs(expectations.dixon_coles_rho) > 1e-9:
        tau = dixon_coles_tau(
            ft_h,
            ft_a,
            expectations.lambda_home,
            expectations.lambda_away,
            expectations.dixon_coles_rho,
        )
        probs = tau / np.sum(tau)
        idx = rng.choice(n_simulations, size=n_simulations, replace=True, p=probs)
        ht_h = ht_h[idx]
        ht_a = ht_a[idx]
        h2_h = h2_h[idx]
        h2_a = h2_a[idx]
        ft_h = ht_h + h2_h
        ft_a = ht_a + h2_a

    # 3. Mild match-tempo correlation factor for shots & corners
    # Teams attacking more in a given iteration generate slightly more shots/corners
    home_tempo = 0.90 + 0.10 * (ft_h / max(0.5, expectations.lambda_home))
    away_tempo = 0.90 + 0.10 * (ft_a / max(0.5, expectations.lambda_away))
    home_tempo = np.clip(home_tempo, 0.75, 1.35)
    away_tempo = np.clip(away_tempo, 0.75, 1.35)

    # 4. Corners (Negative Binomial)
    r_c = dispersions.corners.r
    mu_ch = expectations.corners_home * home_tempo
    mu_ca = expectations.corners_away * away_tempo
    corners_home = rng.negative_binomial(r_c, r_c / (r_c + mu_ch))
    corners_away = rng.negative_binomial(r_c, r_c / (r_c + mu_ca))

    # 5. Shots on target & Total shots (Negative Binomial + exact hierarchy invariants)
    r_sot = dispersions.shots_on_target.r
    mu_soth = expectations.sot_home * home_tempo
    mu_sota = expectations.sot_away * away_tempo
    sot_home = rng.negative_binomial(r_sot, r_sot / (r_sot + mu_soth))
    sot_away = rng.negative_binomial(r_sot, r_sot / (r_sot + mu_sota))
    sot_home = np.maximum(sot_home, ft_h)
    sot_away = np.maximum(sot_away, ft_a)

    r_sh = dispersions.shots.r
    mu_shh = expectations.shots_home * home_tempo
    mu_sha = expectations.shots_away * away_tempo
    shots_home = rng.negative_binomial(r_sh, r_sh / (r_sh + mu_shh))
    shots_away = rng.negative_binomial(r_sh, r_sh / (r_sh + mu_sha))
    shots_home = np.maximum(shots_home, sot_home)
    shots_away = np.maximum(shots_away, sot_away)

    # 6. Fouls and Cards (Negative Binomial)
    r_f = dispersions.fouls.r
    fouls_home = rng.negative_binomial(
        r_f, r_f / (r_f + expectations.fouls_home), size=n_simulations
    )
    fouls_away = rng.negative_binomial(
        r_f, r_f / (r_f + expectations.fouls_away), size=n_simulations
    )

    r_cd = dispersions.cards.r
    cards_home = rng.negative_binomial(
        r_cd, r_cd / (r_cd + expectations.cards_home), size=n_simulations
    )
    cards_away = rng.negative_binomial(
        r_cd, r_cd / (r_cd + expectations.cards_away), size=n_simulations
    )

    elapsed = time.perf_counter() - t0

    return MatchSimulationResult(
        n_simulations=n_simulations,
        elapsed_seconds=elapsed,
        home_team=expectations.home_team,
        away_team=expectations.away_team,
        barca_is_home=barca_is_home,
        goals_ht_home=ht_h,
        goals_ht_away=ht_a,
        goals_2h_home=h2_h,
        goals_2h_away=h2_a,
        goals_ft_home=ft_h,
        goals_ft_away=ft_a,
        corners_home=corners_home,
        corners_away=corners_away,
        shots_home=shots_home,
        shots_away=shots_away,
        sot_home=sot_home,
        sot_away=sot_away,
        fouls_home=fouls_home,
        fouls_away=fouls_away,
        cards_home=cards_home,
        cards_away=cards_away,
    )
