"""ETL module for downloading, cleaning, and caching football-data.co.uk CSVs."""

from __future__ import annotations

import io
import logging
import unicodedata
from typing import Iterable

import httpx
import pandas as pd

import config
from src.scrapers.cache_manager import CacheManager

logger = logging.getLogger(__name__)

REQUIRED_NUMERIC_COLS: tuple[str, ...] = (
    "FTHG",
    "FTAG",
    "HTHG",
    "HTAG",
    "HS",
    "AS",
    "HST",
    "AST",
    "HC",
    "AC",
    "HF",
    "AF",
    "HY",
    "AY",
    "HR",
    "AR",
)

OPTIONAL_NUMERIC_COLS: tuple[str, ...] = ("HxG", "AxG")


def _strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def normalize_team_name(name: str) -> str:
    """Normalize a team name to its canonical representation."""
    if not isinstance(name, str):
        return str(name)
    cleaned = _strip_accents(name).strip()
    key = cleaned.lower()
    if key in config.TEAM_NAME_ALIASES:
        return config.TEAM_NAME_ALIASES[key]
    return cleaned


def resolve_league_code(competicion: str) -> str:
    """Map competition name to football-data.co.uk league code."""
    if competicion in config.COMPETITION_LEAGUE_CODES:
        return config.COMPETITION_LEAGUE_CODES[competicion]
    for k, v in config.COMPETITION_LEAGUE_CODES.items():
        if k.lower() == competicion.lower():
            return v
    raise ValueError(
        f"Unsupported competition '{competicion}'. "
        f"Available: {list(config.COMPETITION_LEAGUE_CODES.keys())}"
    )


def clean_football_data_df(raw_df: pd.DataFrame, temporada: str) -> pd.DataFrame:
    """Clean and standardize a raw football-data.co.uk DataFrame."""
    df = raw_df.copy()
    df = df.dropna(subset=["Date", "HomeTeam", "AwayTeam", "FTHG", "FTAG"]).copy()

    df["Date"] = pd.to_datetime(df["Date"], dayfirst=True, errors="coerce")
    df = df.dropna(subset=["Date"]).copy()

    df["HomeTeam"] = df["HomeTeam"].astype(str).map(normalize_team_name)
    df["AwayTeam"] = df["AwayTeam"].astype(str).map(normalize_team_name)
    df["Season"] = str(temporada)

    keep_cols: list[str] = ["Season", "Date", "HomeTeam", "AwayTeam"]
    if "Time" in df.columns:
        df["Time"] = df["Time"].fillna("").astype(str)
        keep_cols.append("Time")
    if "FTR" in df.columns:
        keep_cols.append("FTR")

    for col in REQUIRED_NUMERIC_COLS:
        if col not in df.columns:
            df[col] = pd.NA
        df[col] = pd.to_numeric(df[col], errors="coerce")
        keep_cols.append(col)

    for col in OPTIONAL_NUMERIC_COLS:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
            keep_cols.append(col)

    df = df[keep_cols].sort_values("Date").reset_index(drop=True)
    return df


def describe_team_source(df: pd.DataFrame, status_by_season: dict[str, str]) -> str:
    """Return a transparent description of team match data and xG availability by season."""
    parts: list[str] = []
    for season, st in status_by_season.items():
        sub = df[df["Season"] == str(season)] if "Season" in df.columns else df
        has_xg = (
            "HxG" in sub.columns
            and "AxG" in sub.columns
            and int(sub["HxG"].notna().sum()) > 0
        )
        xg_label = "HxG/AxG real + goles reales" if has_xg else "solo goles reales (sin HxG)"
        parts.append(f"{season}: {st} ({xg_label})")
    return "football-data.co.uk [" + "; ".join(parts) + "]"


class FootballDataClient:
    """Downloads and caches match data from football-data.co.uk."""

    def __init__(
        self,
        cache: CacheManager | None = None,
        timeout: float = config.HTTP_TIMEOUT_SECONDS,
    ) -> None:
        self.cache = cache or CacheManager()
        self.timeout = timeout

    def _build_url(self, temporada: str, league_code: str) -> str:
        return config.FOOTBALL_DATA_URL_TEMPLATE.format(
            temporada=temporada,
            league_code=league_code,
        )

    def fetch_season(
        self,
        temporada: str = config.DEFAULT_TEMPORADA,
        competicion: str = config.DEFAULT_COMPETICION,
        force_refresh: bool = False,
    ) -> tuple[pd.DataFrame, str]:
        """Fetch cleaned match DataFrame for a season and return (df, source_status).

        source_status is one of: 'cache_fresh', 'network', 'cache_stale_fallback'.
        """
        league_code = resolve_league_code(competicion)
        cache_key = f"football_data_{league_code}_{temporada}"

        if not force_refresh:
            cached = self.cache.load_dataframe(cache_key, allow_stale=False)
            if cached.is_hit and cached.data is not None:
                logger.info("Loaded %s from fresh cache (%s)", cache_key, cached.path)
                return cached.data, "cache_fresh"

        url = self._build_url(temporada, league_code)
        headers = {"User-Agent": config.DEFAULT_USER_AGENTS[0]}

        try:
            with httpx.Client(
                timeout=self.timeout,
                follow_redirects=True,
                headers=headers,
            ) as client:
                resp = client.get(url)
                resp.raise_for_status()
            raw_df = pd.read_csv(io.StringIO(resp.text))
            cleaned = clean_football_data_df(raw_df, temporada=temporada)
            self.cache.save_dataframe(cache_key, cleaned)
            logger.info("Downloaded %d matches from %s", len(cleaned), url)
            return cleaned, "network"
        except Exception as exc:
            logger.warning("Network fetch failed for %s: %s", url, exc)
            stale = self.cache.load_dataframe(cache_key, allow_stale=True)
            if stale.is_hit and stale.data is not None:
                logger.warning(
                    "Using stale cache fallback for %s (%s)", cache_key, stale.path
                )
                return stale.data, "cache_stale_fallback"
            raise RuntimeError(
                f"Failed to download {url} and no cached fallback exists: {exc}"
            ) from exc

    def fetch_seasons(
        self,
        temporadas: Iterable[str],
        competicion: str = config.DEFAULT_COMPETICION,
        force_refresh: bool = False,
    ) -> tuple[pd.DataFrame, dict[str, str]]:
        """Fetch and concatenate multiple seasons, returning (df, status_by_season)."""
        frames: list[pd.DataFrame] = []
        statuses: dict[str, str] = {}
        for temp in temporadas:
            try:
                df, status = self.fetch_season(
                    temporada=temp,
                    competicion=competicion,
                    force_refresh=force_refresh,
                )
                frames.append(df)
                statuses[temp] = status
            except RuntimeError as exc:
                logger.warning("Skipping season %s: %s", temp, exc)
                statuses[temp] = "unavailable"
        if not frames:
            raise RuntimeError("No season data could be loaded from any source.")
        combined = pd.concat(frames, ignore_index=True).sort_values("Date").reset_index(drop=True)
        return combined, statuses

    def find_rival_domestic_matches(
        self,
        rival_canon: str,
        temporadas: Iterable[str],
        force_refresh: bool = False,
    ) -> tuple[pd.DataFrame | None, str | None]:
        """Search supported European domestic leagues in football-data.co.uk for a non-LaLiga rival."""
        for code in config.EUROPEAN_DOMESTIC_CODES:
            try:
                df, _ = self.fetch_seasons(
                    temporadas=temporadas,
                    competicion=code,
                    force_refresh=force_refresh,
                )
                has_team = (df["HomeTeam"] == rival_canon).any() or (df["AwayTeam"] == rival_canon).any()
                if has_team:
                    return df, f"football-data.co.uk ({code})"
            except Exception:
                continue
        return None, None
