"""Build mappings/finishes.json: fallback physical finishes from TCGplayer (tcgcsv.com) for cards without TCGdex variants.

    uv run python tools/import_finishes.py [--dump .cache/tcgdex] [--refresh] [--dry-run]

TCGdex omits variant flags on ~12,240 versions across 120 sets (notably XY, Sun & Moon, Trainer Kits, BW Promos,
Japanese S/SV sets, and digital-only Pokémon TCG Pocket). For paper TCG sets that have TCGplayer group mappings in
sets/sets.json, this tool queries tcgcsv.com's /products and /prices endpoints (cached in .cache/ via tools/net.py)
and writes canonical physical finishes (`nonfoil`, `holo`, `reverse-holo`) into mappings/finishes.json.

Every Tier 2 (card-number) match requires verified card identity against TCGplayer's product name (English card name
for international cards, Pokédex English species name(s) via dexId/guess_dex for Asian Pokémon, and canonical English
name via guess_en_te_name for Asian Trainers and Energies), and sets whose numbering diverges from their TCGplayer
group (e.g. regional zh-tw/th/id decks vs 53-card Japanese decks) are refused as a whole.

tools/import_tcgdex.py reads mappings/finishes.json strictly as a fallback when upstream TCGdex has no variant data
(`detailed_variants(card)` is falsy), so upstream TCGdex always wins once it gains variants for a card. Digital-only
Pokémon TCG Pocket sets are skipped because they have no physical card stock.
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from pathlib import Path

import net
import tcgdex
from pkmjson import CARDS, MAPPINGS, ROOT, SETS, read_json, write_json

TCGCSV = "https://tcgcsv.com/tcgplayer"
OUT_PATH = MAPPINGS / "finishes.json"

# TCGplayer price subTypeName -> canonical pkmjson finish.
SUBTYPE_MAP: dict[str, str] = {
    "Normal": "nonfoil",
    "Holofoil": "holo",
    "Reverse Holofoil": "reverse-holo",
    "1st Edition": "nonfoil",
    "1st Edition Normal": "nonfoil",
    "1st Edition Holofoil": "holo",
    "Unlimited": "nonfoil",
    "Unlimited Normal": "nonfoil",
    "Unlimited Holofoil": "holo",
}

# TCGplayer booster rarities that are always printed holofoil; a Normal-only price subtype on these indicates a
# catalog error (e.g. asia/S4a-155 Cramorant V Double Rare). Secret Rare is intentionally excluded because XY
# Evolutions Secret Rares (xy12-109..113) are genuinely non-holo, and unrarified deck reprints (SI, SVF) have no rarity.
_FOIL_ONLY_RARITIES: frozenset[str] = frozenset({
    "Double Rare",
    "Triple Rare",
    "Shiny Secret Rare",
    "Special Art Rare",
    "Art Rare",
    "Illustration Rare",
    "Special Illustration Rare",
    "Amazing Rare",
    "Radiant Rare",
    "Hyper Rare",
    "Rainbow Rare",
    "Holo Rare",
    "Holo Rare V",
    "Holo Rare VMAX",
    "Holo Rare VSTAR",
    "Holo Rare GX",
    "Holo Rare EX",
    "Shiny Holo Rare",
    "Prism Rare",
    "ACE SPEC Rare",
})

# Full Pokémon type words -> 1-letter TCGplayer shorthand codes (including 'o' for Dragon on Fairy Charm).
_TYPE_TO_CODE: dict[str, str] = {
    "grass": "g",
    "fire": "r",
    "water": "w",
    "lightning": "l",
    "psychic": "p",
    "fighting": "f",
    "darkness": "d",
    "metal": "m",
    "fairy": "y",
    "colorless": "c",
    "dragon": "o",
}
_TYPE_RUN_RE = re.compile(r"(?:" + "|".join(_TYPE_TO_CODE) + r")+", re.IGNORECASE)

_MIRROR_RE = re.compile(
    r"\((?:Mirror Holo(?:foil)?|Reverse Holofoil|Pokeball Pattern|Master Ball Pattern)\)",
    re.IGNORECASE,
)
_EXPLICIT_FINISH_RE = re.compile(r"\((?:Non-Holo|Holo(?:foil)?)\)", re.IGNORECASE)
_SPECIAL_VARIANT_RE = re.compile(
    r"\[(?:Staff|Top |Quarter|Semi|Finalist|Champion|1st|2nd|3rd|4th|Prerelease)"
    r"|\((?:Staff|Prerelease|Worlds|League|Build-A-Bear|Toys|GameStop|Target|Walmart|Best Buy|"
    r"Deck Exclusive|Cracked Ice|Cosmos|Crosshatch|Tinsel|Oversized|Jumbo)",
    re.IGNORECASE,
)


def ext_value(product: dict, name: str) -> str | None:
    """Value of a named entry in a tcgcsv product's extendedData, or None."""
    for entry in product.get("extendedData") or ():
        if entry.get("name") == name:
            val = entry.get("value")
            return val.strip() if isinstance(val, str) and val.strip() else None
    return None


def normalize_card_number(raw: str | None) -> str | None:
    """Canonical comparable card number: strip '/<denom>', drop leading zeros after optional alpha prefix, uppercase."""
    if not raw or not isinstance(raw, str):
        return None
    part = raw.strip().split("/", 1)[0].strip().upper()
    if not part:
        return None
    return re.sub(r"^([A-Z]*)0+(?=\d)", r"\1", part)


def number_denominator(raw: str | None) -> int | None:
    """Integer denominator of a printed card number like '001/028', or None."""
    if not raw or "/" not in raw:
        return None
    denom = raw.split("/", 1)[1].strip()
    return int(denom) if denom.isdigit() else None


def is_mirror_product(name: str) -> bool:
    return bool(_MIRROR_RE.search(name))


def is_special_variant_product(name: str) -> bool:
    return bool(_SPECIAL_VARIANT_RE.search(name))


def map_subtypes(subtypes: Iterable[str]) -> set[str]:
    return {SUBTYPE_MAP[st] for st in subtypes if st in SUBTYPE_MAP}


def canonical_order(finishes: Iterable[str]) -> list[str]:
    wanted = set(finishes)
    return [f for f in tcgdex.FINISHES if f in wanted]


def _ascii_fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def _extract_bracketed_latin(text: str) -> str:
    """Extract '[Exeggutor]' from mixed-script names like 'ナッシー[Exeggutor]'."""
    m = re.search(r"\[([A-Za-z][A-Za-z0-9 '&.-]+)\]", text)
    if m and any(ord(ch) > 127 for ch in text[:m.start()]):
        return m.group(1)
    return text


def _word_tokens(text: str) -> tuple[str, ...]:
    s = _ascii_fold(_extract_bracketed_latin(text)).lower()
    s = s.replace("prism star", " ").replace("◇", " ")
    s = s.replace("'", "").replace("\u2019", "")
    return tuple(re.findall(r"[a-z0-9]+", s))


def _collapse_type_token(token: str) -> str:
    """Collapse a standalone type word or concatenated type run (e.g. 'water' -> 'w', 'grassfirewater' -> 'grw')."""
    if _TYPE_RUN_RE.fullmatch(token):
        return re.sub(
            "|".join(_TYPE_TO_CODE),
            lambda m: _TYPE_TO_CODE[m.group(0)],
            token,
        )
    return token


def _collapsed_word_tokens(tokens: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(_collapse_type_token(t) for t in tokens)


def _contains_subseq(haystack: tuple[str, ...], needle: tuple[str, ...]) -> bool:
    n = len(needle)
    if n == 0 or n > len(haystack):
        return False
    return any(haystack[i : i + n] == needle for i in range(len(haystack) - n + 1))


def _name_variants(en_name: str) -> list[tuple[str, ...]]:
    """Acceptable whole-word token sequences for matching a canonical English card/species name against TCGplayer."""
    base = _extract_bracketed_latin(en_name)
    out: list[tuple[str, ...]] = [_word_tokens(base)]
    # Non-ASCII-dropped form matches TCGplayer listings that strip accented chars (e.g. 'PokéStop' -> 'PokStop').
    ascii_only = _word_tokens("".join(c for c in base if ord(c) < 128))
    if ascii_only:
        out.append(ascii_only)
    if base.lower().startswith("basic ") and base.lower().endswith(" energy"):
        out.append(_word_tokens(base[6:]))
    if "team flare" in base.lower():
        out.append(_word_tokens(re.sub(r"\s*team flare.*$", "", base, flags=re.IGNORECASE)))
    stripped = re.sub(
        r"[\s-]+(?:TAG TEAM|V-UNION|VMAX|VSTAR|BREAK|LV\.X|EX|GX|ex|V|M|Prism Star)$",
        "",
        base,
        flags=re.IGNORECASE,
    )
    if stripped != base:
        out.append(_word_tokens(stripped))
    if "♀" in base:
        out.append(_word_tokens(base.replace("♀", " f")))
        out.append(_word_tokens(base.replace("♀", " female")))
    if "♂" in base:
        out.append(_word_tokens(base.replace("♂", " m")))
        out.append(_word_tokens(base.replace("♂", " male")))
    if "(" in base:
        out.append(_word_tokens(base.split("(", 1)[0]))
    return list(dict.fromkeys(v for v in out if v))


def product_matches_identity(expected_names: list[str], product_name: str, is_pokemon: bool) -> bool:
    """Return True iff ``product_name`` matches the expected English card/species name(s) on whole-word boundaries."""
    if not expected_names or not product_name:
        return False
    pwords = _word_tokens(product_name)
    if not pwords:
        return False
    pcollapsed = _collapsed_word_tokens(pwords)

    def _matches_one(en_name: str) -> bool:
        for variant in _name_variants(en_name):
            if len(variant) == 1 and len(variant[0]) < 3:
                # Short single-token names such as 'N' require an exact leading word match.
                if pwords[0] == variant[0]:
                    return True
                continue
            if _contains_subseq(pwords, variant):
                return True
            collapsed = _collapsed_word_tokens(variant)
            if collapsed != variant and _contains_subseq(pcollapsed, collapsed):
                return True
        return False

    if is_pokemon:
        return all(_matches_one(name) for name in expected_names)
    return _matches_one(expected_names[0])


def load_english_species_names(path: Path = MAPPINGS / "species_names.csv") -> dict[int, str]:
    """dex_id -> English species name from mappings/species_names.csv."""
    out: dict[int, str] = {}
    with path.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            if row["lang"] == "en":
                out[int(row["dex_id"])] = row["name"]
    return out


def expected_english_names(
    card: dict,
    region: str,
    dex_to_en: Mapping[int, str],
    species_names: Mapping[str, Mapping[str, int]],
    te_names: Mapping[str, Mapping[tuple[str, str], str]],
    oracle_splits: tcgdex.OracleOverrides,
) -> list[str]:
    """Resolve the English name(s) used to verify a Tier 2 TCGplayer match."""
    name_dict = card.get("name")
    if isinstance(name_dict, dict) and isinstance(name_dict.get("en"), str) and name_dict["en"].strip():
        return [name_dict["en"].strip()]
    if card.get("category") == "Pokemon":
        dex_ids = card.get("dexId") or tcgdex.guess_dex(card, species_names) or []
        return [dex_to_en[d] for d in dex_ids if d in dex_to_en]
    guessed = tcgdex.guess_en_te_name({**card, "region": region}, te_names, oracle_splits)
    return [guessed[0]] if guessed else []


def _is_suspect_foil_normal(product: dict | None, finishes: set[str]) -> bool:
    """True when a guaranteed-foil booster rarity has only Normal prices on TCGplayer."""
    if not product or finishes != {"nonfoil"}:
        return False
    return (ext_value(product, "Rarity") or "") in _FOIL_ONLY_RARITIES


def resolve_card_finishes(
    card: dict,
    region: str,
    set_official: int | None,
    prices_by_pid: Mapping[int, set[str]],
    prods_by_num: Mapping[str, list[dict]],
    expected_names: list[str] | None = None,
    prods_by_pid: Mapping[int, dict] | None = None,
) -> tuple[list[str] | None, str]:
    """Resolve canonical finishes for one card lacking TCGdex variants, returning (finishes | None, reason)."""
    is_pokemon = card.get("category") == "Pokemon"
    lnum = normalize_card_number(card.get("localId"))

    # Tier 1: exact card-level TCGdex thirdParty.tcgplayer product ID.
    tp_pid = (card.get("thirdParty") or {}).get("tcgplayer")
    if isinstance(tp_pid, int):
        mapped = map_subtypes(prices_by_pid.get(tp_pid, ()))
        if mapped:
            if prods_by_pid and _is_suspect_foil_normal(prods_by_pid.get(tp_pid), mapped):
                return None, "foil-rarity-normal-mismatch"
            # Future-proofing: if TCGdex adds TCGplayer IDs to Asian cards, preserve sibling Mirror Holofoil reverse-holo.
            if region == "asia" and expected_names:
                siblings = [
                    pr for pr in prods_by_num.get(lnum or "", ())
                    if is_mirror_product(pr.get("name") or "")
                    and product_matches_identity(expected_names, pr.get("name") or "", is_pokemon)
                ]
                if siblings:
                    mapped = mapped | {"reverse-holo"}
            return canonical_order(mapped), "pid"

    # Tier 2: card localId matched against tcgcsv extendedData.Number within the set's TCGplayer group(s).
    cands = list(prods_by_num.get(lnum or "", ()))
    if not cands:
        return None, "unmatched"

    # Require verified card identity on EVERY Tier 2 match (including single candidates); never fall through on mismatch.
    if expected_names is None:
        name_dict = card.get("name")
        en = name_dict.get("en") if isinstance(name_dict, dict) else None
        expected_names = [en] if isinstance(en, str) and en.strip() else []
    if not expected_names:
        return None, "no-identity"

    verified = [pr for pr in cands if product_matches_identity(expected_names, pr.get("name") or "", is_pokemon)]
    if not verified:
        return None, "name-mismatch"
    cands = verified

    # Disambiguate sibling mini-sets sharing tcgplayerGroupIds by official denominator when multiple candidates remain.
    if set_official and len(cands) > 1:
        denom_matched = [pr for pr in cands if number_denominator(ext_value(pr, "Number")) == set_official]
        if denom_matched:
            cands = denom_matched

    mirror_cands = [pr for pr in cands if is_mirror_product(pr.get("name") or "")]
    base_cands = [pr for pr in cands if not is_mirror_product(pr.get("name") or "")]

    # Japanese Mirror Holofoil pairs: merge the plain base product's finishes with reverse-holo, ONLY when the plain
    # base product also has known price subtypes (never emit reverse-holo alone when the base card merely lacks listings).
    if region == "asia" and mirror_cands:
        if not base_cands:
            return None, "unmatched"
        base_fins = [map_subtypes(prices_by_pid.get(pr["productId"], ())) for pr in base_cands]
        base_fins = [f for f in base_fins if f]
        if len({frozenset(f) for f in base_fins}) == 1:
            return canonical_order(base_fins[0] | {"reverse-holo"}), "mirror"
        return None, "ambiguous"

    # Never infer finishes solely from a Mirror/Reverse-only product without a matching plain card.
    cand_fins = [
        (pr, map_subtypes(prices_by_pid.get(pr["productId"], ())))
        for pr in base_cands
    ]
    cand_fins = [(pr, f) for pr, f in cand_fins if f]
    if not cand_fins:
        return None, "unmatched"

    if len({frozenset(f) for _, f in cand_fins}) == 1:
        if all(_is_suspect_foil_normal(pr, f) for pr, f in cand_fins):
            return None, "foil-rarity-normal-mismatch"
        return canonical_order(cand_fins[0][1]), "number"

    # Drop special-variant promo/staff/foil-pattern products if the remaining plain products agree.
    plain = [(pr, f) for pr, f in cand_fins if not is_special_variant_product(pr.get("name") or "")]
    if plain and len({frozenset(f) for _, f in plain}) == 1:
        if all(_is_suspect_foil_normal(pr, f) for pr, f in plain):
            return None, "foil-rarity-normal-mismatch"
        return canonical_order(plain[0][1]), "number"

    # Explicit finish split of the exact same card, e.g. "(Non-Holo)" + "(Holofoil)" in Alternate Art Promos (xya).
    if plain and all(_EXPLICIT_FINISH_RE.search(pr.get("name") or "") for pr, _ in plain):
        merged: set[str] = set()
        for _, f in plain:
            merged |= f
        if merged:
            return canonical_order(merged), "explicit-finish-split"

    return None, "ambiguous"


def _load_group(fetcher: net.Fetcher, category: int, group_id: int) -> tuple[list[dict], list[dict]]:
    products = (fetcher.get(f"{TCGCSV}/{category}/{group_id}/products") or {}).get("results") or []
    prices = (fetcher.get(f"{TCGCSV}/{category}/{group_id}/prices") or {}).get("results") or []
    return products, prices


def build(
    dump: Path,
    sets_path: Path,
    cards_dir: Path,
    fetcher: net.Fetcher,
) -> tuple[dict[str, list[str]], Counter]:
    """Build {card_key: finishes} for paper TCG cards lacking upstream TCGdex variants."""
    sets = read_json(sets_path)
    live_cards: dict[str, dict] = {}
    for path in sorted(cards_dir.rglob("*.json")):
        body = read_json(path)
        for card in body["cards"]:
            live_cards[f"{body['region']}/{card['id']}"] = card

    dex_to_en = load_english_species_names()
    species_names = tcgdex.load_species_names()
    extra_species = tcgdex.build_extra_species_names(live_cards.values())
    merged_species = {
        lang: {**species_names.get(lang, {}), **extra_species.get(lang, {})}
        for lang in set(species_names) | set(extra_species)
    }
    te_names = tcgdex.load_trainer_energy_names()
    oracle_splits = tcgdex.load_oracle_splits()

    id_overrides = tcgdex.load_set_metadata().get("duplicateSetIdOverrides") or {}
    _, _, raw_cards = tcgdex.load_dump(dump)

    # Group cards lacking native TCGdex variants by (region, set_id), deduplicating supplements by card key.
    missing_by_set: dict[tuple[str, str], dict[str, dict]] = defaultdict(dict)
    stats: Counter = Counter()
    for raw in sorted(raw_cards, key=lambda c: (c["folder"], c["set"], c["setFile"], c["id"])):
        region = tcgdex.region_of(raw["folder"])
        set_id = raw["set"]
        card_id = raw["id"]
        if id_overrides.get(f"{region}/{raw['setFile']}") == set_id:
            set_id = raw["setFile"]
            card_id = f"{set_id}-{raw['localId']}"
        card_key = f"{region}/{card_id}"
        if card_key not in live_cards:
            continue
        if tcgdex.detailed_variants(raw):
            continue
        s = sets.get(f"{region}/{set_id}") or {}
        if s.get("game") == "pocket":
            stats["skipped_pocket"] += 1
            continue
        # Keep the first (home) record if a cross-set supplement exists.
        missing_by_set[region, set_id].setdefault(card_key, {**raw, "id": card_id, "set": set_id})

    resolved: dict[str, list[str]] = {}
    unknown_subtypes: Counter = Counter()

    for (region, set_id), cards in sorted(missing_by_set.items()):
        skey = f"{region}/{set_id}"
        s = sets.get(skey) or {}
        gids = (s.get("identifiers") or {}).get("tcgplayerGroupIds") or []
        if not gids:
            stats["skipped_no_group"] += len(cards)
            continue
        category = 3 if region == "international" else 85
        official = ((s.get("tcgdex") or {}).get("cardCount") or {}).get("official")
        prices_by_pid: dict[int, set[str]] = defaultdict(set)
        prods_by_num: dict[str, list[dict]] = defaultdict(list)
        prods_by_pid: dict[int, dict] = {}
        for gid in gids:
            products, prices = _load_group(fetcher, category, gid)
            for row in prices:
                st = row.get("subTypeName")
                if not st:
                    continue
                if st not in SUBTYPE_MAP:
                    unknown_subtypes[st] += 1
                    continue
                prices_by_pid[row["productId"]].add(st)
            for prod in products:
                if isinstance(prod.get("productId"), int):
                    prods_by_pid[prod["productId"]] = prod
                num = normalize_card_number(ext_value(prod, "Number"))
                if num:
                    prods_by_num[num].append(prod)

        set_tier1: dict[str, tuple[list[str], str]] = {}
        set_tier2: dict[str, tuple[list[str], str]] = {}
        set_reasons: Counter = Counter()
        tier2_verified = 0
        tier2_mismatched = 0

        for card_key, raw_card in sorted(cards.items()):
            live_card = live_cards[card_key]
            exp_names = expected_english_names(live_card, region, dex_to_en, merged_species, te_names, oracle_splits)
            # Combine normalized spine fields (clean category, dexId, stripped colliding langs) with raw thirdParty.
            merged_card = {**live_card, "thirdParty": raw_card.get("thirdParty")}
            finishes, reason = resolve_card_finishes(
                merged_card, region, official, prices_by_pid, prods_by_num, exp_names, prods_by_pid,
            )
            set_reasons[reason] += 1
            if finishes:
                if reason == "pid":
                    set_tier1[card_key] = (finishes, reason)
                else:
                    set_tier2[card_key] = (finishes, reason)
                    tier2_verified += 1
            elif reason == "name-mismatch":
                tier2_mismatched += 1

        # Refuse Tier 2 matches for an entire set whose card numbering diverges from its TCGplayer group
        # (e.g. 22-card zh-tw/th/id starter decks mapped to 53-card Japanese decks like asia/SVHK, asia/SVHM).
        if tier2_mismatched >= 3 and tier2_mismatched > tier2_verified:
            stats["skipped_divergent_set"] += len(set_tier2)
            for card_key, (finishes, reason) in set_tier1.items():
                resolved[card_key] = finishes
                stats[f"outcome:{reason}"] += 1
            stats["outcome:name-mismatch"] += tier2_mismatched
            for reason, count in set_reasons.items():
                if reason not in ("pid", "number", "mirror", "explicit-finish-split", "name-mismatch"):
                    stats[f"outcome:{reason}"] += count
            continue

        for card_key, (finishes, _) in (*set_tier1.items(), *set_tier2.items()):
            resolved[card_key] = finishes
        for reason, count in set_reasons.items():
            stats[f"outcome:{reason}"] += count

    if unknown_subtypes:
        print(f"note: ignored unknown tcgcsv subTypeNames: {dict(unknown_subtypes)}", file=sys.stderr)
    return dict(sorted(resolved.items())), stats


def _diff_summary(previous: Mapping[str, list[str]], current: Mapping[str, list[str]]) -> str:
    added = len(current.keys() - previous.keys())
    removed = len(previous.keys() - current.keys())
    changed = sum(1 for k in previous.keys() & current.keys() if previous[k] != current[k])
    return f"+{added} added, -{removed} removed, ~{changed} changed"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dump", default=tcgdex.DUMP, type=Path)
    parser.add_argument("--sets", default=SETS, type=Path)
    parser.add_argument("--cards", default=CARDS, type=Path)
    parser.add_argument("--out", default=OUT_PATH, type=Path)
    parser.add_argument("--cache", default=ROOT / ".cache", type=Path)
    parser.add_argument("--refresh", action="store_true", help="fetch tcgcsv.com again instead of reading .cache/")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if not (args.dump / "cards.jsonl").exists():
        print(f"no TCGdex dump in {args.dump}: run tools/sync_tcgdex.sh", file=sys.stderr)
        return 1
    previous = (read_json(args.out).get("cards") or {}) if args.out.exists() else {}
    fetcher = net.Fetcher(args.cache, pause=0.05, refresh=args.refresh)
    cards, stats = build(args.dump, args.sets, args.cards, fetcher)
    summary = ", ".join(f"{k}={v}" for k, v in sorted(stats.items()))
    print(f"resolved {len(cards)} cards ({summary})")
    if previous:
        print(f"diff against {args.out}: {_diff_summary(previous, cards)}")
    if args.dry_run:
        return 0
    write_json(args.out, {"cards": cards}, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
