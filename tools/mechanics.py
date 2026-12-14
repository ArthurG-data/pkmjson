"""Structured Pokémon TCG mechanics, Rule Box classification, and multi-card (LEGEND / V-UNION) links.

Combines deterministic card-level rules (stage, suffix, rarity, abilities, Pokédex numbers, and authoritative names)
with curated seed card keys in ``mappings/mechanics.json`` (validated against ``schema/mechanics.schema.json``) for
frame/badge mechanics that TCGdex does not expose structurally (Tera, Ancient, Future, Single/Rapid/Fusion Strike,
Team Plasma, BW ACE SPEC, TAG TEAM Supporters, and rare upstream omissions).

Outputs consumed by ``tools/spine.py`` and ``tools/legality.py``:
- ``mechanics`` (optional sorted non-empty list of canonical all-lowercase kebab-case tags) on ``AllOracles`` and
  ``AllCards``.
- ``ruleBox`` (``bool``) on ``AllOracles`` and ``AllCards``.
- ``multiCard`` (optional object linking the 2 halves of a LEGEND or 4 pieces of a V-UNION) on ``AllCards``.
"""
from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

import tcgdex
import uuids
from pkmjson import MAPPINGS, read_json

MECHANICS_PATH = MAPPINGS / "mechanics.json"

# Mechanics whose cards carry a Rule Box (excluded in Gym Leader Challenge).
# Note: ``gold-star`` (e.g. Greninja ☆) and TAG TEAM Supporters (``tag-team`` without ``gx``) do NOT have a Rule Box;
# TAG TEAM Pokémon-GX carry both ``tag-team`` and ``gx``, so they get ``ruleBox: True`` via ``gx``.
RULE_BOX_MECHANICS = frozenset({
    "break",
    "ex",
    "ex-bw-xy",
    "gx",
    "legend",
    "lv-x",
    "mega",
    "prism-star",
    "radiant",
    "v",
    "v-union",
    "vmax",
    "vstar",
})

NON_RULE_BOX_MECHANICS = frozenset({
    "ace-spec",
    "ancient",
    "ancient-trait",
    "delta-species",
    "fusion-strike",
    "future",
    "gold-star",
    "owners-pokemon",
    "prime",
    "rapid-strike",
    "restored",
    "shining",
    "single-strike",
    "sp",
    "tag-team",
    "team-plasma",
    "tera",
    "ultra-beast",
})

ALL_MECHANICS = RULE_BOX_MECHANICS | NON_RULE_BOX_MECHANICS

# Series whose Pokémon with suffix="EX" in TCGdex are actually lowercase Pokémon ex (not BW/XY Pokémon-EX).
_EX_LOWER_SERIES = frozenset({"ex", "PCG", "ADV", "sv", "SV", "me", "M", "tcgp"})

# National Pokédex numbers of Ultra Beast species (Nihilego through Blacephalon, excluding Necrozma #800 which is only
# an Ultra Beast in its Dawn Wings, Dusk Mane, and Ultra Necrozma forms).
_ULTRA_BEAST_DEX_IDS = frozenset({793, 794, 795, 796, 797, 798, 799, 803, 804, 805, 806})
_UB_NECROZMA_EN = ("Ultra Necrozma", "Dawn Wings Necrozma", "Dusk Mane Necrozma")
_UB_NECROZMA_JA = ("ウルトラネクロズマ", "あかつきのつばさ", "たそがれのたてがみ")

# Non-owner Japanese prefixes before ``の`` (Pokémon Center city promos, Gold Star machine translations, form names,
# and Unown/Castform translations) so Asia-only Owner's Pokémon detection has zero false positives.
_JA_NON_OWNER_PREFIXES = frozenset({
    "いたずら好き",
    "まる",
    "カナザワ",
    "シブヤ",
    "トウホク",
    "ヒロシマ",
    "フクオカ",
    "ホロン",
    "救助隊DX",
    "トーチ",
    "レイカザ",
    "日当たり",
    "未定",
    "雨",
})

_RE_EX_UPPER = re.compile(r"(?:\s|-|(?<=[^\x00-\x7f]))EX$")
_RE_EX_LOWER = re.compile(r"(?:\s|-|(?<=[^\x00-\x7f]))ex$")
_RE_GX = re.compile(r"(?:\s|-|(?<=[^\x00-\x7f]))GX$")
_RE_V = re.compile(r"(?:\s|-|(?<=[^\x00-\x7f]))V$")
_RE_VMAX = re.compile(r"(?:\s|-|(?<=[^\x00-\x7f]))VMAX$")
_RE_VSTAR = re.compile(r"(?:\s|-|(?<=[^\x00-\x7f]))VSTAR$")
_RE_VUNION = re.compile(r"(?:\s|-|(?<=[^\x00-\x7f]))V-UNION$")
_RE_BREAK = re.compile(r"(?:\s|-|(?<=[^\x00-\x7f]))BREAK$")
_RE_LVX = re.compile(r"(?:\s|-)LV\.X$", re.IGNORECASE)
_RE_LEGEND = re.compile(r"(?:\s|-|(?<=[^\x00-\x7f]))LEGEND$")
_RE_SP_EN = re.compile(r"\s(?:G|GL|E4|4|C|FB)(?:\s+LV\.X)?$")
_RE_SP_JA = re.compile(r"(?:\s|(?<=[^\x00-\x7f]))(?:GL|FB|G|C|4|四天王)(?:\s*LV\.X)?$")
_RE_MEGA_XY_EN = re.compile(r"^M\s+.+(?:\s|-)EX$")
_RE_MEGA_ME_EN = re.compile(r"^Mega\s+.+\s+ex$")
_RE_GOLD_STAR_EN = re.compile(r"(?:[☆★]|\sStar)(?:\s+δ)?$")


def load_mechanics(path: Path = MECHANICS_PATH) -> dict:
    """Load curated mechanic seeds and multi-card groups from ``mappings/mechanics.json``."""
    return read_json(path)


def _primary_names(card: dict) -> list[str]:
    """Authoritative printed name(s) for regex checks: English when present, else Japanese, else all remaining
    languages. Prevents single-language upstream typos (e.g. Italian 'Zygarde-GX' on XY Zygarde-EX) from misfiring."""
    names = card.get("name")
    if not isinstance(names, dict):
        return []
    if isinstance(names.get("en"), str) and names["en"]:
        return [names["en"]]
    if isinstance(names.get("ja"), str) and names["ja"]:
        return [names["ja"]]
    return [v for v in names.values() if isinstance(v, str) and v]


def card_mechanics(card: dict, set_entry: dict | None = None) -> set[str]:
    """Deterministically derived mechanic tags for a single ``card`` (before curated ``mappings/mechanics.json``)."""
    mechs: set[str] = set()
    cat = card.get("category")
    names = card.get("name") if isinstance(card.get("name"), dict) else {}
    en = names.get("en") if isinstance(names.get("en"), str) else ""
    ja = names.get("ja") if isinstance(names.get("ja"), str) else ""
    all_names = [v for v in names.values() if isinstance(v, str) and v]
    primary = _primary_names(card)
    suffix = card.get("suffix")
    stage = card.get("stage")
    rarity = card.get("rarity") or ""
    serie = (set_entry.get("serie") if isinstance(set_entry, dict) else None) or ""

    # Prism Star applies across Pokémon, Trainers, and Special Energies.
    if any("◇" in v for v in all_names):
        mechs.add("prism-star")

    # SV/ME ACE SPEC cards carry dedicated rarity; BW ACE SPECs come from curated mappings/mechanics.json.
    if rarity == "ACE SPEC Rare":
        mechs.add("ace-spec")

    if cat != "Pokemon":
        return mechs

    if any(isinstance(a, dict) and a.get("type") == "Ancient Trait" for a in card.get("abilities") or ()):
        mechs.add("ancient-trait")

    if stage == "RESTORED":
        mechs.add("restored")

    if any("δ" in v for v in all_names):
        mechs.add("delta-species")

    if rarity == "Radiant Rare" or en.startswith("Radiant ") or ja.startswith("かがやく"):
        mechs.add("radiant")

    if en.startswith("Shining ") or ja.startswith("ひかる"):
        mechs.add("shining")

    if (
        (en and _RE_GOLD_STAR_EN.search(en))
        or any("☆" in v or "★" in v for v in all_names)
        or ja.endswith("の星")
    ):
        mechs.add("gold-star")

    # V-family stages/suffixes (check VSTAR before VMAX as defense in depth; exclude Unown V from DP6).
    if stage == "VSTAR" or any(_RE_VSTAR.search(v) for v in primary):
        mechs.add("vstar")
    elif stage == "VMAX" or any(_RE_VMAX.search(v) for v in primary):
        mechs.add("vmax")
    elif stage == "V-UNION" or any(_RE_VUNION.search(v) for v in primary):
        mechs.add("v-union")
    elif (suffix == "V" or any(_RE_V.search(v) for v in primary)) and not en.startswith("Unown "):
        mechs.add("v")

    if stage == "BREAK" or any(_RE_BREAK.search(v) for v in primary):
        mechs.add("break")

    if stage == "LEVEL-UP" or any(_RE_LVX.search(v) for v in primary):
        mechs.add("lv-x")

    if suffix == "Legend" or any(_RE_LEGEND.search(v) for v in primary):
        mechs.add("legend")

    if suffix == "Prime":
        mechs.add("prime")

    if (
        suffix == "SP"
        or (en and _RE_SP_EN.search(en) and not en.startswith("Unown "))
        or (not en and ja and _RE_SP_JA.search(ja) and not ja.startswith("アンノーン"))
    ):
        mechs.add("sp")

    is_gx = suffix in ("GX", "TAG TEAM-GX") or any(_RE_GX.search(v) for v in primary)
    if is_gx:
        mechs.add("gx")
        if suffix == "TAG TEAM-GX" or any("&" in v or "＆" in v for v in primary):
            mechs.add("tag-team")

    # Lowercase Pokémon ex (EX-era, SV, ME, Pocket) vs uppercase Pokémon-EX (BW/XY).
    if any(_RE_EX_LOWER.search(v) for v in primary):
        mechs.add("ex")
    elif any(_RE_EX_UPPER.search(v) for v in primary):
        mechs.add("ex-bw-xy")
    elif suffix == "ex":
        mechs.add("ex")
    elif suffix == "EX":
        mechs.add("ex" if serie in _EX_LOWER_SERIES else "ex-bw-xy")

    # Mega Evolution Pokémon: XY M <Name>-EX and ME Mega <Name> ex (excluding Meganium/Yanmega in Japanese and
    # TAG TEAM Mega Sableye & Tyranitar-GX).
    if (
        stage == "MEGA"
        or (en and (_RE_MEGA_XY_EN.search(en) or _RE_MEGA_ME_EN.search(en)))
        or (ja.startswith("M") and ja.endswith("EX"))
        or (ja.startswith("メガ") and ja.endswith("ex") and not ja.startswith(("メガニウム", "メガヤンマ")))
    ):
        mechs.add("mega")

    # Ultra Beasts (SM era, Classic Collection Buzzwole-GX, and Pokémon TCG Pocket Ultra Beasts).
    dex = set(card.get("dexId") or ())
    if dex & _ULTRA_BEAST_DEX_IDS:
        mechs.add("ultra-beast")
    elif 800 in dex and (
        any(tok in en for tok in _UB_NECROZMA_EN)
        or any(tok in ja for tok in _UB_NECROZMA_JA)
    ):
        mechs.add("ultra-beast")

    # Owner's Pokémon (e.g. Brock's Onix, Rocket's Mewtwo, Iono's Bellibolt ex, Team Rocket's Mewtwo ex).
    # Holon is a region ("Holon's Magneton"), not a Trainer.
    if en:
        if ("'s " in en or "\u2019s " in en) and not en.startswith(("Holon's ", "Holon\u2019s ")):
            mechs.add("owners-pokemon")
    elif ja and "の" in ja and not ja.endswith("の星"):
        prefix = ja.split("の", 1)[0]
        if prefix and " " not in prefix and "\u3000" not in prefix and prefix not in _JA_NON_OWNER_PREFIXES:
            mechs.add("owners-pokemon")

    return mechs


def has_rule_box(card: dict, set_entry: dict | None = None) -> bool:
    """Whether ``card`` deterministically carries a Rule Box mechanic."""
    return bool(card_mechanics(card, set_entry) & RULE_BOX_MECHANICS)


def _card_key_to_oracle(spine: uuids.Spine) -> dict[str, str]:
    return {
        f"{body['region']}/{card['id']}": card["oracleId"]
        for body in spine.cards.values()
        for card in body["cards"]
    }


def oracle_mechanics(spine: uuids.Spine, cfg: dict | None = None) -> dict[str, tuple[list[str], bool]]:
    """Compute ``{oracleId: (sorted_mechanics, ruleBox)}`` for every oracle in ``spine``."""
    rules = load_mechanics() if cfg is None else cfg
    key_to_oracle = _card_key_to_oracle(spine)

    curated_by_oracle: dict[str, set[str]] = defaultdict(set)
    for mech, keys in (rules.get("oracleMechanics") or {}).items():
        for ck in keys:
            if (oid := key_to_oracle.get(ck)) is not None:
                curated_by_oracle[oid].add(mech)

    by_oracle: dict[str, set[str]] = defaultdict(set)
    for set_key, body in spine.cards.items():
        set_entry = spine.sets.get(set_key)
        for card in body["cards"]:
            oid = card["oracleId"]
            by_oracle[oid] |= card_mechanics(card, set_entry)
            if oid in curated_by_oracle:
                by_oracle[oid] |= curated_by_oracle[oid]

    return {
        oid: (sorted(mechs), bool(mechs & RULE_BOX_MECHANICS))
        for oid, mechs in sorted(by_oracle.items())
    }


def card_multi_cards(spine: uuids.Spine, cfg: dict | None = None) -> dict[str, dict]:
    """Compute ``{cardKey: {"type", "part", "totalParts", "parts", "partUuids"}}`` for every card in a complete
    LEGEND or V-UNION multi-card group."""
    rules = load_mechanics() if cfg is None else cfg
    card_uuids = {
        f"{body['region']}/{card['id']}": card["uuid"]
        for body in spine.cards.values()
        for card in body["cards"]
    }
    out: dict[str, dict] = {}
    for group in rules.get("multiCard") or ():
        parts = list(group["parts"])
        if any(ck not in card_uuids for ck in parts):
            continue
        part_uuids = [card_uuids[ck] for ck in parts]
        total = len(parts)
        for idx, ck in enumerate(parts, start=1):
            out[ck] = {
                "type": group["type"],
                "part": idx,
                "totalParts": total,
                "parts": parts,
                "partUuids": part_uuids,
            }
    return out


def mechanics_errors(
    spine: uuids.Spine,
    path: Path | None = None,
    formats_path: Path | None = None,
) -> list[str]:
    """Validate ``mappings/mechanics.json`` cross-references against ``spine``, multi-card group invariants,
    stage-vs-name consistency, ``tcgdex.CARD_FIXES`` targets, and consistency with ``mappings/formats.json``
    ``aceSpecCards``."""
    mech_path = MECHANICS_PATH if path is None else path
    cfg = load_mechanics(mech_path)
    key_to_oracle = _card_key_to_oracle(spine)
    key_to_set = {
        f"{body['region']}/{card['id']}": set_key
        for set_key, body in spine.cards.items()
        for card in body["cards"]
    }
    errors: list[str] = []

    for mech, keys in sorted((cfg.get("oracleMechanics") or {}).items()):
        if mech not in ALL_MECHANICS:
            errors.append(f"{mech_path}: oracleMechanics names unknown mechanic {mech!r}")
            continue
        seen: dict[str, str] = {}
        for ck in keys:
            oid = key_to_oracle.get(ck)
            if oid is None:
                errors.append(f"{mech_path}: oracleMechanics.{mech} names missing card {ck}")
                continue
            if oid in seen:
                errors.append(f"{mech_path}: oracleMechanics.{mech} lists {ck} and {seen[oid]} for the same oracle {oid}")
            else:
                seen[oid] = ck

    by_oracle = oracle_mechanics(spine, cfg)
    for oid, (mechs, _) in by_oracle.items():
        if "ex" in mechs and "ex-bw-xy" in mechs:
            errors.append(f"oracle {oid}: carries both 'ex' and 'ex-bw-xy' mechanics")

    # Stage-vs-name invariant: VSTAR, VMAX, and V-UNION Pokémon must have matching stage and name suffix.
    stage_checks = ((_RE_VSTAR, "VSTAR"), (_RE_VMAX, "VMAX"), (_RE_VUNION, "V-UNION"))
    for body in spine.cards.values():
        reg = body["region"]
        for card in body["cards"]:
            if card.get("category") != "Pokemon":
                continue
            primary = _primary_names(card)
            stage = card.get("stage")
            for rx, want in stage_checks:
                name_matches = any(rx.search(v) for v in primary)
                if name_matches and stage != want:
                    errors.append(f"{reg}/{card['id']}: name ends in {want} but stage is {stage!r}")
                elif stage == want and not name_matches:
                    errors.append(f"{reg}/{card['id']}: stage is {want!r} but primary name {primary!r} does not end in {want}")

    expected_parts = {"legend": 2, "v-union": 4}
    seen_multi: dict[str, int] = {}
    for idx, group in enumerate(cfg.get("multiCard") or ()):
        mtype = group.get("type")
        parts = group.get("parts") or []
        want = expected_parts.get(mtype)
        if want is None:
            errors.append(f"{mech_path}: multiCard[{idx}] has unknown type {mtype!r}")
            continue
        if len(parts) != want:
            errors.append(f"{mech_path}: multiCard[{idx}] ({mtype}) has {len(parts)} parts, expected {want}")
        sets_in_group: set[str] = set()
        for ck in parts:
            oid = key_to_oracle.get(ck)
            if oid is None:
                errors.append(f"{mech_path}: multiCard[{idx}] names missing card {ck}")
                continue
            sets_in_group.add(key_to_set[ck])
            if ck in seen_multi:
                errors.append(f"{mech_path}: multiCard[{idx}] repeats card {ck} already in multiCard[{seen_multi[ck]}]")
            else:
                seen_multi[ck] = idx
            mechs, _ = by_oracle[oid]
            if mtype not in mechs:
                errors.append(f"{mech_path}: multiCard[{idx}] member {ck} does not carry mechanic {mtype!r}")
        if len(sets_in_group) > 1:
            errors.append(f"{mech_path}: multiCard[{idx}] spans multiple sets {sorted(sets_in_group)}")

    # Every LEGEND or V-UNION card must either belong to a multiCard group or be explicitly waived in incompleteMultiCard.
    incomplete_multi: set[str] = set()
    for ck in cfg.get("incompleteMultiCard") or ():
        oid = key_to_oracle.get(ck)
        if oid is None:
            errors.append(f"{mech_path}: incompleteMultiCard names missing card {ck}")
            continue
        if ck in seen_multi:
            errors.append(f"{mech_path}: incompleteMultiCard lists {ck} which is already in multiCard[{seen_multi[ck]}]")
            continue
        mechs, _ = by_oracle[oid]
        if "legend" not in mechs and "v-union" not in mechs:
            errors.append(f"{mech_path}: incompleteMultiCard entry {ck} does not carry 'legend' or 'v-union'")
            continue
        incomplete_multi.add(ck)

    for ck, oid in sorted(key_to_oracle.items()):
        mechs, _ = by_oracle[oid]
        if ("legend" in mechs or "v-union" in mechs) and ck not in seen_multi and ck not in incomplete_multi:
            errors.append(f"{mech_path}: {ck} carries legend/v-union but is in neither multiCard nor incompleteMultiCard")

    # Ensure every curated upstream fix in tools/tcgdex.py still targets an existing card.
    if path is None:
        for ck in sorted(tcgdex.CARD_FIXES):
            if ck not in key_to_oracle:
                errors.append(f"tools/tcgdex.py: CARD_FIXES names missing card {ck}")

    # Cross-check mappings/formats.json aceSpecCards are all tagged ace-spec.
    fmt_path = MAPPINGS / "formats.json" if formats_path is None else formats_path
    if fmt_path.exists():
        fmt_cfg = read_json(fmt_path)
        for ck in sorted(fmt_cfg.get("aceSpecCards") or ()):
            oid = key_to_oracle.get(ck)
            if oid is not None and "ace-spec" not in by_oracle[oid][0]:
                errors.append(f"{mech_path}: formats.json aceSpecCards entry {ck} is not tagged 'ace-spec'")

    return errors
