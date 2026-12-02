"""Out-of-sample backtesting for FC Barcelona LaLiga matches (Brier Score, Log-Loss, Goal Bias)."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

import config
from src.analytics.markets import compute_all_markets
from src.models.dispersion import estimate_league_dispersions
from src.models.team_strength import estimate_match_expectations
from src.simulation.monte_carlo import simulate_match_vectorized


@dataclass(frozen=True)
class BacktestMatchRow:
    """Out-of-sample prediction vs actual outcome for a single historical match."""

    season: str
    date: str
    home_team: str
    away_team: str
    actual_score: str
    actual_1x2: str
    p_home: float
    p_draw: float
    p_away: float
    brier_1x2: float
    log_loss_1x2: float
    p_over_2_5: float
    actual_over_2_5: bool
    brier_over_2_5: float
    p_btts: float
    actual_btts: bool
    brier_btts: float
    pred_total_goals: float
    actual_total_goals: int
    goal_bias: float
    pred_barca_goals: float
    actual_barca_goals: int
    barca_goal_bias: float


@dataclass(frozen=True)
class BacktestSummary:
    """Aggregate out-of-sample backtest metrics."""

    n_matches: int
    mean_brier_1x2: float
    mean_log_loss_1x2: float
    mean_brier_over_2_5: float
    mean_brier_btts: float
    mean_goal_bias: float
    mean_barca_goal_bias: float
    matches: list[BacktestMatchRow]


def run_barca_backtest(
    matches_df: pd.DataFrame,
    temporada: str | None = None,
    last_n: int = 25,
    n_simulations: int = 25_000,
    seed: int = config.DEFAULT_SEED,
) -> BacktestSummary:
    """Evaluate model calibration on the last N completed FC Barcelona matches.

    When temporada is None, evaluates across all loaded seasons (e.g. 2526 + 2627).
    Strictly out-of-sample: each match on date D is predicted using only matches with Date < D.
    """
    df = matches_df.copy()
    df["Date"] = pd.to_datetime(df["Date"])
    df = df.sort_values("Date").reset_index(drop=True)

    target_df = df[df["Season"] == str(temporada)] if (temporada and "Season" in df.columns) else df
    barca_matches = target_df[
        (target_df["HomeTeam"] == "Barcelona") | (target_df["AwayTeam"] == "Barcelona")
    ].tail(last_n)

    if barca_matches.empty:
        raise ValueError("No completed Barcelona matches found for backtest.")

    rows: list[BacktestMatchRow] = []
    for idx, m in barca_matches.iterrows():
        match_date = m["Date"]
        match_season = str(m["Season"]) if "Season" in m else config.DEFAULT_TEMPORADA
        hist_df = df[df["Date"] < match_date]
        if hist_df.empty:
            continue

        home_team = str(m["HomeTeam"])
        away_team = str(m["AwayTeam"])
        barca_is_home = home_team == "Barcelona"

        exp = estimate_match_expectations(
            hist_df,
            home_team=home_team,
            away_team=away_team,
            current_season=match_season,
            ref_date=match_date,
        )
        disp = estimate_league_dispersions(hist_df)
        sim = simulate_match_vectorized(
            exp,
            disp,
            barca_is_home=barca_is_home,
            n_simulations=n_simulations,
            seed=seed + int(idx),
        )
        markets = compute_all_markets(sim)
        res_1x2 = markets["result_markets"][:3]
        p_h = res_1x2[0].probability
        p_d = res_1x2[1].probability
        p_a = res_1x2[2].probability

        hg = int(m["FTHG"])
        ag = int(m["FTAG"])
        if hg > ag:
            actual_1x2 = "1"
            y = np.array([1.0, 0.0, 0.0])
            p_actual = p_h
        elif hg == ag:
            actual_1x2 = "X"
            y = np.array([0.0, 1.0, 0.0])
            p_actual = p_d
        else:
            actual_1x2 = "2"
            y = np.array([0.0, 0.0, 1.0])
            p_actual = p_a

        p_vec = np.array([p_h, p_d, p_a])
        brier_1x2 = float(np.sum((p_vec - y) ** 2))
        log_loss = float(-np.log(max(1e-6, p_actual)))

        p_o25 = markets["flat_probs"]["Total Over 2.5"]
        actual_o25 = (hg + ag) > 2.5
        brier_o25 = float((p_o25 - (1.0 if actual_o25 else 0.0)) ** 2)

        p_btts = markets["flat_probs"]["BTTS Si"]
        actual_btts = (hg >= 1) and (ag >= 1)
        brier_btts = float((p_btts - (1.0 if actual_btts else 0.0)) ** 2)

        pred_h = markets["meta"]["expected_goals_home"]
        pred_a = markets["meta"]["expected_goals_away"]
        pred_tot = pred_h + pred_a
        actual_tot = hg + ag
        pred_barca = pred_h if barca_is_home else pred_a
        actual_barca = hg if barca_is_home else ag

        rows.append(
            BacktestMatchRow(
                season=match_season,
                date=match_date.strftime("%Y-%m-%d"),
                home_team=home_team,
                away_team=away_team,
                actual_score=f"{hg}-{ag}",
                actual_1x2=actual_1x2,
                p_home=p_h,
                p_draw=p_d,
                p_away=p_a,
                brier_1x2=brier_1x2,
                log_loss_1x2=log_loss,
                p_over_2_5=p_o25,
                actual_over_2_5=actual_o25,
                brier_over_2_5=brier_o25,
                p_btts=p_btts,
                actual_btts=actual_btts,
                brier_btts=brier_btts,
                pred_total_goals=pred_tot,
                actual_total_goals=actual_tot,
                goal_bias=pred_tot - actual_tot,
                pred_barca_goals=pred_barca,
                actual_barca_goals=actual_barca,
                barca_goal_bias=pred_barca - actual_barca,
            )
        )

    if not rows:
        raise ValueError("Backtest could not evaluate any matches.")

    return BacktestSummary(
        n_matches=len(rows),
        mean_brier_1x2=float(np.mean([r.brier_1x2 for r in rows])),
        mean_log_loss_1x2=float(np.mean([r.log_loss_1x2 for r in rows])),
        mean_brier_over_2_5=float(np.mean([r.brier_over_2_5 for r in rows])),
        mean_brier_btts=float(np.mean([r.brier_btts for r in rows])),
        mean_goal_bias=float(np.mean([r.goal_bias for r in rows])),
        mean_barca_goal_bias=float(np.mean([r.barca_goal_bias for r in rows])),
        matches=rows,
    )
