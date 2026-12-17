"""The card spine as a whole: its checks and the release records built from it.

The spine is sets/series.json, sets/sets.json, data/cards/ and data/sealed/, with the UUIDs data/uuids/ keeps
(uuids.Spine holds it all). This module checks what ties them together, and flattens them into the release files'
records: AllSets, AllCards, AllPrintings and AllProducts.
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

import legality
import mechanics
import uuids
from pkmjson import ROOT, asset_language, flatten, pool_of, printings, read_json

ASSETS = "https://assets.tcgdex.net"


def _schema(name: str) -> dict:
    return read_json(ROOT / "schema" / name)


HOME = {"international": "en", "asia": "ja"}


def printing_index(spine: uuids.Spine) -> dict[tuple[str, str, str, str], dict]:
    """{(region, TCGdex card id, TCGdex variant id, language): printing}: what a product's card item names, in each
    language. An item's variant is the same in every language."""
    out = {}
    for body in spine.cards.values():
        for card in body["cards"]:
            for p in printings(card):
                for variant in (p.get("identifiers") or {}).get("tcgdexVariantIds", {}).values():
                    out[body["region"], card["id"], variant, p["language"]] = p
    return out


def printing_of(index: dict, region: str, item: dict, language: str) -> dict | None:
    """The printing a card item is in a release of this language, else in the tree's home language."""
    card, variant = item["tcgdexCardId"], item["tcgdexVariantId"]
    return index.get((region, card, variant, language)) or index.get((region, card, variant, HOME[region]))


def card_errors(spine: uuids.Spine) -> list[str]:
    """data/cards/ against its schema, and each file, card and printing where and once."""
    errors = []
    schema = Draft202012Validator(_schema("cards.schema.json"), format_checker=FormatChecker())
    seen: Counter = Counter()
    for key, body in sorted(spine.cards.items()):
        where = f"data/cards/{key}.json"
        found = [f"{where}: {e.json_path}: {e.message}" for e in schema.iter_errors(body)]
        errors += found[:20]
        if found:
            continue
        if f"{body['region']}/{body['set']}" != key:
            errors.append(f"{where}: holds {body['region']}/{body['set']}, not {key}")
        if key not in spine.sets:
            errors.append(f"{where}: set {key} is not in sets/sets.json")
        for card in body["cards"]:
            if not card["id"].startswith(f"{body['set']}-"):
                errors.append(f"{where}: card {card['id']} is not of set {body['set']}")
            seen[body["region"], card["id"]] += 1
            ids = [p["id"] for p in printings(card)]
            for dup in sorted({i for i in ids if ids.count(i) > 1}):
                errors.append(f"{where}: printing {dup} twice")
    errors += [f"card {r}/{c} is in data/cards/ {n} times" for (r, c), n in sorted(seen.items()) if n > 1]
    import tcgdex

    for key, s in sorted(spine.series.items()):
        if not any(v for v in (s.get("name") or {}).values()):
            errors.append(f"sets/series.json: {key}: empty name")
        want_game = tcgdex.set_game(s.get("serie"))
        if s.get("game") != want_game:
            errors.append(f"sets/series.json: {key}: game is {s.get('game')!r}, not {want_game!r}")
    pocket_types = ("pocket_expansion", "pocket_promo")
    asia_markets = ("jp", "cn", "tw", "sea")
    for key, s in sorted(spine.sets.items()):
        if s.get("serie") and f"{s['region']}/{s['serie']}" not in spine.series:
            errors.append(f"sets/sets.json: {key}: serie {s['serie']} is not in sets/series.json")
        want_game = tcgdex.set_game(s.get("serie"))
        if s.get("game") != want_game:
            errors.append(f"sets/sets.json: {key}: game is {s.get('game')!r}, not {want_game!r}")
        st, mkt = s.get("setType"), s.get("market")
        if st not in tcgdex.SET_TYPES:
            errors.append(f"sets/sets.json: {key}: invalid setType {st!r}")
        elif (want_game == "pocket") != (st in pocket_types):
            errors.append(f"sets/sets.json: {key}: setType {st!r} does not match game {want_game!r}")
        if mkt not in tcgdex.MARKETS:
            errors.append(f"sets/sets.json: {key}: invalid market {mkt!r}")
        elif want_game == "pocket" and mkt != "global":
            errors.append(f"sets/sets.json: {key}: Pocket set must have market 'global', not {mkt!r}")
        elif want_game == "tcg" and s["region"] == "international" and mkt != "international":
            errors.append(f"sets/sets.json: {key}: international TCG set must have market 'international', not {mkt!r}")
        elif want_game == "tcg" and s["region"] == "asia" and mkt not in asia_markets:
            errors.append(f"sets/sets.json: {key}: Asian set must have Asian market, not {mkt!r}")
        parent = s.get("parentSet")
        if st == "subset" and not parent:
            errors.append(f"sets/sets.json: {key}: subset is missing parentSet")
        if parent is not None and st != "subset":
            errors.append(f"sets/sets.json: {key}: non-subset (setType={st!r}) must not carry parentSet")
        if parent is not None:
            if parent == key:
                errors.append(f"sets/sets.json: {key}: parentSet cannot reference itself")
            elif parent not in spine.sets:
                errors.append(f"sets/sets.json: {key}: parentSet {parent} is not in sets/sets.json")
            else:
                parent_entry = spine.sets[parent]
                if parent_entry["region"] != s["region"] or parent_entry.get("game") != s.get("game"):
                    errors.append(f"sets/sets.json: {key}: parentSet {parent} has mismatched region/game")
                if parent_entry.get("setType") == "subset":
                    errors.append(f"sets/sets.json: {key}: parentSet {parent} cannot itself be a subset")
        if (corr := s.get("correspondingSets")) is not None:
            if not corr or corr != sorted(set(corr)):
                errors.append(f"sets/sets.json: {key}: correspondingSets must be non-empty, unique, and sorted")
            for target in corr:
                if target not in spine.sets:
                    errors.append(f"sets/sets.json: {key}: correspondingSet {target} is not in sets/sets.json")
                    continue
                other = spine.sets[target]
                if other["region"] == s["region"]:
                    errors.append(f"sets/sets.json: {key}: correspondingSet {target} is in the same region")
                if other.get("game") != s.get("game"):
                    errors.append(f"sets/sets.json: {key}: correspondingSet {target} has mismatched game")
                if key not in (other.get("correspondingSets") or ()):
                    errors.append(f"sets/sets.json: {key}: correspondingSet {target} does not link back to {key}")
        if tcg := s.get("tcgdex"):
            want_rd = tcgdex.canonical_release_date(tcg.get("releaseDate"), s["region"])
            if want_rd and s.get("releaseDate") != want_rd:
                errors.append(f"sets/sets.json: {key}: releaseDate is {s.get('releaseDate')!r}, not {want_rd!r}")
            n_cards = len((spine.cards.get(key) or {}).get("cards") or ())
            want_status = tcgdex.card_data_status(n_cards, (tcg.get("cardCount") or {}).get("official"))
            if s.get("cardDataStatus") != want_status:
                errors.append(f"sets/sets.json: {key}: cardDataStatus is {s.get('cardDataStatus')!r}, "
                              f"not {want_status!r}")
    return errors


def link_errors(spine: uuids.Spine) -> list[str]:
    """Every card a product holds is a printing of the spine, with the same TCGplayer product, and every set a booster
    pack can hold is a set of the spine."""
    errors = []
    index = printing_index(spine)
    for family in spine.families:
        d = family.data
        where = f"data/sealed/{d['region']}/{d['set']}/{d['id']}.json"
        items = list(d["contents"].get("cards", [])) + [i for r in d["releases"]
                                                         for i in r.get("contents", {}).get("cards", [])]
        for item in items:
            printing = printing_of(index, d["region"], item, HOME[d["region"]])
            if printing is None:
                errors.append(f"{where}: no printing of {d['region']}/{item['tcgdexCardId']} has TCGdex variant "
                              f"{item['tcgdexVariantId']}")
                continue
            tcgplayer = set((printing.get("identifiers") or {}).get("tcgplayerProductIds", {}).values())
            if "tcgplayerProductId" in item and tcgplayer and item["tcgplayerProductId"] not in tcgplayer:
                errors.append(f"{where}: {item['tcgdexCardId']} names TCGplayer product {item['tcgplayerProductId']}, "
                              f"its printing {printing['id']} {sorted(tcgplayer)}")
        for r in d["releases"]:
            for p in pool_of(d, r):
                if f"{p['region']}/{p['set']}" not in spine.sets:
                    errors.append(f"{where}: its pool names {p['region']}/{p['set']}, which is not in sets/sets.json")
    return sorted(set(errors))


def oracle_split_errors(spine: uuids.Spine, path=None, te_names_path=None) -> list[str]:
    """Check mappings/oracle_splits.json against the spine: every named card exists, split groups stay within one
    (game, category, canonical English name), no English split or trainerTypeFix is bypassed by a shared raw English
    fingerprint, every enNameOverride names a valid English card of the same game/category, and every multi-oracle
    English Trainer/Energy canonical name is explained by ``splits`` or Basic vs Special Energy."""
    import tcgdex
    from pkmjson import MAPPINGS

    splits_path = MAPPINGS / "oracle_splits.json" if path is None else path
    try:
        overrides = tcgdex.load_oracle_splits(splits_path)
    except (OSError, ValueError) as exc:
        return [str(exc)]
    names_path = MAPPINGS / "trainer_energy_names.csv" if te_names_path is None else te_names_path
    try:
        te_names = tcgdex.load_trainer_energy_names(names_path)
    except (OSError, ValueError) as exc:
        return [str(exc)]
    views: dict[str, dict] = {}
    en_fps: dict[str, list[str]] = {}
    by_te_name: dict[tuple[str, str, str], list[tuple[str, dict]]] = {}
    for body in spine.cards.values():
        serie = (spine.sets.get(f"{body['region']}/{body['set']}") or {}).get("serie")
        for card in body["cards"]:
            view = uuids.card_view(card, body["region"], serie)
            key = f"{body['region']}/{card['id']}"
            views[key] = view
            if tcgdex.canonical_language(view["languages"]) == "en":
                en_fps.setdefault(tcgdex.fingerprint(view, "en"), []).append(key)
                if view["category"] in ("Trainer", "Energy"):
                    ek = tcgdex._energy_kind(view, "en") if view["category"] == "Energy" else None
                    name = tcgdex._canonical_te_name(view["category"], tcgdex.text(view.get("name"), "en") or "", ek)
                    if name:
                        by_te_name.setdefault((tcgdex.game(view), view["category"], name), []).append((key, view))
    errors = []
    by_group: dict[str, set[tuple[str, str, str]]] = {}
    group_oracles: dict[str, set[str | None]] = {}
    for card_key, group in sorted(overrides.splits.items()):
        view = views.get(card_key)
        if view is None:
            errors.append(f"{splits_path}: split {group!r} names missing card {card_key}")
            continue
        if view["category"] not in ("Trainer", "Energy"):
            errors.append(f"{splits_path}: split {group!r} card {card_key} is not a Trainer/Energy")
            continue
        group_oracles.setdefault(group, set()).add(view.get("oracleId"))
        if tcgdex.canonical_language(view["languages"]) == "en":
            ek = tcgdex._energy_kind(view, "en") if view["category"] == "Energy" else None
            cname = tcgdex._canonical_te_name(view["category"], tcgdex.text(view.get("name"), "en") or "", ek)
            by_group.setdefault(group, set()).add((tcgdex.game(view), view["category"], cname))
            fp = tcgdex.fingerprint(view, "en")
            for peer in en_fps.get(fp, []):
                if overrides.splits.get(peer) != group:
                    errors.append(f"{splits_path}: split {group!r} card {card_key} shares raw fingerprint with {peer}")
        else:
            guessed = tcgdex.guess_en_te_name(view, te_names, overrides)
            if guessed is None:
                errors.append(f"{splits_path}: split {group!r} non-English card {card_key} has no resolved English name")
                continue
            by_group.setdefault(group, set()).add((tcgdex.game(view), view["category"], guessed[0]))
    for group, identities in sorted(by_group.items()):
        if len(identities) > 1:
            errors.append(f"{splits_path}: split {group!r} spans multiple cards {sorted(identities)}")
    for group, oracles in sorted(group_oracles.items()):
        if len(oracles) > 1:
            errors.append(f"{splits_path}: split {group!r} cards span {len(oracles)} oracles")
    for card_key, fixed in sorted(overrides.trainer_type_fixes.items()):
        view = views.get(card_key)
        if view is None:
            errors.append(f"{splits_path}: trainerTypeFixes names missing card {card_key}")
            continue
        if view["category"] != "Trainer":
            errors.append(f"{splits_path}: trainerTypeFixes card {card_key} is not a Trainer")
            continue
        if tcgdex.canonical_language(view["languages"]) == "en":
            fp = tcgdex.fingerprint(view, "en")
            for peer in en_fps.get(fp, []):
                if overrides.trainer_type_fixes.get(peer) != fixed:
                    errors.append(f"{splits_path}: trainerTypeFixes card {card_key} shares raw fingerprint with {peer}")
    for card_key in sorted(overrides.en_name_overrides):
        view = views.get(card_key)
        if view is None:
            errors.append(f"{splits_path}: enNameOverrides names missing card {card_key}")
            continue
        if view["category"] not in ("Trainer", "Energy") or tcgdex.canonical_language(view["languages"]) == "en":
            errors.append(f"{splits_path}: enNameOverrides card {card_key} is not a non-English Trainer/Energy")
            continue
        guessed = tcgdex.guess_en_te_name(view, te_names, overrides)
        if guessed is None or (tcgdex.game(view), view["category"], guessed[0]) not in by_te_name:
            errors.append(f"{splits_path}: enNameOverrides card {card_key} targets unknown English card "
                          f"{overrides.en_name_overrides[card_key]!r}")
    for (g, cat, name), items in sorted(by_te_name.items()):
        oracle_ids = {view.get("oracleId") for _, view in items}
        if len(oracle_ids) <= 1:
            continue
        by_bucket: dict[tuple[str | None, str | None], set[str | None]] = {}
        for card_key, view in items:
            kind = tcgdex._energy_kind(view, "en") if cat == "Energy" and name in tcgdex.BASIC_ENERGY_NAMES else None
            if cat == "Energy" and name in tcgdex.BASIC_ENERGY_NAMES and kind is None:
                errors.append(f"{splits_path}: {g}/{cat} {name!r} card {card_key} has unknown basic/special kind")
                continue
            bucket = (overrides.splits.get(card_key), kind)
            by_bucket.setdefault(bucket, set()).add(view.get("oracleId"))
        for bucket, bucket_oracles in sorted(by_bucket.items(), key=lambda kv: str(kv[0])):
            if len(bucket_oracles) > 1:
                errors.append(f"{splits_path}: unexplained split on {g}/{cat} {name!r} "
                              f"(bucket {bucket} has {len(bucket_oracles)} oracles)")
    return errors


def trainer_energy_name_errors(spine: uuids.Spine, path=None) -> list[str]:
    """Check mappings/trainer_energy_names.csv against the spine: file loads cleanly without collisions, only maps
    non-English names, and every mapped English name matches at least one English card of that category."""
    import tcgdex
    from pkmjson import MAPPINGS

    names_path = MAPPINGS / "trainer_energy_names.csv" if path is None else path
    try:
        te_names = tcgdex.load_trainer_energy_names(names_path)
    except (OSError, ValueError) as exc:
        return [str(exc)]
    en_te: set[tuple[str, str]] = set()
    for body in spine.cards.values():
        serie = (spine.sets.get(f"{body['region']}/{body['set']}") or {}).get("serie")
        for card in body["cards"]:
            view = uuids.card_view(card, body["region"], serie)
            if tcgdex.canonical_language(view["languages"]) == "en" and view["category"] in ("Trainer", "Energy"):
                ek = tcgdex._energy_kind(view, "en") if view["category"] == "Energy" else None
                cname = tcgdex._canonical_te_name(view["category"], tcgdex.text(view.get("name"), "en") or "", ek)
                if cname:
                    en_te.add((view["category"], cname))
    errors = []
    for cat, entries in sorted(te_names.items()):
        for (lang, name_key), en_name in sorted(entries.items()):
            if lang == "en":
                errors.append(f"{names_path}: {cat} row ({lang!r}, {name_key!r}) must not map English")
                continue
            forced = ("basic" if (cat == "Energy" and en_name.startswith("basic ")
                                  and en_name[6:] in tcgdex.BASIC_ENERGY_NAMES) else None)
            if cat == "Energy" and en_name.startswith("basic ") and forced is None:
                errors.append(f"{names_path}: {cat} row ({lang!r}, {name_key!r}) has invalid Basic Energy {en_name!r}")
                continue
            cname = tcgdex._canonical_te_name(cat, en_name, forced)
            if (cat, cname) not in en_te:
                errors.append(f"{names_path}: {cat} row ({lang!r}, {name_key!r}) targets unknown English card {en_name!r}")
    return errors


def language_integrity_errors(
    spine: uuids.Spine,
    species_names=None,
    te_names=None,
) -> list[str]:
    """Check language integrity across the spine: no non-canonical language aliases (such as ``pt-br``), every card
    printing language valid for its ``(region, game)``, no set carrying phantom ``zh-cn`` copied verbatim from
    ``zh-tw``, and no Asian card fusing colliding languages naming different cards."""
    import tcgdex
    from pkmjson import LANGUAGE_ALIASES, allowed_languages

    species = tcgdex.load_species_names() if species_names is None else species_names
    te = tcgdex.load_trainer_energy_names() if te_names is None else te_names
    views_by_set: dict[str, list[dict]] = {}
    errors = []
    for key, s in sorted(spine.series.items()):
        for lang in sorted(set(s.get("name") or ()) & set(LANGUAGE_ALIASES)):
            errors.append(f"sets/series.json: {key}: non-canonical language {lang}")
    for key, s in sorted(spine.sets.items()):
        game = "pocket" if s.get("serie") == tcgdex.POCKET_SERIE else "tcg"
        allowed = allowed_languages(s["region"], game)
        for lang in sorted(set(s.get("languages") or ()) & set(LANGUAGE_ALIASES)):
            errors.append(f"sets/sets.json: {key}: non-canonical language {lang} in languages")
        for lang in sorted((set(s.get("languages") or ()) - set(LANGUAGE_ALIASES)) - allowed):
            errors.append(f"sets/sets.json: {key}: language {lang} not allowed for {s['region']}/{game} in languages")
        tcg = s.get("tcgdex") or {}
        for field in ("name", "releaseDate", "logos"):
            val = tcg.get(field)
            if isinstance(val, dict):
                for lang in sorted(set(val) & set(LANGUAGE_ALIASES)):
                    errors.append(f"sets/sets.json: {key}: non-canonical language {lang} in tcgdex.{field}")
    for key, body in sorted(spine.cards.items()):
        serie = (spine.sets.get(key) or {}).get("serie")
        views_by_set[key] = [uuids.card_view(c, body["region"], serie) for c in body["cards"]]
        game = "pocket" if serie == tcgdex.POCKET_SERIE else "tcg"
        allowed = allowed_languages(body["region"], game)
        for card in body["cards"]:
            text_langs = {lang for d in tcgdex._localized_dicts(card) for lang in d}
            image_langs = set(card.get("imageLanguages") or ())
            printing_langs = {lang for v in card["versions"] for lang in v["printings"]}
            bad_aliases = sorted((text_langs | image_langs | printing_langs) & set(LANGUAGE_ALIASES))
            for lang in bad_aliases:
                errors.append(f"data/cards/{key}.json: {card['id']}: non-canonical language {lang}")
            for lang in sorted(((printing_langs | image_langs) - set(LANGUAGE_ALIASES)) - allowed):
                errors.append(f"data/cards/{key}.json: {card['id']}: language {lang} not allowed for "
                              f"{body['region']}/{game}")
    extra_species = tcgdex.build_extra_species_names(v for vs in views_by_set.values() for v in vs)
    for key, set_entry in sorted(spine.sets.items()):
        views = views_by_set.get(key) or []
        if views and tcgdex.is_phantom_zh_cn_set(views):
            errors.append(f"data/cards/{key}.json: phantom zh-cn copied verbatim from zh-tw with no zh-cn images")
        tcg_meta = set_entry.get("tcgdex") or {}
        if not any(tcgdex._has_lang(v, "zh-cn") for v in views):
            for field in tcgdex.phantom_zh_cn_set_fields(tcg_meta):
                errors.append(f"sets/sets.json: {key}: phantom zh-cn tcgdex.{field} copied verbatim from zh-tw")
            langs_meta = set_entry.get("languages") or {}
            zh_cn, zh_tw = langs_meta.get("zh-cn") or {}, langs_meta.get("zh-tw") or {}
            if (zh_cn.get("name") and zh_cn.get("name") == zh_tw.get("name")
                    and (not zh_cn.get("logo") or zh_cn.get("logoLanguage"))):
                errors.append(f"sets/sets.json: {key}: phantom zh-cn languages entry copied verbatim from zh-tw")
        if views and set_entry["region"] == "asia":
            for card_id, bad in sorted(tcgdex.set_colliding_languages(views, species, te, extra_species).items()):
                errors.append(f"data/cards/{key}.json: {card_id}: colliding language(s) {', '.join(bad)}")
        # Only a printing with its own number can take another card's: the card numbers of a set are unique.
        body = spine.cards.get(key) or {"cards": []}
        renumbered = {lang for c in body["cards"] for v in c["versions"] for lang, own in v["printings"].items()
                      if "localId" in own}
        for lang in sorted(renumbered):
            holder: dict[str, str] = {}
            for c in body["cards"]:
                for number in {v["printings"][lang].get("localId", c["localId"]) for v in c["versions"]
                               if lang in v["printings"]}:
                    if (other := holder.setdefault(number, c["id"])) != c["id"]:
                        errors.append(f"data/cards/{key}.json: {other} and {c['id']} both have number {number} in {lang}")
    return errors


def set_metadata_errors(
    spine: uuids.Spine,
    metadata_path=None,
    pack_pools_path=None,
    renames_path=None,
) -> list[str]:
    """Check mappings/set_metadata.json, mappings/pack_pools.json, and mappings/tcgdex_renames.json against
    sets/series.json and sets/sets.json: no stale keys, every set's taxonomy agrees with set_metadata.json, every
    correspondence targets a 'jp' set, every pack_pools.json extraSets subset agrees with parentSet, and every
    rename target exists."""
    import tcgdex
    from pkmjson import MAPPINGS

    meta_path = MAPPINGS / "set_metadata.json" if metadata_path is None else metadata_path
    pools_path = MAPPINGS / "pack_pools.json" if pack_pools_path is None else pack_pools_path
    ren_path = (MAPPINGS / "tcgdex_renames.json" if metadata_path is None else None) if renames_path is None else renames_path
    meta = tcgdex.load_set_metadata(meta_path)
    errors = []
    for skey in sorted(meta.get("seriesNames") or ()):
        if skey not in spine.series:
            errors.append(f"{meta_path}: seriesNames names missing series {skey}")
    for section in ("setNames", "setTypes", "markets"):
        for skey in sorted(meta.get(section) or ()):
            if skey not in spine.sets:
                errors.append(f"{meta_path}: {section} names missing set {skey}")
    for skey in sorted(meta.get("excludedEmptySets") or ()):
        if skey in spine.sets:
            errors.append(f"{meta_path}: excludedEmptySets names live set {skey}")
    parent_sets = meta.get("parentSets") or {}
    for child, parent in sorted(parent_sets.items()):
        if child not in spine.sets:
            errors.append(f"{meta_path}: parentSets names missing child set {child}")
        elif spine.sets[child].get("setType") != "subset":
            errors.append(f"{meta_path}: parentSets child {child} has setType {spine.sets[child].get('setType')!r}, "
                          f"expected 'subset'")
        if parent not in spine.sets:
            errors.append(f"{meta_path}: parentSets names missing parent set {parent}")
    raw_corr = meta.get("setCorrespondences") or {}
    for left, rights in sorted(raw_corr.items()):
        if left not in spine.sets:
            errors.append(f"{meta_path}: setCorrespondences names missing set {left}")
        for right in rights:
            if right not in spine.sets:
                errors.append(f"{meta_path}: setCorrespondences[{left}] names missing set {right}")
            elif spine.sets[right].get("market") != "jp":
                errors.append(f"{meta_path}: setCorrespondences[{left}] target {right} has market "
                              f"{spine.sets[right].get('market')!r}, expected 'jp'")
    type_overrides = meta.get("setTypes") or {}
    market_overrides = meta.get("markets") or {}
    expected_corr = tcgdex.symmetric_correspondences(raw_corr)
    for key, s in sorted(spine.sets.items()):
        want_type = tcgdex.set_type(s["region"], s["set"], s.get("serie"), type_overrides)
        if s.get("setType") != want_type:
            errors.append(f"sets/sets.json: {key}: setType is {s.get('setType')!r}, not {want_type!r}")
        want_market = tcgdex.set_market(s["region"], s["set"], s.get("serie"), market_overrides)
        if s.get("market") != want_market:
            errors.append(f"sets/sets.json: {key}: market is {s.get('market')!r}, not {want_market!r}")
        want_parent = parent_sets.get(key)
        if s.get("parentSet") != want_parent:
            errors.append(f"sets/sets.json: {key}: parentSet is {s.get('parentSet')!r}, not {want_parent!r}")
        want_corr = expected_corr.get(key)
        if s.get("correspondingSets") != want_corr:
            errors.append(f"sets/sets.json: {key}: correspondingSets is {s.get('correspondingSets')!r}, "
                          f"not {want_corr!r}")
    if pools_path.exists():
        pools = read_json(pools_path)
        for parent_key, children in sorted((pools.get("extraSets") or {}).items()):
            region = parent_key.split("/", 1)[0]
            for child_set in children:
                child_key = f"{region}/{child_set}"
                if child_key not in spine.sets:
                    errors.append(f"{pools_path}: extraSets[{parent_key}] names missing set {child_key}")
                elif spine.sets[child_key].get("parentSet") != parent_key:
                    errors.append(f"{pools_path}: extraSets[{parent_key}] child {child_key} has parentSet "
                                  f"{spine.sets[child_key].get('parentSet')!r}, not {parent_key!r}")
    if ren_path is not None and ren_path.exists():
        ren = read_json(ren_path)
        for old, new in sorted((ren.get("series") or {}).items()):
            if old == new:
                errors.append(f"{ren_path}: series rename {old} targets itself")
            elif new not in spine.series:
                errors.append(f"{ren_path}: series rename {old} -> {new} targets missing series {new}")
        for old, new in sorted((ren.get("sets") or {}).items()):
            if old == new:
                errors.append(f"{ren_path}: sets rename {old} targets itself")
            elif new not in spine.sets:
                errors.append(f"{ren_path}: sets rename {old} -> {new} targets missing set {new}")
    return errors


def variant_completeness_stats(spine: uuids.Spine) -> dict:
    """Count total versions and ``finishes: null`` versions across the spine, by region and by set."""
    by_region: dict[str, dict[str, int]] = {}
    by_set: dict[str, dict[str, int]] = {}
    total = 0
    null_total = 0
    for key, body in sorted(spine.cards.items()):
        region = body["region"]
        reg_bucket = by_region.setdefault(region, {"total": 0, "null": 0, "setsWithNull": 0})
        set_total = 0
        set_null = 0
        for card in body["cards"]:
            for version in card["versions"]:
                set_total += 1
                if version.get("finishes") is None:
                    set_null += 1
        total += set_total
        null_total += set_null
        reg_bucket["total"] += set_total
        reg_bucket["null"] += set_null
        if set_null:
            reg_bucket["setsWithNull"] += 1
            by_set[key] = {"total": set_total, "null": set_null}
    return {
        "totalVersions": total,
        "knownFinishVersions": total - null_total,
        "nullFinishVersions": null_total,
        "setsWithNullFinishes": len(by_set),
        "byRegion": by_region,
        "bySet": by_set,
    }


def variant_hygiene_errors(spine: uuids.Spine, promo_map_path=None) -> list[str]:
    """Check variant and marketplace hygiene across the spine:
    - no ``promoTypes`` entry uses category ``uncategorized``, and every ``(name, category)`` matches
      ``mappings/promo_types.csv``;
    - ``tcgplayerProductIds`` appears only on each region's home language (``en`` / ``ja``);
    - ``zh-cn`` printings never carry ``cardmarketProductIds`` or ``cardtraderIds``.
    """
    import tcgdex
    from pkmjson import MAPPINGS

    path = MAPPINGS / "promo_types.csv" if promo_map_path is None else promo_map_path
    promo_map = tcgdex.load_promo_map(path)
    allowed_pairs = set(promo_map.values())
    errors: list[str] = []
    for key, body in sorted(spine.cards.items()):
        region = body["region"]
        home = HOME[region]
        where = f"data/cards/{key}.json"
        for card in body["cards"]:
            for version in card["versions"]:
                for pt in version.get("promoTypes") or ():
                    name, cat = pt.get("name"), pt.get("category")
                    if cat == "uncategorized":
                        errors.append(f"{where}: {card['id']}: uncategorized promoType {name!r}")
                    elif (name, cat) not in allowed_pairs:
                        errors.append(f"{where}: {card['id']}: promoType ({name!r}, {cat!r}) is not in {path.name}")
            for p in printings(card):
                ids = p.get("identifiers") or {}
                lang = p["language"]
                if "tcgplayerProductIds" in ids and lang != home:
                    errors.append(f"{where}: {p['id']}: tcgplayerProductIds on non-home language {lang!r}")
                if lang == "zh-cn":
                    for mkt in ("cardmarketProductIds", "cardtraderIds"):
                        if mkt in ids:
                            errors.append(f"{where}: {p['id']}: {mkt} must not appear on zh-cn printing")
    return errors


def finishes_errors(spine: uuids.Spine, path: Path | None = None) -> list[str]:
    """Validate ``mappings/finishes.json`` against its schema and the spine:
    - schema conformance;
    - no digital-only Pocket card carries fallback physical finishes;
    - each card's finishes are in canonical order (``nonfoil``, ``holo``, ``reverse-holo``).

    Keys whose card is absent from the spine are tolerated here so ``daily.yml`` refreshes (which cannot edit
    ``mappings/finishes.json``) are never blocked when upstream TCGdex renames or removes a card; use
    ``stale_finishes()`` or re-run ``tools/import_finishes.py`` to prune stale entries.
    """
    import tcgdex
    from pkmjson import MAPPINGS

    cfg_path = MAPPINGS / "finishes.json" if path is None else path
    if not cfg_path.exists():
        return []
    schema = Draft202012Validator(_schema("finishes.schema.json"), format_checker=FormatChecker())
    raw = read_json(cfg_path)
    schema_errs = [f"{cfg_path}: {e.json_path}: {e.message}" for e in schema.iter_errors(raw)]
    if schema_errs:
        return schema_errs

    live_cards: dict[str, str] = {}
    for skey, body in spine.cards.items():
        game = (spine.sets.get(skey) or {}).get("game", "tcg")
        for card in body["cards"]:
            live_cards[f"{body['region']}/{card['id']}"] = game

    errors: list[str] = []
    for card_key, finishes in sorted((raw.get("cards") or {}).items()):
        game = live_cards.get(card_key)
        if game == "pocket":
            errors.append(f"{cfg_path}: {card_key}: digital-only Pocket cards must not have fallback physical finishes")
        canonical = [f for f in tcgdex.FINISHES if f in finishes]
        if finishes != canonical:
            errors.append(f"{cfg_path}: {card_key}: finishes {finishes!r} must be in canonical order {canonical!r}")
    return errors


def stale_finishes(spine: uuids.Spine, path: Path | None = None) -> list[str]:
    """Card keys in ``mappings/finishes.json`` that are not present in ``spine``."""
    from pkmjson import MAPPINGS

    cfg_path = MAPPINGS / "finishes.json" if path is None else path
    if not cfg_path.exists():
        return []
    raw = read_json(cfg_path)
    live = {f"{body['region']}/{card['id']}" for body in spine.cards.values() for card in body["cards"]}
    return sorted(k for k in (raw.get("cards") or {}) if k not in live)


def images_errors(spine: uuids.Spine, path: Path | None = None) -> list[str]:
    """Validate ``mappings/images.json`` against its schema and canonical language sorting.

    Keys whose card is absent from the spine are tolerated here so ``daily.yml`` refreshes (which cannot edit
    ``mappings/images.json``) are never blocked when upstream TCGdex renames or removes a card; use
    ``stale_images()`` or re-run ``tools/import_images.py`` to prune stale entries.
    """
    from pkmjson import MAPPINGS

    cfg_path = MAPPINGS / "images.json" if path is None else path
    if not cfg_path.exists():
        return []
    schema = Draft202012Validator(_schema("images.schema.json"), format_checker=FormatChecker())
    raw = read_json(cfg_path)
    schema_errs = [f"{cfg_path}: {e.json_path}: {e.message}" for e in schema.iter_errors(raw)]
    if schema_errs:
        return schema_errs

    errors: list[str] = []
    for card_key, langs in sorted((raw.get("cards") or {}).items()):
        if langs != sorted(langs):
            errors.append(f"{cfg_path}: {card_key}: image languages {langs!r} must be sorted")
    return errors


def stale_images(spine: uuids.Spine, path: Path | None = None) -> list[str]:
    """Card keys in ``mappings/images.json`` that are not present in ``spine``."""
    from pkmjson import MAPPINGS

    cfg_path = MAPPINGS / "images.json" if path is None else path
    if not cfg_path.exists():
        return []
    raw = read_json(cfg_path)
    live = {f"{body['region']}/{card['id']}" for body in spine.cards.values() for card in body["cards"]}
    return sorted(k for k in (raw.get("cards") or {}) if k not in live)


def errors(spine: uuids.Spine, registry: dict) -> list[str]:
    """Everything wrong with the spine, its links and its UUIDs."""
    found = card_errors(spine)
    if found:
        return found
    return link_errors(spine) + uuids.errors(spine, registry)


# --- release records ----------------------------------------------------------------------------------------------


def image(region_serie: str, set_id: str, local_id: str, lang: str) -> str:
    return f"{ASSETS}/{asset_language(region_serie, lang)}/{region_serie}/{set_id}/{local_id}"


def all_sets(spine: uuids.Spine) -> dict[str, dict]:
    """AllSets: each set with its id (its key), its UUID, its series (id, UUID, game, name), and UUID counterparts
    for parentSet and correspondingSets."""
    out = {}
    for key, s in spine.sets.items():
        entry: dict = {"id": key}
        for k, v in s.items():
            if k == "serie":
                continue
            entry[k] = v
            if k == "parentSet":
                entry["parentSetUuid"] = spine.sets[v]["uuid"]
            elif k == "correspondingSets":
                entry["correspondingSetUuids"] = [spine.sets[c]["uuid"] for c in v]
        if (serie := spine.series.get(f"{s['region']}/{s.get('serie')}")) is not None:
            entry["serie"] = {
                "id": s["serie"],
                "uuid": serie["uuid"],
                "game": serie["game"],
                "name": serie["name"],
            }
        elif "serie" in s:
            entry["serie"] = s["serie"]
        out[key] = entry
    return out


_SET_TYPE_RANK = {
    "expansion": 6,
    "pocket_expansion": 6,
    "special": 5,
    "subset": 4,
    "starter_deck": 3,
    "promo": 2,
    "pocket_promo": 2,
    "energy": 2,
    "pop": 1,
    "trainer_kit": 1,
    "mcdonalds": 1,
    "memorabilia": 0,
}

ORACLE_GAMEPLAY_FIELDS = (
    "hp", "types", "stage", "suffix", "evolveFrom", "retreat", "trainerType", "energyType",
    "dexId", "effect", "item", "attacks", "abilities", "weaknesses", "resistances",
)


def _merge_localized(items: list[dict], field: str) -> dict[str, str]:
    merged: dict[str, str] = {}
    for card in items:
        val = card.get(field)
        if isinstance(val, dict):
            for lang, text in val.items():
                if isinstance(text, str) and text:
                    merged[lang] = text
    return merged


_NON_EVOLVING_STAGES = frozenset({"Basic", "Baby", "V-UNION"})


def _fallback_field_allowed(field: str, category: str, stage: str | None, energy_type: str | None) -> bool:
    """Whether an oracle field missing from ``canonicalCard`` may safely fall back to a ranked sibling print."""
    if field == "trainerType":
        return category == "Trainer"
    if field == "energyType":
        return category == "Energy"
    if field == "effect":
        return category == "Trainer" or (category == "Energy" and energy_type != "Normal")
    if field == "attacks":
        return category in ("Pokemon", "Trainer")
    if field in ("abilities", "item"):
        return category == "Pokemon"
    if field == "evolveFrom":
        return category == "Pokemon" and stage is not None and stage not in _NON_EVOLVING_STAGES
    return False


def all_oracles(
    spine: uuids.Spine,
    legalities_by_oracle: dict[str, dict[str, str]] | None = None,
    rules: dict | None = None,
    mechanics_by_oracle: dict[str, tuple[list[str], bool]] | None = None,
) -> dict[str, dict]:
    """AllOracles: one record per oracleId (Scryfall oracle_cards equivalent) with canonical gameplay fields,
    oracle-level mechanics/ruleBox and legalities, the canonical representative card key, and the sorted AllCards
    keys of its prints."""
    cfg = legality.load_formats() if rules is None else rules
    ntl = legality.compile_ntl(cfg)
    by_mech = mechanics.oracle_mechanics(spine) if mechanics_by_oracle is None else mechanics_by_oracle
    by_legality = (
        legality.oracle_legalities(spine, cfg, by_mech)
        if legalities_by_oracle is None
        else legalities_by_oracle
    )
    grouped: dict[str, list[tuple[str, dict, dict, bool]]] = {}
    for key, body in spine.cards.items():
        set_entry = spine.sets[key]
        for card in body["cards"]:
            card_key = f"{body['region']}/{card['id']}"
            has_tl = any(legality.is_tournament_legal(card, set_entry, p, ntl) for p in printings(card))
            grouped.setdefault(card["oracleId"], []).append((card_key, set_entry, card, has_tl))

    out: dict[str, dict] = {}
    for oid, entries in sorted(grouped.items()):
        # Ascending chronological/priority order for merging localised wording so newer tournament-legal text wins.
        ordered = sorted(
            entries,
            key=lambda e: (e[3], e[1].get("releaseDate") or "", _SET_TYPE_RANK.get(e[1].get("setType") or "", 0), e[0]),
        )
        # Canonical representative card: prefer tournament-legal, English (else Japanese), then latest releaseDate.
        canon_key, canon_set, canon_card, _ = max(
            entries,
            key=lambda e: (
                e[3],
                bool((e[2].get("name") or {}).get("en")),
                bool((e[2].get("name") or {}).get("ja")),
                e[1].get("releaseDate") or "",
                _SET_TYPE_RANK.get(e[1].get("setType") or "", 0),
                e[0],
            ),
        )
        ordered_cards = [e[2] for e in ordered]
        name = _merge_localized(ordered_cards, "name") or dict(canon_card.get("name") or {})
        category = canon_card["category"]
        stage = canon_card.get("stage")
        mechs, rule_box = by_mech.get(oid, ([], False))
        record: dict = {
            "oracleId": oid,
            "game": canon_set.get("game", "tcg"),
            "category": category,
            "name": name,
            "ruleBox": rule_box,
            **({"mechanics": list(mechs)} if mechs else {}),
            "legalities": dict(by_legality[oid]),
            "canonicalCard": canon_key,
            "cards": sorted(e[0] for e in entries),
        }
        for field in ORACLE_GAMEPLAY_FIELDS:
            if field in canon_card:
                val = canon_card[field]
            elif _fallback_field_allowed(field, category, stage, record.get("energyType")):
                val = next((c[field] for c in reversed(ordered_cards) if c.get(field)), None)
                if val is None:
                    continue
            else:
                continue
            if field in ("effect", "evolveFrom") and isinstance(val, dict):
                merged = _merge_localized(ordered_cards, field)
                record[field] = merged or dict(val)
            elif field == "item" and isinstance(val, dict):
                item_out = dict(val)
                for sub in ("name", "effect"):
                    if isinstance(val.get(sub), dict):
                        sub_merged: dict[str, str] = {}
                        for c in ordered_cards:
                            if isinstance(c.get("item"), dict) and isinstance(c["item"].get(sub), dict):
                                for lang, text in c["item"][sub].items():
                                    if isinstance(text, str) and text:
                                        sub_merged[lang] = text
                        item_out[sub] = sub_merged or dict(val[sub])
                record[field] = item_out
            elif field in ("attacks", "abilities") and isinstance(val, list):
                merged_list = []
                for idx, entry in enumerate(val):
                    if not isinstance(entry, dict):
                        merged_list.append(entry)
                        continue
                    item_out = dict(entry)
                    for sub in ("name", "effect"):
                        if isinstance(entry.get(sub), dict):
                            sub_merged = {}
                            for c in ordered_cards:
                                lst = c.get(field)
                                if isinstance(lst, list) and len(lst) == len(val) and isinstance(lst[idx], dict):
                                    sub_val = lst[idx].get(sub)
                                    if isinstance(sub_val, dict):
                                        for lang, text in sub_val.items():
                                            if isinstance(text, str) and text:
                                                sub_merged[lang] = text
                            item_out[sub] = sub_merged or dict(entry[sub])
                    merged_list.append(item_out)
                record[field] = merged_list
            else:
                record[field] = val
        out[oid] = record
    return out


def all_cards_and_printings(
    spine: uuids.Spine,
    legalities_by_oracle: dict[str, dict[str, str]] | None = None,
    rules: dict | None = None,
    mechanics_by_oracle: dict[str, tuple[list[str], bool]] | None = None,
    multi_cards_by_card: dict[str, dict] | None = None,
) -> tuple[dict[str, dict], dict[str, dict]]:
    """AllCards, keyed `<region>/<card id>`, and AllPrintings, keyed `<region>/<printing id>`, each record with its
    key as id. A card lists its printings by key and carries oracle-level `ruleBox`, `mechanics`, `legalities`, and
    optional `multiCard`; a printing names its card, set and oracle by UUID and carries `tournamentLegal` and its image
    link."""
    cfg = legality.load_formats() if rules is None else rules
    ntl = legality.compile_ntl(cfg)
    by_mech = mechanics.oracle_mechanics(spine) if mechanics_by_oracle is None else mechanics_by_oracle
    by_multi = mechanics.card_multi_cards(spine) if multi_cards_by_card is None else multi_cards_by_card
    by_legality = (
        legality.oracle_legalities(spine, cfg, by_mech)
        if legalities_by_oracle is None
        else legalities_by_oracle
    )
    cards, prints = {}, {}
    for body in spine.cards.values():
        region, set_id = body["region"], body["set"]
        s = spine.sets[f"{region}/{set_id}"]
        serie = s.get("serie")
        for card in body["cards"]:
            card_key = f"{region}/{card['id']}"
            flat = [p for p in printings(card)]
            record = {k: v for k, v in card.items() if k not in ("versions", "imageLanguages")}
            mechs, rule_box = by_mech.get(card["oracleId"], ([], False))
            multi = by_multi.get(card_key)
            record = {"uuid": card["uuid"], "id": card_key, "region": region, "set": set_id, "setUuid": s["uuid"],
                      **{k: v for k, v in record.items() if k not in ("uuid", "id")},
                      "ruleBox": rule_box,
                      **({"mechanics": list(mechs)} if mechs else {}),
                      **({"multiCard": dict(multi)} if multi is not None else {}),
                      "legalities": dict(by_legality[card["oracleId"]]),
                      "printings": [f"{region}/{p['id']}" for p in flat]}
            cards[card_key] = record
            images = set(card.get("imageLanguages", []))
            for p in flat:
                key = f"{region}/{p['id']}"
                printing = {"uuid": p["uuid"], "id": key, "cardUuid": card["uuid"], "oracleId": card["oracleId"],
                            "illustrationId": card["illustrationId"],
                            "card": card_key, "region": region, "set": set_id, "setUuid": s["uuid"],
                            "localId": card["localId"], **{k: v for k, v in p.items() if k not in ("uuid", "id")},
                            "tournamentLegal": legality.is_tournament_legal(card, s, p, ntl)}
                if p["language"] in images and serie:
                    printing["image"] = image(serie, set_id, printing["localId"], p["language"])
                prints[key] = printing
    return cards, prints


def all_products(spine: uuids.Spine) -> dict[str, dict]:
    """AllProducts, each product with its id (its key), each card item's printing and each pool set's UUID."""
    index = printing_index(spine)
    out = {key: {"id": key, **entry} for key, entry in flatten(spine.families).items()}
    for entry in out.values():
        for item in entry["contents"]["cards"]:
            if (p := printing_of(index, entry["region"], item, entry["language"])) is not None:
                item["printing"] = p["uuid"]
        for p in entry["contents"].get("pool", []):
            p["setUuid"] = spine.sets[f"{p['region']}/{p['set']}"]["uuid"]
    return out


def release_records(spine: uuids.Spine) -> dict[str, dict]:
    """{release file: its records} of the release record files: AllSets, AllOracles, AllCards, AllPrintings and AllProducts."""
    cfg = legality.load_formats()
    mech_cfg = mechanics.load_mechanics()
    by_mech = mechanics.oracle_mechanics(spine, mech_cfg)
    by_multi = mechanics.card_multi_cards(spine, mech_cfg)
    by_legality = legality.oracle_legalities(spine, cfg, by_mech)
    cards, prints = all_cards_and_printings(spine, by_legality, cfg, by_mech, by_multi)
    return {
        "AllSets": all_sets(spine),
        "AllOracles": all_oracles(spine, by_legality, cfg, by_mech),
        "AllCards": cards,
        "AllPrintings": prints,
        "AllProducts": all_products(spine),
    }


def all_uuids(sets: dict, cards: dict, prints: dict, products: dict, series: dict) -> dict[str, dict]:
    """AllUuids: every UUID with the natural key a reader matches its own rows on, per kind. Small enough to read
    without the other files (MTGJSON's AllIdentifiers, the other way round).

    - series and sets: `<region>/<code>`;
    - cards: `[<region>/<card id>, <oracle id>]`;
    - printings: `[<region>/<card id>, <language>, <version key>]`;
    - oracles: the AllCards keys of their cards;
    - illustrations: the AllCards keys of their cards;
    - productReleases: `[<family id>:<language>, <family uuid>]`.
    """
    oracles: dict[str, list[str]] = {}
    illustrations: dict[str, list[str]] = {}
    for key, c in cards.items():
        oracles.setdefault(c["oracleId"], []).append(key)
        illustrations.setdefault(c["illustrationId"], []).append(key)
    return {
        "series": {s["uuid"]: key for key, s in sorted(series.items())},
        "sets": {s["uuid"]: key for key, s in sorted(sets.items())},
        "cards": {c["uuid"]: [key, c["oracleId"]] for key, c in sorted(cards.items())},
        "printings": {p["uuid"]: [p["card"], p["language"], p["versionKey"]] for _, p in sorted(prints.items())},
        "oracles": {u: sorted(keys) for u, keys in sorted(oracles.items())},
        "illustrations": {u: sorted(keys) for u, keys in sorted(illustrations.items())},
        "productReleases": {e["uuid"]: [key, e["familyUuid"]] for key, e in sorted(products.items())},
    }
