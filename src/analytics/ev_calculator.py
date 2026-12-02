"""Expected Value (EV) and Edge calculator against external bookmaker odds."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class EVEvaluation:
    """Comparison between model probability and bookmaker decimal odds."""

    market: str
    model_prob: float
    fair_odds: float | None
    bookie_odds: float
    implied_bookie_prob: float
    edge_pct: float
    ev_pct: float
    is_value: bool


def evaluar_cuotas(
    resultados_sim: dict[str, Any],
    dict_cuotas_casa: dict[str, float],
) -> list[EVEvaluation]:
    """Compare simulated probabilities against bookmaker decimal odds.

    Returns a list of EVEvaluation sorted by descending EV (%).
    """
    flat_probs: dict[str, float] = resultados_sim.get("flat_probs", {})
    # Build case-insensitive lookup for convenience
    lower_map = {k.lower(): (k, v) for k, v in flat_probs.items()}

    evaluations: list[EVEvaluation] = []
    for market_name, bookie_odds in dict_cuotas_casa.items():
        if bookie_odds <= 1.0:
            raise ValueError(f"Bookmaker odds must be > 1.0 for '{market_name}', got {bookie_odds}")

        if market_name in flat_probs:
            canonical_name = market_name
            prob = flat_probs[market_name]
        elif market_name.lower() in lower_map:
            canonical_name, prob = lower_map[market_name.lower()]
        else:
            # Substring fallback match if unambiguous
            matches = [(k, v) for k, v in flat_probs.items() if market_name.lower() in k.lower()]
            if not matches:
                continue
            canonical_name, prob = matches[0]

        implied_prob = 1.0 / bookie_odds
        edge_pct = (prob - implied_prob) * 100.0
        ev_pct = (prob * bookie_odds - 1.0) * 100.0
        fair_odds = (1.0 / prob) if prob > 1e-6 else None

        evaluations.append(
            EVEvaluation(
                market=canonical_name,
                model_prob=prob,
                fair_odds=fair_odds,
                bookie_odds=bookie_odds,
                implied_bookie_prob=implied_prob,
                edge_pct=edge_pct,
                ev_pct=ev_pct,
                is_value=ev_pct > 0.0,
            )
        )

    evaluations.sort(key=lambda e: e.ev_pct, reverse=True)
    return evaluations
