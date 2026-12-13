"""Oracle-level format legality and per-printing tournament-legality evaluation.

Reads curated rules from ``mappings/formats.json`` (validated against ``schema/formats.schema.json``) and computes:

- ``tournamentLegal`` (``bool``) on every printing in ``AllPrintings.json``: ``False`` for oversized cards,
  World Championships deck reprints (``player-name`` promo category), Classic Collection non-legal reprints,
  My First Battle, Ancient Mew, metal cards, Japanese-back error prints, memorabilia sets, and joke cards printed
  with "cannot be used at official tournaments".
- ``legalities`` (``{format: "legal" | "banned" | "not_legal"}``) on every oracle in ``AllOracles.json`` and
  propagated onto every card in ``AllCards.json``:
  - Paper TCG (``game == "tcg"``): ``standard``, ``expanded``, ``glc``, ``standardJp``, ``extraJp``.
  - Pokémon TCG Pocket (``game == "pocket"``): ``pocket`` only (never misleading paper format keys).

An oracle is ``"legal"`` in a format when not banned, not disqualified by format deckbuilding exclusions (GLC Rule
Box / ACE SPEC), and either evergreen (the 8 Standard Basic Energies) or backed by at least one card that has at
least one ``tournamentLegal`` printing and meets the format's region, market, series/set, and regulation-mark rules.
"""
from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

import uuids
from pkmjson import MAPPINGS, printings, read_json

FORMATS_PATH = MAPPINGS / "formats.json"
TCG_FORMATS = ("standard", "expanded", "glc", "standardJp", "extraJp")
POCKET_FORMATS = ("pocket",)
LEGALITY_VALUES = ("legal", "banned", "not_legal")

RULE_BOX_SUFFIXES = frozenset({"EX", "GX", "TAG TEAM-GX", "V", "ex"})
RULE_BOX_STAGES = frozenset({"MEGA", "BREAK", "VMAX", "VSTAR", "V-UNION"})
_RULE_BOX_NAME_RE = re.compile(r"(?:\s|-)(?:EX|GX|ex|V|VMAX|VSTAR|V-UNION|BREAK)$")


def load_formats(path: Path = FORMATS_PATH) -> dict:
    """Load curated format legality rules from ``mappings/formats.json``."""
    return read_json(path)


def _normalized_reg_mark(card: dict) -> str | None:
    """Normalise TCGdex regulationMark to a single uppercase ASCII letter, else None (drops 'None' typos)."""
    raw = card.get("regulationMark")
    if not isinstance(raw, str):
        return None
    stripped = raw.strip().upper()
    return stripped if len(stripped) == 1 and "A" <= stripped <= "Z" else None


def is_tournament_legal(card: dict, set_entry: dict, printing: dict, rules: dict) -> bool:
    """Whether ``printing`` of ``card`` in ``set_entry`` is legal for sanctioned tournament play."""
    ntl = rules["nonTournamentLegal"]
    if ntl.get("oversized") and printing.get("oversized"):
        return False
    if set_entry.get("setType") in set(ntl.get("setTypes") or ()):
        return False
    region, set_id = set_entry["region"], set_entry["set"]
    if f"{region}/{set_id}" in set(ntl.get("sets") or ()):
        return False
    if f"{region}/{card['id']}" in set(ntl.get("cards") or ()):
        return False
    if card.get("rarity") in set(ntl.get("rarities") or ()):
        return False
    bad_cats = set(ntl.get("promoCategories") or ())
    bad_types = set(ntl.get("promoTypes") or ())
    for pt in printing.get("promoTypes") or ():
        if pt.get("category") in bad_cats or pt.get("name") in bad_types:
            return False
    return True


def has_rule_box(card: dict) -> bool:
    """Whether ``card`` carries a Rule Box (excluded in Gym Leader Challenge): EX, GX, TAG TEAM-GX, V, VMAX, VSTAR,
    V-UNION, ex, BREAK, Radiant Pokémon, and Prism Star (Pokémon, Trainer, and Energy)."""
    if card.get("suffix") in RULE_BOX_SUFFIXES:
        return True
    if card.get("stage") in RULE_BOX_STAGES:
        return True
    if card.get("rarity") == "Radiant Rare":
        return True
    names = card.get("name") if isinstance(card.get("name"), dict) else {}
    for val in names.values():
        if isinstance(val, str) and "◇" in val:
            return True
    en = names.get("en")
    if isinstance(en, str):
        if en.startswith("Radiant "):
            return True
        if card.get("category") == "Pokemon" and _RULE_BOX_NAME_RE.search(en):
            return True
    ja = names.get("ja")
    if isinstance(ja, str) and card.get("category") == "Pokemon" and ja.startswith("かがやく"):
        return True
    return False


def is_ace_spec(card: dict, ace_spec_oracles: set[str]) -> bool:
    """Whether ``card`` is an ACE SPEC card (SV/ME 'ACE SPEC Rare' or curated BW ACE SPEC oracle)."""
    return card.get("oracleId") in ace_spec_oracles or card.get("rarity") == "ACE SPEC Rare"


def _card_key_to_oracle(spine: uuids.Spine) -> dict[str, str]:
    return {
        f"{body['region']}/{card['id']}": card["oracleId"]
        for body in spine.cards.values()
        for card in body["cards"]
    }


def _card_matches_format(card: dict, set_entry: dict, fmt: dict) -> bool:
    """Whether a card with at least one tournament-legal printing satisfies ``fmt``'s region/market/set/mark rules."""
    if set_entry.get("game") != fmt["game"]:
        return False
    if set_entry["region"] != fmt["region"]:
        return False
    if set_entry.get("market") not in fmt["markets"]:
        return False
    set_key = f"{set_entry['region']}/{set_entry['set']}"
    in_scope = set_entry.get("serie") in fmt["series"] or set_key in (fmt.get("sets") or ())
    if not in_scope:
        return False
    if reg_marks := fmt.get("regulationMarks"):
        return _normalized_reg_mark(card) in reg_marks
    return True


def oracle_legalities(spine: uuids.Spine, rules: dict | None = None) -> dict[str, dict[str, str]]:
    """Compute ``{oracleId: {format: "legal" | "banned" | "not_legal"}}`` for every oracle in ``spine``."""
    cfg = load_formats() if rules is None else rules
    key_to_oracle = _card_key_to_oracle(spine)
    ace_spec_oracles = {key_to_oracle[k] for k in cfg.get("aceSpecCards") or () if k in key_to_oracle}

    # Pre-resolve per-format banned and evergreen oracle sets.
    formats = cfg["formats"]
    banned_by_fmt = {
        fname: {key_to_oracle[k] for k in fcfg.get("banned") or () if k in key_to_oracle}
        for fname, fcfg in formats.items()
    }
    evergreen_by_fmt = {
        fname: {key_to_oracle[k] for k in fcfg.get("evergreenCards") or () if k in key_to_oracle}
        for fname, fcfg in formats.items()
    }

    # Group cards by oracleId and check tournament-legal printing presence once per card.
    by_oracle: dict[str, list[tuple[dict, dict, bool]]] = defaultdict(list)
    for key, body in spine.cards.items():
        set_entry = spine.sets[key]
        for card in body["cards"]:
            has_tl = any(is_tournament_legal(card, set_entry, p, cfg) for p in printings(card))
            by_oracle[card["oracleId"]].append((card, set_entry, has_tl))

    out: dict[str, dict[str, str]] = {}
    for oid, entries in sorted(by_oracle.items()):
        game = entries[0][1].get("game", "tcg")
        fmt_names = POCKET_FORMATS if game == "pocket" else TCG_FORMATS
        oracle_rule_box = any(has_rule_box(card) for card, _, _ in entries)
        oracle_ace_spec = any(is_ace_spec(card, ace_spec_oracles) for card, _, _ in entries)
        legalities: dict[str, str] = {}
        for fname in fmt_names:
            fcfg = formats[fname]
            if oid in banned_by_fmt[fname]:
                legalities[fname] = "banned"
                continue
            if fcfg.get("excludeRuleBox") and oracle_rule_box:
                legalities[fname] = "not_legal"
                continue
            if fcfg.get("excludeAceSpec") and oracle_ace_spec:
                legalities[fname] = "not_legal"
                continue
            if oid in evergreen_by_fmt[fname]:
                legalities[fname] = "legal"
                continue
            if any(has_tl and _card_matches_format(card, set_entry, fcfg) for card, set_entry, has_tl in entries):
                legalities[fname] = "legal"
            else:
                legalities[fname] = "not_legal"
        out[oid] = legalities
    return out


def format_errors(spine: uuids.Spine, path: Path | None = None) -> list[str]:
    """Validate ``mappings/formats.json`` cross-references against ``spine`` and check legality invariants."""
    formats_path = FORMATS_PATH if path is None else path
    cfg = load_formats(formats_path)
    key_to_oracle = _card_key_to_oracle(spine)
    errors: list[str] = []

    ntl = cfg["nonTournamentLegal"]
    for skey in sorted(ntl.get("sets") or ()):
        if skey not in spine.sets:
            errors.append(f"{formats_path}: nonTournamentLegal.sets names missing set {skey}")
    for ckey in sorted(ntl.get("cards") or ()):
        if ckey not in key_to_oracle:
            errors.append(f"{formats_path}: nonTournamentLegal.cards names missing card {ckey}")
    for ckey in sorted(cfg.get("aceSpecCards") or ()):
        if ckey not in key_to_oracle:
            errors.append(f"{formats_path}: aceSpecCards names missing card {ckey}")

    for fname, fcfg in sorted(cfg["formats"].items()):
        region = fcfg["region"]
        for sid in fcfg.get("series") or ():
            if f"{region}/{sid}" not in spine.series:
                errors.append(f"{formats_path}: formats.{fname}.series names missing series {region}/{sid}")
        for skey in fcfg.get("sets") or ():
            if skey not in spine.sets:
                errors.append(f"{formats_path}: formats.{fname}.sets names missing set {skey}")
        for ckey in fcfg.get("evergreenCards") or ():
            if ckey not in key_to_oracle:
                errors.append(f"{formats_path}: formats.{fname}.evergreenCards names missing card {ckey}")
        seen_banned: dict[str, str] = {}
        for ckey in fcfg.get("banned") or ():
            oid = key_to_oracle.get(ckey)
            if oid is None:
                errors.append(f"{formats_path}: formats.{fname}.banned names missing card {ckey}")
                continue
            if oid in seen_banned:
                errors.append(f"{formats_path}: formats.{fname}.banned lists {ckey} and {seen_banned[oid]} "
                              f"for the same oracle {oid}")
            else:
                seen_banned[oid] = ckey

    # Global legality invariants across all computed oracles.
    by_oracle = oracle_legalities(spine, cfg)
    oracle_game: dict[str, str] = {}
    for key, body in spine.cards.items():
        game = spine.sets[key].get("game", "tcg")
        for card in body["cards"]:
            oracle_game[card["oracleId"]] = game
    for oid, leg in sorted(by_oracle.items()):
        game = oracle_game[oid]
        if game == "pocket":
            if set(leg) != set(POCKET_FORMATS):
                errors.append(f"oracle {oid}: Pocket oracle has unexpected format keys {sorted(leg)}")
        else:
            if set(leg) != set(TCG_FORMATS):
                errors.append(f"oracle {oid}: TCG oracle has unexpected format keys {sorted(leg)}")
            if leg.get("standard") == "legal" and leg.get("expanded") == "not_legal":
                errors.append(f"oracle {oid}: standard is legal while expanded is not_legal")
            if leg.get("standardJp") == "legal" and leg.get("extraJp") == "not_legal":
                errors.append(f"oracle {oid}: standardJp is legal while extraJp is not_legal")
    return errors
