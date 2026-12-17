"""Write the card spine from TCGdex's cards-database: the series, the sets' TCGdex facts and every card and printing.

    tools/sync_tcgdex.sh                         # dump the pinned commit to .cache/tcgdex/ first
    uv run python tools/import_tcgdex.py [--dump .cache/tcgdex] [--dry-run]

It writes:
- sets/series.json: every TCGdex series, keyed `<region>/<serie>`, with its `game` and name per language;
- sets/sets.json: in every set's entry, the keys this tool owns (`serie`, `game`, `setType`, `market`, `parentSet`,
  `correspondingSets`, `releaseDate`, `cardDataStatus`, `identifiers` and `tcgdex`). The other keys are kept:
  `languages` is import_sets.py's, `uuid` is uuids.py's. A TCGdex set sets.json lacks is added.
- data/cards/<region>/<set>.json: the set's cards, each with its printings (see tools/tcgdex.py for the rules);
- data/translations.json: TCGdex's meta/translations merged with mappings/translations.json (upstream wins on key conflict), giving localised enum labels across all 12 active card languages.

Run tools/uuids.py after the import chain to stamp every UUID. The repository's placeholders do not
make it in, and review/tcgdex.json says why: a set file that declares another file's set id, and the cards filed
under it.

A set's TCGplayer groups are the ones TCGdex names and the ones mappings/tcgplayer_groups.json ties to it.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import tcgdex
from pkmjson import CARDS, MAPPINGS, REVIEW, SERIES, SETS, TRANSLATIONS, read_json, write_cards, write_json

# The card fields kept as TCGdex states them, in this order. A card's set, number and variants become the record's
# own keys and its printings. Format legality is computed at the oracle level from mappings/formats.json (tools/legality.py).
CARD_FIELDS = ("category", "name", "rarity", "illustrator", "regulationMark", "hp", "types", "stage", "suffix",
               "evolveFrom", "retreat", "trainerType", "energyType", "dexId", "cameoDexIds", "effect", "description",
               "item", "attacks", "abilities", "weaknesses", "resistances", "boosters")


def serie_key(serie: dict) -> str:
    """A serie's id. A placeholder whose id is 'null' goes by its file name."""
    return serie["file"] if serie["id"] == "null" else serie["id"]


def kept_sets(sets: list[dict], id_overrides: dict[str, str] | None = None) -> tuple[dict[tuple[str, str], dict], list[dict]]:
    """{(region, set id): set} with each id once, and the placeholders left out. Of several files declaring one id,
    the file named like the id is the set's; else the first by file name. ``id_overrides`` maps ``<region>/<file>`` to
    an erroneously declared sibling id so distinct set files are kept under their true file name."""
    overrides = id_overrides or {}
    by_id: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for s in sets:
        region = tcgdex.region_of(s["folder"])
        if overrides.get(f"{region}/{s['file']}") == s["id"]:
            s = {**s, "id": s["file"]}
        by_id[region, s["id"]].append(s)
    kept, review = {}, []
    for key, found in sorted(by_id.items()):
        found = sorted(found, key=lambda s: (s["file"] != s["id"], s["file"]))
        kept[key] = found[0]
        review += [{"region": key[0], "set": key[1], "file": s["file"],
                    "reason": f"declares the id of {found[0]['file']}"} for s in found[1:]]
    return kept, review


def _append_collision_reviews(region: str, card_id: str,
                              per_lang: list[tuple[str, dict]], review: list[dict]) -> None:
    """Aggregate per-language duplicate (versionKey, finish) collisions on one card into review/tcgdex.json entries."""
    grouped: dict[tuple[str, str], dict] = {}
    for lang, col in per_lang:
        bucket = grouped.setdefault((col["versionKey"], col["finish"]), {
            "languages": set(),
            "merged": {},
            "conflicts": defaultdict(list),
        })
        bucket["languages"].add(lang)
        for src, val in (col.get("mergedThirdParty") or {}).items():
            bucket["merged"][src] = val
        for src, pair in (col.get("conflictingThirdParty") or {}).items():
            seen = bucket["conflicts"][src]
            for val in pair:
                if val not in seen:
                    seen.append(val)
    for (vkey, finish), info in sorted(grouped.items()):
        merged = dict(sorted(info["merged"].items()))
        conflicts = {src: vals for src, vals in sorted(info["conflicts"].items())}
        if conflicts:
            reason = "duplicate (versionKey, finish) variant in TCGdex; conflicting thirdParty IDs (kept first)"
        elif merged:
            reason = "duplicate (versionKey, finish) variant in TCGdex; merged non-conflicting thirdParty IDs"
        else:
            reason = "duplicate (versionKey, finish) variant in TCGdex"
        entry: dict = {
            "region": region,
            "card": card_id,
            "versionKey": vkey,
            "finish": finish,
            "languages": sorted(info["languages"]),
            "reason": reason,
        }
        if merged:
            entry["mergedThirdParty"] = merged
        if conflicts:
            entry["conflictingThirdParty"] = conflicts
        review.append(entry)


def grouped_versions(card: dict, region: str, promo_map: dict, stats: Counter,
                     set_stamp: str | None = None, review: list[dict] | None = None,
                     fallback_finishes: tuple[str, ...] | None = None) -> list[dict]:
    """The card's versions, each with its printings by language.

    A version holds what its printings share: promo types, oversize, finishes and the TCGdex, Cardmarket and
    CardTrader ids of each finish. Each language holds its own TCGplayer ids, the home language's only, and whatever differs from the
    version, which is a variant TCGdex marks as printed in some languages only. pkmjson.printings() lays them out
    one printing per language and version again.
    """
    per_key: dict[str, dict[str, dict]] = {}
    per_lang_collisions: list[tuple[str, dict]] = []
    for lang in card["languages"]:
        lang_collisions: list[dict] = []
        found = tcgdex.versions(card, lang, promo_map, stats, set_stamp, lang_collisions, fallback_finishes)
        for col in lang_collisions:
            per_lang_collisions.append((lang, col))
        known = bool(found)
        if not found:
            found = {"": {"promos": set(), "oversized": False, "finishes": {}}}
        for key, version in found.items():
            ids = tcgdex.marketplace_ids(card, region, lang, version)
            facts = {"finishes": [f for f in tcgdex.FINISHES if f in version["finishes"]] if known else None}
            shared = {}
            if variants := {f: v["variantId"] for f, v in sorted(version["finishes"].items())
                            if v.get("variantId") and v["variantId"] != tcgdex.GENERATED}:
                shared["tcgdexVariantIds"] = variants
            shared.update({k: ids[k] for k in ("cardmarketProductIds", "cardtraderIds") if k in ids})
            facts["identifiers"] = shared
            facts["own"] = {k: v for k, v in ids.items() if k == "tcgplayerProductIds"}
            facts["version"] = version
            per_key.setdefault(key, {})[lang] = facts
    if review is not None and per_lang_collisions:
        _append_collision_reviews(region, card["id"], per_lang_collisions, review)
    out = []
    for key, langs in sorted(per_key.items()):
        # What most of the languages have is the version's; the others say how they differ.
        common = Counter(json.dumps([f["finishes"], f["identifiers"]], sort_keys=True) for f in langs.values())
        finishes, identifiers = json.loads(common.most_common(1)[0][0])
        version = next(iter(langs.values()))["version"]
        entry: dict = {}
        if key:
            entry["key"] = key
        if version["promos"]:
            entry["promoTypes"] = [{"name": n, "category": c} for n, c in sorted(version["promos"])]
        if version["oversized"]:
            entry["oversized"] = True
        # TCGdex knows no variant of the card: its finishes are not known, not none.
        entry["finishes"] = finishes
        if identifiers:
            entry["identifiers"] = identifiers
        printings = {}
        for lang, facts in langs.items():
            own: dict = {}
            if facts["finishes"] != finishes:
                own["finishes"] = facts["finishes"]
            ids = {k: v for k, v in facts["identifiers"].items() if identifiers.get(k) != v}
            ids.update({k: None for k in identifiers if k not in facts["identifiers"]})
            ids.update(facts["own"])
            if ids:
                own["identifiers"] = ids
            if number := (card.get("localIds") or {}).get(lang):
                own["localId"] = number
            printings[lang] = own
        entry["printings"] = printings
        out.append(entry)
    return out


def card_record(card: dict, region: str, promo_map: dict, stats: Counter,
                set_stamp: str | None = None, review: list[dict] | None = None,
                fallback_finishes: tuple[str, ...] | None = None,
                extra_images: tuple[str, ...] = ()) -> dict:
    card = tcgdex.normalize_card_gameplay(card, region)
    record = {"id": card["id"], "localId": card["localId"]}
    record.update({k: card[k] for k in CARD_FIELDS if k in card})
    # The languages TCGdex has an image in. The image is https://assets.tcgdex.net/<language>/<serie>/<set>/<number>.
    known_images = set(card.get("images") or ()) | set(extra_images)
    if images := [lang for lang in card["languages"] if lang in known_images]:
        record["imageLanguages"] = images
    record["versions"] = grouped_versions(card, region, promo_map, stats, set_stamp, review, fallback_finishes)
    return record


def set_entry(previous: dict | None, s: dict, region: str, groups: list[int]) -> dict:
    """A set's sets.json entry: the keys this tool owns, from TCGdex, and the others kept from `previous`."""
    third = s.get("thirdParty") or {}
    identifiers = {}
    if ids := sorted({*groups, *([third["tcgplayer"]] if third.get("tcgplayer") else [])}):
        identifiers["tcgplayerGroupIds"] = ids
    if third.get("cardmarket"):
        identifiers["cardmarketExpansionIds"] = [third["cardmarket"]]
    facts = {"name": s["name"], "releaseDate": s["releaseDate"], "cardCount": s["cardCount"]}
    facts.update({k: s[k] for k in ("abbreviations", "tcgOnline", "logos", "symbol") if s.get(k)})
    entry = {"region": region, "set": s["id"]}
    if previous and "uuid" in previous:
        entry["uuid"] = previous["uuid"]
    entry["serie"] = s["serie"] if s["serie"] != "null" else s["serieFile"]
    if identifiers:
        entry["identifiers"] = identifiers
    entry["tcgdex"] = facts
    entry["languages"] = (previous or {}).get("languages", {})
    return entry


def set_stamp_errors(set_stamps: dict[tuple[str, str], str], kept: dict, promo_map: dict) -> list[str]:
    """What is wrong with mappings/set_stamps.json: a set TCGdex does not list, or a stamp that is no promo type."""
    known = {name for name, _ in promo_map.values()}
    errors = [f"mappings/set_stamps.json names {region}/{set_id}, which TCGdex does not list"
              for region, set_id in sorted(set_stamps) if (region, set_id) not in kept]
    errors += [f"mappings/set_stamps.json gives {region}/{set_id} {name}, which is no promo type of "
               "mappings/promo_types.csv" for (region, set_id), name in sorted(set_stamps.items()) if name not in known]
    return errors


def _merge_dict_field(base: object, extra: object) -> object:
    if isinstance(base, dict) and isinstance(extra, dict):
        return {**base, **extra}
    return base if base is not None else extra


def _merge_language_supplement(base: dict, extra: dict) -> dict:
    """Merge a cross-set regional release (such as French pl4-AR1..AR9 filed under Supreme Victors) into its home
    card. ``extra`` carries languages disjoint from ``base``."""
    merged = dict(base)
    merged["languages"] = [*base["languages"], *(lang for lang in extra["languages"] if lang not in base["languages"])]
    merged["images"] = {**(base.get("images") or {}), **(extra.get("images") or {})}
    for key in ("name", "effect", "description", "evolveFrom"):
        if key in extra:
            merged[key] = _merge_dict_field(base.get(key), extra[key])
    if isinstance(extra.get("item"), dict):
        item = dict(base.get("item") or {})
        for key in ("name", "effect"):
            if key in extra["item"]:
                item[key] = _merge_dict_field(item.get(key), extra["item"][key])
        merged["item"] = item
    for list_key in ("attacks", "abilities"):
        base_items = base.get(list_key) or []
        extra_items = extra.get(list_key) or []
        if extra_items and len(base_items) == len(extra_items):
            merged[list_key] = [
                {**b, **{k: _merge_dict_field(b.get(k), e[k]) for k in ("name", "effect") if k in e}}
                for b, e in zip(base_items, extra_items, strict=True)
            ]
    return merged


def _fitting_text(text: dict, card: dict, lang: str) -> dict:
    """What of `text`, one language of a TCGdex record, is sure to be `card`'s. TCGdex lays a language's text out on
    the card it files it under, so its attacks can be cut short, padded or named "0": they are kept only when there
    is one for each of the card's. So are its abilities. Text of a kind the card has none of is left out."""
    out = {"languages": [lang], "images": text.get("images") or {}, "name": text["name"]}
    if "effect" in text and (card.get("effect") or card["category"] != "Pokemon"):
        out["effect"] = text["effect"]
    if "evolveFrom" in text and card.get("evolveFrom"):
        out["evolveFrom"] = text["evolveFrom"]
    if "description" in text and card["category"] == "Pokemon":
        out["description"] = text["description"]
    for key in ("attacks", "abilities"):
        named = [m for m in text.get(key) or [] if (name := (m.get("name") or {}).get(lang)) and not name.isdigit()]
        if named and len(named) == len(card.get(key) or []):
            out[key] = named
    return out


def renumber_language(cards: dict[str, dict], lang: str, numbers: dict[str, dict], region: str, set_id: str,
                      review: list[dict]) -> None:
    """Put a set's `lang` text on the cards it names, in place, where mappings/market_numbers.json says that language
    numbers them otherwise. `cards` is {number: card} and `numbers` {number: {"localId", "name"}}: the number the
    language prints on that card, and its name.

    TCGdex files such a text under the card's number or under the printed one, card by card. The name says which:
    the text with the mapped name is the card's. A card whose text is under neither gets the mapped name alone. A
    text filed under a mapped card that names none of them is left out, and `review` says so."""
    def named(number: str, name: str) -> bool:
        text = (cards.get(number, {}).get("name") or {}).get(lang)
        return bool(text) and tcgdex.normalize_species_name(text) == tcgdex.normalize_species_name(name)

    def note(number: str, reason: str) -> None:
        review.append({"region": region, "card": f"{set_id}-{number}", "languages": [lang], "reason": reason})

    found: dict[str, str | None] = {}
    for number, entry in numbers.items():
        if number in cards:
            found[number] = next((n for n in (number, entry["localId"]) if named(n, entry["name"])), None)
        else:
            note(number, "in mappings/market_numbers.json but not in TCGdex")
    texts = {n: tcgdex.only_language(cards[n], lang) for n in found.values() if n}
    for number in sorted({*found, *texts}):
        if number not in texts and tcgdex._has_lang(cards[number], lang):
            note(number, "left out this language's text: it names a card mappings/market_numbers.json does not have")
        cards[number] = tcgdex.strip_language(cards[number], lang)
    for number, source in found.items():
        entry, card = numbers[number], cards[number]
        if source is None:
            extra = {"languages": [lang], "name": {lang: entry["name"]}}
            note(number, "TCGdex has no text of this language's card; named by mappings/market_numbers.json")
        else:
            extra = _fitting_text(texts[source], card, lang)
            if source != entry["localId"]:
                # An image link is built from the printed number, and TCGdex files this one under another.
                extra["images"] = {}
        cards[number] = {**_merge_language_supplement(card, extra),
                         "localIds": {**(card.get("localIds") or {}), lang: entry["localId"]}}


def build(dump: Path, sets_path: Path, groups: dict[tuple[str, str], list[int]],
          set_metadata: dict | None = None,
          finishes_map: dict[str, tuple[str, ...]] | None = None,
          images_map: dict[str, tuple[str, ...]] | None = None,
          market_numbers: dict[str, dict[str, dict[str, dict]]] | None = None):
    """(series, sets, card files {(region, set): body}, review, stats) from a dump, sets.json as it is, and the
    TCGplayer groups the mapping ties to each set."""
    raw_series, raw_sets, raw_cards = tcgdex.load_dump(dump)
    promo_map = tcgdex.load_promo_map()
    set_stamps = tcgdex.load_set_stamps()
    finishes = tcgdex.load_finishes() if finishes_map is None else finishes_map
    extra_images = tcgdex.load_images() if images_map is None else images_map
    metadata = tcgdex.load_set_metadata() if set_metadata is None else set_metadata
    numbering = tcgdex.load_market_numbers() if market_numbers is None else market_numbers
    series_overrides = metadata.get("seriesNames") or {}
    id_overrides = metadata.get("duplicateSetIdOverrides") or {}
    excluded_empty = metadata.get("excludedEmptySets") or {}
    type_overrides = metadata.get("setTypes") or {}
    market_overrides = metadata.get("markets") or {}
    parent_sets = metadata.get("parentSets") or {}
    correspondences = tcgdex.symmetric_correspondences(metadata.get("setCorrespondences") or {})
    stats: Counter = Counter()
    series = {}
    for s in sorted((tcgdex.normalize_serie_languages(r) for r in raw_series), key=lambda s: (s["folder"], serie_key(s))):
        region = tcgdex.region_of(s["folder"])
        sid = serie_key(s)
        key = f"{region}/{sid}"
        name = {**(series_overrides.get(key) or {}), **(s.get("name") or {})}
        series[key] = {"region": region, "serie": sid, "game": tcgdex.set_game(sid), "name": name}
    kept_raw, review = kept_sets(raw_sets, id_overrides)
    if excluded_empty:
        excluded_card_counts: Counter[str] = Counter()
        for raw_card in raw_cards:
            region = tcgdex.region_of(raw_card["folder"])
            set_id = raw_card["setFile"] if id_overrides.get(f"{region}/{raw_card['setFile']}") == raw_card["set"] else raw_card["set"]
            skey = f"{region}/{set_id}"
            if skey in excluded_empty:
                excluded_card_counts[skey] += 1
        if excluded_card_counts:
            errors = [
                f"mappings/set_metadata.json excludes {skey}, which now has {n} card(s) in TCGdex"
                for skey, n in sorted(excluded_card_counts.items())
            ]
            raise SystemExit("\n".join(errors))
        kept_raw = {k: v for k, v in kept_raw.items() if f"{k[0]}/{k[1]}" not in excluded_empty}
    # Track canonical languages a set gained from an alias (e.g. Pocket's pt-br -> pt) so cards in that set whose
    # name already used the canonical code (such as B2a's 103 pt cards) are published consistently with dump_tcgdex.ts.
    aliased_set_langs: dict[tuple[str, str], set[str]] = {}
    kept = {}
    for key, s in kept_raw.items():
        norm_s = tcgdex.normalize_set_languages(s)
        kept[key] = norm_s
        if isinstance(s.get("name"), dict) and isinstance(norm_s.get("name"), dict):
            if added := set(norm_s["name"]) - set(s["name"]):
                aliased_set_langs[key] = added
    if errors := set_stamp_errors(set_stamps, kept, promo_map):
        raise SystemExit("\n".join(errors))
    previous = read_json(sets_path) if sets_path.exists() else {}
    # Preserve non-TCGdex sealed-only sets from previous sets.json, while pruning deleted/excluded TCGdex sets.
    kept_keys = {f"{region}/{set_id}" for region, set_id in kept}
    sets = {}
    for key, entry in sorted(previous.items()):
        if key in excluded_empty:
            continue
        if "tcgdex" in entry:
            if key not in kept_keys:
                review.append({"region": entry["region"], "set": entry["set"],
                               "reason": "pruned TCGdex set absent from upstream dump"})
            continue
        sets[key] = entry
    for (region, set_id), s in kept.items():
        key = f"{region}/{set_id}"
        sets[key] = set_entry(previous.get(key), s, region, groups.get((region, set_id), []))
    sets = dict(sorted(sets.items()))
    valid_set_files = {(region, s["file"]) for (region, _), s in kept.items()}
    home_cards: dict[tuple[str, str], dict] = {}
    supplements: list[tuple[str, dict]] = []
    for raw_card in sorted(raw_cards, key=lambda c: (c["folder"], c["set"], c["setFile"], c["id"])):
        card = tcgdex.normalize_card_languages(raw_card)
        region = tcgdex.region_of(card["folder"])
        if id_overrides.get(f"{region}/{card['setFile']}") == card["set"]:
            card = {**card, "set": card["setFile"], "id": f"{card['setFile']}-{card['localId']}"}
        home = kept.get((region, card["set"]))
        if home is None or (region, card["setFile"]) not in valid_set_files:
            review.append({"region": region, "card": card["id"], "file": card["setFile"],
                           "reason": "filed under a set file that declares another file's set id"})
            continue
        if card["setFile"] != home["file"]:
            supplements.append((region, card))
            continue
        if unlocked := aliased_set_langs.get((region, card["set"])):
            names = card.get("name") if isinstance(card.get("name"), dict) else {}
            extra_langs = [lang for lang in names if lang in unlocked and names[lang] and lang not in card["languages"]]
            if extra_langs:
                card = {**card, "languages": [*card["languages"], *extra_langs]}
        if not card["languages"]:
            fallback = [lang for lang, val in (card.get("name") or {}).items() if val]
            if not fallback:
                review.append({"region": region, "card": card["id"],
                               "reason": "named in no language its set is published in"})
                continue
            card = {**card, "languages": fallback}
        if (region, card["id"]) in home_cards:
            review.append({"region": region, "card": card["id"], "reason": "card id listed twice"})
            continue
        home_cards[region, card["id"]] = card
    for region, card in supplements:
        if not card["languages"]:
            review.append({"region": region, "card": card["id"],
                           "reason": "named in no language its set is published in"})
            continue
        base = home_cards.get((region, card["id"]))
        if base is None or not set(card["languages"]).isdisjoint(base["languages"]):
            review.append({"region": region, "card": card["id"], "file": card["setFile"],
                           "reason": "filed under a set file that declares another file's set id"})
            continue
        home_cards[region, card["id"]] = _merge_language_supplement(base, card)
    cards_by_set: dict[tuple[str, str], list[tuple[str, str]]] = defaultdict(list)
    for region, card_id in sorted(home_cards):
        cards_by_set[region, home_cards[region, card_id]["set"]].append((region, card_id))
    for _key, entry in sorted(sets.items()):
        region, set_id = entry["region"], entry["set"]
        card_keys = cards_by_set.get((region, set_id), ())
        tcg = entry.get("tcgdex") or {}
        phantom_cards = tcgdex.is_phantom_zh_cn_set(home_cards[k] for k in card_keys)
        has_any_zh_cn = any(tcgdex._has_lang(home_cards[k], "zh-cn") for k in card_keys)
        phantom_meta = tcgdex.phantom_zh_cn_set_fields(tcg) if (phantom_cards or not has_any_zh_cn) else []
        if phantom_cards or phantom_meta:
            stripped = 0
            if phantom_cards:
                for k in card_keys:
                    if tcgdex._has_lang(home_cards[k], "zh-cn"):
                        home_cards[k] = tcgdex.strip_language(home_cards[k], "zh-cn")
                        stripped += 1
            for field in ("name", "releaseDate", "logos"):
                if field in phantom_meta or (phantom_cards and isinstance(tcg.get(field), dict) and "zh-cn" in tcg[field]):
                    if rem := {k: v for k, v in tcg[field].items() if k != "zh-cn"}:
                        tcg[field] = rem
                    else:
                        tcg.pop(field)
            review.append({"region": region, "set": set_id, "language": "zh-cn", "cards": stripped,
                           "reason": tcgdex.COPIED_TEXT})
    for k in list(home_cards):
        home_cards[k] = tcgdex.normalize_card_gameplay(home_cards[k], k[0])
    species_names = tcgdex.load_species_names()
    te_names = tcgdex.load_trainer_energy_names()
    extra_species = tcgdex.build_extra_species_names(home_cards.values())
    for (region, set_id), card_keys in sorted(cards_by_set.items()):
        if region != "asia":
            continue
        # Judged on the text as TCGdex files it: once the mapped texts are on their own cards, a set that numbers
        # its cards by market no longer looks like one, and a text left behind would pass for its card's.
        bad_by_id = tcgdex.set_colliding_languages(
            (home_cards[k] for k in card_keys), species_names, te_names, extra_species,
        )
        for lang, numbers in sorted(numbering.get(f"{region}/{set_id}", {}).items()):
            numbered = {home_cards[k]["localId"]: home_cards[k] for k in card_keys}
            renumber_language(numbered, lang, numbers, region, set_id, review)
            for c in numbered.values():
                home_cards[region, c["id"]] = c
                if c["localId"] in numbers and c["id"] in bad_by_id:   # its text is its own now
                    bad_by_id[c["id"]] = [code for code in bad_by_id[c["id"]] if code != lang]
        for region, card_id in card_keys:
            if bad_langs := bad_by_id.get(card_id):
                card = home_cards[region, card_id]
                for lang in bad_langs:
                    card = tcgdex.strip_language(card, lang)
                home_cards[region, card_id] = card
                review.append({"region": region, "card": card_id, "languages": bad_langs,
                               "reason": tcgdex.OTHER_CARD})
    files: dict[tuple[str, str], dict] = {}
    seen = set(home_cards)
    for (region, _), card in sorted(home_cards.items()):
        body = files.setdefault((region, card["set"]), {"region": region, "set": card["set"], "cards": []})
        ck = f"{region}/{card['id']}"
        body["cards"].append(card_record(
            card, region, promo_map, stats, set_stamps.get((region, card["set"])), review,
            finishes.get(ck), extra_images.get(ck, ()),
        ))
    for body in files.values():
        body["cards"].sort(key=lambda c: natural(c["localId"]))
    # Stamp taxonomy, canonical releaseDate, and cardDataStatus on every set after phantom-language cleanup.
    owned_fields = ("game", "setType", "market", "parentSet", "correspondingSets", "releaseDate", "cardDataStatus")
    for key, entry in sets.items():
        region, set_id, serie = entry["region"], entry["set"], entry.get("serie")
        tcg = entry.get("tcgdex") or {}
        rd = tcgdex.canonical_release_date(tcg.get("releaseDate"), region)
        n_cards = len((files.get((region, set_id)) or {}).get("cards") or ())
        official_count = (tcg.get("cardCount") or {}).get("official")
        status = tcgdex.card_data_status(n_cards, official_count)
        stamped: dict = {
            "game": tcgdex.set_game(serie),
            "setType": tcgdex.set_type(region, set_id, serie, type_overrides),
            "market": tcgdex.set_market(region, set_id, serie, market_overrides),
        }
        if parent := parent_sets.get(key):
            stamped["parentSet"] = parent
        if corr := correspondences.get(key):
            stamped["correspondingSets"] = corr
        if rd:
            stamped["releaseDate"] = rd
        stamped["cardDataStatus"] = status
        reordered = {}
        inserted = False
        for k, v in entry.items():
            if k in owned_fields:
                continue
            reordered[k] = v
            if k == "serie":
                reordered.update(stamped)
                inserted = True
        if not inserted:
            reordered.update(stamped)
        sets[key] = reordered
    stats["cards"] = len(seen)
    stats["versions"] = sum(len(c["versions"]) for b in files.values() for c in b["cards"])
    stats["null_finish_versions"] = sum(
        v.get("finishes") is None for b in files.values() for c in b["cards"] for v in c["versions"]
    )
    stats["printings"] = sum(len(v["printings"]) for b in files.values() for c in b["cards"] for v in c["versions"])
    return series, sets, files, review, stats


def natural(local_id: str) -> tuple:
    """'2' before '10', and 'SWSH020' after 'SWSH019': the digits of a number compare as numbers."""
    return tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in __import__("re").findall(r"\d+|\D+", local_id))


def mapped_groups(path: Path = MAPPINGS / "tcgplayer_groups.json") -> dict[tuple[str, str], list[int]]:
    out: dict[tuple[str, str], list[int]] = defaultdict(list)
    for m in read_json(path):
        out[m["region"], m["set"]].append(m["groupId"])
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dump", default=tcgdex.DUMP, type=Path)
    parser.add_argument("--sets", default=SETS, type=Path)
    parser.add_argument("--series", default=SERIES, type=Path)
    parser.add_argument("--cards", default=CARDS, type=Path)
    parser.add_argument("--review", default=REVIEW, type=Path)
    parser.add_argument("--translations", default=TRANSLATIONS, type=Path)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if not (args.dump / "cards.jsonl").exists():
        print(f"no TCGdex dump in {args.dump}: run tools/sync_tcgdex.sh", file=sys.stderr)
        return 1
    series, sets, files, review, stats = build(args.dump, args.sets, mapped_groups())
    print(f"{len(series)} series, {len(sets)} sets, {stats['cards']} cards, {stats['printings']} printings, "
          f"{stats['null_finish_versions']}/{stats['versions']} versions with finishes=null, "
          f"{len(review)} to review")
    if args.dry_run:
        return 0
    write_json(args.series, series, indent=1)
    write_json(args.sets, sets, indent=1)
    stale = {p for p in args.cards.rglob("*.json")}
    for (region, set_id), body in files.items():
        path = args.cards / f"{region}/{set_id}.json"
        write_cards(path, body)
        stale.discard(path)
    for path in stale:
        path.unlink()
    write_json(args.review / "tcgdex.json", review, indent=1)
    write_json(args.translations, tcgdex.load_translations(args.dump), indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
