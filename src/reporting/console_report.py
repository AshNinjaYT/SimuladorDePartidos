"""Rich console reporting (without emojis) and Markdown/JSON exporters."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from src.analytics.backtest import BacktestSummary
from src.analytics.ev_calculator import EVEvaluation
from src.analytics.markets import MarketOutcome, PlayerMarketRow


def _fmt_odds(odds: float | None) -> str:
    return f"{odds:.2f}" if odds is not None else "-"


def _fmt_pct(prob: float) -> str:
    return f"{prob * 100.0:.2f}%"


def _build_market_table(title: str, items: list[MarketOutcome], show_mean: bool = False) -> Table:
    table = Table(title=title, show_header=True, header_style="bold cyan", expand=False)
    table.add_column("Mercado", style="white", min_width=28)
    if show_mean:
        table.add_column("Media Esp.", justify="right", style="yellow")
    table.add_column("Probabilidad", justify="right", style="green")
    table.add_column("Cuota Justa", justify="right", style="magenta")

    for m in items:
        row = [m.market]
        if show_mean:
            row.append(f"{m.expected_mean:.2f}" if m.expected_mean is not None else "-")
        row.append(_fmt_pct(m.probability))
        row.append(_fmt_odds(m.fair_odds))
        table.add_row(*row)
    return table


def _build_player_table(title: str, rows: list[PlayerMarketRow]) -> Table:
    table = Table(title=title, show_header=True, header_style="bold cyan", expand=False)
    table.add_column("Jugador", style="white", min_width=20)
    table.add_column("Pos", justify="center")
    table.add_column("Min", justify="right")
    table.add_column("Gol +0.5", justify="right", style="green")
    table.add_column("Cuota", justify="right", style="magenta")
    table.add_column("Gol +1.5", justify="right")
    table.add_column("SoT +0.5", justify="right")
    table.add_column("Tiros +1.5", justify="right")
    table.add_column("Asist +0.5", justify="right")
    table.add_column("Tarj +0.5", justify="right", style="yellow")

    for r in rows:
        role_tag = f"{r.name}" if r.is_starter else f"{r.name} (Sup)"
        table.add_row(
            role_tag,
            r.position,
            f"{r.expected_minutes:.0f}",
            _fmt_pct(r.anytime_scorer_prob),
            _fmt_odds(r.anytime_scorer_odds),
            _fmt_pct(r.brace_prob),
            _fmt_pct(r.sot_over_0_5_prob),
            _fmt_pct(r.shots_over_1_5_prob),
            _fmt_pct(r.assist_over_0_5_prob),
            _fmt_pct(r.card_over_0_5_prob),
        )
    return table


def print_simulation_report(
    resultados: dict[str, Any],
    data_sources: dict[str, Any] | None = None,
    ev_results: list[EVEvaluation] | None = None,
    console: Console | None = None,
) -> None:
    """Render the full simulation report in the terminal using rich (no emojis)."""
    con = console or Console()
    meta = resultados["meta"]

    header_lines = [
        f"Partido: {meta['home_team']} vs {meta['away_team']}",
        f"Simulaciones: {meta['n_simulations']:,} | Tiempo motor: {meta['elapsed_seconds']:.3f}s",
        f"xG Simulado: {meta['home_team']} {meta['expected_goals_home']:.2f} - {meta['expected_goals_away']:.2f} {meta['away_team']}",
        f"Corners Esp: {meta['expected_corners_home']:.2f} - {meta['expected_corners_away']:.2f} | "
        f"Tiros Esp: {meta['expected_shots_home']:.1f} - {meta['expected_shots_away']:.1f} | "
        f"Tarjetas Esp: {meta['expected_cards_home']:.2f} - {meta['expected_cards_away']:.2f}",
    ]
    if data_sources:
        for k, v in data_sources.items():
            header_lines.append(f"Fuente {k}: {v}")

    con.print(Panel("\n".join(header_lines), title="Simulador Predictivo FC Barcelona", border_style="blue"))

    lineup_summary = resultados.get("lineup_summary")
    if lineup_summary:
        lu_table = Table(
            title="Alineacion Simulada FC Barcelona (XI Titular + Suplentes)",
            show_header=True,
            header_style="bold cyan",
            expand=False,
        )
        lu_table.add_column("Jugador", style="white", min_width=20)
        lu_table.add_column("Pos", justify="center")
        lu_table.add_column("Rol", justify="center")
        lu_table.add_column("Min Esp.", justify="right", style="yellow")
        for item in lineup_summary.get("starters", []):
            lu_table.add_row(item["name"], item["position"], "Titular", f"{item['minutes']:.0f}")
        for item in lineup_summary.get("subs", []):
            lu_table.add_row(item["name"], item["position"], "Suplente", f"{item['minutes']:.0f}")
        con.print(lu_table)
        excluded = lineup_summary.get("excluded", [])
        excl_str = ", ".join(excluded) if excluded else "Ninguna"
        con.print(f"Bajas / Excluidos FC Barcelona: {excl_str}")

    con.print(_build_market_table("1X2, Doble Oportunidad y DNB", resultados["result_markets"], show_mean=True))
    con.print(_build_market_table("Goles Over / Under", resultados["goals_ou"], show_mean=True))
    con.print(_build_market_table("Ambos Marcan (BTTS) y Handicap Asiatico", resultados["btts"] + resultados["asian_handicap"]))
    con.print(_build_market_table("1a Mitad (1T)", resultados["first_half"], show_mean=True))
    con.print(_build_market_table("Top 8 Marcadores Exactos", resultados["exact_scores"]))
    con.print(_build_market_table("Corners", resultados["corners"], show_mean=True))
    con.print(_build_market_table("Tiros Totales y Tiros a Puerta", resultados["shots"] + resultados["shots_on_target"], show_mean=True))
    con.print(_build_market_table("Tarjetas y Faltas", resultados["cards"] + resultados["fouls"], show_mean=True))

    if resultados["barca_players"]:
        con.print(_build_player_table("Jugadores FC Barcelona (Simulacion Correlacionada)", resultados["barca_players"]))
    if resultados["rival_players"]:
        rival_name = meta["away_team"] if meta["barca_is_home"] else meta["home_team"]
        con.print(_build_player_table(f"Principales Amenazas - {rival_name}", resultados["rival_players"]))

    if ev_results:
        ev_table = Table(title="Evaluacion de Valor Esperado (EV)", show_header=True, header_style="bold cyan")
        ev_table.add_column("Mercado", style="white")
        ev_table.add_column("Prob Modelo", justify="right")
        ev_table.add_column("Cuota Justa", justify="right")
        ev_table.add_column("Cuota Casa", justify="right")
        ev_table.add_column("Edge", justify="right")
        ev_table.add_column("EV", justify="right")
        for e in ev_results:
            ev_style = "green" if e.is_value else "red"
            ev_table.add_row(
                e.market,
                _fmt_pct(e.model_prob),
                _fmt_odds(e.fair_odds),
                f"{e.bookie_odds:.2f}",
                f"[{ev_style}]{e.edge_pct:+.2f}%[/{ev_style}]",
                f"[{ev_style}]{e.ev_pct:+.2f}%[/{ev_style}]",
            )
        con.print(ev_table)


def print_backtest_report(summary: BacktestSummary, console: Console | None = None) -> None:
    """Render out-of-sample backtest summary in terminal."""
    con = console or Console()
    table = Table(
        title=f"Backtest Out-of-Sample FC Barcelona (Ultimos {summary.n_matches} partidos)",
        show_header=True,
        header_style="bold cyan",
    )
    table.add_column("Fecha")
    table.add_column("Partido")
    table.add_column("Resultado", justify="center")
    table.add_column("P(1) / P(X) / P(2)", justify="center")
    table.add_column("Brier 1X2", justify="right")
    table.add_column("LogLoss 1X2", justify="right")
    table.add_column("Brier O2.5", justify="right")
    table.add_column("Brier BTTS", justify="right")
    table.add_column("Sesgo Goles", justify="right")

    for m in summary.matches:
        table.add_row(
            m.date,
            f"{m.home_team} vs {m.away_team}",
            f"{m.actual_score} ({m.actual_1x2})",
            f"{m.p_home*100:.1f}% / {m.p_draw*100:.1f}% / {m.p_away*100:.1f}%",
            f"{m.brier_1x2:.4f}",
            f"{m.log_loss_1x2:.4f}",
            f"{m.brier_over_2_5:.4f}",
            f"{m.brier_btts:.4f}",
            f"{m.goal_bias:+.2f}",
        )
    con.print(table)
    con.print(
        f"Media Brier 1X2: {summary.mean_brier_1x2:.4f} | "
        f"Media Log-Loss 1X2: {summary.mean_log_loss_1x2:.4f} | "
        f"Media Brier O2.5: {summary.mean_brier_over_2_5:.4f} | "
        f"Media Brier BTTS: {summary.mean_brier_btts:.4f} | "
        f"Sesgo Medio Goles: {summary.mean_goal_bias:+.3f}"
    )


def export_markdown_report(
    resultados: dict[str, Any],
    output_path: Path | str,
    data_sources: dict[str, Any] | None = None,
) -> Path:
    """Export the complete simulation report to a clean Markdown file (no emojis)."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    meta = resultados["meta"]

    lines: list[str] = [
        f"# Reporte de Simulacion: {meta['home_team']} vs {meta['away_team']}",
        "",
        f"- **Simulaciones:** {meta['n_simulations']:,}",
        f"- **Tiempo de ejecucion:** {meta['elapsed_seconds']:.3f}s",
        f"- **Goles esperados:** {meta['home_team']} `{meta['expected_goals_home']:.2f}` - `{meta['expected_goals_away']:.2f}` {meta['away_team']}",
        f"- **Corners esperados:** `{meta['expected_corners_home']:.2f}` - `{meta['expected_corners_away']:.2f}`",
        f"- **Tiros esperados:** `{meta['expected_shots_home']:.1f}` - `{meta['expected_shots_away']:.1f}`",
        f"- **Tiros a puerta esperados:** `{meta['expected_sot_home']:.1f}` - `{meta['expected_sot_away']:.1f}`",
        f"- **Tarjetas esperadas:** `{meta['expected_cards_home']:.2f}` - `{meta['expected_cards_away']:.2f}`",
        f"- **Faltas esperadas:** `{meta['expected_fouls_home']:.1f}` - `{meta['expected_fouls_away']:.1f}`",
    ]
    if data_sources:
        for k, v in data_sources.items():
            lines.append(f"- **Fuente {k}:** `{v}`")
    lines.append("")

    lineup_summary = resultados.get("lineup_summary")
    if lineup_summary:
        lines.append("## Alineacion Simulada FC Barcelona")
        lines.append("")
        lines.append("| Jugador | Pos | Rol | Min Esp. |")
        lines.append("| :--- | :---: | :---: | ---: |")
        for item in lineup_summary.get("starters", []):
            lines.append(f"| {item['name']} | {item['position']} | Titular | {item['minutes']:.0f} |")
        for item in lineup_summary.get("subs", []):
            lines.append(f"| {item['name']} | {item['position']} | Suplente | {item['minutes']:.0f} |")
        excluded = lineup_summary.get("excluded", [])
        excl_str = ", ".join(excluded) if excluded else "Ninguna"
        lines.append("")
        lines.append(f"- **Bajas / Excluidos:** {excl_str}")
        lines.append("")

    def _add_section(title: str, items: list[MarketOutcome]) -> None:
        lines.append(f"## {title}")
        lines.append("")
        lines.append("| Mercado | Media Esp. | Probabilidad | Cuota Justa |")
        lines.append("| :--- | ---: | ---: | ---: |")
        for m in items:
            mean_s = f"{m.expected_mean:.2f}" if m.expected_mean is not None else "-"
            lines.append(
                f"| {m.market} | {mean_s} | {_fmt_pct(m.probability)} | {_fmt_odds(m.fair_odds)} |"
            )
        lines.append("")

    _add_section("1X2, Doble Oportunidad y DNB", resultados["result_markets"])
    _add_section("Goles Over / Under", resultados["goals_ou"])
    _add_section("BTTS y Handicap Asiatico", resultados["btts"] + resultados["asian_handicap"])
    _add_section("1a Mitad (1T)", resultados["first_half"])
    _add_section("Top 8 Marcadores Exactos", resultados["exact_scores"])
    _add_section("Corners", resultados["corners"])
    _add_section("Tiros y Tiros a Puerta", resultados["shots"] + resultados["shots_on_target"])
    _add_section("Tarjetas y Faltas", resultados["cards"] + resultados["fouls"])

    def _add_players(title: str, rows: list[PlayerMarketRow]) -> None:
        if not rows:
            return
        lines.append(f"## {title}")
        lines.append("")
        lines.append("| Jugador | Pos | Min | Gol +0.5 | Cuota | Gol +1.5 | SoT +0.5 | SoT +1.5 | Tiros +1.5 | Asist +0.5 | Tarj +0.5 |")
        lines.append("| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
        for r in rows:
            tag = r.name if r.is_starter else f"{r.name} (Sup)"
            lines.append(
                f"| {tag} | {r.position} | {r.expected_minutes:.0f} | "
                f"{_fmt_pct(r.anytime_scorer_prob)} | {_fmt_odds(r.anytime_scorer_odds)} | "
                f"{_fmt_pct(r.brace_prob)} | {_fmt_pct(r.sot_over_0_5_prob)} | {_fmt_pct(r.sot_over_1_5_prob)} | "
                f"{_fmt_pct(r.shots_over_1_5_prob)} | {_fmt_pct(r.assist_over_0_5_prob)} | {_fmt_pct(r.card_over_0_5_prob)} |"
            )
        lines.append("")

    _add_players("Jugadores FC Barcelona", resultados["barca_players"])
    rival_name = meta["away_team"] if meta["barca_is_home"] else meta["home_team"]
    _add_players(f"Principales Amenazas - {rival_name}", resultados["rival_players"])

    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def export_json_report(resultados: dict[str, Any], output_path: Path | str) -> Path:
    """Export simulation summary and markets to JSON."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    serializable: dict[str, Any] = {"meta": resultados["meta"]}
    for key in (
        "result_markets",
        "goals_ou",
        "btts",
        "asian_handicap",
        "first_half",
        "exact_scores",
        "corners",
        "shots",
        "shots_on_target",
        "cards",
        "fouls",
        "barca_players",
        "rival_players",
    ):
        serializable[key] = [asdict(item) for item in resultados[key]]

    path.write_text(json.dumps(serializable, ensure_ascii=False, indent=2), encoding="utf-8")
    return path
