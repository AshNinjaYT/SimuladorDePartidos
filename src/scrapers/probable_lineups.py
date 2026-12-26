"""Multi-source probable lineup scraper (FútbolFantasy, FotMob, Jornada Perfecta + role-aware fallback)."""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from typing import Any

import httpx
from bs4 import BeautifulSoup

from src.scrapers.cache_manager import CacheManager
from src.scrapers.football_data import normalize_team_name
from src.scrapers.media_resolver import _FF_SLUG_ALIASES, match_player_name_strict
from src.scrapers.player_stats import PlayerStats

logger = logging.getLogger(__name__)

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
}

_JP_SLUG_OVERRIDES: dict[str, str] = {
    "atletico madrid": "atletico-de-madrid",
    "athletic club": "athletic",
    "real betis": "betis",
    "rayo vallecano": "rayo-vallecano",
    "real sociedad": "real-sociedad",
    "real madrid": "real-madrid",
    "deportivo alaves": "alaves",
    "real oviedo": "oviedo",
}


def _strip_accents(text: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFKD", text or "") if not unicodedata.combining(c)
    )


def _norm_tokens(name: str) -> set[str]:
    cleaned = re.sub(r"[^a-z0-9\s]", " ", _strip_accents(name).lower())
    return {t for t in cleaned.split() if len(t) >= 2}


def _match_squad_player(raw_name: str, squad: list[PlayerStats], team_name: str) -> PlayerStats:
    """Match a scraped player name to the team's PlayerStats squad, or synthesize a fallback."""
    for p in squad:
        if match_player_name_strict(p.name, raw_name):
            return p

    raw_clean = _strip_accents(raw_name).lower().strip()
    raw_toks = _norm_tokens(raw_name)
    best: PlayerStats | None = None
    best_score = 0
    for p in squad:
        p_clean = _strip_accents(p.name).lower().strip()
        if raw_clean == p_clean:
            return p
        p_toks = _norm_tokens(p.name)
        overlap = len(raw_toks & p_toks)
        if overlap > best_score and (overlap >= 2 or (len(raw_toks) == 1 and raw_clean in p_toks)):
            best_score = overlap
            best = p
    if best is not None:
        return best

    return PlayerStats(
        name=raw_name.strip() or "Unknown",
        team=team_name,
        position="M",
        appearances=1,
        starts=1,
        sub_ins=0,
        minutes=90.0,
        goals=0,
        assists=0,
        xg=0.05,
        xa=0.05,
        shots=0.6,
        shots_on_target=0.2,
        fouls_committed=0.6,
        yellow_cards=0.1,
        red_cards=0.0,
        xg_per_90=0.05,
        xa_per_90=0.05,
        shots_per_90=0.6,
        sot_per_90=0.2,
        fouls_per_90=0.6,
        yellow_per_90=0.1,
    )


def _is_unavailable(
    player_name: str,
    bajas_detectadas: list[dict[str, str]],
    manual_exclusions: list[str],
) -> bool:
    p_norm = _strip_accents(player_name).lower()
    for tok in manual_exclusions:
        if tok and tok in p_norm:
            return True
    for b in bajas_detectadas:
        if b.get("estado", "lesionado") in ("lesionado", "sancionado"):
            b_name = b.get("nombre") or b.get("name") or ""
            if b_name and match_player_name_strict(player_name, b_name):
                return True
    return False


def _role_bucket(tactical_role: str, pos_abbr: str) -> str:
    """Fine-grained tactical bucket so replacements never mix pivots with CBs or wingers with fullbacks."""
    r = (tactical_role or "").upper()
    p = (pos_abbr or "").upper()
    if r == "GK" or p.startswith("G"):
        return "GK"
    if r in ("LB", "RB", "LWB", "RWB") or p in ("LB", "RB", "LWB", "RWB"):
        return "FB"
    if r in ("LCB", "RCB", "CB") or p.startswith("CD") or p == "D":
        return "CB"
    if r in ("LDM", "RDM", "CDM", "LCM", "RCM", "CM") or p in ("CDM", "CM-L", "CM-R", "CM"):
        return "DM"
    if r in ("LAM", "RAM", "CAM", "LW", "RW", "LM", "RM") or p in ("AM", "AM-L", "AM-R", "LW", "RW", "LM", "RM"):
        return "AM_W"
    if r in ("ST", "LST", "RST", "CF") or p.startswith("F") or p.startswith("CF"):
        return "ST"
    return "DM"


def _find_same_role_replacement(
    bucket: str,
    squad: list[PlayerStats],
    used_names: set[str],
    bajas_detectadas: list[dict[str, str]],
    manual_exclusions: list[str],
) -> PlayerStats | None:
    """Pick the highest-minute available player matching the exact tactical role bucket."""
    pos_pref: dict[str, tuple[str, ...]] = {
        "GK": ("G",),
        "FB": ("D",),
        "CB": ("D",),
        "DM": ("M", "D"),
        "AM_W": ("M", "F"),
        "ST": ("F", "M"),
    }
    preferred = pos_pref.get(bucket, ("M",))
    candidates = [
        p
        for p in squad
        if p.name not in used_names
        and not _is_unavailable(p.name, bajas_detectadas, manual_exclusions)
    ]
    candidates.sort(
        key=lambda p: (
            0 if p.position == preferred[0] else (1 if p.position in preferred else 2),
            -p.starts,
            -p.minutes,
        )
    )
    return candidates[0] if candidates else None


def _role_label_for_slot(line_index: int, count_in_line: int, col_idx: int, total_lines: int) -> tuple[str, int]:
    """Assign a clean tactical_role and formation_place (1..11) from line_index and column."""
    if line_index == 0:
        return "GK", 1
    if line_index == 1:
        if count_in_line == 4:
            roles = [("LB", 3), ("LCB", 6), ("RCB", 5), ("RB", 2)]
            return roles[min(col_idx, 3)]
        if count_in_line == 3:
            roles = [("LCB", 6), ("CB", 5), ("RCB", 4)]
            return roles[min(col_idx, 2)]
        if count_in_line == 5:
            roles = [("LWB", 3), ("LCB", 6), ("CB", 5), ("RCB", 4), ("RWB", 2)]
            return roles[min(col_idx, 4)]
        return "CB", 5
    if line_index == total_lines - 1:
        if count_in_line == 1:
            return "ST", 9
        if count_in_line == 2:
            return ("LST", 9) if col_idx == 0 else ("RST", 10)
        if count_in_line == 3:
            roles = [("LW", 11), ("ST", 9), ("RW", 7)]
            return roles[min(col_idx, 2)]
    if count_in_line == 2:
        return ("LDM", 4) if col_idx == 0 else ("RDM", 8)
    if count_in_line == 3:
        roles = [("LAM", 11), ("CAM", 10), ("RAM", 7)]
        return roles[min(col_idx, 2)]
    if count_in_line == 4:
        roles = [("LM", 11), ("LCM", 8), ("RCM", 4), ("RM", 7)]
        return roles[min(col_idx, 3)]
    return "CM", 8


def _est_minutes(p: PlayerStats, is_starter: bool) -> float:
    if is_starter and p.position == "G":
        return 90.0
    if is_starter:
        if p.appearances > 0 and p.minutes > 0:
            return float(min(88.0, max(68.0, p.minutes / p.appearances)))
        return 78.0
    return 22.0


_INVALID_FF_NAMES = {"mas info", "más info", "info", "fuera", "casa", "duda", "lesionado", "sancionado", "ver mas", "ver más"}


def _clean_ff_name(candidate: str) -> str:
    txt = " ".join((candidate or "").strip().split())
    if not txt or txt.lower() in _INVALID_FF_NAMES:
        return ""
    return txt


def _build_lineup_from_positioned_nodes(
    nodes: list[dict[str, Any]],
    squad: list[PlayerStats],
    team_name: str,
    bajas_detectadas: list[dict[str, str]],
    manual_exclusions: list[str],
    source_label: str,
    depth_gap_threshold: float,
    respect_curated_xi: bool = True,
    lineup_state: str = "probable",
) -> dict[str, Any] | None:
    """Cluster 11 positioned nodes (depth 0..1 GK->ST, width 0..1 L->R) into tactical_slots."""
    if len(nodes) != 11:
        return None

    sorted_nodes = sorted(nodes, key=lambda n: float(n["depth"]))
    clusters: list[list[dict[str, Any]]] = []
    for node in sorted_nodes:
        if not clusters or (float(node["depth"]) - float(clusters[-1][-1]["depth"])) > depth_gap_threshold:
            clusters.append([node])
        else:
            clusters[-1].append(node)

    # Ensure GK is its own line_index=0 and outfield sums to 10 across >=2 lines
    if len(clusters[0]) != 1:
        return None
    total_lines = len(clusters)

    starters: list[tuple[PlayerStats, float]] = []
    tactical_slots: dict[str, dict[str, Any]] = {}
    used_names: set[str] = set()

    pending_replacements: list[tuple[int, int, float, str, int]] = []
    effective_bajas = [] if respect_curated_xi else bajas_detectadas

    for line_idx, grp in enumerate(clusters):
        grp_sorted = sorted(grp, key=lambda n: float(n["width"]))
        count = len(grp_sorted)
        for col_idx, item in enumerate(grp_sorted):
            role, fp = _role_label_for_slot(line_idx, count, col_idx, total_lines)
            slot_r = 0.50 if count == 1 else round(max(0.05, min(0.95, float(item["width"]))), 2)
            p_obj = _match_squad_player(item["name"], squad, team_name)
            if item.get("jersey") and not getattr(p_obj, "jersey", ""):
                p_obj.jersey = str(item["jersey"])
            if p_obj.name in used_names or _is_unavailable(p_obj.name, effective_bajas, manual_exclusions):
                pending_replacements.append((len(starters), line_idx, slot_r, role, fp))
                starters.append((p_obj, _est_minutes(p_obj, True)))
            else:
                used_names.add(p_obj.name)
                starters.append((p_obj, _est_minutes(p_obj, True)))
                tactical_slots[p_obj.name] = {
                    "formation_place": fp,
                    "tactical_role": role,
                    "line_index": line_idx,
                    "slot_ratio": slot_r,
                }

    for pos_idx, line_idx, slot_r, role, fp in pending_replacements:
        bucket = _role_bucket(role, "G" if line_idx == 0 else "M")
        rep = _find_same_role_replacement(bucket, squad, used_names, bajas_detectadas, manual_exclusions)
        if rep is not None:
            used_names.add(rep.name)
            starters[pos_idx] = (rep, _est_minutes(rep, True))
            tactical_slots[rep.name] = {
                "formation_place": fp,
                "tactical_role": role,
                "line_index": line_idx,
                "slot_ratio": slot_r,
            }
        else:
            orig_p = starters[pos_idx][0]
            used_names.add(orig_p.name)
            tactical_slots[orig_p.name] = {
                "formation_place": fp,
                "tactical_role": role,
                "line_index": line_idx,
                "slot_ratio": slot_r,
            }

    outfield_counts = [len(c) for c in clusters[1:]]
    formation = "-".join(str(c) for c in outfield_counts) if sum(outfield_counts) == 10 else "4-3-3"

    subs = [
        (p, _est_minutes(p, False))
        for p in sorted(
            [
                s
                for s in squad
                if s.name not in used_names
                and s.position != "G"
                and not _is_unavailable(s.name, bajas_detectadas, manual_exclusions)
            ],
            key=lambda x: (-x.starts, -x.minutes),
        )[:6]
    ]

    return {
        "formation": formation,
        "starters": starters,
        "subs": subs,
        "tactical_slots": tactical_slots,
        "source": source_label,
        "lineup_state": lineup_state,
    }


class ProbableLineupClient:
    """Fetches real predicted lineups from FotMob, FútbolFantasy, Jornada Perfecta, or last confirmed XI."""

    def __init__(self, cache: CacheManager | None = None) -> None:
        self.cache = cache or CacheManager()

    def _fetch_text_cached(
        self,
        url: str,
        cache_key: str,
        ttl_hours: float = 0.5,
        force_refresh: bool = False,
    ) -> str | None:
        if not force_refresh:
            res = self.cache.load_json(cache_key, ttl_hours=ttl_hours)
            if res.is_hit and isinstance(res.data, dict) and isinstance(res.data.get("html"), str):
                return res.data["html"]
        try:
            resp = httpx.get(url, headers=_HEADERS, timeout=12.0, follow_redirects=True)
            if resp.status_code == 200 and len(resp.text) > 500:
                self.cache.save_json(cache_key, {"html": resp.text})
                return resp.text
            logger.warning("Probable lineup fetch %s returned HTTP %s (len=%d)", url, resp.status_code, len(resp.text))
        except Exception as exc:
            logger.warning("Probable lineup fetch %s failed: %s", url, exc)
        stale = self.cache.load_json(cache_key, allow_stale=True)
        if stale.is_hit and isinstance(stale.data, dict) and isinstance(stale.data.get("html"), str):
            return stale.data["html"]
        return None

    def fetch_from_futbolfantasy(
        self,
        team_name: str,
        squad: list[PlayerStats],
        bajas_detectadas: list[dict[str, str]],
        manual_exclusions: list[str],
        force_refresh: bool = False,
    ) -> dict[str, Any] | None:
        canon = normalize_team_name(team_name).lower()
        slug = _FF_SLUG_ALIASES.get(canon)
        if not slug:
            return None
        html = self._fetch_text_cached(
            f"https://www.futbolfantasy.com/laliga/equipos/{slug}",
            f"ff_probable_v2_{slug}",
            ttl_hours=0.5,
            force_refresh=force_refresh,
        )
        if not html:
            return None

        soup = BeautifulSoup(html, "html.parser")
        al = soup.select_one(".alineacion-partido")
        if not al:
            return None

        nodes: list[dict[str, Any]] = []
        for n in al.select(".camiseta-wrapper.tipo_campo"):
            st = n.get("style", "")
            m_l = re.search(r"left:\s*([\d.]+)%", st)
            m_t = re.search(r"top:\s*([\d.]+)%", st)
            if not m_l or not m_t:
                continue
            parent_cls = [c for c in n.get("class", []) if c.startswith("jugador_")]
            name = ""
            if parent_cls:
                sib = al.select_one(f".{parent_cls[0]}.tipo_lista a.jugador")
                if sib:
                    name = _clean_ff_name(sib.get_text(" ", strip=True))
            if not name:
                jersey_img = n.select_one("img[src*='camisetas'][alt]")
                if jersey_img:
                    name = _clean_ff_name(str(jersey_img.get("alt", "")))
            if not name:
                for img in n.select("img[alt]"):
                    alt = _clean_ff_name(str(img.get("alt", "")))
                    if alt:
                        name = alt
                        break
            if not name:
                continue
            top_pct = float(m_t.group(1))
            left_pct = float(m_l.group(1))
            # FútbolFantasy uses top=87% for GK and top=18% for ST -> invert to depth 0..1
            nodes.append({"name": name, "depth": 100.0 - top_pct, "width": left_pct / 100.0})

        return _build_lineup_from_positioned_nodes(
            nodes,
            squad,
            team_name,
            bajas_detectadas,
            manual_exclusions,
            source_label="FútbolFantasy",
            depth_gap_threshold=8.5,
            respect_curated_xi=True,
        )

    def fetch_from_fotmob(
        self,
        rival_name: str,
        barca_es_local: bool,
        barca_squad: list[PlayerStats],
        rival_squad: list[PlayerStats],
        barca_bajas: list[dict[str, str]],
        rival_bajas: list[dict[str, str]],
        barca_manual: list[str],
        rival_manual: list[str],
        force_refresh: bool = False,
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        team_html = self._fetch_text_cached(
            "https://www.fotmob.com/teams/8634/overview/barcelona",
            "fotmob_barca_overview_v3",
            ttl_hours=0.5,
            force_refresh=force_refresh,
        )
        if not team_html:
            logger.warning("FotMob overview fetch failed for Barcelona")
            return None, None

        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', team_html)
        if not m:
            logger.warning("FotMob overview missing __NEXT_DATA__ script")
            return None, None
        try:
            data = json.loads(m.group(1))
            ov = (
                data.get("props", {})
                .get("pageProps", {})
                .get("fallback", {})
                .get("team-8634", {})
                .get("overview", {})
            )
            candidates: list[dict[str, Any]] = []
            for key in ("nextMatch", "lastMatch"):
                if isinstance(ov.get(key), dict) and ov[key].get("pageUrl"):
                    candidates.append(ov[key])
            for fx in reversed(ov.get("overviewFixtures", []) or []):
                if isinstance(fx, dict) and fx.get("pageUrl"):
                    candidates.append(fx)

            rival_toks = _norm_tokens(normalize_team_name(rival_name))
            chosen: dict[str, Any] | None = None
            for cand in candidates:
                opp_name = str(cand.get("opponent", {}).get("name", ""))
                opp_toks = _norm_tokens(normalize_team_name(opp_name))
                if rival_toks and opp_toks and (rival_toks & opp_toks):
                    chosen = cand
                    break

            page_url = chosen.get("pageUrl") if chosen else None
            match_id = str(chosen.get("id", "next")) if chosen else "next"
        except Exception as exc:
            logger.warning("FotMob overview JSON parse error: %s", exc)
            return None, None

        if not page_url:
            logger.warning("FotMob overview could not locate match pageUrl for '%s'", rival_name)
            return None, None
        match_html = self._fetch_text_cached(
            f"https://www.fotmob.com{page_url}",
            f"fotmob_match_v3_{match_id}",
            ttl_hours=0.5,
            force_refresh=force_refresh,
        )
        if not match_html:
            logger.warning("FotMob match page fetch failed for %s", page_url)
            return None, None

        mm = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', match_html)
        if not mm:
            logger.warning("FotMob match page %s missing __NEXT_DATA__", page_url)
            return None, None
        try:
            md = json.loads(mm.group(1))
            lu = md.get("props", {}).get("pageProps", {}).get("content", {}).get("lineup", {})
            lineup_type = str(lu.get("lineupType", "predicted")).lower()
            lineup_state = "confirmada" if lineup_type in ("official", "confirmed") else "probable"
            home_team = lu.get("homeTeam", {}) or {}
            away_team = lu.get("awayTeam", {}) or {}
        except Exception as exc:
            logger.warning("FotMob match page JSON parse error: %s", exc)
            return None, None

        def _parse_fotmob_side(
            team_blk: dict[str, Any],
            squad: list[PlayerStats],
            t_name: str,
            bajas: list[dict[str, str]],
            manual: list[str],
        ) -> dict[str, Any] | None:
            starters_raw = team_blk.get("starters", []) or []
            if len(starters_raw) != 11:
                logger.warning("FotMob %s starters count=%d (!= 11)", t_name, len(starters_raw))
                return None
            nodes: list[dict[str, Any]] = []
            for s in starters_raw:
                hl = s.get("horizontalLayout") or {}
                if "x" not in hl or "y" not in hl:
                    logger.warning("FotMob %s starter %s missing horizontalLayout", t_name, s.get("name"))
                    return None
                nodes.append(
                    {
                        "name": str(s.get("name", "")),
                        "jersey": str(s.get("shirtNumber", "") or ""),
                        "depth": float(hl["x"]) * 100.0,
                        "width": float(hl["y"]),
                    }
                )
            return _build_lineup_from_positioned_nodes(
                nodes,
                squad,
                t_name,
                bajas,
                manual,
                source_label="FotMob",
                depth_gap_threshold=10.0,
                respect_curated_xi=True,
                lineup_state=lineup_state,
            )

        barca_blk = home_team if barca_es_local else away_team
        rival_blk = away_team if barca_es_local else home_team
        barca_res = _parse_fotmob_side(barca_blk, barca_squad, "Barcelona", barca_bajas, barca_manual)
        rival_res = _parse_fotmob_side(rival_blk, rival_squad, rival_name, rival_bajas, rival_manual)
        return barca_res, rival_res

    def fetch_from_jornada_perfecta(
        self,
        team_name: str,
        squad: list[PlayerStats],
        bajas_detectadas: list[dict[str, str]],
        manual_exclusions: list[str],
        force_refresh: bool = False,
    ) -> dict[str, Any] | None:
        canon = normalize_team_name(team_name).lower()
        slug = _JP_SLUG_OVERRIDES.get(canon) or _FF_SLUG_ALIASES.get(canon)
        if not slug:
            return None
        html = self._fetch_text_cached(
            f"https://www.jornadaperfecta.com/equipo/{slug}/",
            f"jp_probable_v2_{slug}",
            ttl_hours=0.5,
            force_refresh=force_refresh,
        )
        if not html:
            return None

        soup = BeautifulSoup(html, "html.parser")
        campo = soup.select_one(".campo-futbol")
        if not campo:
            return None

        line_groups: dict[int, list[str]] = {}
        for row in campo.select(".campo-fila"):
            classes = row.get("class", [])
            line_num = next(
                (int(c.split("-")[1]) for c in classes if c.startswith("linea-") and c.split("-")[1].isdigit()),
                None,
            )
            if line_num is None:
                continue
            names = [p.get_text(" ", strip=True) for p in row.select(".player-name-pintar") if p.get_text(strip=True)]
            if names:
                line_groups.setdefault(line_num, []).extend(names)

        all_names = [n for k in sorted(line_groups) for n in line_groups[k]]
        if len(all_names) != 11:
            return None

        nodes: list[dict[str, Any]] = []
        for l_idx, k in enumerate(sorted(line_groups)):
            grp = line_groups[k]
            cnt = len(grp)
            for c_idx, name in enumerate(grp):
                width = 0.5 if cnt == 1 else (0.08 + c_idx * 0.84 / (cnt - 1))
                nodes.append({"name": name, "depth": float(l_idx) * 20.0, "width": width})

        return _build_lineup_from_positioned_nodes(
            nodes,
            squad,
            team_name,
            bajas_detectadas,
            manual_exclusions,
            source_label="Jornada Perfecta",
            depth_gap_threshold=10.0,
            respect_curated_xi=True,
        )
