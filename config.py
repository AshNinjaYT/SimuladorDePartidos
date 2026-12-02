"""Global configuration, constants, URLs, and model parameters."""

from __future__ import annotations

from pathlib import Path

# Paths
ROOT_DIR: Path = Path(__file__).resolve().parent
DATA_DIR: Path = ROOT_DIR / "data"
CACHE_DIR: Path = DATA_DIR / "cache"
OUTPUTS_DIR: Path = ROOT_DIR / "outputs"

# Cache configuration
DEFAULT_CACHE_TTL_HOURS: float = 12.0

# Data sources
FOOTBALL_DATA_URL_TEMPLATE: str = (
    "https://www.football-data.co.uk/mmz4281/{temporada}/{league_code}.csv"
)

COMPETITION_LEAGUE_CODES: dict[str, str] = {
    "LaLiga": "SP1",
    "LaLiga2": "SP2",
    "SP1": "SP1",
    "SP2": "SP2",
    "Premier League": "E0",
    "E0": "E0",
    "Bundesliga": "D1",
    "D1": "D1",
    "Serie A": "I1",
    "I1": "I1",
    "Ligue 1": "F1",
    "F1": "F1",
    "Eredivisie": "N1",
    "N1": "N1",
    "Liga Portugal": "P1",
    "P1": "P1",
}

EUROPEAN_DOMESTIC_CODES: tuple[str, ...] = ("E0", "D1", "I1", "F1", "N1", "P1", "SP2")

DEFAULT_TEMPORADA: str = "2627"
PREVIOUS_TEMPORADA: str = "2526"
DEFAULT_COMPETICION: str = "LaLiga"

# HTTP configuration
HTTP_TIMEOUT_SECONDS: float = 20.0
DEFAULT_USER_AGENTS: tuple[str, ...] = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
)

# Model & Simulation parameters
DEFAULT_N_SIMULACIONES: int = 100_000
DEFAULT_SEED: int = 42

# Exponential time decay (per day): half-life ~ 154 days -> xi ~ 0.0045
TIME_DECAY_XI: float = 0.0045

# Bayesian shrinkage threshold when team has few venue matches in current season
MIN_MATCHES_FULL_WEIGHT: int = 4

# Damping exponent & bounds on team attack/defense ratios to prevent multiplicative blowups
STRENGTH_DAMPING_EXP: float = 0.95
ATT_RATIO_BOUNDS: tuple[float, float] = (0.55, 1.95)
DEF_RATIO_BOUNDS: tuple[float, float] = (0.55, 1.50)
LAMBDA_HOME_BOUNDS: tuple[float, float] = (0.25, 3.20)
LAMBDA_AWAY_BOUNDS: tuple[float, float] = (0.20, 2.85)

# Weighting between xG and actual goals when xG is available
XG_WEIGHT: float = 0.65
ACTUAL_GOALS_WEIGHT: float = 0.35

# Dixon-Coles low-score correlation parameter (typical range -0.15 to -0.05)
DEFAULT_DIXON_COLES_RHO: float = -0.08

# Default league average cards per match (used as fallback if league data unavailable)
DEFAULT_LEAGUE_CARDS_PER_MATCH: float = 4.6

# Team name canonicalization map (lowercase stripped -> canonical name)
TEAM_NAME_ALIASES: dict[str, str] = {
    "barcelona": "Barcelona",
    "fc barcelona": "Barcelona",
    "barca": "Barcelona",
    "fc barca": "Barcelona",
    "real madrid": "Real Madrid",
    "ath madrid": "Atletico Madrid",
    "atletico madrid": "Atletico Madrid",
    "atletico de madrid": "Atletico Madrid",
    "ath bilbao": "Athletic Bilbao",
    "athletic bilbao": "Athletic Bilbao",
    "athletic club": "Athletic Bilbao",
    "sociedad": "Real Sociedad",
    "real sociedad": "Real Sociedad",
    "betis": "Real Betis",
    "real betis": "Real Betis",
    "sevilla": "Sevilla",
    "villarreal": "Villarreal",
    "valencia": "Valencia",
    "osasuna": "Osasuna",
    "getafe": "Getafe",
    "celta": "Celta Vigo",
    "celta vigo": "Celta Vigo",
    "mallorca": "Mallorca",
    "girona": "Girona",
    "vallecano": "Rayo Vallecano",
    "rayo vallecano": "Rayo Vallecano",
    "espanol": "Espanyol",
    "espanyol": "Espanyol",
    "alaves": "Alaves",
    "las palmas": "Las Palmas",
    "leganes": "Leganes",
    "valladolid": "Valladolid",
    "la coruna": "Deportivo La Coruna",
    "deportivo": "Deportivo La Coruna",
    "deportivo la coruna": "Deportivo La Coruna",
    "deportivo de la coruna": "Deportivo La Coruna",
    "dep. la coruna": "Deportivo La Coruna",
    "elche": "Elche",
    "levante": "Levante",
    "oviedo": "Real Oviedo",
    "real oviedo": "Real Oviedo",
    "almeria": "Almeria",
    "granada": "Granada",
    "cadiz": "Cadiz",
    "malaga": "Malaga",
    "malaga cf": "Malaga",
    "santander": "Racing Santander",
    "racing": "Racing Santander",
    "racing santander": "Racing Santander",
    "mirandes": "Mirandes",
    "granada cf": "Granada",
    "manchester city": "Man City",
    "man city": "Man City",
    "manchester united": "Man United",
    "man united": "Man United",
    "liverpool": "Liverpool",
    "arsenal": "Arsenal",
    "chelsea": "Chelsea",
    "bayern munich": "Bayern Munich",
    "fc bayern munchen": "Bayern Munich",
    "borussia dortmund": "Dortmund",
    "dortmund": "Dortmund",
    "paris saint-germain": "Paris SG",
    "psg": "Paris SG",
    "paris sg": "Paris SG",
    "inter": "Inter",
    "inter milan": "Inter",
    "ac milan": "Milan",
    "milan": "Milan",
    "juventus": "Juventus",
    "napoli": "Napoli",
    "benfica": "Benfica",
    "fc porto": "Porto",
    "porto": "Porto",
    "sporting cp": "Sp Lisbon",
    "ajax": "Ajax",
    "psv": "PSV Eindhoven",
    "psv eindhoven": "PSV Eindhoven",
    "feyenoord": "Feyenoord",
}
