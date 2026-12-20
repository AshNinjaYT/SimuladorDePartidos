"""Historical team stats, H2H, league rankings, and standings for Scout Picks panels."""

from __future__ import annotations

from typing import Any

import pandas as pd

import config
from src.scrapers.football_data import normalize_team_name

_TEAM_ABBR: dict[str, str] = {
    "Barcelona": "BAR",
    "Real Madrid": "RMA",
    "Atletico Madrid": "ATM",
    "Athletic Bilbao": "ATH",
    "Athletic Club": "ATH",
    "Villarreal": "VIL",
    "Real Sociedad": "RSO",
    "Real Betis": "BET",
    "Celta Vigo": "CEL",
    "Sevilla": "SEV",
    "Valencia": "VAL",
    "Girona": "GIR",
    "Osasuna": "OSA",
    "Mallorca": "MLL",
    "Getafe": "GET",
    "Rayo Vallecano": "RAY",
    "Espanyol": "ESP",
    "Alaves": "ALA",
    "Las Palmas": "LPA",
    "Leganes": "LEG",
    "Valladolid": "VLL",
    "Deportivo La Coruna": "DEP",
    "Malaga": "MAL",
    "Levante": "LEV",
    "Elche": "ELC",
    "Oviedo": "OVI",
    "Granada": "GRA",
    "Cadiz": "CAD",
    "Almeria": "ALM",
}


def _abbr(team: str) -> str:
    if team in _TEAM_ABBR:
        return _TEAM_ABBR[team]
    words = [w for w in team.split() if len(w) >= 2]
    if len(words) >= 2:
        return (words[0][:2] + words[1][:1]).upper()
    return team[:3].upper()


def _safe_int(val: Any) -> int:
    try:
        if pd.isna(val):
            return 0
        return int(round(float(val)))
    except Exception:
        return 0


def _build_match_entry(row: pd.Series, team_name: str, team_logos: dict[str, str]) -> dict[str, Any]:
    is_home = str(row["HomeTeam"]) == team_name
    opp = str(row["AwayTeam"] if is_home else row["HomeTeam"])
    fthg = _safe_int(row.get("FTHG"))
    ftag = _safe_int(row.get("FTAG"))
    hthg = _safe_int(row.get("HTHG"))
    htag = _safe_int(row.get("HTAG"))

    gf = fthg if is_home else ftag
    ga = ftag if is_home else fthg
    ht_f = hthg if is_home else htag
    ht_a = htag if is_home else hthg
    h2_f = max(0, gf - ht_f)
    h2_a = max(0, ga - ht_a)

    res = "W" if gf > ga else ("D" if gf == ga else "L")
    dt = pd.to_datetime(row["Date"], errors="coerce")
    date_short = dt.strftime("%d/%m") if not pd.isna(dt) else ""
    date_iso = dt.strftime("%Y-%m-%d") if not pd.isna(dt) else str(row["Date"])[:10]

    hy, ay = _safe_int(row.get("HY")), _safe_int(row.get("AY"))
    hr, ar = _safe_int(row.get("HR")), _safe_int(row.get("AR"))

    yf = hy if is_home else ay
    ya = ay if is_home else hy
    rf = hr if is_home else ar
    ra = ar if is_home else hr

    return {
        "date": date_short,
        "date_iso": date_iso,
        "season": str(row.get("Season", "")),
        "opponent": opp,
        "opponent_short": _abbr(opp),
        "opponent_logo": team_logos.get(opp, ""),
        "is_home": is_home,
        "score": f"{gf}-{ga}",
        "result": res,
        "goals_for": gf,
        "goals_against": ga,
        "ht_goals_for": ht_f,
        "ht_goals_against": ht_a,
        "h2_goals_for": h2_f,
        "h2_goals_against": h2_a,
        "shots_for": _safe_int(row.get("HS") if is_home else row.get("AS")),
        "shots_against": _safe_int(row.get("AS") if is_home else row.get("HS")),
        "sot_for": _safe_int(row.get("HST") if is_home else row.get("AST")),
        "sot_against": _safe_int(row.get("AST") if is_home else row.get("HST")),
        "corners_for": _safe_int(row.get("HC") if is_home else row.get("AC")),
        "corners_against": _safe_int(row.get("AC") if is_home else row.get("HC")),
        "fouls_for": _safe_int(row.get("HF") if is_home else row.get("AF")),
        "fouls_against": _safe_int(row.get("AF") if is_home else row.get("HF")),
        "yellows_for": yf,
        "yellows_against": ya,
        "reds_for": rf,
        "reds_against": ra,
        "cards_for": yf + rf,
        "cards_against": ya + ra,
    }


def _compute_standings(
    df: pd.DataFrame,
    team_logos: dict[str, str],
    mode: str = "all",
) -> list[dict[str, Any]]:
    stats: dict[str, dict[str, Any]] = {}

    def _ensure(team: str) -> dict[str, Any]:
        if team not in stats:
            stats[team] = {
                "team": team,
                "logo_url": team_logos.get(team, ""),
                "pj": 0,
                "g": 0,
                "e": 0,
                "p": 0,
                "gf": 0,
                "gc": 0,
                "pts": 0,
                "form": [],
            }
        return stats[team]

    for _, row in df.iterrows():
        h = str(row["HomeTeam"])
        a = str(row["AwayTeam"])
        hg = _safe_int(row.get("FTHG"))
        ag = _safe_int(row.get("FTAG"))
        if mode in ("all", "home"):
            hb = _ensure(h)
            hb["pj"] += 1
            hb["gf"] += hg
            hb["gc"] += ag
            if hg > ag:
                hb["g"] += 1
                hb["pts"] += 3
                hb["form"].append("W")
            elif hg == ag:
                hb["e"] += 1
                hb["pts"] += 1
                hb["form"].append("D")
            else:
                hb["p"] += 1
                hb["form"].append("L")
        if mode in ("all", "away"):
            ab = _ensure(a)
            ab["pj"] += 1
            ab["gf"] += ag
            ab["gc"] += hg
            if ag > hg:
                ab["g"] += 1
                ab["pts"] += 3
                ab["form"].append("W")
            elif ag == hg:
                ab["e"] += 1
                ab["pts"] += 1
                ab["form"].append("D")
            else:
                ab["p"] += 1
                ab["form"].append("L")

    rows = []
    for entry in stats.values():
        entry["dg"] = entry["gf"] - entry["gc"]
        entry["form"] = entry["form"][-5:]
        rows.append(entry)
    rows.sort(key=lambda r: (-r["pts"], -r["dg"], -r["gf"], r["team"]))
    for idx, r in enumerate(rows, start=1):
        r["rank"] = idx
    return rows


def _compute_team_rankings(
    df: pd.DataFrame,
    home_team: str,
    away_team: str,
) -> dict[str, dict[str, list[dict[str, Any]]]]:
    if df.empty:
        empty = {"attack": [], "defense": []}
        return {"home": empty, "away": empty}

    per_team: dict[str, dict[str, float]] = {}
    counts: dict[str, int] = {}

    for _, row in df.iterrows():
        h = str(row["HomeTeam"])
        a = str(row["AwayTeam"])
        for team, is_h in ((h, True), (a, False)):
            counts[team] = counts.get(team, 0) + 1
            b = per_team.setdefault(team, {
                "gf": 0.0, "sf": 0.0, "sotf": 0.0, "cf": 0.0, "ff": 0.0, "yf": 0.0,
                "ga": 0.0, "sa": 0.0, "sota": 0.0, "ca": 0.0, "fa": 0.0, "ya": 0.0,
            })
            b["gf"] += _safe_int(row.get("FTHG") if is_h else row.get("FTAG"))
            b["ga"] += _safe_int(row.get("FTAG") if is_h else row.get("FTHG"))
            b["sf"] += _safe_int(row.get("HS") if is_h else row.get("AS"))
            b["sa"] += _safe_int(row.get("AS") if is_h else row.get("HS"))
            b["sotf"] += _safe_int(row.get("HST") if is_h else row.get("AST"))
            b["sota"] += _safe_int(row.get("AST") if is_h else row.get("HST"))
            b["cf"] += _safe_int(row.get("HC") if is_h else row.get("AC"))
            b["ca"] += _safe_int(row.get("AC") if is_h else row.get("HC"))
            b["ff"] += _safe_int(row.get("HF") if is_h else row.get("AF"))
            b["fa"] += _safe_int(row.get("AF") if is_h else row.get("HF"))
            hy, ay = _safe_int(row.get("HY")) + _safe_int(row.get("HR")), _safe_int(row.get("AY")) + _safe_int(row.get("AR"))
            b["yf"] += hy if is_h else ay
            b["ya"] += ay if is_h else hy

    avgs: dict[str, dict[str, float]] = {
        t: {k: v / max(1, counts[t]) for k, v in metrics.items()}
        for t, metrics in per_team.items()
    }
    total_teams = len(avgs)

    attack_specs = [
        ("Goles", "gf", True),
        ("Tiros", "sf", True),
        ("Tiros a puerta", "sotf", True),
        ("Córners", "cf", True),
        ("Faltas cometidas", "ff", False),
        ("Tarjetas", "yf", False),
    ]
    defense_specs = [
        ("Goles encajados", "ga", False),
        ("Tiros recibidos", "sa", False),
        ("Tiros a puerta recibidos", "sota", False),
        ("Córners en contra", "ca", False),
        ("Faltas recibidas", "fa", True),
        ("Tarjetas rival", "ya", True),
    ]

    def _team_side(team_name: str) -> dict[str, list[dict[str, Any]]]:
        if team_name not in avgs:
            return {"attack": [], "defense": []}
        out: dict[str, list[dict[str, Any]]] = {"attack": [], "defense": []}
        for bucket, specs in (("attack", attack_specs), ("defense", defense_specs)):
            for label, key, higher_is_better in specs:
                ordered = sorted(
                    avgs.keys(),
                    key=lambda t: (-avgs[t][key] if higher_is_better else avgs[t][key], t),
                )
                rank = ordered.index(team_name) + 1
                out[bucket].append({
                    "label": label,
                    "avg": round(avgs[team_name][key], 2),
                    "rank": rank,
                    "total_teams": total_teams,
                })
        return out

    return {
        "home": _team_side(home_team),
        "away": _team_side(away_team),
    }


def build_scout_analysis(
    matches_df: pd.DataFrame,
    rival: str,
    barca_local: bool,
    team_logos: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Build historical Scout Picks charts, H2H, rankings, and league standings."""
    logos = team_logos or {}
    rival_canon = normalize_team_name(rival)
    home_team = "Barcelona" if barca_local else rival_canon
    away_team = rival_canon if barca_local else "Barcelona"

    if matches_df.empty:
        return {
            "home_team": home_team,
            "away_team": away_team,
            "home_logo": logos.get(home_team, ""),
            "away_logo": logos.get(away_team, ""),
            "home_history": [],
            "away_history": [],
            "h2h": [],
            "standings": {"all": [], "home": [], "away": []},
            "team_rankings": {"home": {"attack": [], "defense": []}, "away": {"attack": [], "defense": []}},
        }

    df = matches_df.copy()
    df["Date"] = pd.to_datetime(df["Date"], errors="coerce")
    df = df.dropna(subset=["Date"]).sort_values("Date", ascending=True).reset_index(drop=True)

    def _history_for(team_name: str, limit: int = 20) -> list[dict[str, Any]]:
        sub = df[(df["HomeTeam"] == team_name) | (df["AwayTeam"] == team_name)].tail(limit)
        return [_build_match_entry(row, team_name, logos) for _, row in sub.iterrows()]

    home_history = _history_for(home_team, limit=20)
    away_history = _history_for(away_team, limit=20)

    h2h_sub = df[
        ((df["HomeTeam"] == home_team) & (df["AwayTeam"] == away_team))
        | ((df["HomeTeam"] == away_team) & (df["AwayTeam"] == home_team))
    ].tail(10)
    h2h_rows: list[dict[str, Any]] = []
    for _, row in h2h_sub.iterrows():
        entry = _build_match_entry(row, home_team, logos)
        mh = str(row["HomeTeam"])
        ma = str(row["AwayTeam"])
        hg = _safe_int(row.get("FTHG"))
        ag = _safe_int(row.get("FTAG"))
        winner = "home" if entry["goals_for"] > entry["goals_against"] else (
            "away" if entry["goals_against"] > entry["goals_for"] else "draw"
        )
        h2h_rows.append({
            **entry,
            "match_home": mh,
            "match_away": ma,
            "match_home_score": hg,
            "match_away_score": ag,
            "winner": winner,
        })

    curr_season = config.DEFAULT_TEMPORADA
    curr_df = df[df["Season"] == curr_season]
    if curr_df.empty:
        latest_season = str(df["Season"].iloc[-1])
        curr_df = df[df["Season"] == latest_season]

    standings = {
        "all": _compute_standings(curr_df, logos, mode="all"),
        "home": _compute_standings(curr_df, logos, mode="home"),
        "away": _compute_standings(curr_df, logos, mode="away"),
    }
    team_rankings = _compute_team_rankings(curr_df, home_team, away_team)

    return {
        "home_team": home_team,
        "away_team": away_team,
        "home_logo": logos.get(home_team, ""),
        "away_logo": logos.get(away_team, ""),
        "home_history": home_history,
        "away_history": away_history,
        "h2h": h2h_rows,
        "standings": standings,
        "team_rankings": team_rankings,
    }
