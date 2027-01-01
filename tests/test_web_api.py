"""Tests for FastAPI web backend aligned with API_CONTRACT.md, CORS, static assets, and Colab UI."""

from __future__ import annotations

import ast
import json
import math
import re
from pathlib import Path

from fastapi.testclient import TestClient

from src.web.api import app

client = TestClient(app)


def test_serve_index_and_compiled_assets() -> None:
    resp = client.get("/")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    assert "Barça Predict" in resp.text

    # Verify compiled JS/CSS assets referenced in index.html exist and return 200
    asset_paths = re.findall(r'(?:src|href)="(/assets/[^"]+)"', resp.text)
    assert len(asset_paths) >= 1
    for asset_path in asset_paths:
        asset_resp = client.get(asset_path)
        assert asset_resp.status_code == 200


def test_api_meta_contract_and_cors() -> None:
    resp = client.get("/api/meta", headers={"Origin": "https://example.trycloudflare.com"})
    assert resp.status_code == 200
    assert resp.headers.get("access-control-allow-origin") == "*"

    data = resp.json()
    assert data["barca_id"] == "Barcelona"
    equipos = data["equipos"]
    assert isinstance(equipos, list)
    names = {e["nombre"] for e in equipos}
    assert "Barcelona" in names
    assert "Deportivo La Coruna" in names
    assert "Real Madrid" in names
    for eq in equipos:
        assert eq["id"]
        assert "logo_url" in eq


def test_api_simulate_contract_and_manual_bajas() -> None:
    resp = client.post(
        "/api/simulate",
        json={
            "rival_id": "Deportivo La Coruna",
            "barca_local": False,
            "simulaciones": 10_000,
            "factor_arbitro": None,
            "bajas_manuales": [{"equipo_id": "Barcelona", "jugador_id": "Pedri"}],
        },
    )
    assert resp.status_code == 200
    data = resp.json()

    assert data["barca_local"] is False
    assert data["alineacion_estado"] in ("confirmada", "probable")
    assert data["barca_logo"].startswith("https://")
    assert data["rival_logo"].startswith("https://")
    assert data["simulaciones"] == 10_000
    assert isinstance(data["fuentes"], list) and len(data["fuentes"]) >= 1

    # Probabilities in 0-100 range summing to ~100
    probs = data["probabilidades"]
    total_p = probs["local"] + probs["empate"] + probs["visitante"]
    assert math.isclose(total_p, 100.0, abs_tol=0.4)

    # Both teams have 11 starters with valid contract fields and headshots
    barca_titulares = data["barca"]["titulares"]
    rival_titulares = data["rival"]["titulares"]
    assert len(barca_titulares) == 11
    assert len(rival_titulares) == 11

    valid_positions = {"GK", "DEF", "MID", "FWD"}
    required_markets = {
        "+0.5 Gol",
        "+1.5 Goles",
        "+0.5 Asistencia",
        "Gol o Asistencia",
        "+0.5 Tiros Puerta",
        "+1.5 Tiros Puerta",
        "+1.5 Tiros",
        "+0.5 Faltas",
        "+0.5 Tarjeta",
    }
    gk_required_markets = {
        "Portería a cero",
        "+1.5 Paradas",
        "+2.5 Paradas",
        "+3.5 Paradas",
        "+4.5 Paradas",
        "+0.5 Tarjeta",
    }
    for player in barca_titulares + rival_titulares:
        assert player["posicion"] in valid_positions
        assert player["headshot_url"] is None or player["headshot_url"].startswith("https://")
        if player["posicion"] == "GK":
            assert gk_required_markets.issubset(set(player["mercados"].keys()))
            assert player["mercados"]["Portería a cero"]["probabilidad"] > 0.0
            assert player["mercados"]["+1.5 Paradas"]["probabilidad"] > 0.0
        else:
            assert required_markets.issubset(set(player["mercados"].keys()))
    assert any(
        (p["mercados"].get("+0.5 Faltas", {}).get("probabilidad") or 0.0) > 0.0
        for p in barca_titulares + rival_titulares
        if p["posicion"] != "GK"
    )

    for player in barca_titulares:
        assert "Pedri" not in player["nombre"]

    # Check match_info.arbitro is returned automatically even without factor_arbitro in payload
    assert "arbitro" in data
    assert "arbitro" in data["match_info"]
    assert data["match_info"]["arbitro"]["estado"] in ("confirmado", "sin_confirmar")
    assert 0.78 <= data["match_info"]["arbitro"]["factor_tarjetas"] <= 1.28

    # Check circular statistics categories
    for cat in ("Goles y Partido", "Córners", "Tiros y Tarjetas", "Faltas", "Marcadores Exactos"):
        items = data["estadisticas"][cat]
        assert len(items) >= 1
        for m in items:
            assert m["probabilidad"] is not None
            assert not math.isnan(m["probabilidad"])
            assert 0.0 <= m["probabilidad"] <= 100.0

    faltas_items = data["estadisticas"]["Faltas"]
    barca_over = next(m for m in faltas_items if m["titulo"].startswith("Barça Más de "))
    barca_under = next(
        m for m in faltas_items
        if m["titulo"] == barca_over["titulo"].replace("Más de ", "Menos de ")
    )
    assert math.isclose(barca_over["probabilidad"] + barca_under["probabilidad"], 100.0, abs_tol=0.4)
    assert any("Deportivo La Coruna Más de " in m["titulo"] for m in faltas_items)
    assert any("Deportivo La Coruna Menos de " in m["titulo"] for m in faltas_items)

    tyt_titles = {m["titulo"] for m in data["estadisticas"]["Tiros y Tarjetas"]}
    assert {
        "Habrá Penalti (+0.5)",
        "Penalti a Favor Barça",
        "Habrá Tarjeta Roja (+0.5)",
        "+22.5 Tiros Totales",
        "Barça Más Tarjetas",
    }.issubset(tyt_titles)
    cor_titles = {m["titulo"] for m in data["estadisticas"]["Córners"]}
    assert {
        "-8.5 Córners Totales",
        "1ª Mitad +3.5 Córners",
        "Barça Córners -1.5",
    }.issubset(cor_titles)


def test_match_context_referee_and_confirmed_vs_probable() -> None:
    from src.scrapers.match_context import MatchContextClient

    ctx_client = MatchContextClient()
    estado, nombre, factor = ctx_client._extract_official({})
    assert estado == "sin_confirmar"
    assert nombre == "Árbitro sin confirmar"
    assert factor == 1.0

    estado2, nombre2, _ = ctx_client._extract_official(
        {"gameInfo": {"officials": [{"displayName": "Jesus Gil Manzano", "position": {"name": "Referee"}}]}}
    )
    assert estado2 == "confirmado"
    assert nombre2 == "Jesus Gil Manzano"


def test_referee_bayesian_shrinkage_factors() -> None:
    from src.scrapers.referee_stats import compute_bayesian_referee_factors

    # Strict referee (6.5 cards/match vs 4.5 league avg, n=12) -> > 1.0
    fc_strict, _, prof_strict = compute_bayesian_referee_factors(
        tarjetas_por_partido=6.5,
        n_matches=12,
        tarjetas_media_liga=4.5,
    )
    assert fc_strict > 1.08
    assert prof_strict == "Tarjetero / Estricto"

    # Permissive referee (3.0 cards/match vs 4.6 league avg, n=14) -> < 1.0
    fc_lenient, _, prof_lenient = compute_bayesian_referee_factors(
        tarjetas_por_partido=3.0,
        n_matches=14,
        tarjetas_media_liga=4.6,
    )
    assert fc_lenient < 0.92
    assert prof_lenient == "Permisivo"

    # Unconfirmed / 0 matches -> exactly 1.0
    fc_none, ff_none, prof_none = compute_bayesian_referee_factors(
        tarjetas_por_partido=None,
        n_matches=0,
        tarjetas_media_liga=4.6,
    )
    assert fc_none == 1.0
    assert ff_none == 1.0
    assert prof_none == "Sin datos"


def test_api_played_match_stats() -> None:
    resp = client.get("/api/match-stats?event_id=401882783&competition_slug=esp.1")
    assert resp.status_code == 200
    d = resp.json()
    assert d["event_id"] == "401882783"
    assert d["home"]["score"] is not None
    assert d["away"]["score"] is not None
    assert len(d["stats"]) >= 8
    labels = {s["label"] for s in d["stats"]}
    assert {"Posesión", "Tiros totales", "Faltas cometidas"}.issubset(labels)
    assert len(d["events"]) >= 1


def test_api_scout_analysis() -> None:
    resp = client.get("/api/scout-analysis?rival_id=Real%20Madrid&barca_local=true")
    assert resp.status_code == 200
    d = resp.json()
    assert d["home_team"] == "Barcelona"
    assert d["away_team"] == "Real Madrid"
    assert len(d["home_history"]) >= 10
    assert len(d["away_history"]) >= 10
    assert len(d["standings"]["all"]) >= 18
    assert len(d["team_rankings"]["home"]["attack"]) >= 5
    sample_row = d["home_history"][0]
    assert "shots_for" in sample_row and "corners_for" in sample_row and "fouls_for" in sample_row
    assert "safe_picks" in d and isinstance(d["safe_picks"], list)
    assert "safe_picks_disclaimer" in d and d["safe_picks_disclaimer"]
    for sp in d["safe_picks"]:
        assert sp["hit_rate"] >= 70
        assert sp["est_odds"] >= 1.15
        assert sp["entity_type"] in ("match", "team")


def test_injuries_exclusion_and_live_ttl(tmp_path: Path) -> None:
    from datetime import datetime, timedelta, timezone
    from src.scrapers.cache_manager import CacheManager
    from src.scrapers.match_context import MatchContextClient, _compute_event_ttl_hours
    from src.scrapers.player_stats import PlayerStats

    # Within [-120, +150] min window -> TTL must be <= 60s
    now = datetime.now(timezone.utc)
    iso_30m_ahead = (now + timedelta(minutes=30)).isoformat()
    assert _compute_event_ttl_hours(iso_30m_ahead) <= (60.0 / 3600.0) + 1e-6

    # Far future -> 6h TTL
    iso_3d_ahead = (now + timedelta(days=3)).isoformat()
    assert _compute_event_ttl_hours(iso_3d_ahead) == 6.0

    # Probable XI must exclude injured/suspended players
    cm = CacheManager(cache_dir=tmp_path)
    ctx_client = MatchContextClient(cache=cm)
    cm.save_json("espn_schedule_played_esp.1_83", {"events": []})

    squad = [
        PlayerStats(
            name="Joan García" if i == 0 else f"Player {i}",
            team="Barcelona",
            position="G" if i == 0 else ("D" if i <= 5 else ("M" if i <= 10 else "F")),
            minutes=1000.0 - i * 30,
            appearances=12,
            starts=10,
            sub_ins=2,
            goals=1.0,
            assists=1.0,
            xg=1.0,
            xa=1.0,
            shots=10.0,
            shots_on_target=4.0,
            fouls_committed=5.0,
            yellow_cards=1.0,
            red_cards=0.0,
            xg_per_90=0.2,
            xa_per_90=0.1,
            shots_per_90=1.2,
            sot_per_90=0.5,
            fouls_per_90=0.8,
            yellow_per_90=0.1,
        )
        for i in range(16)
    ]
    bajas = [
        {"nombre": "Player 1", "estado": "lesionado", "motivo": "Lesión muscular"},
        {"nombre": "Player 6", "estado": "sancionado", "motivo": "Roja directa"},
        {"nombre": "Player 11", "estado": "duda", "motivo": "Molestias"},
    ]
    lu = ctx_client._build_probable_lineup(
        team_name="Barcelona",
        team_id="83",
        logo_url="",
        squad=squad,
        bajas_detectadas=bajas,
        manual_exclusions=[],
    )
    selected = {p.name for p, _ in lu.starters + lu.subs}
    assert "Player 1" not in selected
    assert "Player 6" not in selected
    assert len(lu.starters) == 11


def test_media_resolver_and_image_proxy(tmp_path: Path) -> None:
    from src.scrapers.cache_manager import CacheManager
    from src.scrapers.media_resolver import MediaResolver, match_player_name_strict

    # Strict matching prevents surname collisions
    assert match_player_name_strict("Eric García", "Eric García") is True
    assert match_player_name_strict("Eric García", "Joan García") is False
    assert match_player_name_strict("Giuliano Simeone", "Giovanni Simeone") is False
    assert match_player_name_strict("Fermín López", "Fermín López") is True
    assert match_player_name_strict("Gerard Martín", "Álvaro Martín") is False

    cm = CacheManager(cache_dir=tmp_path)
    cm.save_json(
        "media_cache_v3",
        {
            "schema_version": 3,
            "player_v2:barcelona:pedri": "https://media.futbolfantasy.com/thumb/150x150/pedri.png",
        },
    )
    resolver = MediaResolver(cache=cm)
    res = resolver.resolve_player_headshots([{"name": "Pedri", "headshot_url": None}], team_name="Barcelona")
    assert res["Pedri"] == "https://media.futbolfantasy.com/thumb/150x150/pedri.png"

    # Disallowed host must return 403
    bad_proxy = client.get("/api/image-proxy?url=https://evil.example.com/a.png")
    assert bad_proxy.status_code == 403


def test_api_ev_calculation() -> None:
    resp = client.post(
        "/api/ev",
        json={
            "flat_probs": {"Total Over 2.5": 0.60, "BTTS Si": 0.50},
            "cuotas": {"Total Over 2.5": 2.00, "BTTS Si": 1.80},
        },
    )
    assert resp.status_code == 200
    results = resp.json()["results"]
    assert len(results) == 2
    assert results[0]["market"] == "Total Over 2.5"
    assert math.isclose(results[0]["ev_pct"], 20.0, rel_tol=1e-4)
    assert math.isclose(results[0]["edge_pct"], 10.0, rel_tol=1e-4)
    assert results[0]["is_value"] is True


def test_api_schedule_and_ordering() -> None:
    resp = client.get("/api/schedule")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["competitions"]) >= 1
    assert data["next_match"] is not None

    upcoming = data["upcoming"]
    played = data["played"]
    assert len(upcoming) >= 1
    assert len(played) >= 1

    # No duplicate event_ids across upcoming + played
    all_ids = [m["event_id"] for m in upcoming + played]
    assert len(all_ids) == len(set(all_ids))

    # Chronological upcoming, reverse-chronological played
    up_dates = [m["date_iso"] for m in upcoming]
    assert up_dates == sorted(up_dates)
    pl_dates = [m["date_iso"] for m in played]
    assert pl_dates == sorted(pl_dates, reverse=True)


def test_api_simulate_ucl_and_played_out_of_sample() -> None:
    sched = client.get("/api/schedule").json()

    # 1. Champions League upcoming match (non-LaLiga rival)
    ucl_up = [m for m in sched["upcoming"] if m["competition_slug"] == "uefa.champions"]
    if ucl_up:
        m = ucl_up[0]
        r_ucl = client.post(
            "/api/simulate",
            json={
                "rival_id": m["rival_name"],
                "barca_local": m["barca_es_local"],
                "simulaciones": 5_000,
                "event_id": m["event_id"],
                "competition_slug": "uefa.champions",
            },
        )
        assert r_ucl.status_code == 200
        d_ucl = r_ucl.json()
        assert d_ucl["competition_slug"] == "uefa.champions"
        assert len(d_ucl["barca"]["titulares"]) == 11

    # 2. Already played match (out-of-sample + real score)
    played_match = sched["played"][0]
    r_pl = client.post(
        "/api/simulate",
        json={
            "rival_id": played_match["rival_name"],
            "barca_local": played_match["barca_es_local"],
            "simulaciones": 5_000,
            "event_id": played_match["event_id"],
            "competition_slug": played_match["competition_slug"],
        },
    )
    assert r_pl.status_code == 200
    d_pl = r_pl.json()
    assert d_pl["match_status"] == "played"
    assert d_pl["real_home_score"] is not None
    assert d_pl["real_away_score"] is not None


def test_colab_ui_notebook_json_and_syntax() -> None:
    nb_path = Path(__file__).resolve().parent.parent / "notebooks" / "colab_ui.ipynb"
    assert nb_path.exists()
    data = json.loads(nb_path.read_text(encoding="utf-8"))
    assert data["nbformat"] == 4
    assert len(data["cells"]) >= 3
    for cell in data["cells"]:
        if cell["cell_type"] == "code":
            ast.parse("".join(cell["source"]))


def test_tactical_slots_and_short_names() -> None:
    from src.scrapers.match_context import resolve_tactical_slot
    from src.web.api import format_short_name

    # 4-2-3-1: 11 players mapped to exact line_index & slot_ratio
    gk = resolve_tactical_slot("4-2-3-1", 1, "G")
    assert gk[0] == 0 and gk[1] == 0.5

    lb = resolve_tactical_slot("4-2-3-1", 3, "LB")
    rb = resolve_tactical_slot("4-2-3-1", 2, "RB")
    assert lb[0] == 1 and lb[1] < rb[1]

    am_l = resolve_tactical_slot("4-2-3-1", 11, "AM-L")
    am_c = resolve_tactical_slot("4-2-3-1", 10, "AM")
    am_r = resolve_tactical_slot("4-2-3-1", 7, "AM-R")
    assert am_l[0] == 3 and am_c[0] == 3 and am_r[0] == 3
    assert am_l[1] < am_c[1] < am_r[1]

    st = resolve_tactical_slot("4-2-3-1", 9, "F")
    assert st[0] == 4 and st[1] == 0.5

    # 4-4-2: 2 strikers share line_index 3 with distinct left/right slot_ratio
    cf_l = resolve_tactical_slot("4-4-2", 9, "CF-L")
    cf_r = resolve_tactical_slot("4-4-2", 10, "CF-R")
    assert cf_l[0] == 3 and cf_r[0] == 3
    assert cf_l[1] < cf_r[1]

    # Smart short_name formatting & disambiguation
    team = ["Joan García", "Eric García", "Lamine Yamal", "Robin Le Normand", "Frenkie de Jong", "Lee Kang-In"]
    assert format_short_name("Joan García", team) == "Joan García"
    assert format_short_name("Eric García", team) == "Eric García"
    assert format_short_name("Lamine Yamal", team) == "Lamine Yamal"
    assert format_short_name("Robin Le Normand", team) == "Le Normand"
    assert format_short_name("Frenkie de Jong", team) == "de Jong"
    assert format_short_name("Lee Kang-In", team) == "Lee Kang-In"


def _assert_team_lineup_invariants(team_payload: dict[str, Any]) -> None:
    titulares = team_payload["titulares"]
    assert len(titulares) == 11, f"{team_payload['nombre']} starters={len(titulares)}"
    names = [p["nombre"] for p in titulares]
    assert len(set(names)) == 11, f"Duplicate starters in {team_payload['nombre']}: {names}"
    gks = [p for p in titulares if p["line_index"] == 0]
    assert len(gks) == 1, f"Expected 1 GK at line_index=0, got {len(gks)}"

    formacion = team_payload["formacion"]
    digits = [int(x) for x in formacion.split("-") if x.isdigit()]
    assert sum(digits) == 10, f"Invalid formation {formacion} (sum={sum(digits)})"

    counts: dict[int, int] = {}
    for p in titulares:
        li = p["line_index"]
        if li >= 1:
            counts[li] = counts.get(li, 0) + 1
    actual_counts = [counts[li] for li in sorted(counts)]
    assert actual_counts == digits, f"Formation {formacion} != line_index counts {actual_counts}"


def test_lineup_invariants_and_corrupted_formation_repair() -> None:
    from src.scrapers.match_context import _validate_and_sync_lineup
    from src.scrapers.player_stats import PlayerStats

    def _mk(name: str, pos: str) -> PlayerStats:
        return PlayerStats(
            name=name, position=pos, team="Barcelona", appearances=10, starts=10,
            sub_ins=0, minutes=900, goals=0, assists=0, xg=1.0, xa=1.0, shots=0, shots_on_target=0,
            fouls_committed=0, yellow_cards=0, red_cards=0,
            xg_per_90=0.1, xa_per_90=0.1, shots_per_90=0.5, sot_per_90=0.2,
            fouls_per_90=0.5, yellow_per_90=0.1,
        )

    starters = [(_mk("GK", "G"), 90.0)] + [(_mk(f"D{i}", "D"), 90.0) for i in range(4)] + [
        (_mk(f"M{i}", "M"), 85.0) for i in range(3)
    ] + [(_mk(f"F{i}", "F"), 85.0) for i in range(3)]
    slots = {
        "GK": {"formation_place": 1, "tactical_role": "GK", "line_index": 0, "slot_ratio": 0.5},
        "D0": {"formation_place": 3, "tactical_role": "LB", "line_index": 1, "slot_ratio": 0.08},
        "D1": {"formation_place": 6, "tactical_role": "LCB", "line_index": 1, "slot_ratio": 0.36},
        "D2": {"formation_place": 5, "tactical_role": "RCB", "line_index": 1, "slot_ratio": 0.64},
        "D3": {"formation_place": 2, "tactical_role": "RB", "line_index": 1, "slot_ratio": 0.92},
        "M0": {"formation_place": 8, "tactical_role": "LCM", "line_index": 2, "slot_ratio": 0.2},
        "M1": {"formation_place": 4, "tactical_role": "CDM", "line_index": 2, "slot_ratio": 0.5},
        "M2": {"formation_place": 10, "tactical_role": "RCM", "line_index": 2, "slot_ratio": 0.8},
        "F0": {"formation_place": 11, "tactical_role": "LW", "line_index": 3, "slot_ratio": 0.14},
        "F1": {"formation_place": 9, "tactical_role": "ST", "line_index": 3, "slot_ratio": 0.5},
        "F2": {"formation_place": 7, "tactical_role": "RW", "line_index": 3, "slot_ratio": 0.86},
    }
    ordered, _, fixed_fmt = _validate_and_sync_lineup(starters + [(_mk("D0", "D"), 90.0)], slots, "4-3-3-2")
    assert len(ordered) == 11
    assert fixed_fmt == "4-3-3"

    r = client.post(
        "/api/simulate",
        json={"rival_id": "Atletico Madrid", "barca_local": True, "simulaciones": 5_000},
    )
    assert r.status_code == 200
    data = r.json()
    _assert_team_lineup_invariants(data["barca"])
    _assert_team_lineup_invariants(data["rival"])


def test_simulate_real_json_has_short_name_line_index_slot_ratio() -> None:
    sched = client.get("/api/schedule").json()
    atleti = next(
        (m for m in sched["played"] + sched["upcoming"] if "Atletico" in m["rival_name"] or "Atlético" in m["rival_name"]),
        None,
    )
    payload: dict[str, Any] = {"rival_id": "Atletico Madrid", "barca_local": True, "simulaciones": 5_000}
    if atleti:
        payload["event_id"] = atleti["event_id"]
        payload["competition_slug"] = atleti["competition_slug"]
        payload["barca_local"] = atleti["barca_es_local"]

    r = client.post("/api/simulate", json=payload)
    assert r.status_code == 200
    data = r.json()
    for team_key in ("barca", "rival"):
        titulares = data[team_key]["titulares"]
        assert len(titulares) == 11
        for p in titulares:
            assert isinstance(p.get("short_name"), str) and p["short_name"].strip()
            assert p["short_name"] != "Normand"
            assert isinstance(p.get("line_index"), int)
            assert isinstance(p.get("slot_ratio"), (int, float))
            assert 0.0 <= float(p["slot_ratio"]) <= 1.0


def test_probable_lineups_role_aware_and_celta_vigo() -> None:
    from src.scrapers.probable_lineups import _find_same_role_replacement, _role_bucket
    from src.scrapers.player_stats import PlayerStats

    def _mk(name: str, pos: str, mins: float) -> PlayerStats:
        return PlayerStats(
            name=name, position=pos, team="Barcelona", appearances=10, starts=10,
            sub_ins=0, minutes=mins, goals=0, assists=0, xg=1.0, xa=1.0, shots=0,
            shots_on_target=0, fouls_committed=0, yellow_cards=0, red_cards=0,
            xg_per_90=0.1, xa_per_90=0.1, shots_per_90=0.5, sot_per_90=0.2,
            fouls_per_90=0.5, yellow_per_90=0.1,
        )

    squad = [
        _mk("Center Back Backup", "D", 500),
        _mk("Pivot Backup", "M", 600),
        _mk("Striker Backup", "F", 700),
    ]
    # Replacing a pivot (LDM) must select a midfielder, not a higher-minute striker or CB
    rep_dm = _find_same_role_replacement(_role_bucket("LDM", "M"), squad, set(), [], [])
    assert rep_dm is not None and rep_dm.name == "Pivot Backup"
    # Replacing a fullback (LB) must select a defender, not a higher-minute midfielder or striker
    rep_fb = _find_same_role_replacement(_role_bucket("LB", "D"), squad, set(), [], [])
    assert rep_fb is not None and rep_fb.name == "Center Back Backup"

    r = client.post(
        "/api/simulate",
        json={"rival_id": "Celta Vigo", "barca_local": True, "simulaciones": 5_000},
    )
    assert r.status_code == 200
    d = r.json()
    assert d["alineacion_estado"] in ("probable", "confirmada")
    assert d["alineacion_fuente"]
    _assert_team_lineup_invariants(d["barca"])
    _assert_team_lineup_invariants(d["rival"])
    barca_short_names = [p["short_name"] for p in d["barca"]["titulares"]]
    assert "García" not in barca_short_names  # Joan García & Eric García must be disambiguated


def test_interactive_altas_bajas_and_xi_overrides() -> None:
    base = client.post(
        "/api/simulate",
        json={"rival_id": "Celta Vigo", "barca_local": True, "simulaciones": 5_000},
    ).json()
    assert len(base["barca"]["plantilla"]) >= 11
    assert len(base["rival"]["plantilla"]) >= 11

    out_player = base["barca"]["titulares"][-1]  # Striker (Raphinha)
    in_player = base["barca"]["suplentes"][0]
    baja_name = base["barca"]["bajas"][0]["nombre"] if base["barca"]["bajas"] else None

    payload: dict[str, Any] = {
        "rival_id": "Celta Vigo",
        "barca_local": True,
        "simulaciones": 5_000,
        "barca_xi_override": [{"out": out_player["nombre"], "in": in_player["nombre"]}],
    }
    if baja_name:
        payload["altas_manuales"] = [{"equipo_id": "Barcelona", "jugador_id": baja_name}]

    updated = client.post("/api/simulate", json=payload).json()
    _assert_team_lineup_invariants(updated["barca"])
    _assert_team_lineup_invariants(updated["rival"])

    new_starter = next((p for p in updated["barca"]["titulares"] if p["nombre"] == in_player["nombre"]), None)
    assert new_starter is not None
    assert new_starter["line_index"] == out_player["line_index"]
    assert new_starter["slot_ratio"] == out_player["slot_ratio"]
    assert any(p["nombre"] == out_player["nombre"] for p in updated["barca"]["suplentes"])
    if baja_name:
        assert not any(b["nombre"] == baja_name for b in updated["barca"]["bajas"])


def test_preserve_overrides_across_simulates_and_refresh() -> None:
    base = client.post(
        "/api/simulate",
        json={"rival_id": "Celta Vigo", "barca_local": True, "simulaciones": 5_000},
    ).json()
    out_p = base["barca"]["titulares"][-1]
    in_p = base["barca"]["suplentes"][0]
    baja_name = base["barca"]["bajas"][0]["nombre"] if base["barca"]["bajas"] else None
    sub_baja = base["barca"]["suplentes"][1]

    override_req: dict[str, Any] = {
        "rival_id": "Celta Vigo",
        "barca_local": True,
        "simulaciones": 5_000,
        "barca_xi_override": [{"out": out_p["nombre"], "in": in_p["nombre"]}],
        "bajas_manuales": [{"equipo_id": "Barcelona", "jugador_id": sub_baja["id"]}],
    }
    if baja_name:
        override_req["altas_manuales"] = [{"equipo_id": "Barcelona", "jugador_id": baja_name}]

    # Call 1: Apply overrides
    res1 = client.post("/api/simulate", json=override_req).json()
    assert any(p["nombre"] == in_p["nombre"] for p in res1["barca"]["titulares"])
    assert not any(p["nombre"] == sub_baja["nombre"] for p in res1["barca"]["suplentes"])

    # Call 2: Simulate again with same overrides (e.g., changing simulations or pressing Simular)
    res2 = client.post("/api/simulate", json={**override_req, "simulaciones": 10_000}).json()
    assert any(p["nombre"] == in_p["nombre"] for p in res2["barca"]["titulares"])

    # Call 3: Refresh lineup from internet (empty overrides + forzar_actualizacion=True)
    res3 = client.post(
        "/api/simulate",
        json={"rival_id": "Celta Vigo", "barca_local": True, "simulaciones": 5_000, "forzar_actualizacion": True},
    ).json()
    assert any(p["nombre"] == out_p["nombre"] for p in res3["barca"]["titulares"])


def test_frontend_payload_overrides_accents_short_names_and_multi_swaps() -> None:
    base = client.post(
        "/api/simulate",
        json={"rival_id": "Celta Vigo", "barca_local": True, "simulaciones": 5_000},
    ).json()
    b_st = base["barca"]["titulares"]
    b_sub = base["barca"]["suplentes"]
    r_st = base["rival"]["titulares"]
    r_sub = base["rival"]["suplentes"]

    # Exact frontend api.ts payload format with accents, short_names, and multiple sequential swaps
    payload = {
        "rival_id": "Celta Vigo",
        "barca_local": True,
        "simulaciones": 5_000,
        "bajas_manuales": [],
        "altas_manuales": [],
        "barca_xi_override": [
            {"out": b_st[-1]["nombre"], "in": b_sub[0]["nombre"]},  # sub in by full accented name
            {"out": b_st[8]["short_name"], "in": b_st[5]["short_name"]},  # starter-to-starter swap by short_name
        ],
        "rival_xi_override": [
            {"out": r_st[-1]["short_name"], "in": r_sub[0]["nombre"]},
        ],
        "event_id": base["event_id"],
        "competition_slug": base["competition_slug"],
        "forzar_actualizacion": False,
    }
    res = client.post("/api/simulate", json=payload).json()
    _assert_team_lineup_invariants(res["barca"])
    _assert_team_lineup_invariants(res["rival"])

    assert any(p["nombre"] == b_sub[0]["nombre"] for p in res["barca"]["titulares"])
    assert any(p["nombre"] == r_sub[0]["nombre"] for p in res["rival"]["titulares"])
    # Swapped starters exchanged their line_index & slot_ratio
    p8_after = next(p for p in res["barca"]["titulares"] if p["nombre"] == b_st[8]["nombre"])
    p5_after = next(p for p in res["barca"]["titulares"] if p["nombre"] == b_st[5]["nombre"])
    assert p8_after["line_index"] == b_st[5]["line_index"]
    assert p5_after["line_index"] == b_st[8]["line_index"]


def test_api_xi_impact_changes_xg_and_win_prob() -> None:
    # Scenario A: strong XI (Rodri, Pedri, Gordon, Olmo, Lamine Yamal, Raphinha)
    res_strong = client.post(
        "/api/simulate",
        json={
            "rival_id": "Celta Vigo",
            "barca_local": True,
            "simulaciones": 20_000,
            "barca_xi_override": [{"out": "Brian Fariñas", "in": "Rodri"}],
        },
    ).json()

    # Scenario B: rotation/youth XI (replacing Gordon, Olmo, Lamine Yamal with bench/youth players)
    res_weak = client.post(
        "/api/simulate",
        json={
            "rival_id": "Celta Vigo",
            "barca_local": True,
            "simulaciones": 20_000,
            "barca_xi_override": [
                {"out": "Anthony Gordon", "in": "Òscar Gistau"},
                {"out": "Dani Olmo", "in": "Tommy Marqués"},
                {"out": "Lamine Yamal", "in": "Brian Fariñas"},
            ],
        },
    ).json()

    assert "xi_impact" in res_strong and "xi_impact" in res_weak
    assert res_strong.get("compute_backend") in ("CPU (NumPy)", "GPU (CUDA)", "GPU (CuPy)")
    assert res_strong["xg"]["local"] > res_weak["xg"]["local"]
    assert res_strong["probabilidades"]["local"] > res_weak["probabilidades"]["local"]
    assert res_weak["xi_impact"]["barca"]["attack_pct"] < 0.0

    # Debutant Òscar Gistau must have non-zero individual probabilities
    gistau = next((p for p in res_weak["barca"]["titulares"] if "Gistau" in p["nombre"]), None)
    if gistau is not None:
        assert gistau["mercados"]["+0.5 Gol"]["probabilidad"] > 0.0
        assert gistau["mercados"]["+0.5 Tiros Puerta"]["probabilidad"] > 0.0


def test_live_odds_client_caching_cooldown_and_credits_brake(tmp_path, monkeypatch) -> None:
    from datetime import datetime, timedelta, timezone
    from src.scrapers.cache_manager import CacheManager
    from src.scrapers.odds_client import LiveOddsClient
    import httpx

    monkeypatch.setenv("ODDS_API_KEY", "test-key-123")
    calls = {"count": 0}

    class _FakeResponse:
        status_code = 200
        headers = {"x-requests-remaining": "486", "x-requests-used": "14"}

        def json(self):
            return [
                {
                    "home_team": "FC Barcelona",
                    "away_team": "Espanyol",
                    "bookmakers": [
                        {
                            "key": "winamax_fr",
                            "last_update": "2026-12-26T21:00:00Z",
                            "markets": [
                                {
                                    "key": "h2h",
                                    "outcomes": [
                                        {"name": "FC Barcelona", "price": 1.32},
                                        {"name": "Draw", "price": 5.50},
                                        {"name": "Espanyol", "price": 9.20},
                                    ],
                                },
                                {
                                    "key": "totals",
                                    "outcomes": [
                                        {"name": "Over", "point": 2.5, "price": 1.48},
                                        {"name": "Under", "point": 2.5, "price": 2.65},
                                    ],
                                },
                            ],
                        }
                    ],
                }
            ]

    def _fake_get(url, params=None, timeout=8.0):
        calls["count"] += 1
        return _FakeResponse()

    monkeypatch.setattr(httpx, "get", _fake_get)
    cache = CacheManager(cache_dir=tmp_path)
    client = LiveOddsClient(cache=cache)

    # 1. First call fetches from provider and records credit headers
    r1 = client.fetch_match_odds("Espanyol", barca_local=True, competition_slug="esp.1")
    assert calls["count"] == 1
    assert r1["status"] == "connected"
    assert r1["from_cache"] is False
    assert r1["credits_remaining"] == 486
    assert r1["credits_used"] == 14
    assert r1["winamax"]["odds"]["1 (FC Barcelona)"] == 1.32
    assert r1["winamax"]["odds"]["Más de 2.5 Goles"] == 1.48
    assert r1["pokerstars"]["status"] == "unsupported"

    # 2. Second call within TTL reuses cache (0 extra credits)
    r2 = client.fetch_match_odds("Espanyol", barca_local=True, competition_slug="esp.1")
    assert calls["count"] == 1
    assert r2["from_cache"] is True
    assert r2["credits_remaining"] == 486

    # 3. Forced refresh within 2-minute cooldown reuses cache (prevents double-click spend)
    r3 = client.fetch_match_odds("Espanyol", barca_local=True, competition_slug="esp.1", force_refresh=True)
    assert calls["count"] == 1
    assert r3["from_cache"] is True

    # 4. Low-credits safety brake (< 20 remaining) blocks automatic refresh even when cache is expired
    old_iso = (datetime.now(timezone.utc) - timedelta(hours=10)).isoformat()
    cache.save_json(
        "odds_v2_soccer_spain_la_liga",
        {
            "events": _FakeResponse().json(),
            "fetched_at": old_iso,
            "credits_remaining": 15,
            "credits_used": 485,
        },
    )
    r4 = client.fetch_match_odds("Espanyol", barca_local=True, competition_slug="esp.1", force_refresh=False)
    assert calls["count"] == 1
    assert r4["from_cache"] is True
    assert r4["credits_remaining"] == 15


def test_api_player_analysis(tmp_path, monkeypatch) -> None:
    from src.analytics import player_analysis as pa
    from src.scrapers.cache_manager import CacheManager

    fake_summary = {
        "header": {
            "competitions": [
                {
                    "date": "2026-12-19T20:00:00Z",
                    "competitors": [
                        {"homeAway": "home", "score": "3", "team": {"displayName": "FC Barcelona", "logo": "https://example.com/fcb.png"}},
                        {"homeAway": "away", "score": "0", "team": {"displayName": "Real Sociedad", "logo": "https://example.com/rso.png"}},
                    ],
                }
            ]
        },
        "rosters": [
            {
                "homeAway": "home",
                "team": {"displayName": "FC Barcelona"},
                "roster": [
                    {
                        "starter": True,
                        "athlete": {"id": "999", "displayName": "Pedri"},
                        "stats": [
                            {"name": "appearances", "value": 1.0},
                            {"name": "totalShots", "value": 3.0},
                            {"name": "shotsOnTarget", "value": 1.0},
                            {"name": "totalGoals", "value": 1.0},
                            {"name": "goalAssists", "value": 1.0},
                            {"name": "foulsCommitted", "value": 1.0},
                            {"name": "foulsSuffered", "value": 2.0},
                            {"name": "yellowCards", "value": 0.0},
                        ],
                    }
                ],
            }
        ],
    }

    monkeypatch.setattr(
        pa,
        "_collect_completed_events",
        lambda team_name, comp, cache, max_matches=15: [
            {"event_id": "12345", "competition_slug": "esp.1", "competition_name": "LaLiga", "date_iso": "2026-12-19T20:00:00Z"}
        ],
    )
    monkeypatch.setattr(pa, "_fetch_summary_cached", lambda cache, eid, slug, timeout=8.0: fake_summary)

    res = pa.get_player_match_analysis("Barcelona", "Pedri", athlete_id="999", cache=CacheManager(cache_dir=tmp_path))
    assert res["matches_count"] == 1
    log = res["logs"][0]
    assert log["opponent"] == "Real Sociedad"
    assert log["shots"] == 3
    assert log["shots_on_target"] == 1
    assert log["goal_or_assist"] == 2
    assert log["fouls_committed"] == 1


