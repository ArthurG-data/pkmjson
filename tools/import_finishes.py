"""Build mappings/finishes.json: fallback physical finishes from TCGplayer (tcgcsv.com) for cards without TCGdex variants.

    uv run python tools/import_finishes.py [--dump .cache/tcgdex] [--refresh] [--dry-run]

TCGdex omits variant flags on ~12,240 versions across 120 sets (notably XY, Sun & Moon, Trainer Kits, BW Promos,
Japanese S/SV sets, and digital-only Pokémon TCG Pocket). For paper TCG sets that have TCGplayer group mappings in
sets/sets.json, this tool queries tcgcsv.com's /products and /prices endpoints (cached in .cache/ via tools/net.py)
and writes canonical physical finishes (`nonfoil`, `holo`, `reverse-holo`) into mappings/finishes.json.

tools/import_tcgdex.py reads mappings/finishes.json strictly as a fallback when upstream TCGdex has no variant data
(`detailed_variants(card) is None`), so upstream TCGdex always wins once it gains variants for a card. Digital-only
Pokémon TCG Pocket sets are skipped because they have no physical card stock.
"""
from __future__ import annotations

import argparse
import re
import sys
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
            return val if isinstance(val, str) and val.strip() else None
    return None


def normalize_card_number(raw: str | None) -> str | None:
    """Canonical comparable card number: strip '/<denom>', drop leading zeros on numeric prefixes, uppercase."""
    if not raw or not isinstance(raw, str):
        return None
    part = raw.strip().split("/", 1)[0].strip()
    if not part:
        return None
    return re.sub(r"^0+(?=\d)", "", part).upper()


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


def _norm_name(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def canonical_order(finishes: Iterable[str]) -> list[str]:
    wanted = set(finishes)
    return [f for f in tcgdex.FINISHES if f in wanted]


def resolve_card_finishes(
    card: dict,
    region: str,
    set_official: int | None,
    prices_by_pid: Mapping[int, set[str]],
    prods_by_num: Mapping[str, list[dict]],
) -> tuple[list[str] | None, str]:
    """Resolve canonical finishes for one card lacking TCGdex variants, returning (finishes | None, reason)."""
    # Tier 1: exact card-level TCGdex thirdParty.tcgplayer product ID.
    tp_pid = (card.get("thirdParty") or {}).get("tcgplayer")
    if isinstance(tp_pid, int):
        mapped = map_subtypes(prices_by_pid.get(tp_pid, ()))
        if mapped:
            return canonical_order(mapped), "pid"

    # Tier 2: card localId matched against tcgcsv extendedData.Number within the set's TCGplayer group(s).
    lnum = normalize_card_number(card.get("localId"))
    cands = list(prods_by_num.get(lnum or "", ()))
    if not cands:
        return None, "unmatched"

    # Filter out sibling mini-sets sharing a set's tcgplayerGroupIds when denominators distinguish them (e.g. asia/S8a).
    if set_official and len(cands) > 1:
        denom_matched = [pr for pr in cands if number_denominator(ext_value(pr, "Number")) == set_official]
        if denom_matched:
            cands = denom_matched

    # Disambiguate shared-group sets (e.g. Trainer Kits) by English card name when present.
    en_name = (card.get("name") or {}).get("en") if isinstance(card.get("name"), dict) else None
    if en_name and len(cands) > 1:
        en_norm = _norm_name(en_name)
        if en_norm:
            name_matched = [pr for pr in cands if en_norm in _norm_name(pr.get("name") or "")]
            if name_matched:
                cands = name_matched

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
        return canonical_order(cand_fins[0][1]), "number"

    # Drop special-variant promo/staff/foil-pattern products if the remaining plain products agree.
    plain = [(pr, f) for pr, f in cand_fins if not is_special_variant_product(pr.get("name") or "")]
    if plain and len({frozenset(f) for _, f in plain}) == 1:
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
    live_card_keys = {
        f"{body['region']}/{card['id']}"
        for path in sorted(cards_dir.rglob("*.json"))
        for body in (read_json(path),)
        for card in body["cards"]
    }

    id_overrides = (tcgdex.load_set_metadata().get("duplicateSetIdOverrides") or {})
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
        if card_key not in live_card_keys:
            continue
        if tcgdex.detailed_variants(raw) is not None:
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
                num = normalize_card_number(ext_value(prod, "Number"))
                if num:
                    prods_by_num[num].append(prod)

        for card_key, card in sorted(cards.items()):
            finishes, reason = resolve_card_finishes(card, region, official, prices_by_pid, prods_by_num)
            stats[f"outcome:{reason}"] += 1
            if finishes:
                resolved[card_key] = finishes

    if unknown_subtypes:
        print(f"note: ignored unknown tcgcsv subTypeNames: {dict(unknown_subtypes)}", file=sys.stderr)
    return dict(sorted(resolved.items())), stats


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
    fetcher = net.Fetcher(args.cache, pause=0.05, refresh=args.refresh)
    cards, stats = build(args.dump, args.sets, args.cards, fetcher)
    summary = ", ".join(f"{k}={v}" for k, v in sorted(stats.items()))
    print(f"resolved {len(cards)} cards ({summary})")
    if args.dry_run:
        return 0
    write_json(args.out, {"cards": cards}, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
