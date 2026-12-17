"""TCGdex's cards-database, as tools/dump_tcgdex.ts dumps it, and the rules that turn it into sets, cards and
printings.

The rules are AutoMana's (core/repositories/app_integration/tcgdex/tcgdex_build.py), which ported them from the
pokemon_exploration prototype that proved them on all of TCGdex:
- A **card** is one TCGdex card id in one tree (`international/sv08-001`).
- An **oracle** is the gameplay card that all its reprints share. It is grouped by a fingerprint of its English rules
  text, or, for a card with no English text, linked to the one English card with the same language-free
  fingerprint.
- A **printing** is a card in one language and one version. The version is the promo types its variants carry
  (a stamp, a foil pattern, an edition) and whether it is oversized. Each printing lists its finishes (nonfoil,
  holo, reverse-holo) and the TCGdex variant of each.

These functions take and give plain dicts, with no I/O but `load_dump`.
"""
from __future__ import annotations

import csv
import difflib
import functools
import hashlib
import json
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from pkmjson import MAPPINGS, POCKET_SERIE, ROOT, normalize_language

DUMP = ROOT / ".cache" / "tcgdex"
FOLDERS = {"data": "international", "data-asia": "asia"}
# TCGplayer sells English singles for the international tree and Japanese ones for the Asian tree. A TCGplayer id
# goes only on the printing in that language.
HOME_LANGUAGE = {"international": "en", "asia": "ja"}
# Three finishes, Scryfall style. Metal and lenticular cards take the closest finish, plus a card-stock promo type.
FINISH = {"normal": "nonfoil", "holo": "holo", "reverse": "reverse-holo", "metal": "holo", "lenticular": "nonfoil"}
FINISHES = ("nonfoil", "holo", "reverse-holo")
FINISH_TO_TCGDEX = {"nonfoil": "normal", "holo": "holo", "reverse-holo": "reverse"}
GENERATED = "generated"
# The rules fields that define a gameplay card. Everything else (set, number, rarity, artist, flavour text,
# regulation mark, variants) can change between reprints of one card.
GAMEPLAY_FIELDS = ["category", "hp", "types", "stage", "suffix", "retreat", "trainerType", "energyType",
                   "weaknesses", "resistances", "dexId"]
TEXT_FIELDS = ["name", "effect", "evolveFrom"]
# Fields data-asia sometimes leaves empty (the Japanese Base Set has no weaknesses).
OPTIONAL_NEUTRAL_FIELDS = ["weaknesses", "resistances", "retreat"]


def region_of(folder: str) -> str:
    return FOLDERS[folder]


def load_dump(path: Path = DUMP) -> tuple[list[dict], list[dict], list[dict]]:
    """(series, sets, cards) as dump_tcgdex.ts wrote them."""
    def rows(name: str) -> list[dict]:
        with (path / f"{name}.jsonl").open(encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]
    return rows("series"), rows("sets"), rows("cards")


def load_translations(path: Path = DUMP, extra_path: Path | None = MAPPINGS / "translations.json") -> dict:
    """TCGdex's meta/translations supplemented with ``extra_path``: ``{language: {enum: {English key: translation}}}``.
    TCGdex's own entries win whenever both define the same ``(language, enum, key)``."""
    raw = json.loads((path / "translations.json").read_text(encoding="utf-8"))
    extra = json.loads(extra_path.read_text(encoding="utf-8")) if extra_path and extra_path.exists() else {}
    merged: dict[str, dict[str, dict[str, str]]] = {}
    for source in (extra, raw):
        for lang, sections in source.items():
            target = merged.setdefault(normalize_language(lang), {})
            for section, entries in sections.items():
                target.setdefault(section, {}).update(entries)
    return {lang: merged[lang] for lang in sorted(merged)}


def dump_commit(path: Path = DUMP) -> str | None:
    commit = path / "commit.txt"
    return commit.read_text(encoding="utf-8").strip() if commit.exists() else None


# --- oracles ----------------------------------------------------------------------------------------------------


def text(value, lang: str):
    """A translatable field is a {lang: text} dict."""
    return value.get(lang) if isinstance(value, dict) else value


def norm(v):
    if isinstance(v, str):
        return re.sub(r"\s+", " ", v.replace("×", "x").replace("’", "'")).strip().lower()
    if isinstance(v, int) and not isinstance(v, bool):
        return str(v)   # damage is 40 in some files and "40" in others
    if isinstance(v, list):
        return [norm(x) for x in v]
    if isinstance(v, dict):
        return {k: norm(x) for k, x in sorted(v.items())}
    return v


def sha1(payload) -> str:
    return hashlib.sha1(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def gameplay_fields(card: dict, fields: list[str]) -> dict:
    """Normalised rules fields. A weakness printed without a multiplier means x2 (the EX-era convention)."""
    payload = {f: norm(card.get(f)) for f in fields}
    if payload.get("weaknesses"):
        payload["weaknesses"] = [dict(w, value=w.get("value") or "x2") for w in payload["weaknesses"]]
    return payload


def _clean(value):
    """NFKC strings (fullwidth digits and signs become ASCII, U+2212 becomes "-") and empty lists become None,
    recursively. data-asia writes ``resistances: []`` where English omits the field."""
    if isinstance(value, str):
        # NFKC turns a subscript minus into U+2212 and leaves U+2212 alone.
        return unicodedata.normalize("NFKC", value).replace("\u2212", "-")
    if isinstance(value, list):
        return [_clean(x) for x in value] or None
    if isinstance(value, dict):
        return {k: _clean(x) for k, x in value.items()}
    return value


def _neutral_fields(card: dict, fields: list[str]) -> dict:
    """``gameplay_fields`` of a cleaned copy of the card: empty lists become None, fullwidth signs become ASCII,
    and valueless resistances (upstream TCGdex junk like ``[{"type": "Colorless"}]``) are ignored."""
    payload = gameplay_fields({f: _clean(card.get(f)) for f in fields}, fields)
    if payload.get("resistances"):
        payload["resistances"] = [r for r in payload["resistances"] if r.get("value")] or None
    return payload


def _optional_values(card: dict) -> dict:
    """The optional neutral fields in the cleaned, normalised form ``neutral_fingerprint`` hashes."""
    return _neutral_fields(card, OPTIONAL_NEUTRAL_FIELDS)


def _conflicts(one: dict, other: dict) -> bool:
    """True when both sides specify an optional neutral field and their values differ.

    When a card specifies ``weaknesses``, an empty/omitted ``resistances`` means "explicitly no resistance" rather
    than "unknown" (unlike legacy sets that omit both weaknesses and resistances), so it conflicts with a card that
    does have a resistance."""
    for f in OPTIONAL_NEUTRAL_FIELDS:
        a, b = one[f], other[f]
        if f == "resistances":
            if a in (None, "") and one["weaknesses"] not in (None, ""):
                a = []
            if b in (None, "") and other["weaknesses"] not in (None, ""):
                b = []
        if a not in (None, "") and b not in (None, "") and a != b:
            return True
    return False


# Card language -> PokéAPI species-name lookup language(s) in mappings/species_names.csv.
# Indonesian cards print English species names; zh-cn / zh-tw entries in TCGdex occasionally cross scripts.
SPECIES_LOOKUP_LANGS: dict[str, tuple[str, ...]] = {
    "ja": ("ja",),
    "zh-tw": ("zh-tw", "zh-cn"),
    "zh-cn": ("zh-cn", "zh-tw"),
    "ko": ("ko",),
    "en": ("en",),
    "id": ("en",),
    "fr": ("fr",),
    "de": ("de",),
    "es": ("es",),
    "es-mx": ("es",),
    "it": ("it",),
}

_OWNER_TAG = re.compile(r"<[^>]+>")
_SPECIES_SUFFIX = re.compile(r"(v-union|vmax|vstar|lv\.x|break|ex|gx|v|☆|◇|δ|★)$", re.IGNORECASE)
_SPECIES_PREFIX = re.compile(
    r"^(メガ|超級|超级|ガラル|アローラ|ヒスイ|パルデア|かがやく|ひかる|ブラック|ホワイト|名探偵|"
    r"伽勒爾|阿羅拉|洗翠|帕底亞|光輝|閃亮|一擊|連擊|白馬|黑馬|衝浪|飛翔|闇黑|純白|加熱|清洗|結冰|旋轉|切割|名偵探|"
    r"伽勒尔|阿罗拉|洗翠|帕底亚|光辉|闪亮|一击|连击|白马|黑马|冲浪|飞翔|暗黑|纯白|名侦探|"
    r"메가|가라르|알로라|히스이|팔데아|찬란한|"
    r"mega|alolan|galarian|hisuian|paldean|radiant|shining|dark|light|surfing|flying|detective|"
    r"bloodmoon|black|white|heat|wash|frost|fan|mow|singlestrike|rapidstrike|icerider|shadowrider|"
    r".{1,6}の|.{1,6}的|.{1,20}'s)",
    re.IGNORECASE,
)
_FORM_SUFFIX = re.compile(
    r"(アカツキ|みどりのめん|かまどのめん|いどのめん|いしずえのめん|"
    r"赫月|碧草面具|火灶面具|水井面具|礎石面具|础石面具|"
    r"topengteal|topengtungku|topengsumur|topengfondasi|bulanmerah|panas|pemotong|kipas|"
    r"wujudmatahari|wujudhujan|wujudsalju|hitam|putih)$",
    re.IGNORECASE,
)


def normalize_species_name(name: str) -> str:
    """Normalise a species or card name for PokéAPI lookup: NFKC, no spaces/zero-width chars, ASCII apostrophe."""
    cleaned = unicodedata.normalize("NFKC", name)
    return re.sub(r"[\s\u200b-\u200d\ufeff]+", "", cleaned).replace("’", "'").casefold()


@functools.lru_cache(maxsize=4)
def load_species_names(path: Path = MAPPINGS / "species_names.csv") -> Mapping[str, Mapping[str, int]]:
    """Read-only ``{lang: {normalised species name: dex_id}}`` from mappings/species_names.csv."""
    index: dict[str, dict[str, int]] = defaultdict(dict)
    with path.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            lang, key, dex_id = row["lang"], normalize_species_name(row["name"]), int(row["dex_id"])
            if (existing := index[lang].get(key)) is not None and existing != dex_id:
                raise ValueError(f"{path}: {lang} name {row['name']!r} collides on dex_id {existing} and {dex_id}")
            index[lang][key] = dex_id
    return MappingProxyType({lang: MappingProxyType(names) for lang, names in index.items()})


def _lookup_species_name(
    lang: str,
    raw: str,
    lookup: Mapping[str, Mapping[str, int]],
    extra_species: Mapping[str, Mapping[str, int]] | None = None,
) -> int | None:
    """Resolve one localised card name to a Pokédex number via PokéAPI names or ``extra_species``."""
    if not raw:
        return None
    n = normalize_species_name(raw)
    s0 = _OWNER_TAG.sub("", n)
    p0 = _SPECIES_PREFIX.sub("", s0)
    s1 = _SPECIES_SUFFIX.sub("", s0)
    s2 = _FORM_SUFFIX.sub("", s1)
    s3 = _SPECIES_PREFIX.sub("", s2)
    for cand in (n, s0, p0, s1, s2, s3):
        if not cand:
            continue
        if lang in SPECIES_LOOKUP_LANGS:
            hit = next((lookup[lk][cand] for lk in SPECIES_LOOKUP_LANGS[lang]
                        if lk in lookup and cand in lookup[lk]), None)
            if hit is not None:
                return hit
        elif extra_species and lang in extra_species and cand in extra_species[lang]:
            return extra_species[lang][cand]
    return None


def guess_dex(card: dict, species_names: Mapping[str, Mapping[str, int]] | None = None) -> list[int] | None:
    """Infer a single Pokédex number from a Pokémon card's localised name(s) when TCGdex omits ``dexId``.

    Used only inside ``neutral_fingerprint`` (never written onto the card). Returns ``[dex_id]`` iff every matching
    language agrees on one species; returns ``None`` on Trainers/Energies, multi-species cards, or language conflicts.
    """
    if card.get("category") != "Pokemon":
        return None
    names = card.get("name")
    if not isinstance(names, dict):
        return None
    lookup = load_species_names() if species_names is None else species_names
    found: set[int] = set()
    for lang, raw in names.items():
        if lang not in SPECIES_LOOKUP_LANGS:
            continue
        if (hit := _lookup_species_name(lang, raw, lookup)) is not None:
            found.add(hit)
    return [next(iter(found))] if len(found) == 1 else None


def _item_payload(card: dict, lang: str) -> dict | None:
    """Normalised held-item name and effect in ``lang``, falling back to the first available language when TCGdex
    omits ``lang`` (e.g. DP3/DP5 held items populated only in fr/de)."""
    item = card.get("item")
    if not isinstance(item, dict):
        return None

    def pick(field: str):
        value = item.get(field)
        if not isinstance(value, dict):
            return value
        if value.get(lang) not in (None, ""):
            return value[lang]
        return next((value[k] for k in sorted(value) if value[k] not in (None, "")), None)

    payload = norm({"name": pick("name"), "effect": pick("effect")})
    return payload if any(v not in (None, "") for v in payload.values()) else None


def game(card: dict) -> str:
    return "pocket" if card["serie"] == POCKET_SERIE else "tcg"


def fingerprint(card: dict, lang: str) -> str:
    """Gameplay identity, from the rules text in one language."""
    payload = gameplay_fields(card, GAMEPLAY_FIELDS)
    payload.update({f: norm(text(card.get(f), lang)) for f in TEXT_FIELDS})
    payload["attacks"] = [norm({"cost": a.get("cost"), "damage": a.get("damage"),
                                "name": text(a.get("name"), lang), "effect": text(a.get("effect"), lang)})
                          for a in card.get("attacks") or []]
    payload["abilities"] = [norm({"type": a.get("type"), "name": text(a.get("name"), lang),
                                  "effect": text(a.get("effect"), lang)}) for a in card.get("abilities") or []]
    if item := _item_payload(card, lang):
        payload["item"] = item
    payload.update(game=game(card), lang=lang)
    return sha1(payload)


def _sorted_cost(cost):
    cleaned = norm(_clean(cost))
    return sorted(cleaned) if isinstance(cleaned, list) else cleaned


def neutral_fingerprint(card: dict, core: bool = False,
                        species_names: Mapping[str, Mapping[str, int]] | None = None) -> str | None:
    """A language-free identity (numbers, types, costs, game) to link cards with no English text. With core, the
    fields data-asia often leaves empty are ignored. None for anything but a Pokémon with a Pokédex number (or a
    species name that ``guess_dex`` resolves unambiguously).

    Computed on a cleaned copy of the card (``_clean``) with sorted attack costs so empty lists, fullwidth signs, and
    attack-cost order differences match across trees without disturbing the exact ``fingerprint``.
    """
    if card["category"] != "Pokemon":
        return None
    dex = card.get("dexId") or guess_dex(card, species_names)
    if not dex:
        return None
    card_for_fp = card if card.get("dexId") else {**card, "dexId": dex}
    fields = [f for f in GAMEPLAY_FIELDS if not (core and f in OPTIONAL_NEUTRAL_FIELDS)]
    payload = _neutral_fields(card_for_fp, fields)
    payload["attacks"] = [{"cost": _sorted_cost(a.get("cost")), "damage": norm(_clean(a.get("damage")))}
                          for a in card.get("attacks") or []]
    payload["n_abilities"] = len(card.get("abilities") or [])
    payload["has_item"] = bool(_item_payload(card, "en"))
    payload["game"] = game(card)
    return sha1(payload)


def canonical_language(languages: Iterable[str]) -> str:
    languages = list(languages)
    return "en" if "en" in languages else sorted(languages)[0]


VALID_TRAINER_TYPES = frozenset({
    "Item", "Rocket's Secret Machine", "Stadium", "Supporter", "Technical Machine", "Tool",
})
BASIC_ENERGY_NAMES = frozenset({
    "grass energy", "fire energy", "water energy", "lightning energy", "psychic energy",
    "fighting energy", "darkness energy", "metal energy", "fairy energy",
})
_MISSING_EFFECT_TOKENS = frozenset({"$$$card.rules.missing.token$$$"})
_COPYRIGHT_FOOTER_MARKERS = ("&copy;", "無断転載はお断りします")


@dataclass(frozen=True)
class OracleOverrides:
    """Read-only curated oracle overrides for Trainer/Energy grouping (mappings/oracle_splits.json)."""
    splits: Mapping[str, str]
    trainer_type_fixes: Mapping[str, str]
    en_name_overrides: Mapping[str, str] = MappingProxyType({})


EMPTY_ORACLE_OVERRIDES = OracleOverrides(MappingProxyType({}), MappingProxyType({}), MappingProxyType({}))


@functools.lru_cache(maxsize=4)
def load_oracle_splits(path: Path = MAPPINGS / "oracle_splits.json") -> OracleOverrides:
    """Load and validate ``mappings/oracle_splits.json`` as a read-only ``OracleOverrides``."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: expected a JSON object")
    unknown = set(raw) - {"splits", "trainerTypeFixes", "enNameOverrides"}
    if unknown:
        raise ValueError(f"{path}: unexpected top-level keys {sorted(unknown)}")
    raw_splits = raw.get("splits", {})
    if not isinstance(raw_splits, dict):
        raise ValueError(f"{path}: 'splits' must be a JSON object")
    splits: dict[str, str] = {}
    for group, entry in raw_splits.items():
        cards = entry.get("cards") if isinstance(entry, dict) else None
        if not isinstance(cards, list) or not cards or not all(isinstance(c, str) and "/" in c for c in cards):
            raise ValueError(f"{path}: split {group!r} must have a non-empty list of '<region>/<card id>' strings")
        for card_key in cards:
            if card_key in splits:
                raise ValueError(f"{path}: card {card_key!r} listed in both {splits[card_key]!r} and {group!r}")
            splits[card_key] = group
    raw_fixes = raw.get("trainerTypeFixes", {})
    if not isinstance(raw_fixes, dict):
        raise ValueError(f"{path}: 'trainerTypeFixes' must be a JSON object")
    fixes: dict[str, str] = {}
    for card_key, trainer_type in raw_fixes.items():
        if not isinstance(card_key, str) or "/" not in card_key:
            raise ValueError(f"{path}: invalid trainerTypeFixes key {card_key!r}")
        if trainer_type not in VALID_TRAINER_TYPES:
            raise ValueError(f"{path}: invalid trainerType {trainer_type!r} for {card_key!r}")
        fixes[card_key] = trainer_type
    raw_name_overrides = raw.get("enNameOverrides", {})
    if not isinstance(raw_name_overrides, dict):
        raise ValueError(f"{path}: 'enNameOverrides' must be a JSON object")
    name_overrides: dict[str, str] = {}
    for card_key, en_name in raw_name_overrides.items():
        if not isinstance(card_key, str) or "/" not in card_key:
            raise ValueError(f"{path}: invalid enNameOverrides key {card_key!r}")
        if not isinstance(en_name, str) or not en_name.strip():
            raise ValueError(f"{path}: invalid enNameOverrides value {en_name!r} for {card_key!r}")
        name_overrides[card_key] = en_name
    return OracleOverrides(MappingProxyType(splits), MappingProxyType(fixes), MappingProxyType(name_overrides))


def _card_key(card: dict) -> str:
    return f"{card['region']}/{card['id']}"


def _is_missing_effect(eff) -> bool:
    if not isinstance(eff, str) or not eff or eff in _MISSING_EFFECT_TOKENS:
        return True
    return any(marker in eff for marker in _COPYRIGHT_FOOTER_MARKERS)


def _energy_kind(card: dict, lang: str, forced_kind: str | None = None) -> str | None:
    """Distinguish Basic vs Special Energy for oracle grouping.

    TCGdex leaves ``energyType`` missing on Trainer Kits and recent gold reprints, occasionally tags Special Energies
    as ``Normal`` (e.g. Reversal Energy, Prism Energy) and Asian Basic Energies as ``Special``, and scrapes Japanese
    website copyright footers into some Basic Energy ``effect`` fields. When ``forced_kind`` is known (e.g. from an
    explicit Asian Basic Energy name), it takes precedence; otherwise any real rules effect marks a Special Energy.
    """
    if forced_kind is not None:
        return forced_kind
    eff = norm(text(card.get("effect"), lang))
    if not _is_missing_effect(eff):
        return "special"
    et = norm(card.get("energyType"))
    if et == "special":
        return "special"
    if et == "normal":
        return "basic"
    return None


def _canonical_te_name(category: str, raw_name: str, energy_kind: str | None = None) -> str:
    """Canonical English Trainer/Energy name for oracle grouping.

    Folds SV-era ``Basic <Type> Energy`` into ``<Type> Energy`` (for non-Special energies) and collapses character
    subtitles on ``Professor's Research (...)`` and ``Boss's Orders (...)``, which are one gameplay card under the
    official Pokémon TCG rules.
    """
    n = norm(_clean(raw_name))
    if category == "Energy" and energy_kind != "special" and n.startswith("basic ") and n[6:] in BASIC_ENERGY_NAMES:
        return n[6:]
    if category == "Trainer":
        if n.startswith("professor's research ("):
            return "professor's research"
        if n.startswith("boss's orders ("):
            return "boss's orders"
    return n


@functools.lru_cache(maxsize=4)
def load_trainer_energy_names(
    path: Path = MAPPINGS / "trainer_energy_names.csv",
) -> Mapping[str, Mapping[tuple[str, str], str]]:
    """Read-only ``{category: {(lang, normalised name): normalised en_name}}`` from mappings/trainer_energy_names.csv.

    Preserves the ``basic <type> energy`` prefix on Basic Energy rows so ``guess_en_te_name`` can tell an Asian
    Basic Energy apart from a Special Darkness/Metal Energy even when TCGdex mislabels ``energyType``.
    """
    required = {"category", "lang", "name", "en_name"}
    index: dict[str, dict[tuple[str, str], str]] = {"Trainer": {}, "Energy": {}}
    with path.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        if not required.issubset(set(reader.fieldnames or ())):
            raise ValueError(f"{path}: missing required columns {sorted(required - set(reader.fieldnames or ()))}")
        for row in reader:
            cat = row["category"]
            if cat not in index:
                raise ValueError(f"{path}: invalid category {cat!r}")
            lang = (row["lang"] or "").strip()
            name_key = norm(_clean(row["name"] or ""))
            en_name = norm(_clean(row["en_name"] or ""))
            if not lang or not name_key or not en_name:
                raise ValueError(f"{path}: empty field in row {row!r}")
            pair = (lang, name_key)
            if (existing := index[cat].get(pair)) is not None and existing != en_name:
                raise ValueError(f"{path}: {cat} {pair!r} collides on {existing!r} and {en_name!r}")
            index[cat][pair] = en_name
    return MappingProxyType({cat: MappingProxyType(entries) for cat, entries in index.items()})


def guess_en_te_name(
    card: dict,
    te_names: Mapping[str, Mapping[tuple[str, str], str]] | None = None,
    overrides: OracleOverrides | None = None,
) -> tuple[str, str | None] | None:
    """Resolve a non-English Trainer/Energy card's canonical English name and optional forced energy kind.

    Returns ``(canonical_en_name, forced_energy_kind)`` iff either an explicit ``enNameOverrides`` entry exists or
    every non-empty language name on the card resolves in ``trainer_energy_names`` and agrees on one canonical English
    card; returns ``None`` on Pokémon, unmapped cards, or upstream multi-language card corruptions whose languages name
    different cards (including a Trainer/Energy fused with a Pokémon in another language).
    """
    cat = card.get("category")
    if cat not in ("Trainer", "Energy"):
        return None
    eff_overrides = overrides or EMPTY_ORACLE_OVERRIDES
    if override := eff_overrides.en_name_overrides.get(_card_key(card)):
        raw_en = norm(_clean(override))
        forced = "basic" if (cat == "Energy" and raw_en.startswith("basic ") and raw_en[6:] in BASIC_ENERGY_NAMES) else None
        return _canonical_te_name(cat, raw_en, forced), forced
    names = card.get("name")
    if not isinstance(names, dict):
        return None
    lookup = (load_trainer_energy_names() if te_names is None else te_names).get(cat, {})
    found: set[tuple[str, str | None]] = set()
    for lang, raw in names.items():
        if not raw:
            continue
        hit = lookup.get((lang, norm(_clean(raw))))
        if hit is None:
            return None
        forced = "basic" if (cat == "Energy" and hit.startswith("basic ") and hit[6:] in BASIC_ENERGY_NAMES) else None
        found.add((_canonical_te_name(cat, hit, forced), forced))
    return next(iter(found)) if len(found) == 1 else None


def _trainer_type(card: dict, overrides: OracleOverrides) -> str | None:
    fixed = overrides.trainer_type_fixes.get(_card_key(card))
    return norm(fixed if fixed is not None else card.get("trainerType"))


def _reprint_key(card: dict, lang: str, overrides: OracleOverrides | None = None) -> str:
    """What two reprints of one card always share, in one language: the game, the kind of card, its name, and for a
    Pokémon its stage, HP and the names, costs and damage of its attacks and the names of its abilities. Wording,
    and the fields TCGdex often leaves empty, are left out.

    English Trainers and Energies use canonical names (folding ``Basic <Type> Energy`` and ``Professor's Research`` /
    ``Boss's Orders`` subtitles), omit ``trainerType`` and ``energyType`` from the bucket key (checked instead in
    ``_fields_compatible``), and separate non-errata'd distinct cards via ``overrides.splits``.
    """
    raw_name = text(card.get("name"), lang) or ""
    if lang == "en" and card["category"] in ("Trainer", "Energy"):
        ek = _energy_kind(card, "en") if card["category"] == "Energy" else None
        payload = {"game": game(card), "category": card["category"], "name": _canonical_te_name(card["category"], raw_name, ek)}
        if overrides and (split := overrides.splits.get(_card_key(card))):
            payload["split"] = split
    else:
        payload = {"game": game(card), "category": card["category"], "name": norm(raw_name)}
        payload["trainerType"] = norm(card.get("trainerType"))
        payload["energyType"] = norm(card.get("energyType"))
    if item := _item_payload(card, lang):
        payload["item"] = item["name"]
    if card["category"] == "Pokemon":
        payload.update(stage=norm(card.get("stage")), hp=norm(_clean(card.get("hp"))), suffix=norm(card.get("suffix")),
                       attacks=[norm({"cost": _clean(a.get("cost")), "damage": _clean(a.get("damage")),
                                      "name": text(a.get("name"), lang)}) for a in card.get("attacks") or []],
                       abilities=[norm({"type": a.get("type"), "name": text(a.get("name"), lang)})
                                  for a in card.get("abilities") or []])
    return sha1(payload)


SIMILAR = 0.85


# Wording the game changed between eras without changing a card: an older reprint says the one, a newer the other.
REWORDINGS = (("the defending pokémon", "your opponent's active pokémon"),
              ("defending pokémon", "your opponent's active pokémon"),
              ("poké-power", "ability"), ("poké-body", "ability"), ("pokémon power", "ability"))


def _words(value) -> str:
    if not (isinstance(value, str) or value is None):
        return json.dumps(norm(value))
    value = norm(value) or ""
    for old, new in REWORDINGS:
        value = value.replace(old, new)
    return re.sub(r"[^\w ]+", "", value)


def _similar(a, b) -> bool:
    """Two texts say the same thing: equal once punctuation is gone, or close enough to be a rewording.

    Symmetric in (a, b): ``difflib.SequenceMatcher.ratio()`` can differ slightly by argument order."""
    a, b = _words(a), _words(b)
    if a == b:
        return True
    return max(difflib.SequenceMatcher(None, a, b, autojunk=False).ratio(),
               difflib.SequenceMatcher(None, b, a, autojunk=False).ratio()) >= SIMILAR


def _fields_compatible(one: dict, other: dict, lang: str, overrides: OracleOverrides | None = None) -> bool:
    """Two cards agree on every non-empty structured gameplay field and held item."""
    one_fields, other_fields = _neutral_fields(one, GAMEPLAY_FIELDS), _neutral_fields(other, GAMEPLAY_FIELDS)
    eff_overrides = overrides or EMPTY_ORACLE_OVERRIDES
    en_te = lang == "en" and one.get("category") == other.get("category")
    for f in GAMEPLAY_FIELDS:
        if en_te and f == "energyType" and one.get("category") == "Energy":
            a, b = _energy_kind(one, lang), _energy_kind(other, lang)
        elif en_te and f == "trainerType" and one.get("category") == "Trainer":
            a, b = _trainer_type(one, eff_overrides), _trainer_type(other, eff_overrides)
        else:
            a, b = one_fields[f], other_fields[f]
        if a not in (None, "") and b not in (None, "") and a != b:
            return False
    item_a, item_b = _item_payload(one, lang), _item_payload(other, lang)
    if bool(item_a) != bool(item_b):
        return False
    return not (item_a and item_b and item_a.get("name") != item_b.get("name"))


def _te_link_compatible(
    non_en: dict,
    en_card: dict,
    overrides: OracleOverrides,
    forced_energy_kind: str | None = None,
) -> bool:
    """A non-English Trainer/Energy agrees with an English Trainer/Energy on every non-empty structured field."""
    non_en_lang = canonical_language(non_en["languages"])
    one_fields = _neutral_fields(non_en, GAMEPLAY_FIELDS)
    other_fields = _neutral_fields(en_card, GAMEPLAY_FIELDS)
    cat = non_en.get("category")
    if cat != en_card.get("category"):
        return False
    for f in GAMEPLAY_FIELDS:
        if f == "energyType" and cat == "Energy":
            a = _energy_kind(non_en, non_en_lang, forced_energy_kind)
            b = _energy_kind(en_card, "en")
        elif f == "trainerType" and cat == "Trainer":
            a = _trainer_type(non_en, overrides)
            b = _trainer_type(en_card, overrides)
        else:
            a, b = one_fields[f], other_fields[f]
        if a not in (None, "") and b not in (None, "") and a != b:
            return False
    return bool(_item_payload(non_en, non_en_lang)) == bool(_item_payload(en_card, "en"))


def _compatible(one: dict, other: dict, lang: str, overrides: OracleOverrides | None = None) -> bool:
    """Two cards with one reprint key are reprints of one card: every rules field either side leaves empty is no
    difference, and (for Pokémon and non-English cards) every text says the same thing.

    English Trainers and Energies in the same ``_reprint_key`` bucket (same game, category, name, and
    ``oracle_splits`` group) with compatible structured fields (``trainerType``, Basic vs Special ``_energy_kind``,
    ``hp``) merge across era wording updates and official Play! Pokémon errata.
    """
    if not _fields_compatible(one, other, lang, overrides):
        return False
    if lang == "en" and one.get("category") in ("Trainer", "Energy"):
        return True
    item_a, item_b = _item_payload(one, lang), _item_payload(other, lang)
    pairs = [(text(one.get(f), lang), text(other.get(f), lang)) for f in ("effect", "evolveFrom")]
    if item_a and item_b:
        pairs.append((item_a.get("effect"), item_b.get("effect")))
    pairs += [(text(x.get("effect"), lang), text(y.get("effect"), lang))
              for key in ("attacks", "abilities")
              for x, y in zip(one.get(key) or [], other.get(key) or [], strict=False)]
    return all(a in (None, "") or b in (None, "") or _similar(a, b) for a, b in pairs)


def _merge_reprints(cards: list[dict], keys: dict[tuple[str, str], str], lang: str,
                    overrides: OracleOverrides | None = None) -> int:
    """Join the fingerprints of reprints of one card that differ only in wording or in a field TCGdex left empty:
    every card of a joined group takes the group's smallest fingerprint. Structured gameplay fields are checked
    across all members of both components so a card with an empty field cannot transitively bridge two incompatible
    cards, and an ambiguous bridge fitting two mutually conflicting components stays unmerged regardless of hash
    order. Gradual multi-era wording chains still join pairwise. Returns the number of fingerprints joined away."""
    parent: dict[str, str] = {}
    members: dict[str, dict[str, dict]] = {}
    for c in cards:
        fp = keys[c["region"], c["id"]]
        members.setdefault(fp, {}).setdefault(fp, c)

    def find(fp: str) -> str:
        while parent.get(fp, fp) != fp:
            fp = parent[fp]
        return fp

    def fields_ok(r1: str, r2: str) -> bool:
        return all(_fields_compatible(x, y, lang, overrides)
                   for x in members[r1].values() for y in members[r2].values())

    def pair_ok(r1: str, r2: str) -> bool:
        return fields_ok(r1, r2) and any(_compatible(x, y, lang, overrides)
                                         for x in members[r1].values() for y in members[r2].values())

    buckets: dict[str, list[dict]] = defaultdict(list)
    for c in cards:
        buckets[_reprint_key(c, lang, overrides)].append(c)
    joined = 0
    for bucket in buckets.values():
        group = sorted({keys[c["region"], c["id"]] for c in bucket})
        for i, fp in enumerate(group):
            for other_fp in group[:i]:
                a, b = find(fp), find(other_fp)
                if a == b or not pair_ok(a, b):
                    continue
                bucket_roots = {find(f) for f in group} - {a, b}
                if any((pair_ok(a, c) and not fields_ok(b, c)) or (pair_ok(b, c) and not fields_ok(a, c))
                       for c in bucket_roots):
                    continue
                keep, drop = min(a, b), max(a, b)
                parent[drop] = keep
                members[keep].update(members.pop(drop))
                joined += 1
    for c in cards:
        keys[c["region"], c["id"]] = find(keys[c["region"], c["id"]])
    return joined


def group_cards(cards: list[dict],
                species_names: Mapping[str, Mapping[str, int]] | None = None,
                oracle_splits: OracleOverrides | None = None,
                trainer_energy_names: Mapping[str, Mapping[tuple[str, str], str]] | None = None,
                ) -> tuple[dict[tuple[str, str], str], Counter]:
    """{(region, card id): oracle fingerprint} for every card, and how each was grouped. An oracle is one gameplay
    card, whatever its reprints: MTG's oracle id.

    1. A card with English text: the fingerprint of its English rules text.
    2. Reprints of one card whose fingerprints differ only in wording (a full stop, a reworded Pokémon Power) or in a
       field TCGdex left empty on one of them are joined (_merge_reprints). English Trainers and Energies join by
       canonical name, Basic/Special energy kind, structured gameplay fields, and curated non-errata exceptions in
       ``mappings/oracle_splits.json``. Different cards of one name (two Pikachu with other attacks, Alph Lithograph
       ONE–FOUR) and a TCG Pocket card and its paper namesake stay apart.
    3. Any other card (Asia-only, French-only...):
       - Pokémon: the one English oracle of the same game matching its language-free fingerprint (using ``guess_dex``
         from mappings/species_names.csv when TCGdex omits ``dexId``, full or core without optional-field conflicts;
         when multiple English oracles fit and every candidate has a known illustrator, a unique matching illustrator
         breaks the tie; otherwise ambiguous).
       - Trainers and Energies: the one compatible English oracle of the same game, category, canonical English name
         (via ``mappings/trainer_energy_names.csv`` and ``enNameOverrides``) and ``oracle_splits`` group.
       - Anything still unmatched or ambiguous takes the fingerprint in its own canonical language, joined like 2.
    """
    keys: dict[tuple[str, str], str] = {}
    stats: Counter = Counter()
    species = load_species_names() if species_names is None else species_names
    overrides = load_oracle_splits() if oracle_splits is None else oracle_splits
    te_names = load_trainer_energy_names() if trainer_energy_names is None else trainer_energy_names
    english = [c for c in cards if canonical_language(c["languages"]) == "en"]
    for c in english:
        keys[c["region"], c["id"]] = fingerprint(c, "en")
    stats["joined reprints"] += _merge_reprints(english, keys, "en", overrides)
    full: dict[str, set[str]] = defaultdict(set)
    core: dict[str, dict[str, dict]] = defaultdict(dict)
    illustrators: dict[str, set[str]] = defaultdict(set)
    en_te: dict[tuple[str, str, str, str | None], dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    for c in english:
        fp = keys[c["region"], c["id"]]
        if ill := norm(_clean(c.get("illustrator"))):
            illustrators[fp].add(ill)
        if c["category"] in ("Trainer", "Energy"):
            raw_name = text(c.get("name"), "en") or ""
            ek = _energy_kind(c, "en") if c["category"] == "Energy" else None
            cname = _canonical_te_name(c["category"], raw_name, ek)
            if cname:
                en_te[(game(c), c["category"], cname, overrides.splits.get(_card_key(c)))][fp].append(c)
        if nf := neutral_fingerprint(c, species_names=species):
            full[nf].add(fp)
            by_fp = core[neutral_fingerprint(c, core=True, species_names=species)]
            values = _optional_values(c)
            if fp not in by_fp:
                by_fp[fp] = values
            else:
                by_fp[fp] = {f: v if v is not None else values[f] for f, v in by_fp[fp].items()}
    others: dict[str, list[dict]] = defaultdict(list)
    for c in cards:
        if canonical_language(c["languages"]) == "en":
            continue
        candidates, how = set(), "unmatched"
        if nf := neutral_fingerprint(c, species_names=species):
            full_candidates = full.get(nf, set())
            own = _optional_values(c)
            core_map = core.get(neutral_fingerprint(c, core=True, species_names=species), {})
            core_candidates = {fp for fp, values in core_map.items() if not _conflicts(own, values)}
            if not full_candidates and len(core_candidates) < len(core_map):
                stats["core_conflict"] += 1
            candidates = full_candidates | core_candidates
            how = "linked" if candidates and candidates == full_candidates else "linked_core"
            if (len(candidates) > 1 and (ill := norm(_clean(c.get("illustrator"))))
                    and all(illustrators[fp] for fp in candidates)):
                by_illustrator = {fp for fp in candidates if ill in illustrators[fp]}
                if len(by_illustrator) == 1:
                    candidates, how = by_illustrator, "linked_illustrator"
        elif c["category"] in ("Trainer", "Energy"):
            if guessed := guess_en_te_name(c, te_names, overrides):
                en_name, forced_kind = guessed
                bucket = en_te.get((game(c), c["category"], en_name, overrides.splits.get(_card_key(c))), {})
                candidates = {
                    fp for fp, members in bucket.items()
                    if all(_te_link_compatible(c, en_c, overrides, forced_kind) for en_c in members)
                }
                how = "linked_name"
        if len(candidates) == 1:
            keys[c["region"], c["id"]] = next(iter(candidates))
            stats[how] += 1
        else:
            lang = canonical_language(c["languages"])
            keys[c["region"], c["id"]] = fingerprint(c, lang)
            others[lang].append(c)
            stats["ambiguous" if len(candidates) > 1 else "unmatched"] += 1
    for lang, group in others.items():
        stats["joined reprints"] += _merge_reprints(group, keys, lang)
    return keys, stats


# --- printings --------------------------------------------------------------------------------------------------


def slug(value: str) -> str:
    return re.sub(r"\s+", "-", value.strip().lower())


def load_promo_map(path: Path = MAPPINGS / "promo_types.csv") -> dict[tuple[str, str], tuple[str, str]]:
    """(source, raw TCGdex value) -> (promo type, category), from the curated mappings/promo_types.csv."""
    with path.open(newline="", encoding="utf-8") as fh:
        return {(r["source"], r["value"]): (r["promo_type"], r["category"]) for r in csv.DictReader(fh)}


def load_set_stamps(path: Path = MAPPINGS / "set_stamps.json") -> dict[tuple[str, str], str]:
    """(region, set) -> the promo type every card of the set carries, from the curated mappings/set_stamps.json."""
    return {tuple(key.split("/", 1)): name for key, name in json.loads(path.read_text(encoding="utf-8")).items()}


def load_finishes(path: Path = MAPPINGS / "finishes.json") -> dict[str, tuple[str, ...]]:
    """<region>/<card id> -> canonical tuple of fallback physical finishes from mappings/finishes.json."""
    if not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    cards = raw.get("cards") if isinstance(raw, dict) else None
    if not isinstance(cards, dict):
        return {}
    return {k: tuple(v) for k, v in cards.items() if isinstance(v, list) and v}


def load_images(path: Path = MAPPINGS / "images.json") -> dict[str, tuple[str, ...]]:
    """<region>/<card id> -> tuple of verified live image languages from mappings/images.json."""
    if not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    cards = raw.get("cards") if isinstance(raw, dict) else None
    if not isinstance(cards, dict):
        return {}
    return {k: tuple(v) for k, v in cards.items() if isinstance(v, list) and v}


def load_market_numbers(path: Path = MAPPINGS / "market_numbers.json") -> dict[str, dict[str, dict[str, dict]]]:
    """{<region>/<set>: {language: {card number: {"localId", "name", "source"}}}} from mappings/market_numbers.json:
    the cards a language numbers otherwise than the card's own number."""
    return json.loads(path.read_text(encoding="utf-8"))["sets"] if path.exists() else {}


def detailed_variants(card: dict, fallback_finishes: Iterable[str] | None = None) -> list[dict] | None:
    """The card's variants, legacy boolean variants rebuilt the way TCGdex's compiler rebuilds them. When TCGdex
    has no variant data (its API would invent one "normal" variant), falls back to ``fallback_finishes`` (from
    mappings/finishes.json) when provided, else None."""
    if not card.get("legacyVariants"):
        variants = card.get("variants")
        if variants:
            return variants
        if fallback_finishes:
            return [{"type": FINISH_TO_TCGDEX[f], "variantId": GENERATED} for f in fallback_finishes]
        return variants
    flags = card.get("variants")
    if not flags:
        if fallback_finishes:
            return [{"type": FINISH_TO_TCGDEX[f], "variantId": GENERATED} for f in fallback_finishes]
        return None
    out = []
    for kind, default in (("normal", True), ("reverse", False), ("holo", False)):
        if flags.get(kind, default):
            out.append({"type": kind, "variantId": GENERATED})
            if flags.get("firstEdition"):
                out.append({"type": kind, "stamp": ["1st-edition"], "variantId": GENERATED})
            if kind == "normal" and flags.get("wPromo"):
                out.append({"type": kind, "stamp": ["w-promo"], "variantId": GENERATED})
    return out


def variant_promo_types(variant: dict, promo_map: dict) -> set[tuple[str, str]]:
    """Every attribute of a TCGdex variant that is not its finish, as (promo type, category) pairs."""
    raw = [("stamp", st) for st in variant.get("stamp") or []]
    raw += [(src, variant[src]) for src in ("subtype", "foil") if variant.get(src)]
    if variant["type"] in ("metal", "lenticular"):
        raw.append(("type", variant["type"]))
    return {promo_map.get((src, value)) or promo_map.get((src, slug(value))) or (slug(value), "uncategorized")
            for src, value in raw}


def version_key(promos: Iterable[str], oversized: bool) -> str:
    """AutoMana's version key: the sorted promo types joined by "+", and "|oversized" for a jumbo card."""
    return "+".join(sorted(promos)) + ("|oversized" if oversized else "")


def versions(card: dict, lang: str, promo_map: dict, stats: Counter | None = None,
             set_stamp: str | None = None, collisions: list[dict] | None = None,
             fallback_finishes: Iterable[str] | None = None) -> dict[str, dict]:
    """{version key: {"promos", "keyed", "oversized", "finishes": {finish: merged TCGdex variant}}} of the card
    in one language. A variant that names its languages is only in those.

    When multiple TCGdex variants of a card map to the same ``(version_key, finish)``, non-conflicting ``thirdParty``
    marketplace IDs are merged into the kept variant, conflicting IDs keep the first variant's value, and every
    collision is appended to ``collisions`` (when provided) so ``tools/import_tcgdex.py`` surfaces it in
    ``review/tcgdex.json`` instead of discarding it silently.

    ``set_stamp`` is the promo type every card of the card's set carries (mappings/set_stamps.json). It tells no two
    printings apart, so it is one of the version's promo types but not part of its key: ``keyed`` holds the promo
    types the key is made of. A card whose variants differ only by that stamp is refused."""
    out: dict[str, dict] = {}
    stamped: dict[str, bool] = {}
    for v in detailed_variants(card, fallback_finishes) or []:
        if v.get("languages") and lang not in v["languages"]:
            continue
        if v.get("type") not in FINISH:
            if stats is not None:
                stats["unknown variant type"] += 1
            continue
        found = variant_promo_types(v, promo_map)
        keyed = {n for n, _ in found if n != set_stamp}
        oversized = v.get("size") == "jumbo"
        key = version_key(keyed, oversized)
        has_stamp = len(keyed) < len({n for n, _ in found})
        if stamped.setdefault(key, has_stamp) != has_stamp:
            raise ValueError(f"{card['id']}: a variant with and one without {set_stamp}, the stamp mappings/"
                             f"set_stamps.json gives its whole set, would share the version key {key!r}")
        version = out.setdefault(key, {"promos": found, "keyed": keyed, "oversized": oversized, "finishes": {}})
        finish = FINISH[v["type"]]
        if finish not in version["finishes"]:
            version["finishes"][finish] = v
            continue
        if stats is not None:
            stats["duplicate variants"] += 1
        existing = version["finishes"][finish]
        existing_tp = dict(existing.get("thirdParty") or {})
        incoming_tp = v.get("thirdParty") or {}
        merged_added: dict[str, int] = {}
        conflicts: dict[str, list[int]] = {}
        for source, val in sorted(incoming_tp.items()):
            if not val:
                continue
            if not existing_tp.get(source):
                existing_tp[source] = val
                merged_added[source] = val
            elif existing_tp[source] != val:
                conflicts[source] = [existing_tp[source], val]
        if merged_added:
            version["finishes"][finish] = {**existing, "thirdParty": existing_tp}
        if collisions is not None:
            entry: dict = {
                "versionKey": key,
                "finish": finish,
                "keptVariantId": existing.get("variantId"),
                "duplicateVariantId": v.get("variantId"),
            }
            if merged_added:
                entry["mergedThirdParty"] = merged_added
            if conflicts:
                entry["conflictingThirdParty"] = conflicts
            collisions.append(entry)
    return out


# TCGdex's thirdParty key and the identifiers key it becomes.
# Marketplace scoping contract:
# - tcgplayerProductIds: home language only (en for international, ja for asia), since TCGplayer uses separate
#   product IDs per language track.
# - cardmarketProductIds / cardtraderIds: single product ID shared across all languages of an expansion release
#   (language is a listing-level attribute on Cardmarket and CardTrader), excluding Simplified Chinese (zh-cn)
#   which follows separate Mainland China set releases.
MARKETPLACES = (("tcgplayer", "tcgplayerProductIds"), ("cardmarket", "cardmarketProductIds"),
                ("cardtrader", "cardtraderIds"))


def marketplace_ids(card: dict, region: str, lang: str, version: dict) -> dict[str, dict[str, int]]:
    """{"tcgplayerProductIds" | "cardmarketProductIds" | "cardtraderIds": {finish: id}} for one printing. A finish of "unknown"
    stands for a printing whose finishes TCGdex does not know.

    A TCGplayer id goes only on the home language's printing (``en`` for international, ``ja`` for asia). Cardmarket
    and CardTrader use a single product id shared across all languages of an expansion (language is a listing-level
    attribute), except ``zh-cn`` (separate Mainland China releases). The card-level id names the regular printing, so
    it is never lent to a stamped or special version. A stamp its whole set carries does not make a version special.
    """
    out: dict[str, dict[str, int]] = {}
    for source, key in MARKETPLACES:
        if source == "tcgplayer" and lang != HOME_LANGUAGE[region]:
            continue
        if source in ("cardmarket", "cardtrader") and lang == "zh-cn":
            continue
        fallback = (card.get("thirdParty") or {}).get(source) if not version.get("keyed", version["promos"]) else None
        if not version["finishes"]:
            if fallback:
                out[key] = {"unknown": fallback}
            continue
        per_finish = {f: (v.get("thirdParty") or {}).get(source) or fallback for f, v in version["finishes"].items()}
        if per_finish := {f: i for f, i in sorted(per_finish.items()) if i}:
            out[key] = per_finish
    return out


# --- language integrity -------------------------------------------------------------------------------------------


_LOCALIZED_CARD_FIELDS = ("name", "effect", "description", "evolveFrom")
# Why review/tcgdex.json says the importer left a language out. tools/uuids.py reads why a printing retired from them.
OTHER_CARD = "quarantined colliding language(s) naming a different card"
COPIED_TEXT = "stripped phantom zh-cn copied verbatim from zh-tw with no zh-cn images"


def _localized_dicts(card: dict) -> Iterable[dict]:
    """Yield every ``{lang: text}`` dict on a card (raw dump or spine card)."""
    for field in _LOCALIZED_CARD_FIELDS:
        if isinstance(value := card.get(field), dict):
            yield value
    if isinstance(item := card.get("item"), dict):
        for field in ("name", "effect"):
            if isinstance(value := item.get(field), dict):
                yield value
    for list_key in ("attacks", "abilities"):
        for entry in card.get(list_key) or []:
            if isinstance(entry, dict):
                for field in ("name", "effect"):
                    if isinstance(value := entry.get(field), dict):
                        yield value


def _card_image_langs(card: dict) -> set[str]:
    if "images" in card:
        return set(card.get("images") or ())
    return set(card.get("imageLanguages") or ())


def _has_lang(card: dict, lang: str) -> bool:
    return lang in (card.get("languages") or ()) or any(lang in d for d in _localized_dicts(card))


def is_phantom_zh_cn_card(card: dict) -> bool:
    """True when a card's ``zh-cn`` data is a verbatim copy of ``zh-tw`` with no ``zh-cn`` image or exclusive variant."""
    if not _has_lang(card, "zh-cn"):
        return False
    if "zh-cn" in _card_image_langs(card):
        return False
    langs = card.get("languages") or ()
    if "zh-cn" in langs and "zh-tw" not in langs:
        return False
    for d in _localized_dicts(card):
        if "zh-cn" in d and ("zh-tw" not in d or d["zh-cn"] != d["zh-tw"]):
            return False
    if not card.get("legacyVariants") and isinstance(card.get("variants"), list):
        for v in card["variants"]:
            vlangs = v.get("languages") or ()
            if "zh-cn" in vlangs and "zh-tw" not in vlangs:
                return False
    for version in card.get("versions") or []:
        plangs = version.get("printings") or {}
        if "zh-cn" in plangs and "zh-tw" not in plangs:
            return False
    return True


def is_phantom_zh_cn_set(cards: Iterable[dict]) -> bool:
    """True when a set has ``zh-cn`` cards and every one of them is a verbatim copy of ``zh-tw`` with no ``zh-cn``
    images. Checked at set level so a genuine Mainland China set is never touched even if a single card's name is
    identical in Simplified and Traditional Chinese."""
    zh_cn_cards = [c for c in cards if _has_lang(c, "zh-cn")]
    return bool(zh_cn_cards) and all(is_phantom_zh_cn_card(c) for c in zh_cn_cards)


def phantom_zh_cn_set_fields(tcgdex_meta: dict) -> list[str]:
    """Localised fields in a set's ``tcgdex`` metadata whose ``zh-cn`` entry is a verbatim copy of ``zh-tw``."""
    return [
        field for field in ("name", "releaseDate", "logos")
        if isinstance(value := tcgdex_meta.get(field), dict)
        and "zh-cn" in value and value.get("zh-cn") == value.get("zh-tw")
    ]


def build_extra_species_names(cards: Iterable[dict]) -> dict[str, dict[str, int]]:
    """Build ``{lang: {normalised name: dex_id}}`` for languages not covered by PokéAPI ``species_names.csv`` (such
    as Thai), using unambiguous majority votes across single-``dexId`` Pokémon cards."""
    votes: dict[str, dict[str, Counter[int]]] = defaultdict(lambda: defaultdict(Counter))
    for card in cards:
        if card.get("category") != "Pokemon":
            continue
        dex = card.get("dexId") or []
        if len(dex) != 1 or not isinstance(card.get("name"), dict):
            continue
        dex_id = dex[0]
        for lang, raw in card["name"].items():
            if not raw or lang in SPECIES_LOOKUP_LANGS:
                continue
            key = _SPECIES_SUFFIX.sub("", _OWNER_TAG.sub("", normalize_species_name(raw)))
            if key:
                votes[lang][key][dex_id] += 1
    out: dict[str, dict[str, int]] = {}
    for lang, by_name in votes.items():
        resolved: dict[str, int] = {}
        for key, counts in by_name.items():
            top = counts.most_common(2)
            if top[0][1] >= 2 and (len(top) == 1 or top[0][1] >= 2 * top[1][1]):
                resolved[key] = top[0][0]
        if resolved:
            out[lang] = resolved
    return out


def _lookup_te_identity(
    cat: str,
    lang: str,
    raw: str,
    te_names: Mapping[str, Mapping[tuple[str, str], str]],
) -> str | None:
    hit = te_names.get(cat, {}).get((lang, norm(_clean(raw))))
    if hit is None:
        return None
    forced = "basic" if (cat == "Energy" and hit.startswith("basic ") and hit[6:] in BASIC_ENERGY_NAMES) else None
    return _canonical_te_name(cat, hit, forced)


def card_lang_identities(
    card: dict,
    species_names: Mapping[str, Mapping[str, int]] | None = None,
    te_names: Mapping[str, Mapping[tuple[str, str], str]] | None = None,
    extra_species: Mapping[str, Mapping[str, int]] | None = None,
) -> dict[str, tuple[str, int | str]]:
    """Resolve each non-empty language on ``card['name']`` to a ``(category, species_or_canonical_en_name)`` identity."""
    names = card.get("name")
    cat = card.get("category")
    if not isinstance(names, dict) or cat not in ("Pokemon", "Trainer", "Energy"):
        return {}
    species = load_species_names() if species_names is None else species_names
    te = load_trainer_energy_names() if te_names is None else te_names
    out: dict[str, tuple[str, int | str]] = {}
    for lang, raw in names.items():
        if not raw:
            continue
        if cat == "Pokemon":
            if (dex_id := _lookup_species_name(lang, raw, species, extra_species)) is not None:
                out[lang] = ("Pokemon", dex_id)
            elif (t := _lookup_te_identity("Trainer", lang, raw, te)) is not None:
                out[lang] = ("Trainer", t)
            elif (e := _lookup_te_identity("Energy", lang, raw, te)) is not None:
                out[lang] = ("Energy", e)
        else:
            other = "Energy" if cat == "Trainer" else "Trainer"
            if (t := _lookup_te_identity(cat, lang, raw, te)) is not None:
                out[lang] = (cat, t)
            elif (dex_id := _lookup_species_name(lang, raw, species, extra_species)) is not None:
                out[lang] = ("Pokemon", dex_id)
            elif (o := _lookup_te_identity(other, lang, raw, te)) is not None:
                out[lang] = (other, o)
    return out


def colliding_languages(
    card: dict,
    species_names: Mapping[str, Mapping[str, int]] | None = None,
    te_names: Mapping[str, Mapping[tuple[str, str], str]] | None = None,
    extra_species: Mapping[str, Mapping[str, int]] | None = None,
) -> list[str]:
    """Return sorted language codes on ``card`` whose name resolves to a different card than the card's anchor
    language(s). Never flags a card whose resolved languages all agree with each other (even if upstream ``dexId`` is
    wrong), and never strips every published language of a card."""
    ids = card_lang_identities(card, species_names, te_names, extra_species)
    if len(set(ids.values())) <= 1:
        return []
    dex = set(card.get("dexId") or [])
    if len(dex) > 1 and all(kind == "Pokemon" and val in dex for kind, val in ids.values()):
        return []
    published = set(card.get("languages") or ())
    cand = {lang: ident for lang, ident in ids.items() if lang in published} or ids
    cat = card.get("category")
    anchor: tuple[str, int | str] | None = None
    if cat == "Pokemon" and len(dex) == 1:
        expected = ("Pokemon", next(iter(dex)))
        if expected in cand.values():
            anchor = expected
    if anchor is None and "ja" in cand and cand["ja"][0] == cat:
        anchor = cand["ja"]
    if anchor is None:
        pool = {lang: ident for lang, ident in cand.items() if ident[0] == cat} or cand
        counts = Counter(pool.values())
        anchor = min(
            counts,
            key=lambda ident: (-counts[ident], 0 if pool.get("ja") == ident else 1,
                               min(lang for lang, i in pool.items() if i == ident)),
        )
    return sorted(lang for lang, ident in ids.items() if ident != anchor)


def non_parallel_lang_pairs(
    cards: Iterable[dict],
    species_names: Mapping[str, Mapping[str, int]] | None = None,
    te_names: Mapping[str, Mapping[tuple[str, str], str]] | None = None,
    extra_species: Mapping[str, Mapping[str, int]] | None = None,
    min_collisions: int = 10,
    min_ratio: float = 0.9,
) -> set[tuple[str, str]]:
    """Return ``(anchor_lang, other_lang)`` pairs whose collector numbering in this set is non-parallel (such as
    ``ja`` vs ``zh-tw`` in Asian promo sets ``S-P`` and ``SV-P``): at least ``min_collisions`` proven collisions and
    at least ``min_ratio`` of resolved cards carrying both languages collide."""
    species = load_species_names() if species_names is None else species_names
    te = load_trainer_energy_names() if te_names is None else te_names
    collided: Counter[tuple[str, str]] = Counter()
    agreed: Counter[tuple[str, str]] = Counter()
    for card in cards:
        published = set(card.get("languages") or ())
        if len(published) < 2:
            continue
        ids = card_lang_identities(card, species, te, extra_species)
        bad = set(colliding_languages(card, species, te, extra_species))
        for anchor in published:
            if anchor in bad:
                continue
            for other in published:
                if other == anchor:
                    continue
                if other in bad:
                    collided[anchor, other] += 1
                elif anchor in ids and other in ids and ids[anchor] == ids[other]:
                    agreed[anchor, other] += 1
    return {
        pair for pair, n in collided.items()
        if n >= min_collisions and n / (n + agreed[pair]) >= min_ratio
    }


def set_colliding_languages(
    cards: Iterable[dict],
    species_names: Mapping[str, Mapping[str, int]] | None = None,
    te_names: Mapping[str, Mapping[tuple[str, str], str]] | None = None,
    extra_species: Mapping[str, Mapping[str, int]] | None = None,
) -> dict[str, list[str]]:
    """Return ``{card_id: sorted colliding languages}`` across one set.

    Combines per-card ``colliding_languages`` with ``non_parallel_lang_pairs``: in a non-parallel set (like ``S-P``
    or ``SV-P``), any card carrying both ``anchor`` and ``other`` quarantines ``other`` unless both languages
    positively resolve to the same identity (preserving agreeing cards such as ``SV-P-001`` Pikachu).
    """
    card_list = list(cards)
    species = load_species_names() if species_names is None else species_names
    te = load_trainer_energy_names() if te_names is None else te_names
    non_parallel = non_parallel_lang_pairs(card_list, species, te, extra_species)
    out: dict[str, list[str]] = {}
    for card in card_list:
        bad = set(colliding_languages(card, species, te, extra_species))
        if non_parallel:
            published = set(card.get("languages") or ())
            names = card.get("name") if isinstance(card.get("name"), dict) else {}
            ids = card_lang_identities(card, species, te, extra_species)
            for anchor, other in sorted(non_parallel):
                if anchor in bad or anchor not in published:
                    continue
                if not (other in published or names.get(other)):
                    continue
                if anchor in ids and other in ids and ids[anchor] == ids[other]:
                    continue
                if other in published and len(published - bad) <= 1:
                    continue
                bad.add(other)
        if bad:
            out[card["id"]] = sorted(bad)
    return out


def _strip_lang_dict(value: dict, lang: str) -> dict | None:
    if lang not in value:
        return value
    cleaned = {k: v for k, v in value.items() if k != lang}
    return cleaned or None


def strip_language(card: dict, lang: str) -> dict:
    """Return a copy of ``card`` with ``lang`` removed from languages, images, localised text dicts (omitting any
    emptied dict), and language-scoped variants (dropping variants whose ``languages`` list becomes empty)."""
    out = dict(card)
    if "languages" in out:
        out["languages"] = [code for code in out["languages"] if code != lang]
    if isinstance(out.get("images"), dict) and lang in out["images"]:
        out["images"] = {k: v for k, v in out["images"].items() if k != lang}
    if "imageLanguages" in out:
        if rem_imgs := [code for code in out["imageLanguages"] if code != lang]:
            out["imageLanguages"] = rem_imgs
        else:
            out.pop("imageLanguages")
    for field in _LOCALIZED_CARD_FIELDS:
        if isinstance(out.get(field), dict):
            if (cleaned := _strip_lang_dict(out[field], lang)) is None:
                out.pop(field)
            else:
                out[field] = cleaned
    if isinstance(out.get("item"), dict):
        item = dict(out["item"])
        for field in ("name", "effect"):
            if isinstance(item.get(field), dict):
                if (cleaned := _strip_lang_dict(item[field], lang)) is None:
                    item.pop(field)
                else:
                    item[field] = cleaned
        if item:
            out["item"] = item
        else:
            out.pop("item")
    for list_key in ("attacks", "abilities"):
        if isinstance(out.get(list_key), list):
            new_list = []
            for entry in out[list_key]:
                if isinstance(entry, dict):
                    copied = dict(entry)
                    for field in ("name", "effect"):
                        if isinstance(copied.get(field), dict):
                            if (cleaned := _strip_lang_dict(copied[field], lang)) is None:
                                copied.pop(field)
                            else:
                                copied[field] = cleaned
                    new_list.append(copied)
                else:
                    new_list.append(entry)
            out[list_key] = new_list
    if not out.get("legacyVariants") and isinstance(out.get("variants"), list):
        new_variants = []
        for v in out["variants"]:
            if v.get("languages"):
                rem = [code for code in v["languages"] if code != lang]
                if not rem:
                    continue
                new_variants.append({**v, "languages": rem})
            else:
                new_variants.append(v)
        out["variants"] = new_variants
    return out


def only_language(card: dict, lang: str) -> dict:
    """A copy of ``card`` with ``lang``'s text, images and variants only."""
    others = {code for d in _localized_dicts(card) for code in d} | set(card.get("languages") or ())
    for other in sorted(others - {lang}):
        card = strip_language(card, other)
    return {**card, "languages": [lang]}


def _normalize_lang_dict(value: dict) -> dict:
    """Return a copy of a ``{lang: text}`` dict with non-canonical tags normalised (e.g. ``pt-br -> pt``).
    If both a canonical key and an alias are present, a non-empty canonical value wins."""
    out: dict = {}
    for k, v in value.items():
        nk = normalize_language(k)
        if nk not in out or (k == nk and v) or not out[nk]:
            out[nk] = v
    return out


def _normalize_lang_list(langs: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(normalize_language(code) for code in langs))


def normalize_serie_languages(serie: dict) -> dict:
    """Return a copy of a TCGdex serie record with language keys normalised."""
    out = dict(serie)
    if isinstance(out.get("name"), dict):
        out["name"] = _normalize_lang_dict(out["name"])
    return out


def normalize_set_languages(s: dict) -> dict:
    """Return a copy of a TCGdex set record with language keys normalised."""
    out = dict(s)
    for field in ("name", "releaseDate", "logos"):
        if isinstance(out.get(field), dict):
            out[field] = _normalize_lang_dict(out[field])
    return out


def normalize_card_languages(card: dict) -> dict:
    """Return a copy of a TCGdex card record with language keys normalised across languages, images, localised
    fields, and language-scoped variants."""
    out = dict(card)
    if "languages" in out:
        out["languages"] = _normalize_lang_list(out["languages"])
    if isinstance(out.get("images"), dict):
        out["images"] = _normalize_lang_dict(out["images"])
    if "imageLanguages" in out:
        out["imageLanguages"] = _normalize_lang_list(out["imageLanguages"])
    for field in _LOCALIZED_CARD_FIELDS:
        if isinstance(out.get(field), dict):
            out[field] = _normalize_lang_dict(out[field])
    if isinstance(out.get("item"), dict):
        item = dict(out["item"])
        for field in ("name", "effect"):
            if isinstance(item.get(field), dict):
                item[field] = _normalize_lang_dict(item[field])
        out["item"] = item
    for list_key in ("attacks", "abilities"):
        if isinstance(out.get(list_key), list):
            new_list = []
            for entry in out[list_key]:
                if isinstance(entry, dict):
                    copied = dict(entry)
                    for field in ("name", "effect"):
                        if isinstance(copied.get(field), dict):
                            copied[field] = _normalize_lang_dict(copied[field])
                    new_list.append(copied)
                else:
                    new_list.append(entry)
            out[list_key] = new_list
    if not out.get("legacyVariants") and isinstance(out.get("variants"), list):
        out["variants"] = [
            ({**v, "languages": _normalize_lang_list(v["languages"])} if v.get("languages") else v)
            for v in out["variants"]
        ]
    return out


# --- set metadata helpers -----------------------------------------------------------------------------------------


GAMES = ("tcg", "pocket")
SET_TYPES = (
    "expansion", "special", "subset", "promo", "starter_deck", "trainer_kit",
    "mcdonalds", "pop", "energy", "memorabilia", "pocket_expansion", "pocket_promo",
)
MARKETS = ("international", "global", "jp", "cn", "tw", "sea")

_CN_SET_RE = re.compile(r"^(?:CBB|CS|csm)")
_TW_SET_RE = re.compile(r"^(?:AC[12]|AS[56]|SC2)")
_SEA_SET_RE = re.compile(r"^(?:AC3|AS[1-4]|SC[13A-F]|SV\d+s$|SVDs$)")


def load_set_metadata(path: Path = MAPPINGS / "set_metadata.json") -> dict:
    """Curated set metadata overrides and taxonomy tables (mappings/set_metadata.json)."""
    empty = {
        "seriesNames": {},
        "setNames": {},
        "duplicateSetIdOverrides": {},
        "excludedEmptySets": {},
        "setTypes": {},
        "markets": {},
        "parentSets": {},
        "setCorrespondences": {},
    }
    if not path.exists():
        return empty
    return {**empty, **json.loads(path.read_text(encoding="utf-8"))}


def set_game(serie: str | None) -> str:
    """'pocket' for Pokémon TCG Pocket (serie == 'tcgp'), else 'tcg'."""
    return "pocket" if serie == POCKET_SERIE else "tcg"


def set_type(region: str, set_id: str, serie: str | None, overrides: Mapping[str, str] | None = None) -> str:
    """Classify a set into pkmjson's 12-value setType taxonomy.

    Curated overrides in mappings/set_metadata.json (`setTypes`) win first; remaining sets follow deterministic
    series/id defaults (Pocket -> pocket_promo / pocket_expansion; international mc -> mcdonalds, tk -> trainer_kit,
    pop -> promo for Nintendo Promos `np` else pop; `*-P` -> promo; default -> expansion).
    """
    key = f"{region}/{set_id}"
    if overrides and key in overrides:
        return overrides[key]
    if serie == POCKET_SERIE:
        return "pocket_promo" if set_id.startswith("P-") else "pocket_expansion"
    if region == "international":
        if serie == "mc":
            return "mcdonalds"
        if serie == "tk":
            return "trainer_kit"
        if serie == "pop":
            return "promo" if set_id == "np" else "pop"
    if set_id.endswith("-P"):
        return "promo"
    return "expansion"


def set_market(region: str, set_id: str, serie: str | None, overrides: Mapping[str, str] | None = None) -> str:
    """Primary release market of a set: 'global' for TCG Pocket, 'international' for Western paper TCG, or one of
    the Asian sub-markets ('jp', 'cn', 'tw', 'sea')."""
    key = f"{region}/{set_id}"
    if overrides and key in overrides:
        return overrides[key]
    if serie == POCKET_SERIE:
        return "global"
    if region == "international":
        return "international"
    if _CN_SET_RE.match(set_id):
        return "cn"
    if _TW_SET_RE.match(set_id):
        return "tw"
    if _SEA_SET_RE.match(set_id):
        return "sea"
    return "jp"


def symmetric_correspondences(correspondences: Mapping[str, Iterable[str]]) -> dict[str, list[str]]:
    """Expand `<international set> -> [<asia set>, ...]` into a symmetric `{set_key: sorted counterparts}` map."""
    out: dict[str, set[str]] = defaultdict(set)
    for left, rights in correspondences.items():
        for right in rights:
            out[left].add(right)
            out[right].add(left)
    return {k: sorted(v) for k, v in sorted(out.items())}


def canonical_release_date(raw: str | dict | None, region: str) -> str | None:
    """Single ISO release date from TCGdex's string-or-dict releaseDate: home language when present, else earliest."""
    if isinstance(raw, str):
        return raw or None
    if isinstance(raw, dict):
        home = "en" if region == "international" else "ja"
        if isinstance(home_rd := raw.get(home), str) and home_rd:
            return home_rd
        dates = [v for v in raw.values() if isinstance(v, str) and v]
        return min(dates) if dates else None
    return None


def card_data_status(card_count: int, official_count: int | None) -> str:
    """'empty' when no cards are imported, 'unknown' when cards exist but official_count is 0/absent (open-ended
    promo sets), 'partial' when fewer than official_count, else 'complete'."""
    if card_count == 0:
        return "empty"
    if not official_count:
        return "unknown"
    if card_count < official_count:
        return "partial"
    return "complete"


# --- gameplay normalization ---------------------------------------------------------------------------------------


# Curated fixes for upstream TCGdex card-level mistakes (wrong category, wrong stage, misplaced attack cost/effect).
CARD_FIXES: Mapping[str, Mapping[str, object]] = MappingProxyType({
    # Asian Trainer cards mislabeled category="Energy" upstream.
    "asia/S5a-065": {"category": "Trainer"},
    "asia/SVAL-011": {"category": "Trainer"},
    "asia/SVAL-012": {"category": "Trainer"},
    "asia/SVAW-019": {"category": "Trainer"},
    "asia/SV7s-205": {"category": "Trainer", "trainerType": "Supporter"},
    "asia/SV7s-206": {"category": "Trainer", "trainerType": "Supporter"},
    "asia/SV7s-207": {"category": "Trainer", "trainerType": "Supporter"},
    "asia/SV7s-208": {"category": "Trainer", "trainerType": "Supporter"},
    "asia/SV7s-209": {"category": "Trainer", "trainerType": "Supporter"},
    "asia/SV7s-210": {"category": "Trainer", "trainerType": "Supporter"},
    "asia/SV7s-211": {"category": "Trainer", "trainerType": "Supporter"},
    "asia/SV7s-212": {"category": "Trainer", "trainerType": "Supporter"},
    "asia/SV7s-221": {"category": "Trainer", "trainerType": "Supporter"},
    "asia/SV7s-222": {"category": "Trainer", "trainerType": "Supporter"},
    "asia/SV7s-223": {"category": "Trainer", "trainerType": "Supporter"},
    # EX Dragon evolving Pokémon-ex mislabeled stage="Basic" upstream.
    "international/ex3-89": {"stage": "Stage2"},
    "international/ex3-90": {"stage": "Stage2"},
    "international/ex3-91": {"stage": "Stage2"},
    "international/ex3-92": {"stage": "Stage2"},
    "international/ex3-95": {"stage": "Stage1"},
    "international/ex3-96": {"stage": "Stage1"},
    # Celebrations Zacian LV.X mislabeled stage="BREAK", and plain XY65 Latios mislabeled suffix="EX".
    "international/swshp-SWSH135": {"stage": "LEVEL-UP"},
    "international/xyp-XY65": {"suffix": None},
})

_NON_VALUE_DAMAGES = frozenset({"", "n/a"})
_RE_STAGE_VSTAR = re.compile(r"(?:\s|-|(?<=[^\x00-\x7f]))VSTAR$")
_RE_STAGE_VMAX = re.compile(r"(?:\s|-|(?<=[^\x00-\x7f]))VMAX$")
_RE_STAGE_VUNION = re.compile(r"(?:\s|-|(?<=[^\x00-\x7f]))V-UNION$")


def _primary_card_names(card: dict) -> list[str]:
    names = card.get("name")
    if not isinstance(names, dict):
        return []
    if isinstance(names.get("en"), str) and names["en"]:
        return [names["en"]]
    if isinstance(names.get("ja"), str) and names["ja"]:
        return [names["ja"]]
    return [v for v in names.values() if isinstance(v, str) and v]


def _clean_localized(value: object, *, strip_missing_effect: bool = False) -> dict[str, str] | None:
    """Drop empty strings (and optionally copyright/missing-token junk) from a ``{lang: text}`` dict.
    Returns ``None`` when nothing remains."""
    if not isinstance(value, dict):
        return None
    out: dict[str, str] = {}
    for lang, raw in value.items():
        if not isinstance(raw, str) or not raw:
            continue
        if strip_missing_effect and _is_missing_effect(norm(raw)):
            continue
        out[lang] = raw
    return out or None


def normalize_damage(value: object) -> str | None:
    """Normalize an attack's ``damage`` to a canonical string (e.g. ``'40'``, ``'20+'``, ``'30×'``, ``'240-'``, ``'?'``),
    or ``None`` when empty / ``'n/a'``."""
    if value is None or isinstance(value, bool):
        return None
    raw = unicodedata.normalize("NFKC", str(value)).strip()
    if raw.lower() in _NON_VALUE_DAMAGES:
        return None
    return raw.replace("x", "×").replace("X", "×").replace("\u2212", "-").replace("－", "-").replace("＋", "+")


def normalize_weakness_value(value: object) -> str:
    """Normalize a weakness's ``value``: canonical ``'×2'`` when omitted/empty/``'x2'``, NFKC ASCII ``'+'`` for
    additive weaknesses, and ``'+20'`` for bare digit typos such as DP3 Weavile's ``'20'``."""
    if value is None or not isinstance(value, str) or not value.strip():
        return "×2"
    raw = unicodedata.normalize("NFKC", value).strip()
    raw = raw.replace("x", "×").replace("X", "×").replace("＋", "+")
    if raw.isdigit():
        return f"+{raw}"
    return raw


def normalize_resistance_value(value: object) -> str | None:
    """Normalize a resistance's ``value`` to ASCII ``'-<N>'``, or ``None`` when missing/empty."""
    if not isinstance(value, str) or not value.strip():
        return None
    raw = unicodedata.normalize("NFKC", value).strip()
    return raw.replace("\u2212", "-").replace("－", "-").replace("₋", "-")


def normalize_card_gameplay(card: dict, region: str) -> dict:
    """Return a copy of ``card`` with gameplay fields strictly normalized and upstream TCGdex junk removed.

    Idempotent: running twice produces an identical dict.
    """
    out = dict(card)
    card_key = f"{region}/{out['id']}"

    if fixes := CARD_FIXES.get(card_key):
        for k, v in fixes.items():
            if v is None:
                out.pop(k, None)
            else:
                out[k] = v

    # Specific misplaced attack data fixes on 3 legacy cards.
    if card_key == "international/xya-28a" and isinstance(out.get("attacks"), list) and len(out["attacks"]) >= 2:
        attacks = [dict(a) for a in out["attacks"]]
        if attacks[1].get("damage") == "{L}{C}{C}" and not attacks[1].get("cost"):
            attacks[1]["cost"] = ["Lightning", "Colorless", "Colorless"]
            attacks[1]["damage"] = "70"
        out["attacks"] = attacks
    elif card_key == "international/dp5-65":
        out.pop("effect", None)
    elif card_key == "international/dpp-DP13" and isinstance(out.get("effect"), dict):
        en_eff = out["effect"].get("en")
        if en_eff and isinstance(out.get("attacks"), list) and out["attacks"]:
            attacks = [dict(a) for a in out["attacks"]]
            first_eff = dict(attacks[0].get("effect") or {})
            first_eff.setdefault("en", en_eff)
            attacks[0]["effect"] = first_eff
            out["attacks"] = attacks
        out.pop("effect", None)

    cat = out.get("category")

    # Regulation mark: single uppercase ASCII letter, else drop ('None' typos, lowercase 'j').
    if "regulationMark" in out:
        raw_mark = out["regulationMark"]
        stripped = raw_mark.strip().upper() if isinstance(raw_mark, str) else ""
        if len(stripped) == 1 and "A" <= stripped <= "Z":
            out["regulationMark"] = stripped
        else:
            out.pop("regulationMark")

    # Illustrator: drop empty strings.
    if "illustrator" in out:
        ill = out["illustrator"].strip() if isinstance(out["illustrator"], str) else ""
        if ill:
            out["illustrator"] = ill
        else:
            out.pop("illustrator")

    # HP: drop bogus non-positive values (45 HGSS Trainers & Energies with hp=0).
    if "hp" in out:
        hp = out["hp"]
        if not isinstance(hp, int) or isinstance(hp, bool) or hp <= 0:
            out.pop("hp")

    # Pokédex numbers: coerce upstream float typos (384.1 -> 384) and drop empty lists.
    for dex_field in ("dexId", "cameoDexIds"):
        if dex_field in out:
            cleaned_dex = [int(x) for x in (out[dex_field] or []) if isinstance(x, (int, float)) and not isinstance(x, bool) and int(x) >= 1]
            if cleaned_dex:
                out[dex_field] = cleaned_dex
            else:
                out.pop(dex_field)

    # Category-scoped cross-category field cleanup and deterministic stage fixes.
    if cat == "Pokemon":
        out.pop("trainerType", None)
        out.pop("energyType", None)
        primary = _primary_card_names(out)
        if any(_RE_STAGE_VSTAR.search(v) for v in primary):
            out["stage"] = "VSTAR"
        elif any(_RE_STAGE_VMAX.search(v) for v in primary):
            out["stage"] = "VMAX"
        elif any(_RE_STAGE_VUNION.search(v) for v in primary):
            out["stage"] = "V-UNION"
        if out.get("stage") == "Basic":
            out.pop("evolveFrom", None)
    elif cat == "Trainer":
        out.pop("energyType", None)
        out.pop("retreat", None)
        out.pop("suffix", None)
        out.pop("types", None)
    elif cat == "Energy":
        out.pop("trainerType", None)
        out.pop("stage", None)
        out.pop("retreat", None)
        out.pop("suffix", None)

    # Dedupe and drop empty lists for types and boosters.
    for list_field in ("types", "boosters"):
        if list_field in out:
            deduped = list(dict.fromkeys(x for x in (out[list_field] or []) if isinstance(x, str) and x))
            if deduped:
                out[list_field] = deduped
            else:
                out.pop(list_field)

    # Localized top-level text fields.
    if "name" in out and isinstance(out["name"], dict):
        if cleaned := _clean_localized(out["name"]):
            out["name"] = cleaned
    for text_field in ("effect", "description", "evolveFrom"):
        if text_field in out:
            cleaned = _clean_localized(out[text_field], strip_missing_effect=(text_field == "effect"))
            if cleaned:
                out[text_field] = cleaned
            else:
                out.pop(text_field)

    # Held item (requires both name and effect per cards.schema.json).
    if "item" in out:
        raw_item = out["item"]
        if isinstance(raw_item, dict):
            item_out = {}
            for sub in ("name", "effect"):
                if sub in raw_item:
                    if cleaned := _clean_localized(raw_item[sub]):
                        item_out[sub] = cleaned
            if "name" in item_out and "effect" in item_out:
                out["item"] = item_out
            else:
                out.pop("item")
        else:
            out.pop("item")

    # Attacks (each attack requires name per cards.schema.json).
    if "attacks" in out:
        norm_attacks = []
        for a in out["attacks"] or []:
            if not isinstance(a, dict):
                continue
            entry: dict = {}
            if cost := [c for c in (a.get("cost") or []) if isinstance(c, str) and c and c != "Void"]:
                entry["cost"] = cost
            if name := _clean_localized(a.get("name")):
                entry["name"] = name
            if (dmg := normalize_damage(a.get("damage"))) is not None:
                entry["damage"] = dmg
            if eff := _clean_localized(a.get("effect")):
                entry["effect"] = eff
            if "name" in entry:
                norm_attacks.append(entry)
        if norm_attacks:
            out["attacks"] = norm_attacks
        else:
            out.pop("attacks")

    # Abilities (each ability requires name and effect per cards.schema.json).
    if "abilities" in out:
        norm_abilities = []
        for ab in out["abilities"] or []:
            if not isinstance(ab, dict):
                continue
            entry = {}
            if isinstance(ab.get("type"), str) and ab["type"]:
                entry["type"] = ab["type"]
            if name := _clean_localized(ab.get("name")):
                entry["name"] = name
            if eff := _clean_localized(ab.get("effect")):
                entry["effect"] = eff
            if "name" in entry and "effect" in entry:
                norm_abilities.append(entry)
        if norm_abilities:
            out["abilities"] = norm_abilities
        else:
            out.pop("abilities")

    # Weaknesses.
    if "weaknesses" in out:
        norm_weak = []
        for w in out["weaknesses"] or []:
            if isinstance(w, dict) and isinstance(w.get("type"), str) and w["type"]:
                norm_weak.append({"type": w["type"], "value": normalize_weakness_value(w.get("value"))})
        if norm_weak:
            out["weaknesses"] = norm_weak
        else:
            out.pop("weaknesses")

    # Resistances.
    if "resistances" in out:
        norm_res = []
        for r in out["resistances"] or []:
            if isinstance(r, dict) and isinstance(r.get("type"), str) and r["type"]:
                if (val := normalize_resistance_value(r.get("value"))) is not None:
                    norm_res.append({"type": r["type"], "value": val})
        if norm_res:
            out["resistances"] = norm_res
        else:
            out.pop("resistances")

    return out

