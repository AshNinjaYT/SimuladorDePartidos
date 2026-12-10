"""Mathematical coherence and invariant tests for the Monte Carlo simulation engine."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from src.analytics.ev_calculator import evaluar_cuotas
from src.analytics.markets import compute_all_markets
from src.models.dispersion import estimate_league_dispersions
from src.models.team_strength import estimate_match_expectations
from src.scrapers.player_stats import PlayerStats, select_probable_lineup
from src.simulation.monte_carlo import simulate_match_vectorized
from src.simulation.player_sim import simulate_team_players_vectorized


def _synthetic_league_df() -> pd.DataFrame:
    rng = np.random.default_rng(123)
    dates = pd.date_range("2026-08-15", periods=40, freq="3D")
    teams = ["Barcelona", "Deportivo La Coruna", "Real Madrid", "Atletico Madrid", "Sevilla", "Valencia"]
    rows = []
    for i, d in enumerate(dates):
        ht = teams[i % len(teams)]
        at = teams[(i + 1) % len(teams)]
        hg = int(rng.poisson(1.6 if ht == "Barcelona" else 1.3))
        ag = int(rng.poisson(1.4 if at == "Barcelona" else 1.0))
        ht_h = int(rng.binomial(hg, 0.45)) if hg > 0 else 0
        ht_a = int(rng.binomial(ag, 0.45)) if ag > 0 else 0
        sot_h = hg + int(rng.poisson(3.0))
        sot_a = ag + int(rng.poisson(2.5))
        sh_h = sot_h + int(rng.poisson(7.0))
        sh_a = sot_a + int(rng.poisson(6.0))
        rows.append(
            {
                "Season": "2627",
                "Date": d,
                "HomeTeam": ht,
                "AwayTeam": at,
                "FTHG": hg,
                "FTAG": ag,
                "HTHG": ht_h,
                "HTAG": ht_a,
                "HxG": max(0.1, hg + rng.normal(0, 0.3)),
                "AxG": max(0.1, ag + rng.normal(0, 0.3)),
                "HS": sh_h,
                "AS": sh_a,
                "HST": sot_h,
                "AST": sot_a,
                "HC": int(rng.poisson(5.5)),
                "AC": int(rng.poisson(4.2)),
                "HF": int(rng.poisson(11.5)),
                "AF": int(rng.poisson(12.5)),
                "HY": int(rng.poisson(2.0)),
                "AY": int(rng.poisson(2.3)),
                "HR": 0,
                "AR": 0,
            }
        )
    return pd.DataFrame(rows)


def _synthetic_players(team: str) -> list[PlayerStats]:
    players = [
        PlayerStats(
            name=f"{team} GK",
            team=team,
            position="G",
            minutes=900,
            appearances=10,
            starts=10,
            sub_ins=0,
            goals=0,
            assists=0,
            xg=0,
            xa=0,
            shots=0,
            shots_on_target=0,
            fouls_committed=0,
            yellow_cards=1,
            red_cards=0,
            xg_per_90=0.0,
            xa_per_90=0.0,
            shots_per_90=0.0,
            sot_per_90=0.0,
            fouls_per_90=0.0,
            yellow_per_90=0.1,
            source="test",
        )
    ]
    for i in range(1, 15):
        pos = "F" if i <= 3 else "M" if i <= 8 else "D"
        xg90 = 0.55 if pos == "F" else 0.18 if pos == "M" else 0.04
        players.append(
            PlayerStats(
                name=f"{team} Player {i}",
                team=team,
                position=pos,
                minutes=900 - i * 40,
                appearances=10,
                starts=max(1, 10 - i // 3),
                sub_ins=i // 3,
                goals=float(max(0, 5 - i)),
                assists=float(max(0, 4 - i // 2)),
                xg=xg90 * 8,
                xa=0.2 * 8,
                shots=20.0,
                shots_on_target=8.0,
                fouls_committed=8.0,
                yellow_cards=2.0,
                red_cards=0.0,
                xg_per_90=xg90,
                xa_per_90=0.20 if pos != "D" else 0.05,
                shots_per_90=2.4 if pos == "F" else 1.2,
                sot_per_90=1.0 if pos == "F" else 0.4,
                fouls_per_90=0.9,
                yellow_per_90=0.18,
                source="test",
            )
        )
    return players


def test_monte_carlo_invariants_and_speed() -> None:
    df = _synthetic_league_df()
    exp = estimate_match_expectations(df, home_team="Deportivo La Coruna", away_team="Barcelona")
    disp = estimate_league_dispersions(df)

    n_sim = 100_000
    sim = simulate_match_vectorized(exp, disp, barca_is_home=False, n_simulations=n_sim, seed=42)

    assert sim.elapsed_seconds < 1.0, f"Simulation took {sim.elapsed_seconds:.3f}s (> 1.0s)"

    # Goals 1H + 2H == FT in every simulation
    assert np.array_equal(sim.goals_ft_home, sim.goals_ht_home + sim.goals_2h_home)
    assert np.array_equal(sim.goals_ft_away, sim.goals_ht_away + sim.goals_2h_away)

    # Shots >= SOT >= Goals in every simulation
    assert np.all(sim.sot_home >= sim.goals_ft_home)
    assert np.all(sim.shots_home >= sim.sot_home)
    assert np.all(sim.sot_away >= sim.goals_ft_away)
    assert np.all(sim.shots_away >= sim.sot_away)

    # Player invariants
    barca_players = _synthetic_players("Barcelona")
    starters, subs, excluded = select_probable_lineup(barca_players)
    assert excluded == []
    p_sim = simulate_team_players_vectorized(
        team_name="Barcelona",
        team_goals_sim=sim.goals_ft_away,
        starters_with_mins=starters,
        subs_with_mins=subs,
        opponent_shots_conceded_factor=exp.home_shots_conceded_factor,
        seed=42,
    )

    total_player_goals = sum((p.goals for p in p_sim.players), np.zeros(n_sim, dtype=int)) + p_sim.residual_goals
    assert np.array_equal(total_player_goals, sim.goals_ft_away)

    zero_goal_mask = sim.goals_ft_away == 0
    for p in p_sim.players:
        assert np.all(p.goals[zero_goal_mask] == 0)
        assert np.all(p.shots_on_target >= p.goals)
        assert np.all(p.shots >= p.shots_on_target)

    # Market probabilities invariants
    markets = compute_all_markets(sim, barca_players_sim=p_sim)
    res_1x2 = markets["result_markets"][:3]
    sum_1x2 = sum(m.probability for m in res_1x2)
    assert math.isclose(sum_1x2, 1.0, rel_tol=1e-9, abs_tol=1e-9)

    for name, prob in markets["flat_probs"].items():
        assert not math.isnan(prob), f"{name} is NaN"
        assert 0.0 <= prob <= 1.0, f"{name} probability out of bounds: {prob}"


def test_excluir_jugadores_and_manual_lineup() -> None:
    players = _synthetic_players("Barcelona")
    # Inject accented player name to verify accent/case-insensitive exclusion
    players[1] = PlayerStats(
        **{**players[1].to_dict(), "name": "Pedri González", "minutes": 950.0}
    )
    players[2] = PlayerStats(
        **{**players[2].to_dict(), "name": "Ronald Araújo", "minutes": 920.0}
    )

    starters, subs, excluded = select_probable_lineup(
        players,
        excluir_jugadores="pedri gonzalez, araujo",
        n_subs=4,
    )
    selected_names = {p.name for p, _ in starters + subs}
    assert "Pedri González" not in selected_names
    assert "Ronald Araújo" not in selected_names
    assert "Pedri González" in excluded
    assert "Ronald Araújo" in excluded
    assert len(starters) == 11


def test_colab_notebook_json_and_syntax() -> None:
    import ast
    import json
    from pathlib import Path

    nb_path = Path(__file__).resolve().parent.parent / "notebooks" / "colab_runner.ipynb"
    assert nb_path.exists()
    data = json.loads(nb_path.read_text(encoding="utf-8"))
    assert data["nbformat"] == 4
    assert len(data["cells"]) >= 5
    for cell in data["cells"]:
        if cell["cell_type"] == "code":
            code = "".join(cell["source"])
            ast.parse(code)


def test_reproducibility_and_ev_calculator() -> None:
    df = _synthetic_league_df()
    exp = estimate_match_expectations(df, home_team="Barcelona", away_team="Real Madrid")
    disp = estimate_league_dispersions(df)

    s1 = simulate_match_vectorized(exp, disp, barca_is_home=True, n_simulations=10_000, seed=99)
    s2 = simulate_match_vectorized(exp, disp, barca_is_home=True, n_simulations=10_000, seed=99)
    assert np.array_equal(s1.goals_ft_home, s2.goals_ft_home)
    assert np.array_equal(s1.corners_away, s2.corners_away)

    markets = compute_all_markets(s1)
    p_btts = markets["flat_probs"]["BTTS Si"]
    ev_list = evaluar_cuotas(markets, {"BTTS Si": 2.10})
    assert len(ev_list) == 1
    expected_ev = (p_btts * 2.10 - 1.0) * 100.0
    assert math.isclose(ev_list[0].ev_pct, expected_ev, rel_tol=1e-6)


def test_xi_strength_impact_and_positional_priors() -> None:
    from src.models.team_strength import compute_xi_impact
    from src.simulation.monte_carlo import detect_compute_backend

    squad = _synthetic_players("Barcelona")
    debutant = PlayerStats(
        name="Oscar Gistau",
        team="Barcelona",
        position="F",
        appearances=0,
        starts=0,
        sub_ins=0,
        minutes=0.0,
        goals=0,
        assists=0,
        xg=0.0,
        xa=0.0,
        shots=0,
        shots_on_target=0,
        fouls_committed=0,
        yellow_cards=0,
        red_cards=0,
        xg_per_90=0.0,
        xa_per_90=0.0,
        shots_per_90=0.0,
        sot_per_90=0.0,
        fouls_per_90=0.0,
        yellow_per_90=0.0,
    )
    full_squad = squad + [debutant]
    strong_xi = [(p, 90.0 if p.position == "G" else 85.0) for p in squad[:11]]
    weak_xi = [(p, 90.0 if p.position == "G" else 85.0) for p in squad[:8]] + [
        (debutant, 78.0),
        (squad[-1], 78.0),
        (squad[-2], 78.0),
    ]

    strong_imp = compute_xi_impact(strong_xi, full_squad)
    weak_imp = compute_xi_impact(weak_xi, full_squad)
    assert strong_imp.attack_factor > weak_imp.attack_factor
    assert strong_imp.shots_factor > weak_imp.shots_factor

    # 0-minute debutant as starter gets non-zero goal & SOT probabilities via positional prior
    df = _synthetic_league_df()
    exp = estimate_match_expectations(df, home_team="Barcelona", away_team="Real Madrid")
    disp = estimate_league_dispersions(df)
    sim = simulate_match_vectorized(exp, disp, barca_is_home=True, n_simulations=10_000, seed=42, use_gpu=False)
    p_sim = simulate_team_players_vectorized(
        team_name="Barcelona",
        team_goals_sim=sim.goals_ft_home,
        starters_with_mins=weak_xi,
        subs_with_mins=[],
        team_sot_sim=sim.sot_home,
        team_shots_sim=sim.shots_home,
        seed=42,
        tactical_roles={"Oscar Gistau": "ST"},
    )
    gistau_sim = next(p for p in p_sim.players if p.name == "Oscar Gistau")
    assert float(np.mean(gistau_sim.goals > 0)) > 0.0
    assert float(np.mean(gistau_sim.shots_on_target > 0)) > 0.0

    label, _ = detect_compute_backend()
    assert label in ("CPU (NumPy)", "GPU (CUDA)", "GPU (CuPy)")


def test_assists_conditioned_on_team_goals_and_352_xi_baseline() -> None:
    df = _synthetic_league_df()
    exp = estimate_match_expectations(df, home_team="Barcelona", away_team="Real Madrid")
    disp = estimate_league_dispersions(df)
    sim = simulate_match_vectorized(exp, disp, barca_is_home=True, n_simulations=15_000, seed=7, use_gpu=False)

    squad = _synthetic_players("Barcelona")
    starters, subs, _ = select_probable_lineup(squad)
    p_sim = simulate_team_players_vectorized(
        team_name="Barcelona",
        team_goals_sim=sim.goals_ft_home,
        starters_with_mins=starters,
        subs_with_mins=subs,
        team_sot_sim=sim.sot_home,
        team_shots_sim=sim.shots_home,
        seed=7,
    )
    zero_goal_mask = sim.goals_ft_home == 0
    for p in p_sim.players:
        assert np.all(p.assists[zero_goal_mask] == 0)
        assert np.all(p.goals + p.assists <= sim.goals_ft_home)

    # 3-5-2 standard XI (1G, 3D, 5M, 2F by minutes) must yield ~0% baseline bias
    from src.models.team_strength import compute_xi_impact

    def _top(pos: str, n: int) -> list[PlayerStats]:
        return sorted([p for p in squad if p.position == pos], key=lambda x: -x.minutes)[:n]

    xi_352_players = _top("G", 1) + _top("D", 3) + _top("M", 5) + _top("F", 2)
    assert len(xi_352_players) == 11
    slots_352 = {p.name: {"tactical_role": p.position} for p in xi_352_players}
    xi_imp = compute_xi_impact(
        [(p, 90.0 if p.position == "G" else 85.0) for p in xi_352_players],
        squad,
        tactical_slots=slots_352,
    )
    assert abs(xi_imp.attack_pct) <= 1.0
    assert abs(xi_imp.shots_pct) <= 1.0
    assert abs(xi_imp.defense_pct) <= 1.0
