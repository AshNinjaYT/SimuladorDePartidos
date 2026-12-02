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
        "+0.5 Tiros Puerta",
        "+1.5 Tiros Puerta",
        "+1.5 Tiros",
        "+0.5 Tarjeta",
    }
    for player in barca_titulares + rival_titulares:
        assert player["posicion"] in valid_positions
        assert player["headshot_url"].startswith("https://")
        assert required_markets.issubset(set(player["mercados"].keys()))

    for player in barca_titulares:
        assert "Pedri" not in player["nombre"]

    # Check circular statistics categories
    for cat in ("Goles y Partido", "Córners", "Tiros y Tarjetas", "Marcadores Exactos"):
        items = data["estadisticas"][cat]
        assert len(items) >= 1
        for m in items:
            assert m["probabilidad"] is not None
            assert not math.isnan(m["probabilidad"])
            assert 0.0 <= m["probabilidad"] <= 100.0


def test_match_context_referee_and_confirmed_vs_probable() -> None:
    from src.scrapers.match_context import MatchContextClient

    ctx_client = MatchContextClient()
    estado, nombre, factor = ctx_client._extract_official({})
    assert estado == "sin_confirmar"
    assert nombre == "Arbitro sin confirmar"
    assert factor == 1.0

    estado2, nombre2, _ = ctx_client._extract_official(
        {"gameInfo": {"officials": [{"displayName": "Jesus Gil Manzano", "position": {"name": "Referee"}}]}}
    )
    assert estado2 == "confirmado"
    assert nombre2 == "Jesus Gil Manzano"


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


def test_colab_ui_notebook_json_and_syntax() -> None:
    nb_path = Path(__file__).resolve().parent.parent / "notebooks" / "colab_ui.ipynb"
    assert nb_path.exists()
    data = json.loads(nb_path.read_text(encoding="utf-8"))
    assert data["nbformat"] == 4
    assert len(data["cells"]) >= 3
    for cell in data["cells"]:
        if cell["cell_type"] == "code":
            ast.parse("".join(cell["source"]))
