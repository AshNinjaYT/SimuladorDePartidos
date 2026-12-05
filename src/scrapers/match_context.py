"""Real-time match context from ESPN: event detection, official referee, injuries, and confirmed/probable lineups."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import httpx
from bs4 import BeautifulSoup

import config
from src.scrapers.cache_manager import CacheManager
from src.scrapers.football_data import _strip_accents, normalize_team_name
from src.scrapers.injuries import InjuriesClient
from src.scrapers.media_resolver import match_player_name_strict
from src.scrapers.player_stats import PlayerStats, PlayerStatsClient, _parse_exclusion_list

logger = logging.getLogger(__name__)

ESPN_SCOREBOARD_URL = "https://site.api.espn.com/apis/site/v2/sports/soccer/{league_slug}/scoreboard"
ESPN_SCHEDULE_URL = "https://site.api.espn.com/apis/site/v2/sports/soccer/{league_slug}/teams/{team_id}/schedule"
ESPN_SUMMARY_URL = "https://site.api.espn.com/apis/site/v2/sports/soccer/{league_slug}/summary?event={event_id}"
FF_CALENDAR_URL = "https://www.futbolfantasy.com/laliga/calendario"

BARCELONA_ESPN_ID = "83"

_FF_TEAM_SLUG_TOKENS: dict[str, str] = {
    "barcelona": "barcelona",
    "atletico madrid": "atletico",
    "real madrid": "real-madrid",
    "athletic bilbao": "athletic",
    "real sociedad": "real-sociedad",
    "real betis": "betis",
    "sevilla": "sevilla",
    "villarreal": "villarreal",
    "valencia": "valencia",
    "celta vigo": "celta",
    "osasuna": "osasuna",
    "getafe": "getafe",
    "mallorca": "mallorca",
    "girona": "girona",
    "rayo vallecano": "rayo",
    "espanyol": "espanyol",
    "alaves": "alaves",
    "deportivo la coruna": "deportivo",
    "elche": "elche",
    "levante": "levante",
    "malaga": "malaga",
    "racing santander": "racing",
    "real oviedo": "oviedo",
}


@dataclass
class TeamLineupContext:
    """Lineup context (confirmed or probable) for a single team."""

    team: str
    team_id: str
    logo_url: str
    formation: str
    starters: list[tuple[PlayerStats, float]]
    subs: list[tuple[PlayerStats, float]]
    bajas_detectadas: list[dict[str, str]] = field(default_factory=list)
    bajas_manuales: list[str] = field(default_factory=list)
    tactical_slots: dict[str, dict[str, Any]] = field(default_factory=dict)


# Deterministic ESPN/Opta formationPlace (1..11) -> (line_index, slot_ratio [0=Left..1=Right], tactical_role)
FORMATION_PLACE_MAP: dict[str, dict[int, tuple[int, float, str]]] = {
    "4-2-3-1": {
        1: (0, 0.50, "GK"),
        3: (1, 0.08, "LB"),
        6: (1, 0.36, "LCB"),
        5: (1, 0.64, "RCB"),
        2: (1, 0.92, "RB"),
        4: (2, 0.30, "LDM"),
        8: (2, 0.70, "RDM"),
        11: (3, 0.12, "LAM"),
        10: (3, 0.50, "CAM"),
        7: (3, 0.88, "RAM"),
        9: (4, 0.50, "ST"),
    },
    "4-3-3": {
        1: (0, 0.50, "GK"),
        3: (1, 0.08, "LB"),
        6: (1, 0.36, "LCB"),
        5: (1, 0.64, "RCB"),
        2: (1, 0.92, "RB"),
        8: (2, 0.20, "LCM"),
        4: (2, 0.50, "CDM"),
        7: (2, 0.80, "RCM"),
        11: (3, 0.14, "LW"),
        9: (3, 0.50, "ST"),
        10: (3, 0.86, "RW"),
    },
    "4-4-2": {
        1: (0, 0.50, "GK"),
        3: (1, 0.08, "LB"),
        6: (1, 0.36, "LCB"),
        5: (1, 0.64, "RCB"),
        2: (1, 0.92, "RB"),
        11: (2, 0.08, "LM"),
        8: (2, 0.36, "LCM"),
        4: (2, 0.64, "RCM"),
        7: (2, 0.92, "RM"),
        9: (3, 0.32, "LST"),
        10: (3, 0.68, "RST"),
    },
    "4-1-4-1": {
        1: (0, 0.50, "GK"),
        3: (1, 0.08, "LB"),
        6: (1, 0.36, "LCB"),
        5: (1, 0.64, "RCB"),
        2: (1, 0.92, "RB"),
        4: (2, 0.50, "CDM"),
        11: (3, 0.08, "LM"),
        8: (3, 0.36, "LCM"),
        10: (3, 0.64, "RCM"),
        7: (3, 0.92, "RM"),
        9: (4, 0.50, "ST"),
    },
    "3-4-2-1": {
        1: (0, 0.50, "GK"),
        6: (1, 0.18, "LCB"),
        5: (1, 0.50, "CB"),
        4: (1, 0.82, "RCB"),
        3: (2, 0.08, "LWB"),
        8: (2, 0.36, "LCM"),
        7: (2, 0.64, "RCM"),
        2: (2, 0.92, "RWB"),
        11: (3, 0.30, "LAM"),
        10: (3, 0.70, "RAM"),
        9: (4, 0.50, "ST"),
    },
    "3-5-2": {
        1: (0, 0.50, "GK"),
        6: (1, 0.18, "LCB"),
        5: (1, 0.50, "CB"),
        4: (1, 0.82, "RCB"),
        3: (2, 0.08, "LWB"),
        8: (2, 0.30, "LCM"),
        7: (2, 0.50, "CDM"),
        10: (2, 0.70, "RCM"),
        2: (2, 0.92, "RWB"),
        11: (3, 0.32, "LST"),
        9: (3, 0.68, "RST"),
    },
    "5-3-2": {
        1: (0, 0.50, "GK"),
        3: (1, 0.08, "LWB"),
        6: (1, 0.29, "LCB"),
        5: (1, 0.50, "CB"),
        4: (1, 0.71, "RCB"),
        2: (1, 0.92, "RWB"),
        11: (2, 0.20, "LCM"),
        8: (2, 0.50, "CM"),
        7: (2, 0.80, "RCM"),
        9: (3, 0.32, "LST"),
        10: (3, 0.68, "RST"),
    },
    "5-4-1": {
        1: (0, 0.50, "GK"),
        3: (1, 0.08, "LWB"),
        6: (1, 0.29, "LCB"),
        5: (1, 0.50, "CB"),
        4: (1, 0.71, "RCB"),
        2: (1, 0.92, "RWB"),
        11: (2, 0.10, "LM"),
        8: (2, 0.36, "LCM"),
        7: (2, 0.64, "RCM"),
        10: (2, 0.90, "RM"),
        9: (3, 0.50, "ST"),
    },
    "4-3-1-2": {
        1: (0, 0.50, "GK"),
        3: (1, 0.08, "LB"),
        6: (1, 0.36, "LCB"),
        5: (1, 0.64, "RCB"),
        2: (1, 0.92, "RB"),
        8: (2, 0.20, "LCM"),
        4: (2, 0.50, "CDM"),
        7: (2, 0.80, "RCM"),
        10: (3, 0.50, "CAM"),
        11: (4, 0.32, "LST"),
        9: (4, 0.68, "RST"),
    },
    "3-4-3": {
        1: (0, 0.50, "GK"),
        4: (1, 0.18, "LCB"),
        5: (1, 0.50, "CB"),
        6: (1, 0.82, "RCB"),
        3: (2, 0.08, "LM"),
        8: (2, 0.36, "LCM"),
        7: (2, 0.64, "RCM"),
        2: (2, 0.92, "RM"),
        11: (3, 0.14, "LW"),
        9: (3, 0.50, "ST"),
        10: (3, 0.86, "RW"),
    },
}


def resolve_tactical_slot(
    formation: str,
    formation_place: int | None,
    pos_abbr: str = "",
) -> tuple[int, float, str]:
    """Map (formation, formation_place, pos_abbr) -> (line_index, slot_ratio, tactical_role)."""
    fmt_clean = (formation or "").strip()
    p_u = (pos_abbr or "").upper()
    if formation_place is not None and fmt_clean in FORMATION_PLACE_MAP:
        fmap = FORMATION_PLACE_MAP[fmt_clean]
        if formation_place in fmap:
            line_idx, slot_r, role = fmap[formation_place]
            # Guard against ESPN generic pos mismatches (e.g. M placed at F or F placed at M in 4-3-3/4-4-2)
            max_line = max(v[0] for v in fmap.values())
            pos_mismatch = (
                (p_u == "F" and line_idx < max_line and max_line <= 3)
                or (p_u == "M" and line_idx == max_line and max_line <= 3)
                or (p_u == "D" and line_idx != 1)
                or (p_u.startswith("G") and line_idx != 0)
            )
            if not pos_mismatch:
                if p_u in ("LB", "LM", "LW", "CD-L", "CM-L", "AM-L", "CF-L") and slot_r > 0.5:
                    slot_r = round(1.0 - slot_r, 2)
                elif p_u in ("RB", "RM", "RW", "CD-R", "CM-R", "AM-R", "CF-R") and slot_r < 0.5:
                    slot_r = round(1.0 - slot_r, 2)
                return line_idx, slot_r, role

    p_u = (pos_abbr or "M").upper()
    if p_u.startswith("G"):
        return 0, 0.50, "GK"
    if p_u in ("LB", "LWB"):
        return 1, 0.08, p_u
    if p_u in ("RB", "RWB"):
        return 1, 0.92, p_u
    if "CD-L" in p_u:
        return 1, 0.36, "LCB"
    if "CD-R" in p_u:
        return 1, 0.64, "RCB"
    if p_u.startswith("D") or p_u.startswith("CD"):
        return 1, 0.50, "CB"
    if p_u in ("LM", "LW", "AM-L"):
        return 2, 0.12, p_u
    if p_u in ("RM", "RW", "AM-R"):
        return 2, 0.88, p_u
    if p_u.startswith("F") or p_u.startswith("CF") or p_u == "ST":
        return 3, 0.50, "ST"
    return 2, 0.50, "CM"


def _is_valid_formation_str(formation: str) -> bool:
    parts = [p.strip() for p in (formation or "").split("-") if p.strip()]
    if len(parts) < 2 or not all(p.isdigit() and int(p) > 0 for p in parts):
        return False
    return sum(int(p) for p in parts) == 10


def _validate_and_sync_lineup(
    starters: list[tuple[PlayerStats, float]],
    tactical_slots: dict[str, dict[str, Any]],
    declared_formation: str,
) -> tuple[list[tuple[PlayerStats, float]], dict[str, dict[str, Any]], str]:
    """Ensure <=11 unique starters, valid tactical_slots, and formation summing to 10 matching line_index counts."""
    deduped: list[tuple[PlayerStats, float]] = []
    seen: set[str] = set()
    for p, mins in starters:
        if p.name in seen:
            continue
        seen.add(p.name)
        deduped.append((p, mins))
        if len(deduped) == 11:
            break

    base_fmt = declared_formation.strip() if _is_valid_formation_str(declared_formation) else "4-3-3"

    # Ensure every starter has a tactical slot, with exactly 1 GK at line_index=0
    gk_assigned = False
    for p, _ in deduped:
        slot = tactical_slots.get(p.name)
        if slot is None:
            li, sr, role = resolve_tactical_slot(base_fmt, None, p.position)
            slot = {
                "formation_place": None,
                "tactical_role": role,
                "line_index": li,
                "slot_ratio": sr,
            }
            tactical_slots[p.name] = slot

        if p.position == "G" and not gk_assigned:
            slot["line_index"] = 0
            slot["slot_ratio"] = 0.50
            slot["tactical_role"] = "GK"
            gk_assigned = True
        elif slot.get("line_index", 2) == 0:
            if not gk_assigned:
                slot["slot_ratio"] = 0.50
                gk_assigned = True
            else:
                slot["line_index"] = 1

    # Re-index outfield lines consecutively starting at 1 and derive formation string
    outfield_lines = sorted({int(tactical_slots[p.name]["line_index"]) for p, _ in deduped if tactical_slots[p.name]["line_index"] >= 1})
    line_remap = {old_li: idx + 1 for idx, old_li in enumerate(outfield_lines)}
    counts_by_line: dict[int, int] = {}
    for p, _ in deduped:
        li = int(tactical_slots[p.name]["line_index"])
        if li >= 1:
            new_li = line_remap[li]
            tactical_slots[p.name]["line_index"] = new_li
            counts_by_line[new_li] = counts_by_line.get(new_li, 0) + 1

    ordered = sorted(
        deduped,
        key=lambda item: (
            int(tactical_slots[item[0].name]["line_index"]),
            float(tactical_slots[item[0].name]["slot_ratio"]),
        ),
    )

    outfield_counts = [counts_by_line[li] for li in sorted(counts_by_line)]
    if sum(outfield_counts) == 10 and len(outfield_counts) >= 2:
        computed_fmt = "-".join(str(c) for c in outfield_counts)
    else:
        computed_fmt = base_fmt

    return ordered, tactical_slots, computed_fmt


def apply_team_lineup_overrides(
    team_lu: TeamLineupContext,
    squad: list[PlayerStats],
    bajas_manuales: list[str] | None = None,
    altas_manuales: list[str] | None = None,
    xi_override: list[dict[str, Any]] | None = None,
) -> TeamLineupContext:
    """Apply manual recoveries (altas), manual exclusions (bajas), and XI substitutions/swaps."""
    from src.scrapers.probable_lineups import _find_same_role_replacement, _role_bucket

    altas_tokens = _parse_exclusion_list(altas_manuales or [])
    bajas_tokens = _parse_exclusion_list(bajas_manuales or [])

    def _matches_tokens(name: str, tokens: list[str]) -> bool:
        if not tokens:
            return False
        norm = _strip_accents(name).lower()
        name_toks = {t for t in re.split(r"[\s\-]+", norm) if len(t) >= 2}
        for tok in tokens:
            t_norm = _strip_accents(tok).lower().strip()
            if not t_norm:
                continue
            if t_norm in norm or match_player_name_strict(name, tok):
                return True
            t_parts = {p for p in re.split(r"[\s\-]+", t_norm) if len(p) >= 2}
            if t_parts and t_parts.issubset(name_toks):
                return True
        return False

    def _matches_player_ref(p: PlayerStats, ref: str) -> bool:
        r_clean = ref.strip()
        if not r_clean:
            return False
        if r_clean.lstrip("#").isdigit() and getattr(p, "jersey", "") == r_clean.lstrip("#"):
            return True
        return match_player_name_strict(p.name, r_clean) or _matches_tokens(p.name, [r_clean])

    # 1. Altas manuales: remove from bajas_detectadas and ensure recovered players are in subs/available
    remaining_bajas: list[dict[str, str]] = []
    recovered_names: list[str] = []
    for b in team_lu.bajas_detectadas:
        b_name = str(b.get("nombre") or b.get("name") or "")
        if b_name and _matches_tokens(b_name, altas_tokens):
            recovered_names.append(b_name)
        else:
            remaining_bajas.append(b)
    for tok in (altas_manuales or []):
        if tok and not any(_matches_tokens(rn, [tok]) for rn in recovered_names):
            recovered_names.append(tok)

    starters = list(team_lu.starters)
    subs = list(team_lu.subs)
    tactical_slots = {k: dict(v) for k, v in (team_lu.tactical_slots or {}).items()}

    existing_names = {p.name for p, _ in starters + subs}
    for rec_name in recovered_names:
        if any(_matches_tokens(en, [rec_name]) for en in existing_names):
            continue
        p_rec = next((p for p in squad if match_player_name_strict(p.name, rec_name)), None)
        if p_rec is None:
            p_rec = next((p for p in squad if _matches_tokens(p.name, [rec_name])), None)
        if p_rec is not None and not _matches_tokens(p_rec.name, bajas_tokens):
            subs.insert(0, (p_rec, 22.0))
            existing_names.add(p_rec.name)

    # 2. XI Overrides (substitutions or starter swaps)
    if xi_override:
        for op in xi_override:
            if not isinstance(op, dict):
                continue
            out_idx: int | None = None
            if "slot_index" in op and isinstance(op["slot_index"], int):
                if 0 <= op["slot_index"] < len(starters):
                    out_idx = op["slot_index"]
            elif op.get("out"):
                out_name = str(op["out"])
                out_idx = next(
                    (i for i, (p, _) in enumerate(starters) if _matches_player_ref(p, out_name)),
                    None,
                )

            in_name = str(op.get("in") or op.get("player_name") or "").strip()
            if out_idx is None or not in_name:
                logger.warning("Skipping xi_override %s: out_idx=%s, in_name=%r", op, out_idx, in_name)
                continue

            out_p, out_m = starters[out_idx]
            out_slot = dict(tactical_slots.get(out_p.name) or {})

            # Check if in_name is already a starter (swap positions!)
            in_starter_idx = next(
                (i for i, (p, _) in enumerate(starters) if _matches_player_ref(p, in_name)),
                None,
            )
            if in_starter_idx is not None:
                if in_starter_idx == out_idx:
                    continue
                in_p, in_m = starters[in_starter_idx]
                in_slot = dict(tactical_slots.get(in_p.name) or {})
                starters[out_idx] = (in_p, 90.0 if out_slot.get("line_index") == 0 else in_m)
                starters[in_starter_idx] = (out_p, 90.0 if in_slot.get("line_index") == 0 else out_m)
                tactical_slots[in_p.name] = out_slot
                tactical_slots[out_p.name] = in_slot
                continue

            # Otherwise find in subs or squad
            in_sub_idx = next(
                (i for i, (p, _) in enumerate(subs) if _matches_player_ref(p, in_name)),
                None,
            )
            if in_sub_idx is not None:
                in_p, _ = subs.pop(in_sub_idx)
            else:
                in_p = next((p for p in squad if _matches_player_ref(p, in_name)), None)
            if in_p is None:
                logger.warning("Skipping xi_override %s: incoming player %r not found in subs/squad", op, in_name)
                continue

            starter_mins = 90.0 if out_slot.get("line_index") == 0 else min(88.0, max(75.0, in_p.minutes / max(1, in_p.appearances)))
            starters[out_idx] = (in_p, starter_mins)
            tactical_slots[in_p.name] = out_slot
            if not _matches_tokens(out_p.name, bajas_tokens):
                subs.insert(0, (out_p, 22.0))

    # 3. Bajas manuales: remove from subs and replace any excluded starter by same-role available player
    if bajas_tokens:
        subs = [(p, m) for p, m in subs if not _matches_tokens(p.name, bajas_tokens)]
        used_names = {p.name for p, _ in starters}
        for idx, (p, _) in enumerate(starters):
            if not _matches_tokens(p.name, bajas_tokens):
                continue
            slot = dict(tactical_slots.get(p.name) or {})
            bucket = _role_bucket(str(slot.get("tactical_role", "")), p.position)
            # Prefer matching sub first, then squad
            sub_cand = next(
                (sp for sp, _ in subs if sp.name not in used_names and sp.position == ("G" if bucket == "GK" else p.position)),
                None,
            )
            rep = sub_cand or _find_same_role_replacement(bucket, squad, used_names, remaining_bajas, bajas_tokens)
            if rep is not None:
                subs = [(sp, sm) for sp, sm in subs if sp.name != rep.name]
                used_names.add(rep.name)
                rep_mins = 90.0 if slot.get("line_index") == 0 else min(88.0, max(75.0, rep.minutes / max(1, rep.appearances)))
                starters[idx] = (rep, rep_mins)
                tactical_slots[rep.name] = slot

    starters, tactical_slots, synced_fmt = _validate_and_sync_lineup(
        starters, tactical_slots, team_lu.formation
    )

    # Ensure subs don't duplicate starters and keep up to 10 bench options
    starter_names = {p.name for p, _ in starters}
    clean_subs: list[tuple[PlayerStats, float]] = []
    seen_subs: set[str] = set()
    for sp, sm in subs:
        if sp.name not in starter_names and sp.name not in seen_subs and not _matches_tokens(sp.name, bajas_tokens):
            clean_subs.append((sp, sm))
            seen_subs.add(sp.name)

    return TeamLineupContext(
        team=team_lu.team,
        team_id=team_lu.team_id,
        logo_url=team_lu.logo_url,
        formation=synced_fmt,
        starters=starters,
        subs=clean_subs[:10],
        bajas_detectadas=remaining_bajas,
        bajas_manuales=list(bajas_manuales or team_lu.bajas_manuales),
        tactical_slots=tactical_slots,
    )


@dataclass
class MatchContext:
    """Complete real-world context for a Barcelona match."""

    event_id: str | None
    fecha: str | None
    competicion: str
    competition_slug: str
    match_status: str  # "played" | "live" | "upcoming"
    real_home_score: int | None
    real_away_score: int | None
    arbitro_estado: str  # "confirmado" | "sin_confirmar"
    arbitro_nombre: str
    arbitro_fuente: str
    factor_arbitro_auto: float
    alineacion_estado: str  # "confirmada" | "probable"
    alineacion_fuente: str
    barca_lineup: TeamLineupContext
    rival_lineup: TeamLineupContext


def _compute_event_ttl_hours(ev_date: str | None) -> float:
    """Return 60s TTL when match is within [-120 min, +150 min] of kickoff, else 10m today / 6h."""
    if not ev_date:
        return 6.0
    try:
        dt = datetime.fromisoformat(ev_date.replace("Z", "+00:00"))
        now = datetime.now(timezone.utc)
        diff_min = (now - dt).total_seconds() / 60.0
        if -120.0 <= diff_min <= 150.0:
            return 60.0 / 3600.0  # 60 seconds
        if dt.date() == now.date():
            return 10.0 / 60.0  # 10 minutes
    except Exception:
        pass
    return 6.0


def _norm_pos_short(pos_abbr: str) -> str:
    p = (pos_abbr or "M").strip().upper()
    if p.startswith("G"):
        return "G"
    if p.startswith("D"):
        return "D"
    if p.startswith("F") or p.startswith("A"):
        return "F"
    return "M"


def _match_player(
    athlete_id: str,
    display_name: str,
    squad: list[PlayerStats],
    team_name: str,
    pos_abbr: str = "M",
    jersey: str = "",
) -> PlayerStats:
    """Match an ESPN summary athlete against the team's PlayerStats list, or synthesize a clean entry."""
    if athlete_id:
        by_id = next((p for p in squad if p.athlete_id == athlete_id), None)
        if by_id is not None:
            if jersey and not by_id.jersey:
                by_id.jersey = jersey
            return by_id

    norm_target = _strip_accents(display_name).lower()
    by_name = next(
        (
            p
            for p in squad
            if _strip_accents(p.name).lower() == norm_target
            or norm_target in _strip_accents(p.name).lower()
            or _strip_accents(p.name).lower() in norm_target
        ),
        None,
    )
    if by_name is not None:
        if jersey and not by_name.jersey:
            by_name.jersey = jersey
        if athlete_id and not by_name.athlete_id:
            by_name.athlete_id = athlete_id
            by_name.headshot_url = f"https://a.espncdn.com/i/headshots/soccer/players/full/{athlete_id}.png"
        return by_name

    pos = _norm_pos_short(pos_abbr)
    headshot = (
        f"https://a.espncdn.com/i/headshots/soccer/players/full/{athlete_id}.png"
        if athlete_id
        else ""
    )
    return PlayerStats(
        name=display_name,
        team=team_name,
        position=pos,
        minutes=180.0,
        appearances=2,
        starts=2,
        sub_ins=0,
        goals=0.0,
        assists=0.0,
        xg=0.2 if pos in ("M", "F") else 0.04,
        xa=0.1 if pos in ("M", "F") else 0.02,
        shots=2.0 if pos != "G" else 0.0,
        shots_on_target=0.7 if pos != "G" else 0.0,
        fouls_committed=1.5 if pos != "G" else 0.0,
        yellow_cards=0.2,
        red_cards=0.0,
        xg_per_90=0.22 if pos == "F" else 0.10 if pos == "M" else 0.03 if pos == "D" else 0.0,
        xa_per_90=0.12 if pos in ("M", "F") else 0.04,
        shots_per_90=1.2 if pos == "F" else 0.7 if pos == "M" else 0.3 if pos == "D" else 0.0,
        sot_per_90=0.45 if pos == "F" else 0.25 if pos == "M" else 0.1 if pos == "D" else 0.0,
        fouls_per_90=0.8 if pos != "G" else 0.0,
        yellow_per_90=0.12 if pos != "G" else 0.02,
        injured=False,
        source="espn_summary",
        xg_is_pure=False,
        athlete_id=athlete_id,
        jersey=jersey,
        headshot_url=headshot,
    )


class MatchContextClient:
    """Fetches real match event, referee, injuries, and confirmed/probable lineups from ESPN."""

    def __init__(
        self,
        cache: CacheManager | None = None,
        player_client: PlayerStatsClient | None = None,
        timeout: float = config.HTTP_TIMEOUT_SECONDS,
    ) -> None:
        self.cache = cache or CacheManager()
        self.player_client = player_client or PlayerStatsClient(cache=self.cache)
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        return {
            "User-Agent": config.DEFAULT_USER_AGENTS[0],
            "Accept": "application/json",
        }

    def _fetch_json_cached(
        self,
        url: str,
        cache_key: str,
        ttl_hours: float,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        if not force_refresh:
            cached = self.cache.load_json(cache_key, ttl_hours=ttl_hours, allow_stale=False)
            if cached.is_hit and isinstance(cached.data, dict):
                return cached.data

        try:
            with httpx.Client(timeout=self.timeout, follow_redirects=True, headers=self._headers()) as client:
                resp = client.get(url)
                resp.raise_for_status()
                payload = resp.json()
            self.cache.save_json(cache_key, payload)
            return payload
        except Exception as exc:
            logger.warning("ESPN fetch failed for %s: %s", url, exc)
            stale = self.cache.load_json(cache_key, allow_stale=True)
            if stale.is_hit and isinstance(stale.data, dict):
                return stale.data
            return {}

    def _find_event(
        self,
        rival_canon: str,
        barca_es_local: bool,
        competition_slug: str = "esp.1",
        force_refresh: bool = False,
    ) -> tuple[str | None, str | None, bool]:
        """Locate the real ESPN event_id between Barcelona and rival.

        Returns (event_id, iso_date, is_today).
        """
        candidates: list[dict[str, Any]] = []

        # 1. Check live/today scoreboard
        sb = self._fetch_json_cached(
            ESPN_SCOREBOARD_URL.format(league_slug=competition_slug),
            f"espn_scoreboard_{competition_slug}",
            ttl_hours=0.25,
            force_refresh=force_refresh,
        )
        candidates.extend(sb.get("events", []) or [])

        # 2. Check upcoming fixtures for Barcelona
        fix = self._fetch_json_cached(
            ESPN_SCHEDULE_URL.format(league_slug=competition_slug, team_id=BARCELONA_ESPN_ID) + "?fixture=true",
            f"espn_barca_fixtures_{competition_slug}",
            ttl_hours=2.0,
            force_refresh=force_refresh,
        )
        candidates.extend(fix.get("events", []) or [])

        # 3. Check already played Barcelona matches as fallback
        played = self._fetch_json_cached(
            ESPN_SCHEDULE_URL.format(league_slug=competition_slug, team_id=BARCELONA_ESPN_ID),
            f"espn_barca_schedule_played_{competition_slug}",
            ttl_hours=6.0,
            force_refresh=force_refresh,
        )
        candidates.extend(played.get("events", []) or [])

        now_date = datetime.now(timezone.utc).date()
        exact_matches: list[tuple[int, str, str, bool]] = []
        venue_agnostic_matches: list[tuple[int, str, str, bool]] = []

        for ev in candidates:
            comps = ev.get("competitions", []) or []
            if not comps:
                continue
            comp = comps[0]
            competitors = comp.get("competitors", []) or []
            home_comp = next((c for c in competitors if c.get("homeAway") == "home"), None)
            away_comp = next((c for c in competitors if c.get("homeAway") == "away"), None)
            if not home_comp or not away_comp:
                continue

            h_name = normalize_team_name(str(home_comp.get("team", {}).get("displayName", "")))
            a_name = normalize_team_name(str(away_comp.get("team", {}).get("displayName", "")))
            if {h_name, a_name} != {"Barcelona", rival_canon}:
                continue

            ev_id = str(ev.get("id", ""))
            ev_date = str(ev.get("date", ""))
            st_name = str(comp.get("status", {}).get("type", {}).get("name", ""))
            is_scheduled = st_name != "STATUS_FULL_TIME"
            priority = 0 if is_scheduled else 1

            is_today = False
            try:
                dt = datetime.fromisoformat(ev_date.replace("Z", "+00:00"))
                is_today = dt.date() == now_date
            except Exception:
                pass

            venue_matches = (barca_es_local and h_name == "Barcelona") or (
                not barca_es_local and a_name == "Barcelona"
            )
            if venue_matches:
                exact_matches.append((priority, ev_id, ev_date, is_today))
            else:
                venue_agnostic_matches.append((priority, ev_id, ev_date, is_today))

        chosen = exact_matches or venue_agnostic_matches
        if not chosen:
            return None, None, False

        chosen.sort(key=lambda x: (x[0], x[2]))
        _, ev_id, ev_date, is_today = chosen[0]
        return ev_id, ev_date, is_today

    def _extract_official(self, summary: dict[str, Any]) -> tuple[str, str, float]:
        header_comp = (summary.get("header", {}).get("competitions") or [{}])[0]
        officials = (
            summary.get("gameInfo", {}).get("officials")
            or header_comp.get("officials")
            or summary.get("boxscore", {}).get("officials")
            or []
        )
        if not officials:
            return "sin_confirmar", "Árbitro sin confirmar", 1.0

        main_ref = next(
            (
                o
                for o in officials
                if "referee" in str(o.get("position", {}).get("name", "")).lower()
            ),
            officials[0],
        )
        name = str(main_ref.get("displayName") or main_ref.get("fullName") or "").strip()
        if not name:
            return "sin_confirmar", "Árbitro sin confirmar", 1.0
        return "confirmado", name, 1.0

    def _fetch_official_from_futbolfantasy(
        self,
        home_team: str,
        away_team: str,
        ev_date: str | None,
    ) -> str | None:
        """Query FutbolFantasy LaLiga calendar & match page for designated CTA referee."""
        h_tok = _FF_TEAM_SLUG_TOKENS.get(home_team.lower(), home_team.lower().split()[0])
        a_tok = _FF_TEAM_SLUG_TOKENS.get(away_team.lower(), away_team.lower().split()[0])
        cache_key = f"ff_referee_{h_tok}_{a_tok}_{(ev_date or '')[:10]}"
        cached = self.cache.load_json(cache_key, ttl_hours=1.0, allow_stale=False)
        if cached.is_hit and isinstance(cached.data, dict):
            return cached.data.get("referee")

        referee_name: str | None = None
        try:
            with httpx.Client(timeout=8.0, follow_redirects=True, headers=self._headers()) as client:
                cal_resp = client.get(FF_CALENDAR_URL)
                if cal_resp.status_code != 200:
                    return None
                soup = BeautifulSoup(cal_resp.text, "lxml")
                candidate_urls: list[str] = []
                for a in soup.find_all("a", href=True):
                    href = str(a["href"])
                    h_low = href.lower()
                    if "/partidos/" in h_low and h_tok in h_low and a_tok in h_low:
                        full = href if href.startswith("http") else f"https://www.futbolfantasy.com{href}"
                        if full not in candidate_urls:
                            candidate_urls.append(full)

                # Prefer exact home-away order in URL slug (e.g. barcelona-atletico)
                candidate_urls.sort(
                    key=lambda u: 0 if f"-{h_tok}-{a_tok}" in u.lower() else 1
                )

                for match_url in candidate_urls[:2]:
                    mr = client.get(match_url)
                    if mr.status_code != 200:
                        continue
                    msoup = BeautifulSoup(mr.text, "lxml")
                    # Optional date window check (±3 days) if ev_date is available
                    page_text = msoup.get_text(" | ", strip=True)
                    for el in msoup.find_all(string=lambda t: t and "rbitro:" in t.lower()):
                        parent_txt = el.parent.parent.get_text(" | ", strip=True)
                        parts = [p.strip() for p in parent_txt.split("|") if p.strip()]
                        for i, part in enumerate(parts):
                            if "rbitro:" in part.lower() and i + 1 < len(parts):
                                cand = parts[i + 1]
                                if cand and cand.lower() not in ("cronica", "crónica", "previa", "-", "por confirmar"):
                                    referee_name = cand
                                    break
                        if referee_name:
                            break
                    if referee_name:
                        break
        except Exception as exc:
            logger.debug("FutbolFantasy referee lookup failed: %s", exc)

        self.cache.save_json(cache_key, {"referee": referee_name})
        return referee_name

    def _extract_injuries_from_summary(
        self, summary: dict[str, Any], team_id: str, squad: list[PlayerStats]
    ) -> list[dict[str, str]]:
        bajas: list[dict[str, str]] = []
        seen: set[str] = set()

        for grp in summary.get("injuries", []) or []:
            grp_tid = str(grp.get("team", {}).get("id", ""))
            if grp_tid and grp_tid != str(team_id):
                continue
            for inj in grp.get("injuries", []) or []:
                ath = inj.get("athlete", {}) or {}
                name = str(ath.get("displayName", "")).strip()
                status = str(inj.get("status", "Baja"))
                if name and name not in seen:
                    bajas.append({"name": name, "motivo": status})
                    seen.add(name)

        for p in squad:
            if p.injured and p.name not in seen:
                bajas.append({"name": p.name, "motivo": p.injury_status or "Lesion/Sancion"})
                seen.add(p.name)

        return bajas

    def _build_confirmed_lineup(
        self,
        roster_block: dict[str, Any],
        team_name: str,
        team_id: str,
        logo_url: str,
        squad: list[PlayerStats],
        bajas_detectadas: list[dict[str, str]],
        manual_exclusions: list[str],
    ) -> TeamLineupContext:
        formation = str(roster_block.get("formation") or "4-3-3")
        raw_players = roster_block.get("roster", []) or []
        excluded_tokens = _parse_exclusion_list(manual_exclusions)
        starters: list[tuple[PlayerStats, float]] = []
        subs: list[tuple[PlayerStats, float]] = []
        tactical_slots: dict[str, dict[str, Any]] = {}

        for entry in raw_players:
            ath = entry.get("athlete", {}) or {}
            aid = str(ath.get("id", "") or "")
            dname = str(ath.get("displayName", "Unknown"))
            pos_abbr = str(entry.get("position", {}).get("abbreviation", "M"))
            jersey = str(entry.get("jersey", "") or "")
            fp_raw = entry.get("formationPlace")
            try:
                fp_int = int(fp_raw) if fp_raw is not None and str(fp_raw).isdigit() else None
            except Exception:
                fp_int = None

            p_obj = _match_player(aid, dname, squad, team_name, pos_abbr=pos_abbr, jersey=jersey)
            p_norm = _strip_accents(p_obj.name).lower()
            if any(tok in p_norm for tok in excluded_tokens):
                continue
            if entry.get("starter"):
                avg_min = min(90.0, max(65.0, p_obj.minutes / max(1, p_obj.appearances)))
                starters.append((p_obj, 90.0 if p_obj.position == "G" else avg_min))
                line_idx, slot_r, tac_role = resolve_tactical_slot(formation, fp_int, pos_abbr)
                tactical_slots[p_obj.name] = {
                    "formation_place": fp_int,
                    "tactical_role": tac_role,
                    "line_index": line_idx,
                    "slot_ratio": slot_r,
                }
            else:
                subs.append((p_obj, 22.0))

        # If manual exclusions removed a starter, promote from subs/squad
        used_names = {p.name for p, _ in starters}
        while len(starters) < 11 and subs:
            sub_p, _ = subs.pop(0)
            if sub_p.name not in used_names:
                starters.append((sub_p, 75.0 if sub_p.position != "G" else 90.0))
                used_names.add(sub_p.name)
        if len(starters) < 11:
            for p in squad:
                if len(starters) >= 11:
                    break
                p_norm = _strip_accents(p.name).lower()
                if p.name not in used_names and not any(tok in p_norm for tok in excluded_tokens):
                    starters.append((p, 75.0 if p.position != "G" else 90.0))
                    used_names.add(p.name)

        starters, tactical_slots, formation = _validate_and_sync_lineup(
            starters, tactical_slots, formation
        )

        return TeamLineupContext(
            team=team_name,
            team_id=team_id,
            logo_url=logo_url,
            formation=formation,
            starters=starters,
            subs=subs[:7],
            bajas_detectadas=bajas_detectadas,
            bajas_manuales=manual_exclusions,
            tactical_slots=tactical_slots,
        )

    def _build_probable_lineup(
        self,
        team_name: str,
        team_id: str,
        logo_url: str,
        squad: list[PlayerStats],
        bajas_detectadas: list[dict[str, str]],
        manual_exclusions: list[str],
        manual_lineup: list[str] | str | None = None,
        competition_slug: str = "esp.1",
        force_refresh: bool = False,
    ) -> TeamLineupContext:
        """Build probable XI from the team's last 3-5 real played matches on ESPN."""
        sched = self._fetch_json_cached(
            ESPN_SCHEDULE_URL.format(league_slug=competition_slug, team_id=team_id),
            f"espn_schedule_played_{competition_slug}_{team_id}_v2",
            ttl_hours=6.0,
            force_refresh=force_refresh,
        )
        played_events = [
            e
            for e in (sched.get("events", []) or [])
            if e.get("competitions", [{}])[0].get("status", {}).get("type", {}).get("name") == "STATUS_FULL_TIME"
        ]
        # Sort newest first and take last 5 matches
        played_events.sort(key=lambda e: str(e.get("date", "")), reverse=True)
        recent_events = played_events[:5]

        start_scores: dict[str, float] = {}
        recent_apps: dict[str, float] = {}
        detected_formation = "4-3-3"
        last_confirmed_roster: list[dict[str, Any]] = []
        last_confirmed_formation = "4-3-3"

        for idx, ev in enumerate(recent_events):
            ev_id = str(ev.get("id", ""))
            if not ev_id:
                continue
            sm = self._fetch_json_cached(
                ESPN_SUMMARY_URL.format(league_slug=competition_slug, event_id=ev_id),
                f"espn_summary_{competition_slug}_{ev_id}_v2",
                ttl_hours=24.0,
                force_refresh=False,
            )
            weight = 0.85**idx
            for r_blk in sm.get("rosters", []) or []:
                if str(r_blk.get("team", {}).get("id", "")) != str(team_id):
                    continue
                if idx == 0 and r_blk.get("formation"):
                    detected_formation = str(r_blk.get("formation"))
                r_entries = r_blk.get("roster", []) or []
                if not last_confirmed_roster:
                    starters_in_blk = [e for e in r_entries if e.get("starter")]
                    if len(starters_in_blk) == 11:
                        last_confirmed_roster = starters_in_blk
                        last_confirmed_formation = str(r_blk.get("formation") or detected_formation)
                for entry in r_entries:
                    ath = entry.get("athlete", {}) or {}
                    aid = str(ath.get("id", "") or "")
                    dname = str(ath.get("displayName", ""))
                    pos_abbr = str(entry.get("position", {}).get("abbreviation", "M"))
                    jersey = str(entry.get("jersey", "") or "")
                    p_obj = _match_player(aid, dname, squad, team_name, pos_abbr=pos_abbr, jersey=jersey)
                    key = p_obj.name
                    if entry.get("starter"):
                        start_scores[key] = start_scores.get(key, 0.0) + weight
                    if entry.get("starter") or entry.get("subbedIn"):
                        recent_apps[key] = recent_apps.get(key, 0.0) + weight

        excluded_tokens = _parse_exclusion_list(manual_exclusions)
        hard_bajas = [
            b["nombre"]
            for b in bajas_detectadas
            if b.get("estado", "lesionado") in ("lesionado", "sancionado")
        ]

        # Role-aware fallback using the most recent confirmed XI + formation_place slots
        if last_confirmed_roster and not manual_lineup:
            from src.scrapers.probable_lineups import _find_same_role_replacement, _role_bucket

            role_starters: list[tuple[PlayerStats, float]] = []
            role_slots: dict[str, dict[str, Any]] = {}
            used_role_names: set[str] = set()

            for entry in last_confirmed_roster:
                ath = entry.get("athlete", {}) or {}
                aid = str(ath.get("id", "") or "")
                dname = str(ath.get("displayName", ""))
                pos_abbr = str(entry.get("position", {}).get("abbreviation", "M"))
                jersey = str(entry.get("jersey", "") or "")
                fp_raw = entry.get("formationPlace")
                fp_int = int(fp_raw) if fp_raw is not None and str(fp_raw).isdigit() else None
                line_idx, slot_r, tac_role = resolve_tactical_slot(last_confirmed_formation, fp_int, pos_abbr)

                p_obj = _match_player(aid, dname, squad, team_name, pos_abbr=pos_abbr, jersey=jersey)
                p_norm = _strip_accents(p_obj.name).lower()
                is_bad = (
                    p_obj.name in used_role_names
                    or any(match_player_name_strict(p_obj.name, b_name) for b_name in hard_bajas)
                    or any(tok in p_norm for tok in excluded_tokens)
                )
                if is_bad:
                    bucket = _role_bucket(tac_role, pos_abbr)
                    rep = _find_same_role_replacement(
                        bucket, squad, used_role_names, bajas_detectadas, excluded_tokens
                    )
                    if rep is not None:
                        p_obj = rep

                used_role_names.add(p_obj.name)
                mins = 90.0 if p_obj.position == "G" else min(88.0, max(68.0, p_obj.minutes / max(1, p_obj.appearances)))
                role_starters.append((p_obj, mins))
                role_slots[p_obj.name] = {
                    "formation_place": fp_int,
                    "tactical_role": tac_role,
                    "line_index": line_idx,
                    "slot_ratio": slot_r,
                }

            role_starters, role_slots, synced_fmt = _validate_and_sync_lineup(
                role_starters, role_slots, last_confirmed_formation
            )
            subs_avail = sorted(
                [
                    p
                    for p in squad
                    if p.name not in used_role_names
                    and p.position != "G"
                    and not any(match_player_name_strict(p.name, b_name) for b_name in hard_bajas)
                    and not any(tok in _strip_accents(p.name).lower() for tok in excluded_tokens)
                ],
                key=lambda x: (-x.starts, -x.minutes),
            )[:6]
            return TeamLineupContext(
                team=team_name,
                team_id=team_id,
                logo_url=logo_url,
                formation=synced_fmt,
                starters=role_starters,
                subs=[(p, 22.0) for p in subs_avail],
                bajas_detectadas=bajas_detectadas,
                bajas_manuales=manual_exclusions,
                tactical_slots=role_slots,
            )

        available: list[PlayerStats] = []
        for p in squad:
            p_norm = _strip_accents(p.name).lower()
            is_hard_baja = any(match_player_name_strict(p.name, b_name) for b_name in hard_bajas)
            if is_hard_baja or any(tok in p_norm for tok in excluded_tokens):
                continue
            available.append(p)

        def _rank_key(p: PlayerStats) -> tuple[float, float, float, int]:
            return (
                start_scores.get(p.name, 0.0),
                recent_apps.get(p.name, 0.0),
                p.minutes,
                p.starts,
            )

        manual_tokens: list[str] = []
        if manual_lineup:
            if isinstance(manual_lineup, str):
                manual_tokens = [_strip_accents(x).lower() for x in manual_lineup.split(",") if x.strip()]
            else:
                manual_tokens = [_strip_accents(str(x)).lower() for x in manual_lineup if str(x).strip()]

        starters: list[PlayerStats] = []
        used: set[str] = set()

        if manual_tokens:
            for tok in manual_tokens:
                match = next(
                    (p for p in available if tok in _strip_accents(p.name).lower() and p.name not in used),
                    None,
                )
                if match is not None:
                    starters.append(match)
                    used.add(match.name)

        if len(starters) < 11:
            gks = sorted([p for p in available if p.position == "G" and p.name not in used], key=_rank_key, reverse=True)
            defs = sorted([p for p in available if p.position == "D" and p.name not in used], key=_rank_key, reverse=True)
            mids = sorted([p for p in available if p.position == "M" and p.name not in used], key=_rank_key, reverse=True)
            fwds = sorted([p for p in available if p.position == "F" and p.name not in used], key=_rank_key, reverse=True)

            # Ensure 1 GK + balanced outfield lines (at least 3 DEF, 2 MID, 1 FWD)
            if gks and not any(p.position == "G" for p in starters):
                starters.append(gks[0])
                used.add(gks[0].name)

            for pool, min_cnt in ((defs, 3), (mids, 2), (fwds, 1)):
                curr_cnt = sum(1 for p in starters if p.position == pool[0].position) if pool else 0
                for p in pool:
                    if curr_cnt >= min_cnt or len(starters) >= 11:
                        break
                    if p.name not in used:
                        starters.append(p)
                        used.add(p.name)
                        curr_cnt += 1

            if len(starters) < 11:
                rest = sorted([p for p in available if p.name not in used and p.position != "G"], key=_rank_key, reverse=True)
                for p in rest:
                    if len(starters) >= 11:
                        break
                    starters.append(p)
                    used.add(p.name)

        starters = starters[:11]
        subs_pool = sorted(
            [p for p in available if p.name not in used and p.position != "G"],
            key=_rank_key,
            reverse=True,
        )[:6]

        def _est_starter_mins(p: PlayerStats) -> float:
            if p.position == "G":
                return 90.0
            if p.appearances > 0 and p.minutes > 0:
                return float(min(88.0, max(68.0, p.minutes / p.appearances)))
            return 78.0

        def _est_sub_mins(p: PlayerStats) -> float:
            if p.appearances > 0 and p.minutes > 0:
                avg = p.minutes / p.appearances
                return float(min(32.0, max(14.0, avg * 0.45)))
            return 22.0

        starter_pairs = [(p, _est_starter_mins(p)) for p in starters]
        # Compute balanced tactical slots for probable XI by position lines
        pos_groups: dict[str, list[PlayerStats]] = {"G": [], "D": [], "M": [], "F": []}
        for p, _ in starter_pairs:
            pos_groups.setdefault(p.position, []).append(p)

        tactical_slots: dict[str, dict[str, Any]] = {}
        line_map = {"G": 0, "D": 1, "M": 2, "F": 3}
        for pos_key, grp in pos_groups.items():
            n_g = len(grp)
            for idx_g, gp in enumerate(grp):
                ratio = 0.5 if n_g <= 1 else round(0.08 + idx_g * 0.84 / (n_g - 1), 2)
                tactical_slots[gp.name] = {
                    "formation_place": None,
                    "tactical_role": pos_key,
                    "line_index": line_map.get(pos_key, 2),
                    "slot_ratio": ratio,
                }

        starter_pairs, tactical_slots, detected_formation = _validate_and_sync_lineup(
            starter_pairs, tactical_slots, detected_formation
        )

        return TeamLineupContext(
            team=team_name,
            team_id=team_id,
            logo_url=logo_url,
            formation=detected_formation,
            starters=starter_pairs,
            subs=[(p, _est_sub_mins(p)) for p in subs_pool],
            bajas_detectadas=bajas_detectadas,
            bajas_manuales=manual_exclusions,
            tactical_slots=tactical_slots,
        )

    def fetch_espn_team_matches_df(
        self,
        team_id: str,
        team_name: str,
        competition_slug: str = "uefa.champions",
    ) -> Any:
        """Build a minimal historical match DataFrame from ESPN schedule for rivals outside football-data."""
        import pandas as pd

        rows: list[dict[str, Any]] = []
        for slug in (competition_slug, "uefa.champions", "eng.1", "ger.1", "ita.1", "fra.1"):
            if not slug or not team_id:
                continue
            sched = self._fetch_json_cached(
                ESPN_SCHEDULE_URL.format(league_slug=slug, team_id=team_id),
                f"espn_schedule_played_{slug}_{team_id}",
                ttl_hours=6.0,
            )
            for ev in sched.get("events", []) or []:
                comp = (ev.get("competitions") or [{}])[0]
                if comp.get("status", {}).get("type", {}).get("name") != "STATUS_FULL_TIME":
                    continue
                comps = comp.get("competitors", []) or []
                hc = next((c for c in comps if c.get("homeAway") == "home"), None)
                ac = next((c for c in comps if c.get("homeAway") == "away"), None)
                if not hc or not ac:
                    continue
                try:
                    hg = int(float((hc.get("score") or {}).get("value", 0)))
                    ag = int(float((ac.get("score") or {}).get("value", 0)))
                except Exception:
                    continue
                h_t = team_name if str(hc.get("team", {}).get("id", "")) == str(team_id) else normalize_team_name(
                    str(hc.get("team", {}).get("displayName", "Opp"))
                )
                a_t = team_name if str(ac.get("team", {}).get("id", "")) == str(team_id) else normalize_team_name(
                    str(ac.get("team", {}).get("displayName", "Opp"))
                )
                dt = pd.to_datetime(ev.get("date", ""), errors="coerce")
                if pd.isna(dt):
                    continue
                rows.append({
                    "Season": config.DEFAULT_TEMPORADA,
                    "Date": dt.tz_localize(None) if dt.tzinfo else dt,
                    "HomeTeam": h_t,
                    "AwayTeam": a_t,
                    "FTHG": hg,
                    "FTAG": ag,
                    "HTHG": round(hg * 0.45),
                    "HTAG": round(ag * 0.45),
                    "HS": 12,
                    "AS": 11,
                    "HST": 4,
                    "AST": 4,
                    "HC": 5,
                    "AC": 4,
                    "HF": 12,
                    "AF": 12,
                    "HY": 2,
                    "AY": 2,
                    "HR": 0,
                    "AR": 0,
                })
            if rows:
                break
        return pd.DataFrame(rows)

    def _fetch_ff_confirmed_lineups(
        self,
        home_team: str,
        away_team: str,
        ev_date: str | None,
        force_refresh: bool = False,
    ) -> dict[str, Any] | None:
        """Check FutbolFantasy match page for confirmed official 11-player lineups & bench."""
        h_tok = _FF_TEAM_SLUG_TOKENS.get(home_team.lower(), home_team.lower().split()[0])
        a_tok = _FF_TEAM_SLUG_TOKENS.get(away_team.lower(), away_team.lower().split()[0])
        cache_key = f"ff_lineups_{h_tok}_{a_tok}_{(ev_date or '')[:10]}"
        ttl = _compute_event_ttl_hours(ev_date)
        if not force_refresh:
            cached = self.cache.load_json(cache_key, ttl_hours=ttl, allow_stale=False)
            if cached.is_hit and isinstance(cached.data, dict):
                return cached.data if cached.data.get("confirmed") else None

        payload: dict[str, Any] = {"confirmed": False}
        try:
            with httpx.Client(timeout=8.0, follow_redirects=True, headers=self._headers()) as client:
                cal_resp = client.get(FF_CALENDAR_URL)
                if cal_resp.status_code != 200:
                    return None
                soup = BeautifulSoup(cal_resp.text, "lxml")
                candidate_urls: list[str] = []
                for a in soup.find_all("a", href=True):
                    href = str(a["href"])
                    h_low = href.lower()
                    if "/partidos/" in h_low and h_tok in h_low and a_tok in h_low:
                        full = href if href.startswith("http") else f"https://www.futbolfantasy.com{href}"
                        if full not in candidate_urls:
                            candidate_urls.append(full)
                candidate_urls.sort(key=lambda u: 0 if f"-{h_tok}-{a_tok}" in u.lower() else 1)

                for match_url in candidate_urls[:2]:
                    mr = client.get(match_url)
                    if mr.status_code != 200:
                        continue
                    low_html = mr.text.lower()
                    if "alineaciones confirmadas" not in low_html and "once oficial" not in low_html:
                        continue
                    msoup = BeautifulSoup(mr.text, "lxml")

                    def _extract_names(selector: str) -> list[str]:
                        box = msoup.select_one(selector)
                        if not box:
                            return []
                        names: list[str] = []
                        for cam in box.select(".camiseta[data-nombre], img[alt]"):
                            n = str(cam.get("data-nombre") or cam.get("alt") or "").strip()
                            if n and n not in names:
                                names.append(n)
                        return names

                    h_xi = _extract_names(".match-p11-side.row-local")
                    a_xi = _extract_names(".match-p11-side.row-visitante")
                    h_subs = _extract_names(".match-p11-suplentes-side.local")
                    a_subs = _extract_names(".match-p11-suplentes-side.visitante")
                    if len(h_xi) == 11 and len(a_xi) == 11:
                        payload = {
                            "confirmed": True,
                            "home_xi": h_xi,
                            "away_xi": a_xi,
                            "home_subs": h_subs,
                            "away_subs": a_subs,
                        }
                        break
        except Exception as exc:
            logger.debug("FutbolFantasy confirmed lineup lookup failed: %s", exc)

        self.cache.save_json(cache_key, payload)
        return payload if payload.get("confirmed") else None

    def _build_ff_confirmed_team_lineup(
        self,
        xi_names: list[str],
        sub_names: list[str],
        team_name: str,
        team_id: str,
        logo_url: str,
        squad: list[PlayerStats],
        bajas_detectadas: list[dict[str, str]],
        manual_exclusions: list[str],
    ) -> TeamLineupContext:
        excluded_tokens = _parse_exclusion_list(manual_exclusions)

        def _resolve_list(names: list[str], is_starter: bool) -> list[tuple[PlayerStats, float]]:
            out: list[tuple[PlayerStats, float]] = []
            for raw_n in names:
                matched = next(
                    (p for p in squad if match_player_name_strict(p.name, raw_n)),
                    None,
                )
                p_obj = matched if matched is not None else _match_player("", raw_n, squad, team_name)
                p_norm = _strip_accents(p_obj.name).lower()
                if any(tok in p_norm for tok in excluded_tokens):
                    continue
                mins = 90.0 if (is_starter and p_obj.position == "G") else (78.0 if is_starter else 22.0)
                out.append((p_obj, mins))
            return out

        starters = _resolve_list(xi_names, is_starter=True)
        subs = _resolve_list(sub_names, is_starter=False)
        pos_groups: dict[str, list[PlayerStats]] = {"G": [], "D": [], "M": [], "F": []}
        for p, _ in starters[:11]:
            pos_groups.setdefault(p.position, []).append(p)
        tactical_slots: dict[str, dict[str, Any]] = {}
        line_map = {"G": 0, "D": 1, "M": 2, "F": 3}
        for pos_key, grp in pos_groups.items():
            n_g = len(grp)
            for idx_g, gp in enumerate(grp):
                ratio = 0.5 if n_g <= 1 else round(0.08 + idx_g * 0.84 / (n_g - 1), 2)
                tactical_slots[gp.name] = {
                    "formation_place": None,
                    "tactical_role": pos_key,
                    "line_index": line_map.get(pos_key, 2),
                    "slot_ratio": ratio,
                }
        default_fmt = "4-3-3" if team_name == "Barcelona" else "4-4-2"
        starters, tactical_slots, computed_fmt = _validate_and_sync_lineup(
            starters, tactical_slots, default_fmt
        )
        return TeamLineupContext(
            team=team_name,
            team_id=team_id,
            logo_url=logo_url,
            formation=computed_fmt,
            starters=starters,
            subs=subs[:9],
            bajas_detectadas=bajas_detectadas,
            bajas_manuales=manual_exclusions,
            tactical_slots=tactical_slots,
        )

    def _fetch_fotmob_confirmed_layout(
        self,
        rival_canon: str,
        ev_date: str | None,
        force_refresh: bool = False,
    ) -> dict[str, Any] | None:
        """Fetch FotMob match-page __NEXT_DATA__ confirmed lineup coordinates."""
        import json

        rival_tok = _strip_accents(rival_canon).lower()
        cache_key = f"fm_confirmed_layout_{re.sub(r'[^a-z0-9]+', '_', rival_tok)}_{(ev_date or '')[:10]}"
        ttl = _compute_event_ttl_hours(ev_date)
        if not force_refresh:
            cached = self.cache.load_json(cache_key, ttl_hours=ttl, allow_stale=False)
            if cached.is_hit and isinstance(cached.data, dict):
                return cached.data if cached.data.get("homeTeam") else None

        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }
        try:
            with httpx.Client(timeout=8.0, follow_redirects=True, headers=headers) as client:
                r1 = client.get("https://www.fotmob.com/teams/8634/overview/barcelona")
                if r1.status_code != 200:
                    return None
                m1 = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', r1.text, re.DOTALL)
                if not m1:
                    return None
                pp1 = json.loads(m1.group(1)).get("props", {}).get("pageProps", {})
                fb = pp1.get("fallback", {}).get("team-8634", {})
                fixtures = fb.get("fixtures", {}).get("allFixtures", {}).get("fixtures", []) or []
                ov = fb.get("overview", {}) or {}
                candidates: list[dict[str, Any]] = []
                for cand in (ov.get("nextMatch"), ov.get("lastMatch")):
                    if isinstance(cand, dict) and cand.get("pageUrl"):
                        candidates.append(cand)
                candidates.extend(reversed(fixtures))

                rival_words = [w for w in rival_tok.split() if len(w) > 2]
                page_url = None
                for fx in candidates:
                    pu = str(fx.get("pageUrl") or "")
                    if not pu:
                        continue
                    fx_blob = _strip_accents(
                        f"{pu} {(fx.get('home') or {}).get('name', '')} {(fx.get('away') or {}).get('name', '')}"
                    ).lower()
                    if rival_tok in fx_blob or (rival_words and all(w in fx_blob for w in rival_words)):
                        page_url = pu
                        break
                if not page_url:
                    return None

                full_url = page_url if page_url.startswith("http") else f"https://www.fotmob.com{page_url}"
                r2 = client.get(full_url)
                if r2.status_code != 200:
                    return None
                m2 = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', r2.text, re.DOTALL)
                if not m2:
                    return None
                lineup = (
                    json.loads(m2.group(1))
                    .get("props", {})
                    .get("pageProps", {})
                    .get("content", {})
                    .get("lineup", {})
                )
                if not isinstance(lineup, dict) or not lineup.get("homeTeam") or not lineup.get("awayTeam"):
                    return None
                self.cache.save_json(cache_key, lineup)
                return lineup
        except Exception as exc:
            logger.debug("FotMob confirmed layout fetch failed: %s", exc)
            return None

    def _apply_fotmob_confirmed_tactical_layout(
        self,
        barca_lu: TeamLineupContext,
        rival_lu: TeamLineupContext,
        rival_canon: str,
        barca_es_local: bool,
        ev_date: str | None,
        force_refresh: bool = False,
    ) -> bool:
        """Overlay FotMob exact formation and verticalLayout (x, y) onto confirmed lineups."""
        fm_lineup = self._fetch_fotmob_confirmed_layout(
            rival_canon, ev_date, force_refresh=force_refresh
        )
        if not fm_lineup:
            return False

        fm_barca = fm_lineup.get("homeTeam" if barca_es_local else "awayTeam") or {}
        fm_rival = fm_lineup.get("awayTeam" if barca_es_local else "homeTeam") or {}

        applied_any = False
        for lu, fm_team in ((barca_lu, fm_barca), (rival_lu, fm_rival)):
            fm_starters = fm_team.get("starters") or []
            fm_fmt = str(fm_team.get("formation") or "").strip()
            if len(fm_starters) != 11 or not fm_fmt:
                continue
            ys = sorted({round(float((p.get("verticalLayout") or {}).get("y", 0.5)), 2) for p in fm_starters})
            if len(ys) < 2:
                continue

            matched_slots: dict[str, dict[str, Any]] = {}
            used_fm: set[int] = set()
            for sp in lu.starters:
                sp_obj = sp[0] if isinstance(sp, tuple) else sp
                best_idx = None
                for idx, fp in enumerate(fm_starters):
                    if idx in used_fm:
                        continue
                    fname = str(fp.get("name") or "")
                    if match_player_name_strict(sp_obj.name, fname):
                        best_idx = idx
                        break
                if best_idx is None:
                    sp_last = _strip_accents(sp_obj.name).lower().split()[-1]
                    for idx, fp in enumerate(fm_starters):
                        if idx in used_fm:
                            continue
                        f_low = _strip_accents(str(fp.get("name") or "")).lower()
                        if sp_last and len(sp_last) >= 3 and sp_last in f_low.split():
                            best_idx = idx
                            break
                if best_idx is None:
                    continue
                used_fm.add(best_idx)
                vl = fm_starters[best_idx].get("verticalLayout") or {}
                y_val = round(float(vl.get("y", 0.5)), 2)
                x_val = float(vl.get("x", 0.5))
                line_idx = min(range(len(ys)), key=lambda i: abs(ys[i] - y_val))
                slot_ratio = round(max(0.05, min(0.95, 1.0 - x_val)), 3)
                prev = lu.tactical_slots.get(sp_obj.name, {})
                matched_slots[sp_obj.name] = {
                    "formation_place": prev.get("formation_place"),
                    "tactical_role": prev.get("tactical_role") or sp_obj.position,
                    "line_index": line_idx,
                    "slot_ratio": slot_ratio,
                }

            if len(matched_slots) >= 9:
                for sp in lu.starters:
                    sp_obj = sp[0] if isinstance(sp, tuple) else sp
                    if sp_obj.name in matched_slots:
                        lu.tactical_slots[sp_obj.name] = matched_slots[sp_obj.name]
                lu.formation = fm_fmt
                applied_any = True

        return applied_any

    def fetch_match_context(
        self,
        rival: str,
        barca_es_local: bool,
        barca_squad: list[PlayerStats],
        rival_squad: list[PlayerStats],
        excluir_jugadores: list[str] | str | None = None,
        alineacion_barca: list[str] | str | None = None,
        event_id: str | None = None,
        competition_slug: str = "esp.1",
        force_refresh: bool = False,
        rival_exclusions: list[str] | None = None,
        altas_barca: list[str] | None = None,
        altas_rival: list[str] | None = None,
        barca_xi_override: list[dict[str, Any]] | None = None,
        rival_xi_override: list[dict[str, Any]] | None = None,
    ) -> MatchContext:
        """Build complete real-world match context for Barcelona vs Rival."""
        rival_canon = normalize_team_name(rival)
        barca_id, barca_logo = self.player_client.get_espn_team_id_and_logo("Barcelona")
        try:
            rival_id, rival_logo = self.player_client.get_espn_team_id_and_logo(
                rival_canon, competition_slug=competition_slug
            )
        except Exception:
            rival_id, rival_logo = "", ""

        ev_id = event_id
        ev_date: str | None = None
        is_today = False
        if not ev_id:
            ev_id, ev_date, is_today = self._find_event(
                rival_canon,
                barca_es_local=barca_es_local,
                competition_slug=competition_slug,
                force_refresh=force_refresh,
            )

        summary: dict[str, Any] = {}
        if ev_id:
            # Use 60s TTL near kickoff [-120 min, +150 min] so official lineups appear immediately
            ttl = _compute_event_ttl_hours(ev_date) if ev_date else (60.0 / 3600.0 if force_refresh else 10.0 / 60.0)
            summary = self._fetch_json_cached(
                ESPN_SUMMARY_URL.format(league_slug=competition_slug, event_id=ev_id),
                f"espn_summary_{competition_slug}_{ev_id}_v3",
                ttl_hours=ttl,
                force_refresh=force_refresh,
            )
            # If ev_date wasn't known beforehand, re-check if match is within live [-120, +150] window
            if not ev_date and not force_refresh:
                hdr_date = (summary.get("header", {}).get("competitions") or [{}])[0].get("date")
                if hdr_date and _compute_event_ttl_hours(str(hdr_date)) <= (60.0 / 3600.0):
                    summary = self._fetch_json_cached(
                        ESPN_SUMMARY_URL.format(league_slug=competition_slug, event_id=ev_id),
                        f"espn_summary_{competition_slug}_{ev_id}",
                        ttl_hours=60.0 / 3600.0,
                        force_refresh=False,
                    )

        # Extract date, status, real scores, and rival_id/logo from summary header if available
        match_status = "upcoming"
        real_home_score: int | None = None
        real_away_score: int | None = None
        header_comp = (summary.get("header", {}).get("competitions") or [{}])[0]
        if header_comp:
            if not ev_date and header_comp.get("date"):
                ev_date = str(header_comp.get("date"))
            st_type = header_comp.get("status", {}).get("type", {})
            st_name = str(st_type.get("name", "")).upper()
            st_state = str(st_type.get("state", "")).lower()
            if st_name == "STATUS_FULL_TIME" or st_state == "post":
                match_status = "played"
            elif st_state == "in":
                match_status = "live"
            for comp_entry in header_comp.get("competitors", []) or []:
                tid = str(comp_entry.get("team", {}).get("id", ""))
                ha = comp_entry.get("homeAway")
                if tid and tid != barca_id and not rival_id:
                    rival_id = tid
                logos = comp_entry.get("team", {}).get("logos", []) or []
                if tid and tid != barca_id and logos and logos[0].get("href"):
                    rival_logo = str(logos[0]["href"])
                if match_status in ("played", "live"):
                    sc_raw = comp_entry.get("score")
                    try:
                        sc_val = int(float(sc_raw)) if sc_raw is not None else None
                    except Exception:
                        sc_val = None
                    if ha == "home":
                        real_home_score = sc_val
                    elif ha == "away":
                        real_away_score = sc_val

        arbitro_estado, arbitro_nombre, factor_arbitro_auto = self._extract_official(summary)
        arbitro_fuente = "ESPN" if arbitro_estado == "confirmado" else "none"
        if arbitro_estado == "sin_confirmar" and competition_slug == "esp.1":
            h_team = "Barcelona" if barca_es_local else rival_canon
            a_team = rival_canon if barca_es_local else "Barcelona"
            ff_ref = self._fetch_official_from_futbolfantasy(h_team, a_team, ev_date)
            if ff_ref:
                arbitro_estado = "confirmado"
                arbitro_nombre = ff_ref
                arbitro_fuente = "FutbolFantasy (CTA)"

        injuries_client = InjuriesClient(cache=self.cache)
        barca_bajas_auto = injuries_client.fetch_team_injuries(
            "Barcelona",
            equipo_role="barca",
            squad=barca_squad,
            espn_summary=summary,
            team_id=barca_id,
            force_refresh=force_refresh,
        )
        rival_bajas_auto = (
            injuries_client.fetch_team_injuries(
                rival_canon,
                equipo_role="rival",
                squad=rival_squad,
                espn_summary=summary,
                team_id=rival_id,
                force_refresh=force_refresh,
            )
            if rival_id
            else []
        )

        manual_display = (
            [x.strip() for x in excluir_jugadores.split(",") if x.strip()]
            if isinstance(excluir_jugadores, str)
            else [str(x).strip() for x in (excluir_jugadores or []) if str(x).strip()]
        )

        rosters = summary.get("rosters", []) or []
        barca_roster_blk = next(
            (r for r in rosters if str(r.get("team", {}).get("id", "")) == str(barca_id)), None
        )
        rival_roster_blk = next(
            (r for r in rosters if str(r.get("team", {}).get("id", "")) == str(rival_id)), None
        )

        barca_confirmed_starters = (
            sum(1 for p in (barca_roster_blk or {}).get("roster", []) if p.get("starter"))
        )
        rival_confirmed_starters = (
            sum(1 for p in (rival_roster_blk or {}).get("roster", []) if p.get("starter"))
        )

        if barca_confirmed_starters == 11 and rival_confirmed_starters == 11 and not alineacion_barca:
            alineacion_estado = "confirmada"
            alineacion_fuente = "ESPN"
            barca_lu = self._build_confirmed_lineup(
                barca_roster_blk,  # type: ignore[arg-type]
                "Barcelona",
                barca_id,
                barca_logo,
                barca_squad,
                barca_bajas_auto,
                manual_display,
            )
            rival_lu = self._build_confirmed_lineup(
                rival_roster_blk,  # type: ignore[arg-type]
                rival_canon,
                rival_id,
                rival_logo,
                rival_squad,
                rival_bajas_auto,
                [],
            )
            if self._apply_fotmob_confirmed_tactical_layout(
                barca_lu,
                rival_lu,
                rival_canon=rival_canon,
                barca_es_local=barca_es_local,
                ev_date=ev_date,
                force_refresh=force_refresh,
            ):
                alineacion_fuente = "ESPN + FotMob"
        else:
            # Fallback Source 2: FutbolFantasy confirmed official lineups
            ff_conf = None
            if competition_slug == "esp.1" and not alineacion_barca:
                h_t = "Barcelona" if barca_es_local else rival_canon
                a_t = rival_canon if barca_es_local else "Barcelona"
                ff_conf = self._fetch_ff_confirmed_lineups(
                    h_t, a_t, ev_date, force_refresh=force_refresh
                )

            if ff_conf:
                alineacion_estado = "confirmada"
                alineacion_fuente = "FútbolFantasy"
                b_xi = ff_conf["home_xi"] if barca_es_local else ff_conf["away_xi"]
                b_subs = ff_conf["home_subs"] if barca_es_local else ff_conf["away_subs"]
                r_xi = ff_conf["away_xi"] if barca_es_local else ff_conf["home_xi"]
                r_subs = ff_conf["away_subs"] if barca_es_local else ff_conf["home_subs"]
                barca_lu = self._build_ff_confirmed_team_lineup(
                    b_xi, b_subs, "Barcelona", barca_id, barca_logo, barca_squad, barca_bajas_auto, manual_display
                )
                rival_lu = self._build_ff_confirmed_team_lineup(
                    r_xi, r_subs, rival_canon, rival_id, rival_logo, rival_squad, rival_bajas_auto, []
                )
            else:
                from src.scrapers.probable_lineups import ProbableLineupClient

                alineacion_estado = "probable"
                prob_client = ProbableLineupClient(cache=self.cache)
                barca_prob: dict[str, Any] | None = None
                rival_prob: dict[str, Any] | None = None

                if not alineacion_barca:
                    # Priority 1: FotMob SSR (LaLiga, UCL, Copa, Supercopa)
                    fm_b, fm_r = prob_client.fetch_from_fotmob(
                        rival_canon,
                        barca_es_local,
                        barca_squad,
                        rival_squad,
                        barca_bajas_auto,
                        rival_bajas_auto,
                        _parse_exclusion_list(manual_display),
                        [],
                        force_refresh=force_refresh,
                    )
                    barca_prob = fm_b
                    if rival_squad:
                        rival_prob = fm_r

                    # Priority 2: FútbolFantasy (LaLiga & Copa del Rey)
                    if competition_slug in ("esp.1", "esp.copa_del_rey"):
                        if barca_prob is None:
                            barca_prob = prob_client.fetch_from_futbolfantasy(
                                "Barcelona",
                                barca_squad,
                                barca_bajas_auto,
                                _parse_exclusion_list(manual_display),
                                force_refresh=force_refresh,
                            )
                        if rival_prob is None and rival_squad:
                            rival_prob = prob_client.fetch_from_futbolfantasy(
                                rival_canon,
                                rival_squad,
                                rival_bajas_auto,
                                [],
                                force_refresh=force_refresh,
                            )

                    # Priority 3: Jornada Perfecta
                    if barca_prob is None and competition_slug == "esp.1":
                        barca_prob = prob_client.fetch_from_jornada_perfecta(
                            "Barcelona",
                            barca_squad,
                            barca_bajas_auto,
                            _parse_exclusion_list(manual_display),
                            force_refresh=force_refresh,
                        )
                    if rival_prob is None and rival_squad and competition_slug == "esp.1":
                        rival_prob = prob_client.fetch_from_jornada_perfecta(
                            rival_canon,
                            rival_squad,
                            rival_bajas_auto,
                            [],
                            force_refresh=force_refresh,
                        )

                if (
                    barca_prob is not None
                    and rival_prob is not None
                    and barca_prob.get("lineup_state") == "confirmada"
                    and rival_prob.get("lineup_state") == "confirmada"
                ):
                    alineacion_estado = "confirmada"

                if barca_prob is not None:
                    b_st, b_slots, b_fmt = _validate_and_sync_lineup(
                        barca_prob["starters"], barca_prob["tactical_slots"], barca_prob["formation"]
                    )
                    barca_lu = TeamLineupContext(
                        team="Barcelona",
                        team_id=barca_id,
                        logo_url=barca_logo,
                        formation=b_fmt,
                        starters=b_st,
                        subs=barca_prob["subs"],
                        bajas_detectadas=barca_bajas_auto,
                        bajas_manuales=manual_display,
                        tactical_slots=b_slots,
                    )
                    b_src = barca_prob["source"]
                else:
                    barca_lu = self._build_probable_lineup(
                        "Barcelona",
                        barca_id,
                        barca_logo,
                        barca_squad,
                        barca_bajas_auto,
                        manual_display,
                        manual_lineup=alineacion_barca,
                        competition_slug=competition_slug,
                        force_refresh=force_refresh,
                    )
                    b_src = "Último XI ESPN"

                if rival_prob is not None:
                    r_st, r_slots, r_fmt = _validate_and_sync_lineup(
                        rival_prob["starters"], rival_prob["tactical_slots"], rival_prob["formation"]
                    )
                    rival_lu = TeamLineupContext(
                        team=rival_canon,
                        team_id=rival_id,
                        logo_url=rival_logo,
                        formation=r_fmt,
                        starters=r_st,
                        subs=rival_prob["subs"],
                        bajas_detectadas=rival_bajas_auto,
                        bajas_manuales=[],
                        tactical_slots=r_slots,
                    )
                    r_src = rival_prob["source"]
                elif rival_id and rival_squad:
                    rival_lu = self._build_probable_lineup(
                        rival_canon,
                        rival_id,
                        rival_logo,
                        rival_squad,
                        rival_bajas_auto,
                        [],
                        competition_slug=competition_slug,
                        force_refresh=force_refresh,
                    )
                    r_src = "Último XI ESPN"
                else:
                    rival_lu = TeamLineupContext(
                        team=rival_canon,
                        team_id=rival_id,
                        logo_url=rival_logo,
                        formation="4-4-2",
                        starters=[],
                        subs=[],
                        bajas_detectadas=rival_bajas_auto,
                    )
                    r_src = "Último XI ESPN"

                alineacion_fuente = b_src if b_src == r_src else f"{b_src} / {r_src}"

        comp_name_map = {
            "esp.1": "LaLiga",
            "uefa.champions": "Champions League",
            "esp.copa_del_rey": "Copa del Rey",
            "esp.super_cup": "Supercopa de España",
        }

        if manual_display or altas_barca or barca_xi_override:
            barca_lu = apply_team_lineup_overrides(
                barca_lu,
                barca_squad,
                bajas_manuales=manual_display,
                altas_manuales=altas_barca,
                xi_override=barca_xi_override,
            )
        if rival_exclusions or altas_rival or rival_xi_override:
            rival_lu = apply_team_lineup_overrides(
                rival_lu,
                rival_squad,
                bajas_manuales=rival_exclusions,
                altas_manuales=altas_rival,
                xi_override=rival_xi_override,
            )

        # Coherence: a player starting in the XI cannot simultaneously be listed as 'lesionado'/'sancionado'
        for lu_obj in (barca_lu, rival_lu):
            starter_names = [p.name for p, _ in lu_obj.starters]
            lu_obj.bajas_detectadas = [
                b
                for b in lu_obj.bajas_detectadas
                if b.get("estado", "lesionado") not in ("lesionado", "sancionado")
                or not any(match_player_name_strict(sn, str(b.get("nombre") or b.get("name") or "")) for sn in starter_names)
            ]

        return MatchContext(
            event_id=ev_id,
            fecha=ev_date,
            competicion=comp_name_map.get(competition_slug, "LaLiga"),
            competition_slug=competition_slug,
            match_status=match_status,
            real_home_score=real_home_score,
            real_away_score=real_away_score,
            arbitro_estado=arbitro_estado,
            arbitro_nombre=arbitro_nombre,
            arbitro_fuente=arbitro_fuente,
            factor_arbitro_auto=factor_arbitro_auto,
            alineacion_estado=alineacion_estado,
            alineacion_fuente=alineacion_fuente,
            barca_lineup=barca_lu,
            rival_lineup=rival_lu,
        )
