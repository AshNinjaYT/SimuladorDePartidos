"""Vectorized Monte Carlo match simulation engine (NumPy/SciPy with optional PyTorch CUDA GPU)."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass

import numpy as np

import config
from src.models.dispersion import LeagueDispersions
from src.models.team_strength import MatchExpectations, dixon_coles_tau

logger = logging.getLogger(__name__)


_CACHED_BACKEND: tuple[str, bool] | None = None


def detect_compute_backend() -> tuple[str, bool]:
    """Return (display_label, gpu_available) cached per process without requiring torch/cupy."""
    global _CACHED_BACKEND
    if _CACHED_BACKEND is not None:
        return _CACHED_BACKEND
    try:
        import torch  # type: ignore[import-not-found]

        if torch.cuda.is_available():
            _CACHED_BACKEND = ("GPU (CUDA)", True)
            return _CACHED_BACKEND
    except Exception:
        pass
    try:
        import cupy as cp  # type: ignore[import-not-found]

        if cp.cuda.runtime.getDeviceCount() > 0:
            _CACHED_BACKEND = ("GPU (CuPy)", True)
            return _CACHED_BACKEND
    except Exception:
        pass
    _CACHED_BACKEND = ("CPU (NumPy)", False)
    return _CACHED_BACKEND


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
    compute_backend: str = "CPU (NumPy)"
    corners_ht_home: np.ndarray | None = None
    corners_ht_away: np.ndarray | None = None
    red_cards_home: np.ndarray | None = None
    red_cards_away: np.ndarray | None = None
    penalties_home: np.ndarray | None = None
    penalties_away: np.ndarray | None = None


def _simulate_torch_cuda(
    expectations: MatchExpectations,
    dispersions: LeagueDispersions,
    n_simulations: int,
    seed: int | None,
) -> tuple[np.ndarray, ...] | None:
    """Execute vectorized Monte Carlo sampling on NVIDIA CUDA via PyTorch, returning numpy arrays."""
    try:
        import torch  # type: ignore[import-not-found]

        if not torch.cuda.is_available():
            return None
        dev = torch.device("cuda")
        gen = torch.Generator(device=dev)
        if seed is not None:
            gen.manual_seed(int(seed))

        def _pois(lam: float) -> "torch.Tensor":
            rate = torch.full((n_simulations,), max(1e-6, float(lam)), device=dev, dtype=torch.float32)
            return torch.poisson(rate, generator=gen).to(torch.int64)

        def _nb(r_val: float, mu: "torch.Tensor | float") -> "torch.Tensor":
            mu_t = mu if isinstance(mu, torch.Tensor) else torch.full((n_simulations,), max(1e-6, float(mu)), device=dev, dtype=torch.float32)
            mu_t = torch.clamp(mu_t, min=1e-6)
            r_t = torch.full_like(mu_t, max(1e-3, float(r_val)))
            rate_t = r_t / mu_t
            gamma_sample = torch.distributions.Gamma(r_t, rate_t).sample()
            return torch.poisson(torch.clamp(gamma_sample, min=1e-6), generator=gen).to(torch.int64)

        ht_h = _pois(expectations.lambda_ht_home)
        ht_a = _pois(expectations.lambda_ht_away)
        h2_h = _pois(expectations.lambda_2h_home)
        h2_a = _pois(expectations.lambda_2h_away)
        ft_h = ht_h + h2_h
        ft_a = ht_a + h2_a

        if abs(expectations.dixon_coles_rho) > 1e-9:
            tau = torch.ones((n_simulations,), device=dev, dtype=torch.float32)
            lh = max(1e-6, float(expectations.lambda_home))
            la = max(1e-6, float(expectations.lambda_away))
            rho = float(expectations.dixon_coles_rho)
            m00 = (ft_h == 0) & (ft_a == 0)
            m01 = (ft_h == 0) & (ft_a == 1)
            m10 = (ft_h == 1) & (ft_a == 0)
            m11 = (ft_h == 1) & (ft_a == 1)
            tau[m00] = max(1e-4, 1.0 - lh * la * rho)
            tau[m01] = max(1e-4, 1.0 + lh * rho)
            tau[m10] = max(1e-4, 1.0 + la * rho)
            tau[m11] = max(1e-4, 1.0 - rho)
            probs = tau / tau.sum()
            idx = torch.multinomial(probs, n_simulations, replacement=True, generator=gen)
            ht_h, ht_a, h2_h, h2_a = ht_h[idx], ht_a[idx], h2_h[idx], h2_a[idx]
            ft_h, ft_a = ht_h + h2_h, ht_a + h2_a

        home_tempo = torch.clamp(0.90 + 0.10 * (ft_h.float() / max(0.5, expectations.lambda_home)), 0.75, 1.35)
        away_tempo = torch.clamp(0.90 + 0.10 * (ft_a.float() / max(0.5, expectations.lambda_away)), 0.75, 1.35)

        corners_home = _nb(dispersions.corners.r, expectations.corners_home * home_tempo)
        corners_away = _nb(dispersions.corners.r, expectations.corners_away * away_tempo)
        sot_home = torch.maximum(_nb(dispersions.shots_on_target.r, expectations.sot_home * home_tempo), ft_h)
        sot_away = torch.maximum(_nb(dispersions.shots_on_target.r, expectations.sot_away * away_tempo), ft_a)
        shots_home = torch.maximum(_nb(dispersions.shots.r, expectations.shots_home * home_tempo), sot_home)
        shots_away = torch.maximum(_nb(dispersions.shots.r, expectations.shots_away * away_tempo), sot_away)
        fouls_home = _nb(dispersions.fouls.r, expectations.fouls_home)
        fouls_away = _nb(dispersions.fouls.r, expectations.fouls_away)
        cards_home = _nb(dispersions.cards.r, expectations.cards_home)
        cards_away = _nb(dispersions.cards.r, expectations.cards_away)
        corners_ht_home = torch.distributions.Binomial(corners_home.float(), 0.46).sample().to(torch.int64)
        corners_ht_away = torch.distributions.Binomial(corners_away.float(), 0.46).sample().to(torch.int64)
        red_cards_home = _pois(max(0.01, expectations.red_cards_home))
        red_cards_away = _pois(max(0.01, expectations.red_cards_away))
        penalties_home = _pois(max(0.01, expectations.penalties_home))
        penalties_away = _pois(max(0.01, expectations.penalties_away))

        return tuple(
            arr.cpu().numpy()
            for arr in (
                ht_h, ht_a, h2_h, h2_a, ft_h, ft_a,
                corners_home, corners_away, shots_home, shots_away,
                sot_home, sot_away, fouls_home, fouls_away, cards_home, cards_away,
                corners_ht_home, corners_ht_away, red_cards_home, red_cards_away,
                penalties_home, penalties_away,
            )
        )
    except Exception as exc:
        logger.warning("GPU Monte Carlo fallback to CPU: %s", exc)
        return None


def simulate_match_vectorized(
    expectations: MatchExpectations,
    dispersions: LeagueDispersions,
    barca_is_home: bool,
    n_simulations: int = config.DEFAULT_N_SIMULACIONES,
    seed: int | None = config.DEFAULT_SEED,
    use_gpu: bool = True,
) -> MatchSimulationResult:
    """Run a fully vectorized Monte Carlo simulation of a football match."""
    t0 = time.perf_counter()
    if use_gpu and detect_compute_backend()[1]:
        gpu_out = _simulate_torch_cuda(expectations, dispersions, n_simulations, seed)
        if gpu_out is not None:
            (
                ht_h, ht_a, h2_h, h2_a, ft_h, ft_a,
                corners_home, corners_away, shots_home, shots_away,
                sot_home, sot_away, fouls_home, fouls_away, cards_home, cards_away,
                corners_ht_home, corners_ht_away, red_cards_home, red_cards_away,
                penalties_home, penalties_away,
            ) = gpu_out
            return MatchSimulationResult(
                n_simulations=n_simulations,
                elapsed_seconds=time.perf_counter() - t0,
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
                compute_backend="GPU (CUDA)",
                corners_ht_home=corners_ht_home,
                corners_ht_away=corners_ht_away,
                red_cards_home=red_cards_home,
                red_cards_away=red_cards_away,
                penalties_home=penalties_home,
                penalties_away=penalties_away,
            )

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

    # 7. First-half corners, red cards, and penalties
    corners_ht_home = rng.binomial(corners_home, 0.46)
    corners_ht_away = rng.binomial(corners_away, 0.46)
    red_cards_home = rng.poisson(max(0.01, expectations.red_cards_home), size=n_simulations)
    red_cards_away = rng.poisson(max(0.01, expectations.red_cards_away), size=n_simulations)
    penalties_home = rng.poisson(max(0.01, expectations.penalties_home), size=n_simulations)
    penalties_away = rng.poisson(max(0.01, expectations.penalties_away), size=n_simulations)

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
        corners_ht_home=corners_ht_home,
        corners_ht_away=corners_ht_away,
        red_cards_home=red_cards_home,
        red_cards_away=red_cards_away,
        penalties_home=penalties_home,
        penalties_away=penalties_away,
    )
