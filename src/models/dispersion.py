"""Negative Binomial dispersion estimation and correlation utilities."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class DispersionParams:
    """Negative Binomial parameters (r, p) and empirical variance-to-mean ratio."""

    r: float
    mean: float
    variance: float

    def p_for_mean(self, mu: float) -> float:
        """Compute success probability p = r / (r + mu) for a given mean mu."""
        mu_pos = max(1e-6, float(mu))
        return float(self.r / (self.r + mu_pos))


def estimate_negbin_r(values: pd.Series | np.ndarray, default_r: float = 12.0) -> DispersionParams:
    """Estimate Negative Binomial shape parameter r = mean^2 / (var - mean).

    Falls back to a high r (near-Poisson) if empirical variance <= mean.
    """
    arr = np.asarray(values, dtype=float)
    arr = arr[~np.isnan(arr)]
    if arr.size < 5:
        mean = float(np.mean(arr)) if arr.size > 0 else 5.0
        return DispersionParams(r=default_r, mean=mean, variance=mean)

    mean = float(np.mean(arr))
    var = float(np.var(arr, ddof=1))
    if mean <= 0.0:
        return DispersionParams(r=default_r, mean=0.0, variance=0.0)

    excess_var = var - mean
    if excess_var <= 1e-4:
        # Near-Poisson when no overdispersion is observed
        r = max(default_r, 50.0)
    else:
        r = float(np.clip((mean * mean) / excess_var, 1.5, 100.0))

    return DispersionParams(r=r, mean=mean, variance=var)


@dataclass(frozen=True)
class LeagueDispersions:
    """Estimated dispersion parameters for count markets in the league."""

    corners: DispersionParams
    shots: DispersionParams
    shots_on_target: DispersionParams
    fouls: DispersionParams
    cards: DispersionParams


def estimate_league_dispersions(df: pd.DataFrame) -> LeagueDispersions:
    """Estimate Negative Binomial dispersion parameters from historical match data."""
    corners_all = pd.concat([df["HC"], df["AC"]], ignore_index=True)
    shots_all = pd.concat([df["HS"], df["AS"]], ignore_index=True)
    sot_all = pd.concat([df["HST"], df["AST"]], ignore_index=True)
    fouls_all = pd.concat([df["HF"], df["AF"]], ignore_index=True)
    cards_all = pd.concat(
        [df["HY"].fillna(0) + df["HR"].fillna(0), df["AY"].fillna(0) + df["AR"].fillna(0)],
        ignore_index=True,
    )

    return LeagueDispersions(
        corners=estimate_negbin_r(corners_all, default_r=10.0),
        shots=estimate_negbin_r(shots_all, default_r=12.0),
        shots_on_target=estimate_negbin_r(sot_all, default_r=8.0),
        fouls=estimate_negbin_r(fouls_all, default_r=15.0),
        cards=estimate_negbin_r(cards_all, default_r=8.0),
    )
