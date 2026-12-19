"""Team attack/defense strength estimation with time decay, Bayesian shrinkage, and Dixon-Coles."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

import config
from src.scrapers.football_data import normalize_team_name


@dataclass(frozen=True)
class MatchExpectations:
    """Expected match parameters for Home vs Away before Monte Carlo simulation."""

    home_team: str
    away_team: str
    lambda_home: float
    lambda_away: float
    lambda_ht_home: float
    lambda_ht_away: float
    lambda_2h_home: float
    lambda_2h_away: float
    dixon_coles_rho: float
    corners_home: float
    corners_away: float
    shots_home: float
    shots_away: float
    sot_home: float
    sot_away: float
    fouls_home: float
    fouls_away: float
    cards_home: float
    cards_away: float
    referee_factor: float
    league_avg_shots: float
    home_shots_conceded_factor: float
    away_shots_conceded_factor: float
    home_matches_used: int
    away_matches_used: int
    red_cards_home: float = 0.10
    red_cards_away: float = 0.12
    penalties_home: float = 0.16
    penalties_away: float = 0.12


def _weighted_mean(values: np.ndarray, weights: np.ndarray, fallback: float) -> float:
    mask = ~np.isnan(values) & (weights > 0)
    if not np.any(mask):
        return fallback
    w_sum = float(np.sum(weights[mask]))
    if w_sum <= 0.0:
        return fallback
    return float(np.sum(values[mask] * weights[mask]) / w_sum)


def _compute_time_weights(dates: pd.Series, ref_date: pd.Timestamp, xi: float) -> np.ndarray:
    days_elapsed = np.maximum(0.0, (ref_date - dates).dt.total_seconds().to_numpy() / 86400.0)
    return np.exp(-xi * days_elapsed)


def _shrink(team_val: float, n_eff: float, prior_val: float, min_matches: int) -> float:
    """Bayesian shrinkage toward prior_val when effective sample size is small."""
    alpha = min(1.0, max(0.0, n_eff / float(min_matches)))
    return alpha * team_val + (1.0 - alpha) * prior_val


def dixon_coles_tau(
    x: np.ndarray,
    y: np.ndarray,
    lambda_h: float,
    lambda_a: float,
    rho: float,
) -> np.ndarray:
    """Vectorized Dixon-Coles low-score correlation adjustment tau(x, y)."""
    tau = np.ones_like(x, dtype=float)
    mask_00 = (x == 0) & (y == 0)
    mask_10 = (x == 1) & (y == 0)
    mask_01 = (x == 0) & (y == 1)
    mask_11 = (x == 1) & (y == 1)

    tau[mask_00] = max(0.01, 1.0 - lambda_h * lambda_a * rho)
    tau[mask_10] = max(0.01, 1.0 + lambda_a * rho)
    tau[mask_01] = max(0.01, 1.0 + lambda_h * rho)
    tau[mask_11] = max(0.01, 1.0 - rho)
    return tau


def estimate_match_expectations(
    matches_df: pd.DataFrame,
    home_team: str,
    away_team: str,
    current_season: str = config.DEFAULT_TEMPORADA,
    ref_date: pd.Timestamp | None = None,
    xi: float | None = None,
    min_matches_shrinkage: int | None = None,
    referee_factor: float = 1.0,
    referee_fouls_factor: float = 1.0,
    rho: float = config.DEFAULT_DIXON_COLES_RHO,
) -> MatchExpectations:
    """Estimate expected goals (FT/1H/2H), corners, shots, fouls, and cards for Home vs Away."""
    xi_val = config.TIME_DECAY_XI if xi is None else xi
    min_m_val = config.MIN_MATCHES_FULL_WEIGHT if min_matches_shrinkage is None else min_matches_shrinkage
    df = matches_df.copy()
    if df.empty:
        raise ValueError("Cannot estimate expectations from empty matches DataFrame.")

    home_canon = normalize_team_name(home_team)
    away_canon = normalize_team_name(away_team)

    df["Date"] = pd.to_datetime(df["Date"])
    if ref_date is None:
        ref_date = df["Date"].max()
    else:
        df = df[df["Date"] < ref_date].copy()
        if df.empty:
            raise ValueError(f"No historical matches strictly before {ref_date}.")

    weights = _compute_time_weights(df["Date"], ref_date, xi=xi_val)
    df = df.assign(_w=weights)

    # Prefer current season for league baselines if enough matches exist
    curr_df = df[df["Season"] == str(current_season)] if "Season" in df.columns else df
    base_df = curr_df if len(curr_df) >= 20 else df

    has_xg = "HxG" in base_df.columns and "AxG" in base_df.columns and base_df["HxG"].notna().sum() >= 10

    # League averages (home & away)
    lg_home_goals = _weighted_mean(base_df["FTHG"].to_numpy(float), base_df["_w"].to_numpy(float), 1.45)
    lg_away_goals = _weighted_mean(base_df["FTAG"].to_numpy(float), base_df["_w"].to_numpy(float), 1.15)
    if has_xg:
        lg_home_xg = _weighted_mean(base_df["HxG"].to_numpy(float), base_df["_w"].to_numpy(float), lg_home_goals)
        lg_away_xg = _weighted_mean(base_df["AxG"].to_numpy(float), base_df["_w"].to_numpy(float), lg_away_goals)
        lg_home_att = config.XG_WEIGHT * lg_home_xg + config.ACTUAL_GOALS_WEIGHT * lg_home_goals
        lg_away_att = config.XG_WEIGHT * lg_away_xg + config.ACTUAL_GOALS_WEIGHT * lg_away_goals
    else:
        lg_home_att = lg_home_goals
        lg_away_att = lg_away_goals

    lg_ht_home_share = float(
        np.clip(
            _weighted_mean(base_df["HTHG"].to_numpy(float), base_df["_w"].to_numpy(float), 0.65)
            / max(0.1, lg_home_goals),
            0.25,
            0.65,
        )
    )
    lg_ht_away_share = float(
        np.clip(
            _weighted_mean(base_df["HTAG"].to_numpy(float), base_df["_w"].to_numpy(float), 0.50)
            / max(0.1, lg_away_goals),
            0.25,
            0.65,
        )
    )

    lg_home_corners = _weighted_mean(base_df["HC"].to_numpy(float), base_df["_w"].to_numpy(float), 5.2)
    lg_away_corners = _weighted_mean(base_df["AC"].to_numpy(float), base_df["_w"].to_numpy(float), 4.3)
    lg_home_shots = _weighted_mean(base_df["HS"].to_numpy(float), base_df["_w"].to_numpy(float), 13.0)
    lg_away_shots = _weighted_mean(base_df["AS"].to_numpy(float), base_df["_w"].to_numpy(float), 10.5)
    lg_home_sot = _weighted_mean(base_df["HST"].to_numpy(float), base_df["_w"].to_numpy(float), 4.5)
    lg_away_sot = _weighted_mean(base_df["AST"].to_numpy(float), base_df["_w"].to_numpy(float), 3.6)
    lg_home_fouls = _weighted_mean(base_df["HF"].to_numpy(float), base_df["_w"].to_numpy(float), 12.0)
    lg_away_fouls = _weighted_mean(base_df["AF"].to_numpy(float), base_df["_w"].to_numpy(float), 12.5)

    base_hc = base_df["HY"].fillna(0).to_numpy(float) + base_df["HR"].fillna(0).to_numpy(float)
    base_ac = base_df["AY"].fillna(0).to_numpy(float) + base_df["AR"].fillna(0).to_numpy(float)
    lg_home_cards = _weighted_mean(base_hc, base_df["_w"].to_numpy(float), 2.2)
    lg_away_cards = _weighted_mean(base_ac, base_df["_w"].to_numpy(float), 2.4)

    def _team_venue_stats(team: str, is_home: bool) -> dict[str, float]:
        sub = df[df["HomeTeam"] == team] if is_home else df[df["AwayTeam"] == team]
        n_matches = len(sub)
        if n_matches == 0:
            return {
                "n": 0.0,
                "att": lg_home_att if is_home else lg_away_att,
                "def": lg_away_att if is_home else lg_home_att,
                "ht_share": lg_ht_home_share if is_home else lg_ht_away_share,
                "corners_for": lg_home_corners if is_home else lg_away_corners,
                "corners_ag": lg_away_corners if is_home else lg_home_corners,
                "shots_for": lg_home_shots if is_home else lg_away_shots,
                "shots_ag": lg_away_shots if is_home else lg_home_shots,
                "sot_for": lg_home_sot if is_home else lg_away_sot,
                "sot_ag": lg_away_sot if is_home else lg_home_sot,
                "fouls_for": lg_home_fouls if is_home else lg_away_fouls,
                "fouls_ag": lg_away_fouls if is_home else lg_home_fouls,
                "cards_for": lg_home_cards if is_home else lg_away_cards,
                "cards_ag": lg_away_cards if is_home else lg_home_cards,
            }

        w = sub["_w"].to_numpy(float)
        gf_col, ga_col = ("FTHG", "FTAG") if is_home else ("FTAG", "FTHG")
        ht_col = "HTHG" if is_home else "HTAG"
        xg_f_col, xg_a_col = ("HxG", "AxG") if is_home else ("AxG", "HxG")
        cf_col, ca_col = ("HC", "AC") if is_home else ("AC", "HC")
        sf_col, sa_col = ("HS", "AS") if is_home else ("AS", "HS")
        stf_col, sta_col = ("HST", "AST") if is_home else ("AST", "HST")
        ff_col, fa_col = ("HF", "AF") if is_home else ("AF", "HF")
        yf_col, rf_col = ("HY", "HR") if is_home else ("AY", "AR")
        ya_col, ra_col = ("AY", "AR") if is_home else ("HY", "HR")

        prior_att = lg_home_att if is_home else lg_away_att
        prior_def = lg_away_att if is_home else lg_home_att

        gf = _weighted_mean(sub[gf_col].to_numpy(float), w, prior_att)
        ga = _weighted_mean(sub[ga_col].to_numpy(float), w, prior_def)

        if has_xg and sub[xg_f_col].notna().sum() >= 2:
            xgf = _weighted_mean(sub[xg_f_col].to_numpy(float), w, gf)
            xga = _weighted_mean(sub[xg_a_col].to_numpy(float), w, ga)
            att_raw = config.XG_WEIGHT * xgf + config.ACTUAL_GOALS_WEIGHT * gf
            def_raw = config.XG_WEIGHT * xga + config.ACTUAL_GOALS_WEIGHT * ga
        else:
            att_raw = gf
            def_raw = ga

        ht_goals = _weighted_mean(sub[ht_col].to_numpy(float), w, gf * 0.44)
        ht_share_raw = float(np.clip(ht_goals / max(0.15, gf), 0.25, 0.65))

        cf = _weighted_mean(sub[cf_col].to_numpy(float), w, lg_home_corners if is_home else lg_away_corners)
        ca = _weighted_mean(sub[ca_col].to_numpy(float), w, lg_away_corners if is_home else lg_home_corners)
        sf = _weighted_mean(sub[sf_col].to_numpy(float), w, lg_home_shots if is_home else lg_away_shots)
        sa = _weighted_mean(sub[sa_col].to_numpy(float), w, lg_away_shots if is_home else lg_home_shots)
        stf = _weighted_mean(sub[stf_col].to_numpy(float), w, lg_home_sot if is_home else lg_away_sot)
        sta = _weighted_mean(sub[sta_col].to_numpy(float), w, lg_away_sot if is_home else lg_home_sot)
        ff = _weighted_mean(sub[ff_col].to_numpy(float), w, lg_home_fouls if is_home else lg_away_fouls)
        fa = _weighted_mean(sub[fa_col].to_numpy(float), w, lg_away_fouls if is_home else lg_home_fouls)

        cards_f = _weighted_mean(
            sub[yf_col].fillna(0).to_numpy(float) + sub[rf_col].fillna(0).to_numpy(float),
            w,
            lg_home_cards if is_home else lg_away_cards,
        )
        cards_a = _weighted_mean(
            sub[ya_col].fillna(0).to_numpy(float) + sub[ra_col].fillna(0).to_numpy(float),
            w,
            lg_away_cards if is_home else lg_home_cards,
        )

        # Effective sample size in current season for shrinkage
        curr_sub = sub[sub["Season"] == str(current_season)] if "Season" in sub.columns else sub
        n_eff = float(len(curr_sub)) if len(curr_sub) > 0 else float(len(sub)) * 0.5

        return {
            "n": float(n_matches),
            "att": _shrink(att_raw, n_eff, prior_att, min_m_val),
            "def": _shrink(def_raw, n_eff, prior_def, min_m_val),
            "ht_share": _shrink(ht_share_raw, n_eff, lg_ht_home_share if is_home else lg_ht_away_share, min_m_val),
            "corners_for": _shrink(cf, n_eff, lg_home_corners if is_home else lg_away_corners, min_m_val),
            "corners_ag": _shrink(ca, n_eff, lg_away_corners if is_home else lg_home_corners, min_m_val),
            "shots_for": _shrink(sf, n_eff, lg_home_shots if is_home else lg_away_shots, min_m_val),
            "shots_ag": _shrink(sa, n_eff, lg_away_shots if is_home else lg_home_shots, min_m_val),
            "sot_for": _shrink(stf, n_eff, lg_home_sot if is_home else lg_away_sot, min_m_val),
            "sot_ag": _shrink(sta, n_eff, lg_away_sot if is_home else lg_home_sot, min_m_val),
            "fouls_for": _shrink(ff, n_eff, lg_home_fouls if is_home else lg_away_fouls, min_m_val),
            "fouls_ag": _shrink(fa, n_eff, lg_away_fouls if is_home else lg_home_fouls, min_m_val),
            "cards_for": _shrink(cards_f, n_eff, lg_home_cards if is_home else lg_away_cards, min_m_val),
            "cards_ag": _shrink(cards_a, n_eff, lg_away_cards if is_home else lg_home_cards, min_m_val),
        }

    h = _team_venue_stats(home_canon, is_home=True)
    a = _team_venue_stats(away_canon, is_home=False)

    # Damped multiplicative Poisson strength model to prevent extreme ratio blowups
    beta = config.STRENGTH_DAMPING_EXP
    h_att_r = float(np.clip(h["att"] / max(0.2, lg_home_att), *config.ATT_RATIO_BOUNDS)) ** beta
    a_def_r = float(np.clip(a["def"] / max(0.2, lg_home_att), *config.DEF_RATIO_BOUNDS)) ** beta
    a_att_r = float(np.clip(a["att"] / max(0.2, lg_away_att), *config.ATT_RATIO_BOUNDS)) ** beta
    h_def_r = float(np.clip(h["def"] / max(0.2, lg_away_att), *config.DEF_RATIO_BOUNDS)) ** beta

    lambda_home = float(np.clip(lg_home_att * h_att_r * a_def_r, *config.LAMBDA_HOME_BOUNDS))
    lambda_away = float(np.clip(lg_away_att * a_att_r * h_def_r, *config.LAMBDA_AWAY_BOUNDS))

    lambda_ht_home = lambda_home * h["ht_share"]
    lambda_2h_home = lambda_home * (1.0 - h["ht_share"])
    lambda_ht_away = lambda_away * a["ht_share"]
    lambda_2h_away = lambda_away * (1.0 - a["ht_share"])

    corners_home = float(np.clip((h["corners_for"] * a["corners_ag"]) / max(1.0, lg_home_corners), 1.5, 11.0))
    corners_away = float(np.clip((a["corners_for"] * h["corners_ag"]) / max(1.0, lg_away_corners), 1.0, 10.0))

    shots_home = float(np.clip((h["shots_for"] * a["shots_ag"]) / max(3.0, lg_home_shots), 4.0, 26.0))
    shots_away = float(np.clip((a["shots_for"] * h["shots_ag"]) / max(3.0, lg_away_shots), 3.0, 24.0))

    sot_home = float(np.clip((h["sot_for"] * a["sot_ag"]) / max(1.0, lg_home_sot), 1.5, 12.0))
    sot_away = float(np.clip((a["sot_for"] * h["sot_ag"]) / max(1.0, lg_away_sot), 1.0, 10.0))

    fouls_home = float(
        np.clip(((h["fouls_for"] * a["fouls_ag"]) / max(3.0, lg_home_fouls)) * referee_fouls_factor, 5.0, 22.0)
    )
    fouls_away = float(
        np.clip(((a["fouls_for"] * h["fouls_ag"]) / max(3.0, lg_away_fouls)) * referee_fouls_factor, 5.0, 22.0)
    )

    cards_home = float(
        np.clip(((h["cards_for"] * a["cards_ag"]) / max(0.5, lg_home_cards)) * referee_factor, 0.5, 6.0)
    )
    cards_away = float(
        np.clip(((a["cards_for"] * h["cards_ag"]) / max(0.5, lg_away_cards)) * referee_factor, 0.5, 6.0)
    )

    avg_shots_match = 0.5 * (lg_home_shots + lg_away_shots)
    home_conceded_factor = float(np.clip(h["shots_ag"] / max(3.0, lg_away_shots), 0.65, 1.55))
    away_conceded_factor = float(np.clip(a["shots_ag"] / max(3.0, lg_home_shots), 0.65, 1.55))

    return MatchExpectations(
        home_team=home_canon,
        away_team=away_canon,
        lambda_home=lambda_home,
        lambda_away=lambda_away,
        lambda_ht_home=lambda_ht_home,
        lambda_ht_away=lambda_ht_away,
        lambda_2h_home=lambda_2h_home,
        lambda_2h_away=lambda_2h_away,
        dixon_coles_rho=rho,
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
        referee_factor=referee_factor,
        league_avg_shots=avg_shots_match,
        home_shots_conceded_factor=home_conceded_factor,
        away_shots_conceded_factor=away_conceded_factor,
        home_matches_used=int(h["n"]),
        away_matches_used=int(a["n"]),
    )


@dataclass(frozen=True)
class XIImpactFactors:
    """Relative strength multipliers of the active XI vs the club's standard season XI."""

    attack_factor: float = 1.0
    defense_factor: float = 1.0
    shots_factor: float = 1.0
    cards_factor: float = 1.0
    attack_pct: float = 0.0
    defense_pct: float = 0.0
    shots_pct: float = 0.0
    cards_pct: float = 0.0

    def to_dict(self) -> dict[str, float]:
        return {
            "attack_pct": self.attack_pct,
            "defense_pct": self.defense_pct,
            "shots_pct": self.shots_pct,
            "cards_pct": self.cards_pct,
        }


def compute_xi_impact(
    starters_with_mins: list[tuple[Any, float]],
    full_squad: list[Any],
    tactical_slots: dict[str, dict[str, Any]] | None = None,
) -> XIImpactFactors:
    """Compare active 11 starters against the club's standard season XI."""
    if not starters_with_mins or len(full_squad) < 11:
        return XIImpactFactors()

    from src.simulation.player_sim import effective_player_rates

    slots = tactical_slots or {}
    max_mins = max((float(getattr(p, "minutes", 0.0)) for p in full_squad), default=900.0)
    max_mins = max(450.0, max_mins)

    def _score_xi(players_list: list[Any]) -> tuple[float, float, float, float]:
        off_total = 0.0
        sh_total = 0.0
        def_total = 0.0
        card_total = 0.0
        for p in players_list:
            mins = max(0.0, float(getattr(p, "minutes", 0.0)))
            rel = min(1.0, max(0.28, (mins / (max_mins * 0.45)) ** 0.5))
            xg_90, xa_90, shots_90, sot_90, yc_90 = effective_player_rates(p, "")
            pos = str(getattr(p, "position", "M")).upper()
            if pos != "G":
                off_total += (xg_90 * 2.2 + xa_90 * 1.1 + sot_90 * 0.45 + shots_90 * 0.12) * (0.45 + 0.55 * rel)
                sh_total += (shots_90 * 0.6 + sot_90 * 1.2) * (0.45 + 0.55 * rel)
            if pos == "G":
                def_w = 1.35
            elif pos == "D":
                def_w = 1.15
            elif pos == "M":
                def_w = 0.80
            else:
                def_w = 0.40
            def_total += def_w * (0.35 + 0.65 * rel)
            card_total += yc_90
        return max(0.25, off_total), max(0.5, sh_total), max(1.0, def_total), max(0.3, card_total)

    # Standard season XI: match active tactical position counts (fallback 1G, 4D, 3M, 3F)
    active_players = [p for p, _ in starters_with_mins[:11]]
    pos_counts: dict[str, int] = {"G": 0, "D": 0, "M": 0, "F": 0}
    for p in active_players:
        pk = str(getattr(p, "position", "M")).upper()
        pos_counts[pk if pk in pos_counts else "M"] += 1
    if sum(pos_counts.values()) != 11:
        pos_counts = {"G": 1, "D": 4, "M": 3, "F": 3}

    by_mins = sorted(full_squad, key=lambda x: (-float(getattr(x, "minutes", 0.0)), -int(getattr(x, "starts", 0))))
    std_xi: list[Any] = []
    used_std: set[str] = set()
    for pos_code in ("G", "D", "M", "F"):
        need = pos_counts[pos_code]
        cnt = 0
        for p in by_mins:
            if cnt >= need:
                break
            if p.name not in used_std and str(getattr(p, "position", "M")).upper() == pos_code:
                std_xi.append(p)
                used_std.add(p.name)
                cnt += 1
    for p in by_mins:
        if len(std_xi) >= 11:
            break
        if p.name not in used_std:
            std_xi.append(p)
            used_std.add(p.name)
    act_off, act_sh, act_def, act_cd = _score_xi(active_players)
    base_off, base_sh, base_def, base_cd = _score_xi(std_xi[:11])

    atk_f = float(np.clip((act_off / base_off) ** 0.75, 0.65, 1.15))
    sh_f = float(np.clip((act_sh / base_sh) ** 0.70, 0.70, 1.18))
    def_f = float(np.clip((base_def / act_def) ** 0.60, 0.85, 1.25))
    cd_f = float(np.clip((act_cd / base_cd) ** 0.65, 0.82, 1.25))

    return XIImpactFactors(
        attack_factor=round(atk_f, 4),
        defense_factor=round(def_f, 4),
        shots_factor=round(sh_f, 4),
        cards_factor=round(cd_f, 4),
        attack_pct=round((atk_f - 1.0) * 100.0, 1),
        defense_pct=round((1.0 - def_f) * 100.0, 1),
        shots_pct=round((sh_f - 1.0) * 100.0, 1),
        cards_pct=round((cd_f - 1.0) * 100.0, 1),
    )
