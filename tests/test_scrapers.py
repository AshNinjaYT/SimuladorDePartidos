"""Unit tests for cache manager, team normalization, and scraper fallback behavior."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pandas as pd

from src.scrapers.cache_manager import CacheManager
from src.scrapers.football_data import FootballDataClient, normalize_team_name
from src.scrapers.player_stats import PlayerStats, PlayerStatsClient


def test_team_name_normalization() -> None:
    assert normalize_team_name("Barcelona") == "Barcelona"
    assert normalize_team_name("FC Barcelona") == "Barcelona"
    assert normalize_team_name("La Coruna") == "Deportivo La Coruna"
    assert normalize_team_name("Deportivo La Coruña") == "Deportivo La Coruna"
    assert normalize_team_name("Ath Madrid") == "Atletico Madrid"
    assert normalize_team_name("Espanol") == "Espanyol"


def test_cache_manager_ttl_and_stale_fallback(tmp_path: Path) -> None:
    cm = CacheManager(cache_dir=tmp_path, ttl_hours=1.0)
    df = pd.DataFrame({"a": [1, 2], "b": ["x", "y"]})
    path = cm.save_dataframe("test_df", df)

    fresh = cm.load_dataframe("test_df", allow_stale=False)
    assert fresh.is_hit and not fresh.is_stale
    assert len(fresh.data) == 2

    # Force mtime 2 hours in the past
    old_time = time.time() - 7200
    os.utime(path, (old_time, old_time))

    expired = cm.load_dataframe("test_df", allow_stale=False)
    assert not expired.is_hit and expired.is_stale

    stale_ok = cm.load_dataframe("test_df", allow_stale=True)
    assert stale_ok.is_hit and stale_ok.is_stale
    assert len(stale_ok.data) == 2


def test_football_data_stale_fallback_on_network_error(tmp_path: Path, monkeypatch) -> None:
    cm = CacheManager(cache_dir=tmp_path, ttl_hours=0.0001)
    df = pd.DataFrame(
        {
            "Season": ["2627"],
            "Date": [pd.Timestamp("2026-10-01")],
            "HomeTeam": ["Barcelona"],
            "AwayTeam": ["Valencia"],
            "FTHG": [3],
            "FTAG": [1],
            "HTHG": [1],
            "HTAG": [0],
            "HS": [18],
            "AS": [7],
            "HST": [8],
            "AST": [2],
            "HC": [7],
            "AC": [3],
            "HF": [10],
            "AF": [14],
            "HY": [1],
            "AY": [3],
            "HR": [0],
            "AR": [0],
        }
    )
    path = cm.save_dataframe("football_data_SP1_2627", df)
    old_time = time.time() - 3600
    os.utime(path, (old_time, old_time))

    client = FootballDataClient(cache=cm)

    def _fail_get(*args, **kwargs):
        raise ConnectionError("Simulated 403/network block")

    import httpx

    monkeypatch.setattr(httpx.Client, "get", _fail_get)
    loaded_df, status = client.fetch_season(temporada="2627", competicion="LaLiga")
    assert status == "cache_stale_fallback"
    assert len(loaded_df) == 1
    assert loaded_df.iloc[0]["HomeTeam"] == "Barcelona"


def test_player_stats_stale_fallback_on_all_sources_blocked(tmp_path: Path, monkeypatch) -> None:
    cm = CacheManager(cache_dir=tmp_path, ttl_hours=0.0001)
    sample = PlayerStats(
        name="Lamine Yamal",
        team="Barcelona",
        position="F",
        minutes=900.0,
        appearances=11,
        starts=10,
        sub_ins=1,
        goals=6.0,
        assists=5.0,
        xg=5.2,
        xa=4.1,
        shots=35.0,
        shots_on_target=16.0,
        fouls_committed=7.0,
        yellow_cards=1.0,
        red_cards=0.0,
        xg_per_90=0.52,
        xa_per_90=0.41,
        shots_per_90=3.5,
        sot_per_90=1.6,
        fouls_per_90=0.7,
        yellow_per_90=0.1,
        source="espn_api",
    )
    path = cm.save_json("players_barcelona_2627", [sample.to_dict()])
    old_time = time.time() - 3600
    os.utime(path, (old_time, old_time))

    client = PlayerStatsClient(cache=cm)
    monkeypatch.setattr(client, "_fetch_understat", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("403")))
    monkeypatch.setattr(client, "_fetch_fotmob", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("401")))
    monkeypatch.setattr(client, "_fetch_espn", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("429")))

    players, status = client.fetch_team_players("Barcelona", "2627")
    assert status == "cache_stale_fallback"
    assert len(players) == 1
    assert players[0].name == "Lamine Yamal"
