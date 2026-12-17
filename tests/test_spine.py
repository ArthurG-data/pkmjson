"""The card spine: TCGdex's variants as versions and printings, oracles across reprints, UUIDs that survive
re-keying, and the links products make to it."""
import copy
import json
from collections import Counter

import pytest

import import_tcgdex
import spine as spine_module
import tcgdex
import uuids
from conftest import card, write_spine
from pkmjson import Family, dumps_cards, printings

PROMOS = {("stamp", "pokemon-center"): ("pokemon-center", "stamp"), ("stamp", "1st-edition"): ("1st-edition", "edition")}


def _dump_card(variants, languages=("en", "fr"), **facts):
    return {"id": "zz1-1", "localId": "1", "set": "zz1", "serie": "zz", "region": "international",
            "category": "Pokemon", "name": {lang: "Pikachu" for lang in languages}, "languages": list(languages),
            "variants": variants, "thirdParty": facts.pop("thirdParty", {}), **facts}


# --- versions and printings -------------------------------------------------------------------------------------


def test_a_stamp_is_a_version_and_the_finish_types_are_three():
    found = tcgdex.versions(_dump_card([
        {"type": "normal", "variantId": "a"}, {"type": "reverse", "variantId": "b"},
        {"type": "holo", "stamp": ["pokemon-center"], "variantId": "c"}, {"type": "metal", "variantId": "d"}]),
        "en", PROMOS)
    assert set(found) == {"", "pokemon-center", "metal"}
    assert set(found[""]["finishes"]) == {"nonfoil", "reverse-holo"}
    assert set(found["pokemon-center"]["finishes"]) == {"holo"}
    assert found["metal"]["promos"] == {("metal", "uncategorized")} and set(found["metal"]["finishes"]) == {"holo"}


def test_a_stamp_its_whole_set_carries_is_a_promo_type_but_not_the_key():
    promos = {**PROMOS, ("stamp", "30th-anniversary"): ("30th-anniversary", "anniversary")}
    card_ = _dump_card([{"type": "holo", "stamp": ["30th-anniversary"], "variantId": "a", "thirdParty": {"tcgplayer": 7}},
                        {"type": "holo", "stamp": ["30th-anniversary", "pokemon-center"], "variantId": "b"}])
    found = tcgdex.versions(card_, "en", promos, set_stamp="30th-anniversary")
    assert set(found) == {"", "pokemon-center"}
    assert found[""]["promos"] == {("30th-anniversary", "anniversary")}
    assert tcgdex.marketplace_ids(card_, "international", "en", found[""])["tcgplayerProductIds"] == {"holo": 7}
    # Without the set's stamp, the same variants are two stamped versions.
    assert set(tcgdex.versions(card_, "en", promos)) == {"30th-anniversary", "30th-anniversary+pokemon-center"}


def test_a_card_whose_variants_differ_only_by_its_set_stamp_is_refused():
    promos = {("stamp", "mcdonalds"): ("mcdonalds", "retail")}
    card_ = _dump_card([{"type": "holo", "stamp": ["mcdonalds"], "variantId": "a"}, {"type": "normal", "variantId": "b"}])
    with pytest.raises(ValueError, match="zz1-1: a variant with and one without mcdonalds"):
        tcgdex.versions(card_, "en", promos, set_stamp="mcdonalds")


def test_the_set_stamps_name_sets_tcgdex_lists_and_known_promo_types():
    promos = {("stamp", "mcdonalds"): ("mcdonalds", "retail")}
    kept = {("international", "2012bw"): {}}
    assert import_tcgdex.set_stamp_errors({("international", "2012bw"): "mcdonalds"}, kept, promos) == []
    assert import_tcgdex.set_stamp_errors({("international", "zz9"): "mcdonalds",
                                           ("international", "2012bw"): "mcdonald"}, kept, promos) == [
        "mappings/set_stamps.json names international/zz9, which TCGdex does not list",
        "mappings/set_stamps.json gives international/2012bw mcdonald, which is no promo type of "
        "mappings/promo_types.csv"]


def test_the_set_stamps_mapping_loads_as_region_and_set():
    assert tcgdex.load_set_stamps()[("international", "30th")] == "30th-anniversary"


def test_a_variant_printed_in_some_languages_only_is_only_there():
    card_ = _dump_card([{"type": "normal", "variantId": "a"}, {"type": "reverse", "variantId": "b", "languages": ["fr"]}])
    assert set(tcgdex.versions(card_, "en", PROMOS)[""]["finishes"]) == {"nonfoil"}
    assert set(tcgdex.versions(card_, "fr", PROMOS)[""]["finishes"]) == {"nonfoil", "reverse-holo"}


def test_legacy_variants_are_rebuilt_as_the_compiler_does():
    card_ = _dump_card({"normal": False, "holo": True, "firstEdition": True}, legacyVariants=True)
    assert tcgdex.detailed_variants(card_) == [{"type": "holo", "variantId": "generated"},
                                               {"type": "holo", "stamp": ["1st-edition"], "variantId": "generated"}]
    assert tcgdex.detailed_variants(_dump_card(None, legacyVariants=True)) is None


def test_tcgplayer_ids_go_on_the_home_language_and_never_to_a_stamped_version():
    card_ = _dump_card([{"type": "normal", "variantId": "a"}], thirdParty={"tcgplayer": 7, "cardmarket": 8})
    plain = tcgdex.versions(card_, "en", PROMOS)[""]
    assert tcgdex.marketplace_ids(card_, "international", "en", plain) == {
        "tcgplayerProductIds": {"nonfoil": 7}, "cardmarketProductIds": {"nonfoil": 8}}
    assert tcgdex.marketplace_ids(card_, "international", "fr", plain) == {"cardmarketProductIds": {"nonfoil": 8}}
    stamped = {"promos": {("pokemon-center", "stamp")}, "oversized": False, "finishes": {"holo": {"variantId": "x"}}}
    assert tcgdex.marketplace_ids(card_, "international", "en", stamped) == {}
    unknown = {"promos": set(), "oversized": False, "finishes": {}}
    assert tcgdex.marketplace_ids(card_, "international", "en", unknown)["tcgplayerProductIds"] == {"unknown": 7}


def test_cardtrader_ids_go_on_every_language_of_the_version_that_names_them():
    dump = _dump_card([{"type": "normal", "variantId": "a", "thirdParty": {"cardtrader": 9}},
                       {"type": "holo", "stamp": ["pokemon-center"], "variantId": "c"}])
    plain, stamped = import_tcgdex.grouped_versions(dump, "international", tcgdex.load_promo_map(), Counter())
    assert plain["identifiers"] == {"tcgdexVariantIds": {"nonfoil": "a"}, "cardtraderIds": {"nonfoil": 9}}
    assert plain["printings"] == {"en": {}, "fr": {}}
    assert "cardtraderIds" not in stamped["identifiers"]


def test_versions_group_their_languages_and_lay_out_as_one_printing_each():
    dump = _dump_card([{"type": "normal", "variantId": "a", "thirdParty": {"tcgplayer": 7}},
                       {"type": "reverse", "variantId": "b", "languages": ["fr"]},
                       {"type": "holo", "stamp": ["pokemon-center"], "variantId": "c"}])
    versions = import_tcgdex.grouped_versions(dump, "international", tcgdex.load_promo_map(), Counter())
    plain = versions[0]
    assert "key" not in plain and plain["finishes"] == ["nonfoil"]
    assert plain["printings"]["fr"] == {"finishes": ["nonfoil", "reverse-holo"],
                                        "identifiers": {"tcgdexVariantIds": {"nonfoil": "a", "reverse-holo": "b"}}}
    assert plain["printings"]["en"] == {"identifiers": {"tcgplayerProductIds": {"nonfoil": 7}}}
    laid = {p["id"]: p for p in printings({"id": "zz1-1", "versions": versions})}
    assert set(laid) == {"zz1-1~en", "zz1-1~fr", "zz1-1~en~pokemon-center", "zz1-1~fr~pokemon-center"}
    assert laid["zz1-1~fr"]["finishes"] == ["nonfoil", "reverse-holo"]
    assert laid["zz1-1~en"]["identifiers"] == {"tcgdexVariantIds": {"nonfoil": "a"},
                                              "tcgplayerProductIds": {"nonfoil": 7}}
    assert laid["zz1-1~en~pokemon-center"]["versionKey"] == "pokemon-center"


def test_a_placeholder_set_file_does_not_replace_the_set_it_copies():
    kept, review = import_tcgdex.kept_sets([{"id": "BW3a", "file": "BW3b", "folder": "data-asia"},
                                            {"id": "BW3a", "file": "BW3a", "folder": "data-asia"}])
    assert kept[("asia", "BW3a")]["file"] == "BW3a" and review[0]["file"] == "BW3b"


def _write_dump(tmp_path, series, sets, cards):
    dump = tmp_path / "dump"
    dump.mkdir()
    for name, rows in (("series", series), ("sets", sets), ("cards", cards)):
        (dump / f"{name}.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    sets_path = tmp_path / "sets.json"
    sets_path.write_text("{}")
    return dump, sets_path


def test_a_cross_set_language_supplement_merges_into_its_home_card(tmp_path, monkeypatch):
    monkeypatch.setattr(import_tcgdex.tcgdex, 'load_set_stamps', lambda: {})
    series = [{"id": "pl", "folder": "data", "name": {"en": "Platinum", "fr": "Platine"}}]
    sets = [
        {"id": "pl3", "file": "Supreme Victors", "folder": "data", "serie": "pl",
         "name": {"en": "Supreme Victors", "fr": "Vainqueurs Suprêmes"}, "releaseDate": "2009-08-19", "cardCount": {"official": 147, "total": 153}},
        {"id": "pl4", "file": "Arceus", "folder": "data", "serie": "pl",
         "name": {"en": "Arceus", "de": "Arceus"}, "releaseDate": "2009-11-04", "cardCount": {"official": 99, "total": 111}},
    ]
    base = {"id": "pl4-AR1", "localId": "AR1", "set": "pl4", "setFile": "Arceus", "folder": "data",
            "category": "Pokemon", "name": {"en": "Arceus", "de": "Arceus"}, "rarity": "Rare",
            "languages": ["en", "de"], "images": {"en": True},
            "attacks": [{"cost": ["Darkness"], "name": {"en": "Prize Count", "de": "Preiszähler"},
                         "effect": {"en": "Do 20.", "de": "20."}, "damage": "20+"}],
            "variants_detailed": [{"type": "holo", "size": "standard"}]}
    supp = {"id": "pl4-AR1", "localId": "AR1", "set": "pl4", "setFile": "Supreme Victors", "folder": "data",
            "category": "Pokemon", "name": {"fr": "Arceus"}, "rarity": "Rare",
            "languages": ["fr"], "images": {"fr": True},
            "attacks": [{"cost": ["Darkness"], "name": {"fr": "Compteur de Récompense"},
                         "effect": {"fr": "Inflige 20."}, "damage": "20+"}],
            "variants_detailed": [{"type": "holo", "size": "standard"}]}
    dump, sets_path = _write_dump(tmp_path, series, sets, [base, supp])
    _, _, files, review, _ = import_tcgdex.build(dump, sets_path, {})
    assert review == []
    merged = files[("international", "pl4")]["cards"][0]
    assert merged["name"] == {"en": "Arceus", "de": "Arceus", "fr": "Arceus"}
    assert merged["attacks"][0]["name"]["fr"] == "Compteur de Récompense"
    assert merged["attacks"][0]["effect"]["fr"] == "Inflige 20."
    assert merged["imageLanguages"] == ["en", "fr"]
    assert list(merged["versions"][0]["printings"]) == ["en", "de", "fr"]


def test_cross_set_overlap_or_placeholder_file_still_goes_to_review(tmp_path, monkeypatch):
    monkeypatch.setattr(import_tcgdex.tcgdex, 'load_set_stamps', lambda: {})
    series = [{"id": "pl", "folder": "data", "name": {"en": "Platinum", "fr": "Platine"}}]
    sets = [
        {"id": "pl3", "file": "Supreme Victors", "folder": "data", "serie": "pl",
         "name": {"en": "Supreme Victors", "fr": "Vainqueurs Suprêmes"}, "releaseDate": "2009-08-19", "cardCount": {"official": 147, "total": 153}},
        {"id": "pl4", "file": "Arceus", "folder": "data", "serie": "pl",
         "name": {"en": "Arceus"}, "releaseDate": "2009-11-04", "cardCount": {"official": 99, "total": 111}},
        {"id": "pl4", "file": "ArceusCopy", "folder": "data", "serie": "pl",
         "name": {"en": "Arceus"}, "releaseDate": "2009-11-04", "cardCount": {"official": 99, "total": 111}},
    ]
    base = {"id": "pl4-AR1", "localId": "AR1", "set": "pl4", "setFile": "Arceus", "folder": "data",
            "category": "Pokemon", "name": {"en": "Arceus"}, "rarity": "Rare",
            "languages": ["en"], "images": {"en": True},
            "variants_detailed": [{"type": "holo", "size": "standard"}]}
    overlap = {**base, "setFile": "Supreme Victors", "languages": ["en", "fr"], "name": {"en": "Arceus", "fr": "Arceus"}}
    placeholder = {**base, "id": "pl4-AR2", "localId": "AR2", "setFile": "ArceusCopy",
                   "languages": ["fr"], "name": {"fr": "Arceus"}}
    dump, sets_path = _write_dump(tmp_path, series, sets, [base, overlap, placeholder])
    _, _, files, review, _ = import_tcgdex.build(dump, sets_path, {})
    merged = files[("international", "pl4")]["cards"][0]
    assert list(merged["versions"][0]["printings"]) == ["en"]
    reasons = {(r.get("card"), r.get("file")) for r in review if "card" in r}
    assert ("pl4-AR1", "Supreme Victors") in reasons
    assert ("pl4-AR2", "ArceusCopy") in reasons


def test_a_card_file_holds_one_card_per_line():
    body = {"region": "international", "set": "zz1", "cards": [card("zz1-1"), card("zz1-2")]}
    text = dumps_cards(body)
    assert json.loads(text) == body and len(text.splitlines()) == 4


# --- oracles ----------------------------------------------------------------------------------------------------


def _views(*cards_):
    return [uuids.card_view(c, "international", "zz") for c in cards_]


def _oracles(*cards_):
    keys, _ = tcgdex.group_cards(_views(*cards_))
    return [keys["international", c["id"]] for c in cards_]


def test_reprints_whose_wording_differs_share_an_oracle():
    one, two = _oracles(card("zz1-1", effect="Flip a coin. If heads, the Defending Pokémon is now Paralyzed."),
                        card("zz1-2", effect="Flip a coin. If heads, your opponent's Active Pokémon is now Paralyzed"))
    assert one == two


def test_a_field_tcgdex_left_empty_on_one_reprint_does_not_split_it():
    assert len(set(_oracles(card("zz1-1", retreat=1), card("zz1-2")))) == 1


def test_different_cards_of_one_name_and_a_pocket_card_stay_apart():
    a, b = _oracles(card("zz1-1"), card("zz1-2", attack="Quick Attack", effect="Draw a card."))
    assert a != b
    paper, pocket = card("zz1-1"), card("zz1-3")
    keys, _ = tcgdex.group_cards([uuids.card_view(paper, "international", "zz"),
                                  uuids.card_view(pocket, "international", "tcgp")])
    assert keys["international", "zz1-1"] != keys["international", "zz1-3"]


def _japanese_card(cid="ZZ1-1", **extra):
    japanese = {**card(cid, name="ピカチュウ", attack="でんきショック", effect="コインを1回投げる。", **extra),
                "name": {"ja": "ピカチュウ"}}
    for attack in japanese["attacks"]:
        attack["name"], attack["effect"] = {"ja": "でんきショック"}, {"ja": "コイン"}
    japanese["versions"] = [{"finishes": ["nonfoil"], "printings": {"ja": {}}}]
    return japanese


def test_english_fingerprint_hash_is_stable():
    assert tcgdex.fingerprint(uuids.card_view(card("zz1-1"), "international", "zz"), "en") == (
        "e3356390b75974bf59c581a7fef5f791af170c77")


def test_clean_normalises_nfkc_minus_and_empty_lists_without_dropping_zero():
    assert tcgdex._clean("60＋") == "60+"
    assert tcgdex._clean("130\u2212") == "130-"
    assert tcgdex._clean("－30") == "-30"
    assert tcgdex._clean([]) is None
    assert tcgdex._clean({"a": [], "b": 0, "c": None}) == {"a": None, "b": 0, "c": None}


def test_a_japanese_pokemon_joins_the_english_oracle_with_its_numbers():
    english = card("zz1-1")
    japanese = _japanese_card()
    keys, stats = tcgdex.group_cards([uuids.card_view(english, "international", "zz"),
                                      uuids.card_view(japanese, "asia", "ZZ")])
    assert keys["asia", "ZZ1-1"] == keys["international", "zz1-1"] and stats["linked"] == 1


def test_empty_lists_fullwidth_signs_and_cost_order_do_not_block_linking():
    english = card("zz1-1", resistances=[{"type": "Fighting", "value": "-30"}])
    english["attacks"][0]["damage"] = "60+"
    english["attacks"][0]["cost"] = ["Water", "Fighting"]
    japanese = _japanese_card("ZZ1-1", weaknesses=[], resistances=[{"type": "Fighting", "value": "－30"}])
    japanese["attacks"][0]["damage"] = "60＋"
    japanese["attacks"][0]["cost"] = ["Fighting", "Water"]
    keys, stats = tcgdex.group_cards([uuids.card_view(english, "international", "zz"),
                                      uuids.card_view(japanese, "asia", "ZZ")])
    assert keys["asia", "ZZ1-1"] == keys["international", "zz1-1"] and stats["linked"] == 1

    # Empty resistances: [] matches omitted resistances (None) directly on the full neutral fingerprint.
    en_plain = card("zz1-2")
    ja_empty = _japanese_card("ZZ1-2", resistances=[])
    keys, stats = tcgdex.group_cards([uuids.card_view(en_plain, "international", "zz"),
                                      uuids.card_view(ja_empty, "asia", "ZZ")])
    assert keys["asia", "ZZ1-2"] == keys["international", "zz1-2"] and stats["linked"] == 1

    # English reprints with fullwidth vs ASCII damage merge cleanly.
    en_fw = card("zz1-3")
    en_fw["attacks"][0]["damage"] = "20＋"
    en_ascii = card("zz1-4")
    en_ascii["attacks"][0]["damage"] = "20+"
    assert len(set(_oracles(en_fw, en_ascii))) == 1


def test_neutral_fingerprint_separates_pocket_and_paper_even_with_core():
    paper = uuids.card_view(card("zz1-1"), "international", "zz")
    pocket = uuids.card_view(card("A1-001"), "international", "tcgp")
    assert tcgdex.neutral_fingerprint(paper) != tcgdex.neutral_fingerprint(pocket)
    assert tcgdex.neutral_fingerprint(paper, core=True) != tcgdex.neutral_fingerprint(pocket, core=True)
    # A Japanese paper card missing weaknesses must not link to a Pocket card with the same stats.
    ja_paper = uuids.card_view(_japanese_card("ZZ1-1"), "asia", "ZZ")
    keys, stats = tcgdex.group_cards([pocket, ja_paper])
    assert keys["asia", "ZZ1-1"] != keys["international", "A1-001"] and stats["unmatched"] == 1


def test_core_fallback_links_missing_optional_fields_rejects_conflicts_and_flags_full_plus_core_ambiguity():
    english = card("zz1-1", weaknesses=[{"type": "Fighting", "value": "×2"}], retreat=2)
    ja_missing = _japanese_card("ZZ1-1", retreat=2)
    ja_conflict = _japanese_card("ZZ1-2", retreat=1)
    keys, stats = tcgdex.group_cards([uuids.card_view(english, "international", "zz"),
                                      uuids.card_view(ja_missing, "asia", "ZZ"),
                                      uuids.card_view(ja_conflict, "asia", "ZZ")])
    assert keys["asia", "ZZ1-1"] == keys["international", "zz1-1"] and stats["linked_core"] == 1
    assert keys["asia", "ZZ1-2"] != keys["international", "zz1-1"] and stats["core_conflict"] == 1

    # When one English oracle matches in full and a second non-conflicting English oracle omits an optional field,
    # the card is ambiguous rather than blindly picking the full match.
    en_full = card("zz1-1", weaknesses=[{"type": "Fighting", "value": "×2"}], retreat=1)
    en_partial = card("zz1-2", attack="Quick Attack", retreat=1)
    ja_both = _japanese_card("ZZ1-3", weaknesses=[{"type": "Fighting", "value": "×2"}], retreat=1)
    keys, stats = tcgdex.group_cards([uuids.card_view(en_full, "international", "zz"),
                                      uuids.card_view(en_partial, "international", "zz"),
                                      uuids.card_view(ja_both, "asia", "ZZ")])
    assert keys["asia", "ZZ1-3"] not in {keys["international", "zz1-1"], keys["international", "zz1-2"]}
    assert stats["ambiguous"] == 1


def test_held_item_distinguishes_cards_including_non_english_item_text():
    plain = card("zz1-1")
    with_en_item = card("zz1-2", item={"name": {"en": "Moon Stone"}, "effect": {"en": "May evolve this turn."}})
    # Real DP3/DP5 shape: English card whose held item is only populated in fr/de.
    with_fr_item = card("zz1-3", item={"name": {"fr": "Pierre Lune", "de": "Mondstein"},
                                       "effect": {"fr": "Peut évoluer.", "de": "Kann sich entwickeln."}})
    other_item = card("zz1-4", item={"name": {"en": "Dusk Stone"}, "effect": {"en": "May evolve this turn."}})
    a, b, c, d = _oracles(plain, with_en_item, with_fr_item, other_item)
    assert len({a, b, c, d}) == 4
    # A non-item Japanese card does not neutrally link to a held-item English card.
    ja_plain = _japanese_card("ZZ1-1")
    keys, stats = tcgdex.group_cards([uuids.card_view(with_fr_item, "international", "zz"),
                                      uuids.card_view(ja_plain, "asia", "ZZ")])
    assert keys["asia", "ZZ1-1"] != keys["international", "zz1-3"] and stats["unmatched"] == 1


def test_reprint_merging_handles_case_differing_suffix_and_ambiguous_bridges():
    # Case-differing suffix (ex vs EX) shares both fingerprint and reprint bucket without crashing.
    ex_low = card("zz1-1", suffix="ex", retreat=1)
    ex_up = card("zz1-2", suffix="EX", retreat=1)
    ex_no_retreat = card("zz1-3", suffix="ex")
    assert len(set(_oracles(ex_low, ex_up, ex_no_retreat))) == 1

    # An ambiguous bridge (retreat=None) compatible with two mutually conflicting cards (retreat=1 vs retreat=2)
    # stays unmerged regardless of fingerprint ordering.
    one, bridge, two = _oracles(card("zz1-1", retreat=1), card("zz1-2"), card("zz1-3", retreat=2))
    assert len({one, bridge, two}) == 3

    # Gradual multi-era wording drift still merges when structured fields agree.
    a, b, c = _oracles(
        card("zz1-1", effect="Flip a coin. If heads, the opponent Active Pokémon takes twenty damage."),
        card("zz1-2", effect="Flip a coin. If heads, the opponent Active Pokémon gets twenty damage now."),
        card("zz1-3", effect="Flip a coin. If heads, your opponent Active Pokémon gets twenty damage right now."),
    )
    assert a == b == c


def test_resistance_absent_with_weakness_present_conflicts_with_resistance():
    # Two English cards with identical stats and weaknesses, one with a resistance and one without.
    en_no_res = card("zz1-1", weaknesses=[{"type": "Fighting", "value": "×2"}], retreat=1)
    en_with_res = card("zz1-2", attack="Quick Attack", weaknesses=[{"type": "Fighting", "value": "×2"}],
                       resistances=[{"type": "Metal", "value": "-20"}], retreat=1)
    ja_no_res = _japanese_card("ZZ1-1", weaknesses=[{"type": "Fighting", "value": "×2"}], retreat=1)
    # A valueless resistance (upstream junk like S9-083 [{"type": "Colorless"}]) is treated as absent.
    ja_junk_res = _japanese_card("ZZ1-3", weaknesses=[{"type": "Fighting", "value": "×2"}],
                                 resistances=[{"type": "Colorless"}], retreat=1)
    # A legacy Japanese card omitting both weaknesses and resistances still treats resistance as unknown.
    ja_legacy = _japanese_card("ZZ1-2", retreat=1)
    keys, stats = tcgdex.group_cards([uuids.card_view(en_no_res, "international", "zz"),
                                      uuids.card_view(en_with_res, "international", "zz"),
                                      uuids.card_view(ja_no_res, "asia", "ZZ"),
                                      uuids.card_view(ja_junk_res, "asia", "ZZ"),
                                      uuids.card_view(ja_legacy, "asia", "ZZ")])
    assert keys["asia", "ZZ1-1"] == keys["international", "zz1-1"]
    assert keys["asia", "ZZ1-3"] == keys["international", "zz1-1"]
    assert stats["linked"] == 2 and stats["core_conflict"] == 0
    # Legacy card with no weaknesses is ambiguous between the two English cards rather than wrongly picking one.
    assert keys["asia", "ZZ1-2"] not in {keys["international", "zz1-1"], keys["international", "zz1-2"]}
    assert stats["ambiguous"] == 1


def test_similar_is_symmetric():
    import difflib
    # Real Strength Charm pair (ex15-81 vs ex4-74) whose SequenceMatcher ratios straddle 0.85 (0.8503 vs 0.8477).
    a = ("Attach Strength Charm to 1 of your Pokémon that doesn't already have a Pokémon Tool attached to it. "
         "If that Pokémon is Knocked Out, discard this card. Whenever an attack from the Pokémon that Strength Charm "
         "is attached to does damage to the Active Pokémon, this attack does 10 more damage (before applying Weakness "
         "and Resistance). Discard Strength Charm at the end of the turn in which this Pokémon attacks.")
    b = ("Attach Strength Charm to 1 of your Pokémon that doesn't already have a Pokémon Tool attached to it. "
         "If that Pokémon is Knocked Out, discard this card. Whenever an attack from the Pokémon that Strength Charm "
         "is attached to does damage to the Active Pokémon (after applying Weakness and Resistance), the attack does "
         "10 more damage. At the end of the turn in which this happens, discard Strength Charm.")
    wa, wb = tcgdex._words(a), tcgdex._words(b)
    assert difflib.SequenceMatcher(None, wa, wb, autojunk=False).ratio() >= tcgdex.SIMILAR
    assert difflib.SequenceMatcher(None, wb, wa, autojunk=False).ratio() < tcgdex.SIMILAR
    assert tcgdex._similar(a, b) is True and tcgdex._similar(b, a) is True


def test_guess_dex_resolves_localised_names_forms_and_rejects_conflicts(tmp_path):
    species = tcgdex.load_species_names()
    expected_langs = {"de", "en", "es", "fr", "it", "ja", "ko", "zh-cn", "zh-tw"}
    assert set(species) == expected_langs
    assert all(len(species[lang]) == 1025 for lang in expected_langs)
    with pytest.raises(TypeError):
        species["en"]["pikachu"] = 999  # cached index is read-only

    # A corrupted CSV with two different dex_ids colliding on a normalised name must fail fast.
    bad = tmp_path / "bad_species.csv"
    bad.write_text("dex_id,lang,name\n25,en,Pikachu\n26,en,pikachu\n", encoding="utf-8")
    with pytest.raises(ValueError, match="collides"):
        tcgdex.load_species_names(bad)

    def poke(names, category="Pokemon"):
        return {"category": category, "name": names}

    assert tcgdex.guess_dex(poke({"ja": "ピカチュウ"}), species) == [25]
    assert tcgdex.guess_dex(poke({"zh-tw": "光輝妙蛙花"}), species) == [3]
    assert tcgdex.guess_dex(poke({"zh-tw": "超能豔鴕"}), species) == [956]
    assert tcgdex.guess_dex(poke({"ja": "メガユキノオーex"}), species) == [460]
    assert tcgdex.guess_dex(poke({"ja": "かがやくリザードン"}), species) == [6]
    assert tcgdex.guess_dex(poke({"ja": "ガチグマ アカツキex"}), species) == [901]
    assert tcgdex.guess_dex(poke({"ja": "オーガポン みどりのめんex"}), species) == [1017]
    assert tcgdex.guess_dex(poke({"zh-tw": "阿羅拉 椰蛋樹V"}), species) == [103]
    assert tcgdex.guess_dex(poke({"ko": "카디나르마 ex"}), species) == [936]
    # Indonesian uses English species names, sometimes with <Trainer> tags or zero-width chars.
    assert tcgdex.guess_dex(poke({"id": "Bellibolt <Mistika> ex"}), species) == [939]
    assert tcgdex.guess_dex(poke({"id": "Munkidori\u200c ex"}), species) == [1015]
    assert tcgdex.guess_dex(poke({"id": "Farfetch'd"}), species) == [83]
    assert tcgdex.guess_dex(poke({"id": "Ogerpon Topeng Teal ex"}), species) == [1017]
    # Prefixed species whose names naturally end in "ex" or "v" must not lose their final letters.
    assert tcgdex.guess_dex(poke({"en": "Ice Rider Calyrex"}), species) == [898]
    assert tcgdex.guess_dex(poke({"en": "Alolan Smoliv"}), species) == [928]
    assert tcgdex.guess_dex(poke({"en": "Heat Rotom ex"}), species) == [479]
    # Trainers, multi-species Tag Teams, and conflicting language entries stay None.
    assert tcgdex.guess_dex(poke({"en": "Pikachu"}, category="Trainer"), species) is None
    assert tcgdex.guess_dex(poke({"en": "Pikachu & Zekrom GX"}), species) is None
    assert tcgdex.guess_dex(poke({"ja": "ピカチュウ", "zh-tw": "拉帝亞斯"}), species) is None


def test_pokemon_missing_dex_id_link_via_species_names_without_mutating_cards():
    english = card("zz1-1")
    zh_no_dex = _japanese_card("ZZ1-1")
    del zh_no_dex["dexId"]
    zh_no_dex["name"] = {"zh-tw": "皮卡丘"}
    zh_no_dex["versions"] = [{"finishes": ["nonfoil"], "printings": {"zh-tw": {}}}]

    id_no_dex = _japanese_card("ZZ1-2")
    del id_no_dex["dexId"]
    id_no_dex["name"] = {"id": "Pikachu <Red>"}
    id_no_dex["versions"] = [{"finishes": ["nonfoil"], "printings": {"id": {}}}]

    views = [uuids.card_view(english, "international", "zz"),
             uuids.card_view(zh_no_dex, "asia", "ZZ"),
             uuids.card_view(id_no_dex, "asia", "ZZ")]
    keys, stats = tcgdex.group_cards(views)
    assert keys["asia", "ZZ1-1"] == keys["international", "zz1-1"]
    assert keys["asia", "ZZ1-2"] == keys["international", "zz1-1"]
    assert stats["linked"] == 2
    assert "dexId" not in zh_no_dex and "dexId" not in id_no_dex

    # An English card omitting dexId also enters the neutral index: links its Asian print when unique...
    en_no_dex = card("zz1-2", attack="Quick Attack")
    del en_no_dex["dexId"]
    ja_match = _japanese_card("ZZ1-3")
    keys, stats = tcgdex.group_cards([uuids.card_view(en_no_dex, "international", "zz"),
                                      uuids.card_view(ja_match, "asia", "ZZ")])
    assert keys["asia", "ZZ1-3"] == keys["international", "zz1-2"] and stats["linked"] == 1
    assert "dexId" not in en_no_dex

    # ...and turns an Asian card ambiguous when it shares neutral stats with another English oracle.
    keys, stats = tcgdex.group_cards([uuids.card_view(english, "international", "zz"),
                                      uuids.card_view(en_no_dex, "international", "zz"),
                                      uuids.card_view(ja_match, "asia", "ZZ")])
    assert keys["asia", "ZZ1-3"] not in {keys["international", "zz1-1"], keys["international", "zz1-2"]}
    assert stats["ambiguous"] == 1


def test_illustrator_breaks_ambiguous_neutral_ties_conservatively():
    en_one = card("zz1-1", illustrator="Mitsuhiro Arita", weaknesses=[{"type": "Fighting", "value": "×2"}], retreat=1)
    # Second English oracle omits weaknesses (core candidate) and has a different illustrator.
    en_two = card("zz1-2", attack="Quick Attack", illustrator="Ken Sugimori", retreat=1)
    ja_one = _japanese_card("ZZ1-1", illustrator="mitsuhiro  arita",
                            weaknesses=[{"type": "Fighting", "value": "×2"}], retreat=1)
    ja_two = _japanese_card("ZZ1-2", illustrator="Ken Sugimori",
                            weaknesses=[{"type": "Fighting", "value": "×2"}], retreat=1)
    ja_other = _japanese_card("ZZ1-3", illustrator="Sui",
                              weaknesses=[{"type": "Fighting", "value": "×2"}], retreat=1)
    ja_none = _japanese_card("ZZ1-4", weaknesses=[{"type": "Fighting", "value": "×2"}], retreat=1)
    keys, stats = tcgdex.group_cards([uuids.card_view(en_one, "international", "zz"),
                                      uuids.card_view(en_two, "international", "zz"),
                                      uuids.card_view(ja_one, "asia", "ZZ"),
                                      uuids.card_view(ja_two, "asia", "ZZ"),
                                      uuids.card_view(ja_other, "asia", "ZZ"),
                                      uuids.card_view(ja_none, "asia", "ZZ")])
    assert keys["asia", "ZZ1-1"] == keys["international", "zz1-1"]
    assert keys["asia", "ZZ1-2"] == keys["international", "zz1-2"]
    assert keys["asia", "ZZ1-3"] not in {keys["international", "zz1-1"], keys["international", "zz1-2"]}
    assert keys["asia", "ZZ1-4"] not in {keys["international", "zz1-1"], keys["international", "zz1-2"]}
    assert stats["linked_illustrator"] == 2 and stats["ambiguous"] == 2

    # If both English candidates share the illustrator, the card stays ambiguous.
    en_same = card("zz1-3", attack="Tail Whip", illustrator="Mitsuhiro Arita", retreat=1)
    keys, stats = tcgdex.group_cards([uuids.card_view(en_one, "international", "zz"),
                                      uuids.card_view(en_same, "international", "zz"),
                                      uuids.card_view(ja_one, "asia", "ZZ")])
    assert keys["asia", "ZZ1-1"] not in {keys["international", "zz1-1"], keys["international", "zz1-3"]}
    assert stats["ambiguous"] == 1

    # If any competing English oracle has no known illustrator, stay conservative and do not break the tie.
    en_unknown = card("zz1-4", attack="Tail Whip", retreat=1)
    keys, stats = tcgdex.group_cards([uuids.card_view(en_one, "international", "zz"),
                                      uuids.card_view(en_unknown, "international", "zz"),
                                      uuids.card_view(ja_one, "asia", "ZZ")])
    assert keys["asia", "ZZ1-1"] not in {keys["international", "zz1-1"], keys["international", "zz1-4"]}
    assert stats["ambiguous"] == 1


def _trainer(cid, name, *, trainer_type=None, effect=None, hp=None, serie="zz", lang="en", region="international"):
    c = {"id": cid, "localId": cid.split("-")[-1], "category": "Trainer", "name": {lang: name},
         "versions": [{"finishes": ["nonfoil"], "printings": {lang: {}}}]}
    if trainer_type is not None:
        c["trainerType"] = trainer_type
    if effect is not None:
        c["effect"] = {lang: effect}
    if hp is not None:
        c["hp"] = hp
    return uuids.card_view(c, region, serie)


def _energy(cid, name, *, energy_type=None, effect=None, serie="zz", lang="en", region="international"):
    c = {"id": cid, "localId": cid.split("-")[-1], "category": "Energy", "name": {lang: name},
         "versions": [{"finishes": ["nonfoil"], "printings": {lang: {}}}]}
    if energy_type is not None:
        c["energyType"] = energy_type
    if effect is not None:
        c["effect"] = {lang: effect}
    return uuids.card_view(c, region, serie)


def test_english_trainers_merge_across_rewordings_errata_and_missing_types():
    # Missing WOTC trainerType, era wording changes, official errata, and upstream missing-text tokens all merge.
    views = [
        _trainer("base1-94", "Potion", effect="Remove up to 2 damage counters from 1 of your Pokémon."),
        _trainer("bw1-100", "Potion", trainer_type="Item", effect="Heal 30 damage from 1 of your Pokémon."),
        _trainer("swsh5-132", "Rapid Strike Style Mustard", trainer_type="Supporter",
                 effect="Put a Rapid Strike Pokémon from your discard pile onto your Bench."),
        _trainer("swsh9tg-TG27", "Rapid Strike Style Mustard", trainer_type="Supporter",
                 effect="$$$CARD.RULES.MISSING.TOKEN$$$"),
        # Conflicting non-empty trainerType stays separate unless fixed by trainerTypeFixes.
        _trainer("col1-78", "Dual Ball", trainer_type="Item", effect="Flip 2 coins."),
        _trainer("ecard1-139", "Dual Ball", trainer_type="Stadium", effect="Flip 2 coins."),
        _trainer("sv1-1", "Mystery Card", trainer_type="Item", effect="Draw a card."),
        _trainer("sv2-1", "Mystery Card", trainer_type="Supporter", effect="Draw a card."),
        # Different HP (e.g. 10 HP vs 50 HP Mysterious Fossil) stays separate automatically.
        _trainer("base3-62", "Mysterious Fossil", hp=10, effect="Play as a Basic Pokémon."),
        _trainer("ex2-91", "Mysterious Fossil", trainer_type="Item", hp=10, effect="Play as a Basic Pokémon."),
        _trainer("ex12-79", "Mysterious Fossil", trainer_type="Item", hp=50, effect="Play as a Basic Pokémon."),
        # Pocket card stays separate from paper TCG namesake.
        _trainer("A1-1", "Potion", trainer_type="Item", effect="Heal 20 damage.", serie="tcgp"),
    ]
    overrides = tcgdex.OracleOverrides(splits={}, trainer_type_fixes={"international/ecard1-139": "Item"})
    keys, _ = tcgdex.group_cards(views, oracle_splits=overrides)
    assert keys["international", "base1-94"] == keys["international", "bw1-100"]
    assert keys["international", "A1-1"] != keys["international", "bw1-100"]
    assert keys["international", "swsh5-132"] == keys["international", "swsh9tg-TG27"]
    assert keys["international", "col1-78"] == keys["international", "ecard1-139"]
    assert keys["international", "sv1-1"] != keys["international", "sv2-1"]
    assert keys["international", "base3-62"] == keys["international", "ex2-91"] != keys["international", "ex12-79"]


def test_english_energies_separate_basic_from_special_despite_mislabeled_energy_type():
    views = [
        # Basic Lightning Energy with missing energyType (Trainer Kit) merges with Normal Basic Lightning Energy.
        _energy("base1-100", "Lightning Energy", energy_type="Normal"),
        _energy("tk-1", "Lightning Energy"),
        # Special Energy mislabeled Normal by TCGdex merges with Special Energy.
        _energy("sv02-192", "Reversal Energy", energy_type="Special", effect="Provides {C} Energy."),
        _energy("sv04-266", "Reversal Energy", energy_type="Normal", effect="Provides {C} Energy."),
        # Special Energy missing both energyType and effect (gold reprint) merges when only Special exists.
        _energy("me04-084", "Bubbly Water Energy", energy_type="Normal", effect="Provides {W} Energy."),
        _energy("me06-132", "Bubbly Water Energy"),
        # Basic Darkness Energy stays separate from Special Darkness Energy, and an unknown card cannot bridge them.
        _energy("bw1-111", "Darkness Energy", energy_type="Normal"),
        _energy("col1-86", "Darkness Energy", energy_type="Special", effect="Attack does 10 more damage."),
        _energy("zz-unknown", "Darkness Energy"),
    ]
    keys, _ = tcgdex.group_cards(views, oracle_splits=tcgdex.EMPTY_ORACLE_OVERRIDES)
    assert keys["international", "base1-100"] == keys["international", "tk-1"]
    assert keys["international", "sv02-192"] == keys["international", "sv04-266"]
    assert keys["international", "me04-084"] == keys["international", "me06-132"]
    assert keys["international", "bw1-111"] != keys["international", "col1-86"]
    assert keys["international", "zz-unknown"] not in {keys["international", "bw1-111"],
                                                       keys["international", "col1-86"]}


def test_oracle_splits_isolate_distinct_same_name_cards_and_leave_non_english_untouched():
    views = [
        _trainer("gym2-116", "Master Ball", effect="Look at top 7."),
        _trainer("ex8-88", "Master Ball", trainer_type="Item", effect="Look at top 7 cards."),
        _trainer("bw10-94", "Master Ball", trainer_type="Item", effect="Search for any Pokémon."),
        _trainer("sv05-153", "Master Ball", trainer_type="Item", effect="Search your deck for a Pokémon."),
        # Non-English cards keep existing trainerType + text matching (empty-text WOTC JA does not merge into ACE SPEC).
        _trainer("PMCG1-090", "パソコン通信", lang="ja", region="asia"),
        _trainer("SV-P-224", "パソコン通信", trainer_type="Item", effect="山札から好きなカードを1枚選ぶ。",
                 lang="ja", region="asia"),
    ]
    overrides = tcgdex.OracleOverrides(
        splits={"international/gym2-116": "master-ball/classic", "international/ex8-88": "master-ball/classic"},
        trainer_type_fixes={},
    )
    keys, _ = tcgdex.group_cards(views, oracle_splits=overrides)
    assert keys["international", "gym2-116"] == keys["international", "ex8-88"]
    assert keys["international", "bw10-94"] == keys["international", "sv05-153"]
    assert keys["international", "gym2-116"] != keys["international", "bw10-94"]
    assert keys["asia", "PMCG1-090"] != keys["asia", "SV-P-224"]


def test_load_oracle_splits_and_spine_validation(tmp_path):
    loaded = tcgdex.load_oracle_splits()
    with pytest.raises(TypeError):
        loaded.splits["international/zz1-1"] = "x"  # type: ignore[index]

    bad_dup = tmp_path / "dup.json"
    bad_dup.write_text(json.dumps({
        "splits": {"a": {"cards": ["international/zz1-1"]}, "b": {"cards": ["international/zz1-1"]}},
        "trainerTypeFixes": {},
    }))
    with pytest.raises(ValueError, match="listed in both"):
        tcgdex.load_oracle_splits(bad_dup)

    bad_fix = tmp_path / "fix.json"
    bad_fix.write_text(json.dumps({"splits": {}, "trainerTypeFixes": {"international/zz1-1": "Bogus"}}))
    with pytest.raises(ValueError, match="invalid trainerType"):
        tcgdex.load_oracle_splits(bad_fix)

    bad_shape = tmp_path / "shape.json"
    bad_shape.write_text(json.dumps({"splits": [], "trainerTypeFixes": {}}))
    with pytest.raises(ValueError, match="must be a JSON object"):
        tcgdex.load_oracle_splits(bad_shape)

    # Spine check catches missing cards, cross-name split groups, raw-fingerprint collisions, and unexplained splits.
    t1 = {"id": "zz1-1", "localId": "1", "category": "Trainer", "name": {"en": "Bill"},
          "effect": {"en": "Draw 2 cards."}, "versions": [{"finishes": ["nonfoil"], "printings": {"en": {}}}]}
    t2 = {"id": "zz1-2", "localId": "2", "category": "Trainer", "name": {"en": "Bill"},
          "effect": {"en": "Draw 2 cards."}, "versions": [{"finishes": ["nonfoil"], "printings": {"en": {}}}]}
    t3 = {"id": "zz1-3", "localId": "3", "category": "Trainer", "name": {"en": "Erika"},
          "effect": {"en": "Draw 3 cards."}, "versions": [{"finishes": ["nonfoil"], "printings": {"en": {}}}]}
    spine = write_spine(tmp_path / "sp", [t1, t2, t3])

    good = tmp_path / "good.json"
    good.write_text(json.dumps({"splits": {"bill/wotc": {"cards": ["international/zz1-1", "international/zz1-2"]}},
                                "trainerTypeFixes": {}}))
    assert spine_module.oracle_split_errors(spine, good) == []
    assert any("must be a JSON object" in e for e in spine_module.oracle_split_errors(spine, bad_shape))

    bad_fp = tmp_path / "bad_fp.json"
    bad_fp.write_text(json.dumps({"splits": {"bill/wotc": {"cards": ["international/zz1-1"]}}, "trainerTypeFixes": {}}))
    assert any("shares raw fingerprint" in e for e in spine_module.oracle_split_errors(spine, bad_fp))

    bad_span = tmp_path / "bad_span.json"
    bad_span.write_text(json.dumps({"splits": {"mixed": {"cards": ["international/zz1-1", "international/zz1-2",
                                                                   "international/zz1-3"]}}, "trainerTypeFixes": {}}))
    assert any("spans multiple cards" in e for e in spine_module.oracle_split_errors(spine, bad_span))

    # Unexplained split guard catches a Trainer type typo, a textless Special Energy tagged Normal, and a typeless
    # Basic/Special-ambiguous Darkness Energy.
    d1 = {"id": "zz1-4", "localId": "4", "category": "Trainer", "trainerType": "Item", "name": {"en": "Dual Ball"},
          "effect": {"en": "Flip 2 coins."}, "versions": [{"finishes": ["nonfoil"], "printings": {"en": {}}}]}
    d2 = {"id": "zz1-5", "localId": "5", "category": "Trainer", "trainerType": "Stadium", "name": {"en": "Dual Ball"},
          "effect": {"en": "Flip 2 coins."}, "versions": [{"finishes": ["nonfoil"], "printings": {"en": {}}}]}
    e1 = {"id": "zz1-6", "localId": "6", "category": "Energy", "energyType": "Special",
          "name": {"en": "Bubbly Water Energy"}, "effect": {"en": "Provides {W} Energy."},
          "versions": [{"finishes": ["nonfoil"], "printings": {"en": {}}}]}
    e2 = {"id": "zz1-7", "localId": "7", "category": "Energy", "energyType": "Normal",
          "name": {"en": "Bubbly Water Energy"}, "versions": [{"finishes": ["nonfoil"], "printings": {"en": {}}}]}
    k1 = {"id": "zz1-8", "localId": "8", "category": "Energy", "energyType": "Normal",
          "name": {"en": "Darkness Energy"}, "versions": [{"finishes": ["nonfoil"], "printings": {"en": {}}}]}
    k2 = {"id": "zz1-9", "localId": "9", "category": "Energy", "energyType": "Special",
          "name": {"en": "Darkness Energy"}, "effect": {"en": "+10 damage."},
          "versions": [{"finishes": ["nonfoil"], "printings": {"en": {}}}]}
    k3 = {"id": "zz1-10", "localId": "10", "category": "Energy", "name": {"en": "Darkness Energy"},
          "versions": [{"finishes": ["nonfoil"], "printings": {"en": {}}}]}
    sp2 = write_spine(tmp_path / "sp2", [d1, d2, e1, e2, k1, k2, k3])
    empty = tmp_path / "empty.json"
    empty.write_text(json.dumps({"splits": {}, "trainerTypeFixes": {}}))
    errs = spine_module.oracle_split_errors(sp2, empty)
    assert any("unexplained split on tcg/Trainer 'dual ball'" in e for e in errs)
    assert any("unexplained split on tcg/Energy 'bubbly water energy'" in e for e in errs)
    assert any("unknown basic/special kind" in e for e in errs)


def test_canonical_english_te_names_fold_basic_energy_and_character_subtitles():
    views = [
        _energy("base1-99", "Grass Energy", energy_type="Normal"),
        _energy("sve-001", "Basic Grass Energy", energy_type="Normal"),
        _trainer("swsh1-178", "Professor's Research", trainer_type="Supporter", effect="Discard your hand and draw 7."),
        _trainer("cel25-23", "Professor's Research (Professor Oak)", trainer_type="Supporter",
                 effect="Discard your hand and draw 7 cards."),
        _trainer("sv01-189", "Professor's Research (Professor Sada)", trainer_type="Supporter",
                 effect="Discard your hand and draw 7 cards."),
        _trainer("swsh2-154", "Boss's Orders", trainer_type="Supporter", effect="Switch 1 of opponent's Benched."),
        _trainer("swsh45-58", "Boss's Orders (Giovanni)", trainer_type="Supporter", effect="Switch 1 Benched."),
        _trainer("sv02-172", "Boss's Orders (Ghetsis)", trainer_type="Supporter", effect="Switch in 1 Benched."),
    ]
    keys, _ = tcgdex.group_cards(views, oracle_splits=tcgdex.EMPTY_ORACLE_OVERRIDES)
    assert keys["international", "base1-99"] == keys["international", "sve-001"]
    assert len({keys["international", "swsh1-178"], keys["international", "cel25-23"],
                keys["international", "sv01-189"]}) == 1
    assert len({keys["international", "swsh2-154"], keys["international", "swsh45-58"],
                keys["international", "sv02-172"]}) == 1


def test_non_english_trainers_and_energies_link_by_name_with_splits_fixes_and_conflict_guard():
    # Multi-language card helper for testing upstream multi-language corruptions.
    def _multi_trainer(cid, names, trainer_type="Item"):
        return uuids.card_view({
            "id": cid, "localId": cid.split("-")[-1], "category": "Trainer", "name": names,
            "trainerType": trainer_type,
            "versions": [{"finishes": ["nonfoil"], "printings": {lang: {} for lang in names}}],
        }, "asia", "SV")

    views = [
        # English anchors
        _trainer("base1-71", "Computer Search", effect="Discard 2 cards."),
        _trainer("bw7-137", "Computer Search", trainer_type="Item", effect="ACE SPEC."),
        _trainer("sv1-194", "Switch", trainer_type="Item", effect="Switch your Active."),
        _trainer("sv1-196", "Ultra Ball", trainer_type="Item", effect="Discard 2, search a Pokémon."),
        _trainer("sm4-96", "Lusamine", trainer_type="Supporter", effect="Put 2 Supporters/Stadiums into hand."),
        _trainer("sm8-182", "Lusamine ◇", trainer_type="Supporter", effect="Prevent all damage done to Ultra Beasts."),
        _trainer("me01-125", "Mystery Garden", trainer_type="Stadium", effect="Draw until you have Psychic cards."),
        _energy("bw1-111", "Darkness Energy", energy_type="Normal"),
        _energy("neo1-104", "Darkness Energy", energy_type="Special", effect="Between turns damage."),
        _energy("col1-86", "Darkness Energy", energy_type="Special", effect="Attacks do 10 more damage."),
        # Asian cards
        _trainer("PMCG1-090", "パソコン通信", lang="ja", region="asia"),
        _trainer("SV-P-224", "パソコン通信", trainer_type="Item", effect="山札から選ぶ。", lang="ja", region="asia"),
        _trainer("SM8-092", "ルザミーネ", trainer_type="Supporter", lang="ja", region="asia"),
        _trainer("M1S-061", "ミステリーガーデン", trainer_type="Item", lang="ja", region="asia"),
        # Upstream multi-language corruptions: conflicting Trainer names (SV4K-060) and Trainer/Energy fused with an
        # unmapped Pokémon in another language (SV-P-043) must both stay unlinked.
        _multi_trainer("SV4K-060", {"ja": "ポケモンいれかえ", "ko": "하이퍼볼"}),
        uuids.card_view({
            "id": "SV-P-043", "localId": "043", "category": "Energy", "energyType": "Normal",
            "name": {"ja": "基本悪エネルギー", "zh-tw": "狠辣椒ex"},
            "versions": [{"finishes": ["nonfoil"], "printings": {"ja": {}, "zh-tw": {}}}],
        }, "asia", "SV"),
        # Basic Darkness Energy with scraped copyright footer in ja, and zh-tw mislabeled energyType="Special".
        _energy("SV-P-181", "基本悪エネルギー", energy_type="Normal",
                effect="&copy;Pokémon/Nintendo/Creatures/GAME FREAK.", lang="ja", region="asia"),
        _energy("SVB-DAR", "基本惡能量", energy_type="Special", lang="zh-tw", region="asia"),
        # Neo Special Darkness Energy routed by split, not basic or EX special.
        _energy("neo1-094", "闇のエネルギー", lang="ja", region="asia"),
    ]
    overrides = tcgdex.OracleOverrides(
        splits={
            "international/base1-71": "computer-search/wotc",
            "asia/PMCG1-090": "computer-search/wotc",
            "international/neo1-104": "darkness-energy/special-neo",
            "asia/neo1-094": "darkness-energy/special-neo",
        },
        trainer_type_fixes={"asia/M1S-061": "Stadium"},
        en_name_overrides={"asia/SM8-092": "Lusamine ◇"},
    )
    te_names = {
        "Trainer": {
            ("ja", "パソコン通信"): "computer search",
            ("ja", "ルザミーネ"): "lusamine",
            ("ja", "ミステリーガーデン"): "mystery garden",
            ("ja", "ポケモンいれかえ"): "switch",
            ("ko", "하이퍼볼"): "ultra ball",
        },
        "Energy": {
            ("ja", "基本悪エネルギー"): "basic darkness energy",
            ("zh-tw", "基本惡能量"): "basic darkness energy",
            ("ja", "闇のエネルギー"): "darkness energy",
        },
    }
    keys, stats = tcgdex.group_cards(views, oracle_splits=overrides, trainer_energy_names=te_names)
    assert keys["asia", "PMCG1-090"] == keys["international", "base1-71"]
    assert keys["asia", "SV-P-224"] == keys["international", "bw7-137"]
    assert keys["asia", "SM8-092"] == keys["international", "sm8-182"] != keys["international", "sm4-96"]
    assert keys["asia", "M1S-061"] == keys["international", "me01-125"]
    assert keys["asia", "SV4K-060"] not in {keys["international", "sv1-194"], keys["international", "sv1-196"]}
    assert keys["asia", "SV-P-043"] != keys["international", "bw1-111"]
    assert keys["asia", "SV-P-181"] == keys["international", "bw1-111"]
    assert keys["asia", "SVB-DAR"] == keys["international", "bw1-111"]
    assert keys["asia", "neo1-094"] == keys["international", "neo1-104"] != keys["international", "col1-86"]
    assert stats["linked_name"] == 7 and stats["unmatched"] == 2


def test_trainer_energy_names_and_non_english_split_validation(tmp_path):
    loaded = tcgdex.load_trainer_energy_names()
    with pytest.raises(TypeError):
        loaded["Trainer"][("ja", "x")] = "y"  # type: ignore[index]

    bad_dup = tmp_path / "dup.csv"
    bad_dup.write_text("category,lang,name,en_name\nTrainer,ja,キズぐすり,Potion\nTrainer,ja,キズぐすり,Super Potion\n",
                       encoding="utf-8")
    with pytest.raises(ValueError, match="collides"):
        tcgdex.load_trainer_energy_names(bad_dup)

    bad_cat = tmp_path / "cat.csv"
    bad_cat.write_text("category,lang,name,en_name\nPokemon,ja,ピカチュウ,Pikachu\n", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid category"):
        tcgdex.load_trainer_energy_names(bad_cat)

    bad_hdr = tmp_path / "hdr.csv"
    bad_hdr.write_text("cat,lang,name\nTrainer,ja,マサキ\n", encoding="utf-8")
    with pytest.raises(ValueError, match="missing required columns"):
        tcgdex.load_trainer_energy_names(bad_hdr)

    # Spine checks validate trainer_energy_names targets and non-English splits / enNameOverrides.
    en_bill = {"id": "zz1-1", "localId": "1", "category": "Trainer", "name": {"en": "Bill"},
               "versions": [{"finishes": ["nonfoil"], "printings": {"en": {}}}]}
    ja_bill = {"id": "ZZ1-1", "localId": "1", "category": "Trainer", "name": {"ja": "マサキ"},
               "versions": [{"finishes": ["nonfoil"], "printings": {"ja": {}}}]}
    sp = write_spine(tmp_path / "sp", [en_bill])
    sp.sets["asia/ZZ1"] = {"region": "asia", "set": "ZZ1", "serie": "ZZ", "languages": {}}
    ja_bill["oracleId"] = sp.cards["international/zz1"]["cards"][0]["oracleId"]
    sp.cards["asia/ZZ1"] = {"region": "asia", "set": "ZZ1", "cards": [ja_bill]}

    good_csv = tmp_path / "good.csv"
    good_csv.write_text("category,lang,name,en_name\nTrainer,ja,マサキ,Bill\n", encoding="utf-8")
    assert spine_module.trainer_energy_name_errors(sp, good_csv) == []
    assert any("missing required columns" in e for e in spine_module.trainer_energy_name_errors(sp, bad_hdr))

    bad_csv = tmp_path / "bad.csv"
    bad_csv.write_text(
        "category,lang,name,en_name\n"
        "Trainer,en,Bill,Bill\n"
        "Trainer,ja,存在しない,Ghost Card\n"
        "Energy,ja,変なエネルギー,Basic Dragon Energy\n",
        encoding="utf-8",
    )
    csv_errs = spine_module.trainer_energy_name_errors(sp, bad_csv)
    assert any("must not map English" in e for e in csv_errs)
    assert any("targets unknown English card 'ghost card'" in e for e in csv_errs)
    assert any("invalid Basic Energy 'basic dragon energy'" in e for e in csv_errs)

    good_splits = tmp_path / "good_splits.json"
    good_splits.write_text(json.dumps({
        "splits": {"bill/wotc": {"cards": ["international/zz1-1", "asia/ZZ1-1"]}},
        "trainerTypeFixes": {"asia/ZZ1-1": "Item"},
        "enNameOverrides": {"asia/ZZ1-1": "Bill"},
    }))
    assert spine_module.oracle_split_errors(sp, good_splits, good_csv) == []

    # Catch a non-English split member that failed to land on the split group's English oracle.
    ja_bill["oracleId"] = "00000000-0000-0000-0000-000000000000"
    assert any("span 2 oracles" in e for e in spine_module.oracle_split_errors(sp, good_splits, good_csv))
    ja_bill["oracleId"] = sp.cards["international/zz1"]["cards"][0]["oracleId"]

    bad_override = tmp_path / "bad_override.json"
    bad_override.write_text(json.dumps({
        "splits": {},
        "trainerTypeFixes": {},
        "enNameOverrides": {"international/zz1-1": "Bill", "asia/ZZ1-1": "No Such Card"},
    }))
    ov_errs = spine_module.oracle_split_errors(sp, bad_override, good_csv)
    assert any("not a non-English Trainer/Energy" in e for e in ov_errs)
    assert any("targets unknown English card 'No Such Card'" in e for e in ov_errs)


# --- UUIDs --------------------------------------------------------------------------------------------------------


def test_the_spine_is_stamped_the_same_every_time(tmp_path):
    one = write_spine(tmp_path / "a", [card("zz1-1"), card("zz1-2")])
    two = write_spine(tmp_path / "b", [card("zz1-1"), card("zz1-2")])
    assert one.cards == two.cards and one.sets == two.sets
    again = copy.deepcopy(one.cards)
    one.stamp()
    assert one.cards == again
    c = one.cards["international/zz1"]["cards"][0]
    assert list(c)[:3] == ["id", "uuid", "oracleId"]
    assert c["oracleId"] == one.cards["international/zz1"]["cards"][1]["oracleId"]   # two prints, one card


def test_a_card_keeps_its_uuid_when_tcgdex_renames_its_set(tmp_path, monkeypatch):
    before = write_spine(tmp_path, [card("zz1-1")])
    old = before.cards["international/zz1"]["cards"][0]["uuid"]
    renames = tmp_path / "renames.json"
    renames.write_text(json.dumps({"sets": {"international/zz1": "international/zz2"}}))
    monkeypatch.setattr(uuids, "RENAMES", renames)
    after = uuids.Spine(series=before.series, registry_path=before.registry_path,
                        sets={"international/zz2": {"region": "international", "set": "zz2", "serie": "zz",
                                                    "languages": {}}},
                        cards={"international/zz2": {"region": "international", "set": "zz2",
                                                     "cards": [{**card("zz2-1")}]}})
    after.stamp(before)
    assert after.sets["international/zz2"]["uuid"] == before.sets["international/zz1"]["uuid"]
    assert after.cards["international/zz2"]["cards"][0]["uuid"] == old


def test_a_printing_keeps_its_uuid_when_its_version_key_changes(tmp_path):
    stamped = [{"key": "staff", "promoTypes": [{"name": "staff", "category": "stamp"}], "finishes": ["holo"],
                "identifiers": {"tcgdexVariantIds": {"holo": "s1"}}, "printings": {"en": {}}}]
    before = write_spine(tmp_path, [card("zz1-1", versions=stamped)])
    old = printings(before.cards["international/zz1"]["cards"][0])[0]["uuid"]
    renamed = copy.deepcopy(stamped)
    renamed[0].update(key="staff-stamp", promoTypes=[{"name": "staff-stamp", "category": "stamp"}])
    after = copy.deepcopy(before)
    after.cards["international/zz1"]["cards"][0]["versions"] = renamed
    after.stamp(before)
    assert printings(after.cards["international/zz1"]["cards"][0])[0]["uuid"] == old


def test_an_oracle_keeps_its_uuid_when_tcgdex_fixes_its_text(tmp_path):
    before = write_spine(tmp_path, [card("zz1-1", attack="Thundr Shock")])
    old = before.cards["international/zz1"]["cards"][0]["oracleId"]
    after = copy.deepcopy(before)
    after.cards["international/zz1"]["cards"][0]["attacks"][0]["name"] = {"en": "Thunder Shock"}
    after.stamp(before)
    assert after.cards["international/zz1"]["cards"][0]["oracleId"] == old


def test_the_spine_errors_name_a_wrong_uuid(tmp_path):
    spine = write_spine(tmp_path, [card("zz1-1")])
    registry = uuids.load_registry(spine.registry_path)
    assert uuids.errors(spine, registry) == []
    spine.cards["international/zz1"]["cards"][0]["versions"][0]["printings"]["en"]["uuid"] = str(uuids.NAMESPACE)
    assert any(e.startswith("printings international/zz1-1~en: uuid") for e in uuids.errors(spine, registry))


# --- links --------------------------------------------------------------------------------------------------------


def _box(*items):
    return {"id": "zz1-box", "region": "international", "set": "zz1", "category": "other", "name": "Box",
            "contentsStatus": "complete", "contents": {"cards": list(items)},
            "releases": [{"language": "en", "name": "Box", "sources": ["https://example.com/"]}]}


def test_a_products_card_must_be_a_printing_with_its_tcgplayer_product(tmp_path):
    versions = [{"finishes": ["holo"], "identifiers": {"tcgdexVariantIds": {"holo": "v1"}},
                 "printings": {"en": {"identifiers": {"tcgplayerProductIds": {"holo": 7}}}}}]
    good = {"tcgdexCardId": "zz1-1", "tcgdexVariantId": "v1", "tcgplayerProductId": 7, "count": 1, "role": "promo"}
    spine = write_spine(tmp_path, [card("zz1-1", versions=versions)], [_box(good)])
    assert spine_module.link_errors(spine) == []
    spine.families = [Family(spine.families[0].path, _box({**good, "tcgdexVariantId": "v9"},
                                                          {**good, "tcgplayerProductId": 8}))]
    errors = spine_module.link_errors(spine)
    assert any("no printing of international/zz1-1 has TCGdex variant v9" in e for e in errors)
    assert any("names TCGplayer product 8" in e for e in errors)


def test_an_oracle_joined_to_another_is_retired_with_the_other_as_its_successor(tmp_path):
    before = write_spine(tmp_path, [card("zz1-1"), card("zz1-2", attack="Thunder Jolt")])
    one, two = before.cards["international/zz1"]["cards"]
    assert one["oracleId"] != two["oracleId"]
    after = copy.deepcopy(before)
    after.cards["international/zz1"]["cards"][1]["attacks"][0]["name"] = {"en": "Thunder Shock"}
    after.stamp(before)
    assert {c["oracleId"] for c in after.cards["international/zz1"]["cards"]} == {one["oracleId"]}
    assert uuids.load_registry(before.registry_path)["oracles"]["successors"] == {two["oracleId"]: [one["oracleId"]]}


def test_a_printing_whose_variants_another_took_is_retired_with_it_as_its_successor(tmp_path):
    versions = [{"finishes": ["nonfoil"], "identifiers": {"tcgdexVariantIds": {"nonfoil": "v1"}}, "printings": {"en": {}}},
                {"key": "staff", "promoTypes": [{"name": "staff", "category": "stamp"}], "finishes": ["holo"],
                 "identifiers": {"tcgdexVariantIds": {"holo": "v2"}}, "printings": {"en": {}}}]
    before = write_spine(tmp_path, [card("zz1-1", versions=versions)])
    plain, staff = (p["uuid"] for p in printings(before.cards["international/zz1"]["cards"][0]))
    after = copy.deepcopy(before)
    after.cards["international/zz1"]["cards"][0]["versions"] = [
        {"finishes": ["nonfoil", "holo"], "identifiers": {"tcgdexVariantIds": {"nonfoil": "v1", "holo": "v2"}},
         "printings": {"en": {}}}]
    after.stamp(before)
    assert [p["uuid"] for p in printings(after.cards["international/zz1"]["cards"][0])] == [plain]
    registry = uuids.load_registry(before.registry_path)
    assert registry["printings"]["successors"] == {staff: [plain]}
    # The registry saved it, grouped as the keys are not: a retired UUID and its successors.
    saved = json.loads((before.registry_path / "printings.json").read_text())
    assert saved["successors"] == {staff: [plain]} and saved["bridges"] == {}


def test_successors_since_finds_what_replaced_a_uuid_that_left_before_they_were_recorded(tmp_path):
    before = write_spine(tmp_path, [card("zz1-1"), card("zz1-2", attack="Thunder Jolt")])
    prior = uuids.load_registry(before.registry_path)
    one, two = (c["oracleId"] for c in before.cards["international/zz1"]["cards"])
    after = copy.deepcopy(before)
    after.cards["international/zz1"]["cards"][1]["attacks"][0]["name"] = {"en": "Thunder Shock"}
    after.stamp(before)
    registry = uuids.load_registry(after.registry_path)
    registry["oracles"]["successors"] = {}   # as a run before successors were recorded left it
    uuids.successors_since(after, registry, before, prior)
    assert registry["oracles"]["successors"] == {two: [one]}
    assert all(registry[k]["successors"] == {} for k in uuids.KINDS if k != "oracles")


def _version(key, variant):
    promos = [{"name": name, "category": "foil" if name.endswith("foil") else "stamp"}
              for name in key.split("+") if name]
    return {**({"key": key, "promoTypes": promos} if key else {}), "finishes": ["nonfoil"],
            "identifiers": {"tcgdexVariantIds": {"nonfoil": variant}}, "printings": {"en": {}}}


def _redescribe(tmp_path, keys_before, keys_after):
    """The printings' UUIDs by version key before, those after, and the successors recorded, when TCGdex replaces
    every variant of a card (new variant ids) with the versions `keys_after`."""
    before = write_spine(tmp_path, [card("zz1-1", versions=[_version(k, f"a{i}") for i, k in enumerate(keys_before)])])
    after = copy.deepcopy(before)
    after.cards["international/zz1"]["cards"][0]["versions"] = [_version(k, f"b{i}") for i, k in enumerate(keys_after)]
    after.stamp(before)
    was = {p["versionKey"]: p["uuid"] for p in printings(before.cards["international/zz1"]["cards"][0])}
    now = {p["versionKey"]: p["uuid"] for p in printings(after.cards["international/zz1"]["cards"][0])}
    return was, now, uuids.load_registry(before.registry_path)["printings"]["successors"]


def test_a_variant_tcgdex_redescribed_is_succeeded_by_the_printing_nearest_its_version(tmp_path):
    # TCGdex dropped the galaxy foil of every variant, which gave each a new variant id.
    was, now, successors = _redescribe(tmp_path, ["galaxy-foil", "1st-edition+galaxy-foil", "staff"],
                                       ["", "1st-edition", "staff"])
    assert successors == {was["galaxy-foil"]: [now[""]], was["1st-edition+galaxy-foil"]: [now["1st-edition"]]}


def test_a_variant_tcgdex_dropped_has_no_successor(tmp_path):
    _, _, successors = _redescribe(tmp_path, ["", "staff"], [""])
    assert successors == {}


def test_a_variant_two_new_printings_are_as_near_to_has_no_successor(tmp_path):
    _, _, successors = _redescribe(tmp_path, ["staff"], ["", "staff+pokemon-center"])
    assert successors == {}


# --- language integrity -------------------------------------------------------------------------------------------


def test_strip_language_drops_exclusive_variants_and_emptied_localized_dicts():
    raw = {
        "id": "SV7-001", "localId": "001", "category": "Pokemon",
        "languages": ["ja", "zh-tw", "zh-cn"],
        "images": {"ja": "https://img/ja", "zh-tw": "https://img/tw"},
        "name": {"ja": "レディバ", "zh-tw": "芭瓢蟲", "zh-cn": "芭瓢蟲"},
        "effect": {"zh-cn": "only"},
        "evolveFrom": {"zh-cn": "only"},
        "item": {"name": {"zh-cn": "only"}},
        "attacks": [{"name": {"ja": "とびだしヘッド", "zh-cn": "魯莽頭擊"}, "effect": {"zh-cn": "only"}, "cost": ["Colorless"]}],
        "legacyVariants": False,
        "variants": [
            {"type": "normal", "variantId": "v1"},
            {"type": "holo", "languages": ["zh-cn"], "variantId": "v2"},
            {"type": "reverse", "languages": ["ja", "zh-cn"], "variantId": "v3"},
        ],
    }
    stripped = tcgdex.strip_language(raw, "zh-cn")
    assert stripped["languages"] == ["ja", "zh-tw"]
    assert stripped["name"] == {"ja": "レディバ", "zh-tw": "芭瓢蟲"}
    assert "effect" not in stripped and "evolveFrom" not in stripped and "item" not in stripped
    assert stripped["attacks"] == [{"name": {"ja": "とびだしヘッド"}, "cost": ["Colorless"]}]
    # The zh-cn-only variant is dropped rather than left with languages=[], which tcgdex.versions() treats as all langs.
    assert stripped["variants"] == [
        {"type": "normal", "variantId": "v1"},
        {"type": "reverse", "languages": ["ja"], "variantId": "v3"},
    ]


def test_phantom_zh_cn_detection_and_build_stripping(tmp_path, monkeypatch):
    monkeypatch.setattr(import_tcgdex.tcgdex, "load_set_stamps", lambda: {})
    series = [{"id": "SV", "folder": "data-asia", "name": {"ja": "SV", "zh-tw": "SV", "zh-cn": "SV"}}]
    sets = [
        {"id": "SV7", "file": "SV7", "folder": "data-asia", "serie": "SV",
         "name": {"ja": "ステラミラクル", "zh-tw": "星晶奇跡", "zh-cn": "星晶奇跡"},
         "releaseDate": {"ja": "2024-07-19", "zh-tw": "2024-08-02", "zh-cn": "2024-08-02"},
         "logos": {"ja": "https://img/ja", "zh-tw": "https://img/tw", "zh-cn": "https://img/tw"},
         "cardCount": {"official": 102, "total": 132}},
        {"id": "SV7b", "file": "SV7b", "folder": "data-asia", "serie": "SV",
         "name": {"ja": "テスト", "zh-tw": "測試", "zh-cn": "測試"},
         "releaseDate": {"ja": "2024-07-19", "zh-tw": "2024-08-02", "zh-cn": "2024-08-02"},
         "cardCount": {"official": 1, "total": 1}},
        {"id": "CSMPiC", "file": "CSMPiC", "folder": "data-asia", "serie": "SV",
         "name": {"zh-cn": "对战派对组合 奖励包"},
         "releaseDate": "2024-01-01", "cardCount": {"official": 48, "total": 48}},
    ]
    sv7_card = {
        "id": "SV7-001", "localId": "001", "set": "SV7", "setFile": "SV7", "folder": "data-asia", "serie": "SV",
        "category": "Pokemon", "dexId": [165], "rarity": "Common",
        "name": {"ja": "レディバ", "zh-tw": "芭瓢蟲", "zh-cn": "芭瓢蟲"},
        "description": {"ja": "jp", "zh-tw": "tw", "zh-cn": "tw"},
        "languages": ["ja", "zh-tw", "zh-cn"],
        "images": {"ja": "https://img/ja", "zh-tw": "https://img/tw"},
        "legacyVariants": False, "variants": [{"type": "normal", "variantId": "v1"}],
    }
    sv7b_card = {
        "id": "SV7b-001", "localId": "001", "set": "SV7b", "setFile": "SV7b", "folder": "data-asia", "serie": "SV",
        "category": "Pokemon", "dexId": [165], "rarity": "Common",
        "name": {"ja": "レディバ", "zh-tw": "芭瓢蟲"},
        "languages": ["ja", "zh-tw"], "images": {},
        "legacyVariants": False, "variants": [{"type": "normal", "variantId": "v1"}],
    }
    real_cn = {
        "id": "CSMPiC-001", "localId": "001", "set": "CSMPiC", "setFile": "CSMPiC", "folder": "data-asia", "serie": "SV",
        "category": "Pokemon", "dexId": [25], "rarity": "Common",
        "name": {"zh-cn": "皮卡丘"}, "languages": ["zh-cn"], "images": {},
        "legacyVariants": False, "variants": [{"type": "normal", "variantId": "v1"}],
    }
    dump, sets_path = _write_dump(tmp_path, series, sets, [sv7_card, sv7b_card, real_cn])
    _, built_sets, files, review, _ = import_tcgdex.build(dump, sets_path, {})

    sv7_out = files[("asia", "SV7")]["cards"][0]
    assert list(sv7_out["versions"][0]["printings"]) == ["ja", "zh-tw"]
    assert "zh-cn" not in sv7_out["name"] and "zh-cn" not in sv7_out["description"]
    assert built_sets["asia/SV7"]["tcgdex"]["name"] == {"ja": "ステラミラクル", "zh-tw": "星晶奇跡"}
    assert built_sets["asia/SV7"]["tcgdex"]["releaseDate"] == {"ja": "2024-07-19", "zh-tw": "2024-08-02"}
    assert built_sets["asia/SV7"]["tcgdex"]["logos"] == {"ja": "https://img/ja", "zh-tw": "https://img/tw"}
    assert any(r.get("set") == "SV7" and r.get("language") == "zh-cn" and r.get("cards") == 1 for r in review)

    # Residual phantom zh-cn set metadata (cards already lack zh-cn) is stripped too so importer and validator agree.
    assert built_sets["asia/SV7b"]["tcgdex"]["name"] == {"ja": "テスト", "zh-tw": "測試"}
    assert built_sets["asia/SV7b"]["tcgdex"]["releaseDate"] == {"ja": "2024-07-19", "zh-tw": "2024-08-02"}
    assert any(r.get("set") == "SV7b" and r.get("language") == "zh-cn" and r.get("cards") == 0 for r in review)

    cn_out = files[("asia", "CSMPiC")]["cards"][0]
    assert list(cn_out["versions"][0]["printings"]) == ["zh-cn"]
    assert built_sets["asia/CSMPiC"]["tcgdex"]["name"] == {"zh-cn": "对战派对组合 奖励包"}


def test_cross_language_collision_detection_and_quarantine(tmp_path, monkeypatch):
    # Thai Spidops ("วาไนเดอร์") learned via majority votes across single-dexId cards, matching SV-P-001.
    thai_spidops_1 = {"category": "Pokemon", "dexId": [918], "name": {"th": "วาไนเดอร์ex"}}
    thai_spidops_2 = {"category": "Pokemon", "dexId": [918], "name": {"th": "วาไนเดอร์"}}
    svp_001 = {"id": "SV-P-001", "category": "Pokemon", "dexId": [25],
               "languages": ["ja", "zh-tw", "th"],
               "name": {"ja": "ピカチュウ", "zh-tw": "皮卡丘", "th": "วาไนเดอร์"}}
    svp_002 = {"id": "SV-P-002", "category": "Pokemon", "dexId": [918],
               "languages": ["ja", "zh-tw"],
               "name": {"ja": "ワナイダー", "zh-tw": "新葉喵"}}
    svp_057 = {"id": "SV-P-057", "category": "Trainer", "trainerType": "Supporter",
               "languages": ["ja", "zh-tw"],
               "name": {"ja": "ボタン", "zh-tw": "臺北的皮卡丘"}}
    svp_098 = {"id": "SV-P-098", "category": "Pokemon", "dexId": [25],
               "languages": ["ja", "zh-tw"],
               "name": {"ja": "名探偵ピカチュウ", "zh-tw": "新葉喵"}}
    sv4k_059 = {"id": "SV4K-059", "category": "Trainer", "trainerType": "Item",
                "languages": ["ja", "zh-tw", "th", "ko"],
                "name": {"ja": "カビゴンドール", "zh-tw": "卡比獸娃娃", "th": "ตุ๊กตาคาบิกอน", "ko": "대지의 그릇"}}
    sk_029 = {"id": "SK-029", "category": "Energy", "energyType": "Special",
              "languages": ["zh-tw"],
              "name": {"zh-tw": "高溫火能量", "ja": "パワフル無色エネルギー"}}
    # S6K-017: both languages agree on Arctovish [883], even though upstream dexId is wrong [882] -> NOT colliding.
    s6k_017 = {"id": "S6K-017", "category": "Pokemon", "dexId": [882],
               "languages": ["ja", "zh-tw"],
               "name": {"ja": "ウオチルドンV", "zh-tw": "鰓魚海獸V"}}
    # Multi-dexId card whose resolved species all belong to card["dexId"] -> NOT colliding.
    multi_dex = {"id": "SM9-031", "category": "Pokemon", "dexId": [25, 644],
                 "languages": ["ja", "zh-tw"],
                 "name": {"ja": "ピカチュウ", "zh-tw": "捷克羅姆"}}

    extra = tcgdex.build_extra_species_names([thai_spidops_1, thai_spidops_2, svp_001])
    assert extra["th"]["วาไนเดอร์"] == 918
    assert tcgdex.colliding_languages(svp_001, extra_species=extra) == ["th"]
    assert tcgdex.colliding_languages(svp_002, extra_species=extra) == ["zh-tw"]
    assert tcgdex.colliding_languages(svp_057, extra_species=extra) == ["zh-tw"]
    assert tcgdex.colliding_languages(svp_098, extra_species=extra) == ["zh-tw"]
    assert tcgdex.colliding_languages(sv4k_059, extra_species=extra) == ["ko"]
    assert tcgdex.colliding_languages(sk_029, extra_species=extra) == ["ja"]
    assert tcgdex.colliding_languages(s6k_017, extra_species=extra) == []
    assert tcgdex.colliding_languages(multi_dex, extra_species=extra) == []

    # End-to-end build() quarantines colliding Asian languages and records them in review.
    monkeypatch.setattr(import_tcgdex.tcgdex, "load_set_stamps", lambda: {})
    series = [{"id": "SV", "folder": "data-asia", "name": {"ja": "SV"}}]
    sets = [{"id": "SV-P", "file": "SV-P", "folder": "data-asia", "serie": "SV",
             "name": {"ja": "SV-P", "zh-tw": "SV-P"}, "releaseDate": "2022-11-18",
             "cardCount": {"official": 0, "total": 2}}]
    raw_cards = [
        {"id": "SV-P-002", "localId": "002", "set": "SV-P", "setFile": "SV-P", "folder": "data-asia", "serie": "SV",
         "category": "Pokemon", "dexId": [918], "rarity": "Promo", "languages": ["ja", "zh-tw"], "images": {},
         "name": {"ja": "ワナイダー", "zh-tw": "新葉喵"},
         "legacyVariants": False, "variants": [{"type": "normal", "variantId": "v1"}]},
        {"id": "SV-P-057", "localId": "057", "set": "SV-P", "setFile": "SV-P", "folder": "data-asia", "serie": "SV",
         "category": "Trainer", "trainerType": "Supporter", "rarity": "Promo", "languages": ["ja", "zh-tw"], "images": {},
         "name": {"ja": "ボタン", "zh-tw": "臺北的皮卡丘"},
         "legacyVariants": False, "variants": [{"type": "normal", "variantId": "v1"}]},
    ]
    dump, sets_path = _write_dump(tmp_path, series, sets, raw_cards)
    _, _, files, review, _ = import_tcgdex.build(dump, sets_path, {}, market_numbers={})
    for c in files[("asia", "SV-P")]["cards"]:
        assert list(c["versions"][0]["printings"]) == ["ja"]
        assert "zh-tw" not in c["name"]
    assert {(r["card"], tuple(r["languages"])) for r in review if "card" in r} == {
        ("SV-P-002", ("zh-tw",)), ("SV-P-057", ("zh-tw",)),
    }


def _korean_card(number, ja, ko, effect=None, **more):
    """A TCGdex Trainer of asia/SV4K, with the Korean text TCGdex files under its number."""
    langs = ["ja", *(["ko"] if ko else [])]
    return {"id": f"SV4K-{number}", "localId": number, "set": "SV4K", "setFile": "SV4K", "folder": "data-asia",
            "serie": "SV", "category": "Trainer", "trainerType": "Item", "rarity": "Uncommon", "languages": langs,
            "images": {}, "name": {"ja": ja, **({"ko": ko} if ko else {})},
            "effect": {"ja": f"{ja}.", **({"ko": f"{ko}."} if ko else {})},
            "legacyVariants": False, "variants": [{"type": "normal", "variantId": "v1"}], **more}


def _build_korean(tmp_path, monkeypatch, cards, numbers):
    monkeypatch.setattr(import_tcgdex.tcgdex, "load_set_stamps", lambda: {})
    series = [{"id": "SV", "folder": "data-asia", "name": {"ja": "SV"}}]
    sets = [{"id": "SV4K", "file": "SV4K", "folder": "data-asia", "serie": "SV", "name": {"ja": "古代の咆哮", "ko": "고대의 포효"},
             "releaseDate": "2023-10-27", "cardCount": {"official": 66, "total": len(cards)}}]
    dump, sets_path = _write_dump(tmp_path, series, sets, cards)
    _, _, files, review, _ = import_tcgdex.build(dump, sets_path, {}, market_numbers={"asia/SV4K": {"ko": numbers}})
    return {c["localId"]: c for c in files["asia", "SV4K"]["cards"]}, review


def _number(local_id, name):
    return {"localId": local_id, "name": name, "source": "https://pokemoncard.co.kr/cards/detail/BS2023021001"}


def test_a_language_numbered_otherwise_goes_to_the_card_it_names_with_its_own_number(tmp_path, monkeypatch):
    cards, review = _build_korean(tmp_path, monkeypatch, [
        # TCGdex files the Korean text by the number printed on the Korean card.
        _korean_card("059", "カビゴンドール", "대지의 그릇"),
        _korean_card("060", "大地の器", "잠만보인형", images={"ja": "x", "ko": "y"}),
        # The text is on the right card, and only its number is Japan's.
        _korean_card("091", "オーリム博士の気迫", "올림박사의 기백", images={"ko": "z"}),
        _korean_card("092", "メロコ", "멜로코"),
        _korean_card("058", "パッチール", "얼루기"),
    ], {"059": _number("060", "잠만보인형"), "060": _number("059", "대지의 그릇"),
        "091": _number("092", "올림박사의 기백"), "092": _number("091", "멜로코")})
    assert {n: c["name"]["ko"] for n, c in cards.items()} == {
        "058": "얼루기", "059": "잠만보인형", "060": "대지의 그릇", "091": "올림박사의 기백", "092": "멜로코"}
    assert {n: c["effect"]["ko"] for n, c in cards.items()}["059"] == "잠만보인형."
    assert cards["059"]["name"]["ja"] == "カビゴンドール"
    assert {n: c["versions"][0]["printings"]["ko"].get("localId") for n, c in cards.items()} == {
        "058": None, "059": "060", "060": "059", "091": "092", "092": "091"}
    assert all("localId" not in c["versions"][0]["printings"]["ja"] for c in cards.values())
    # An image TCGdex files by the printed number follows its text. One filed by another number is left out, since
    # an image link is built from the number.
    assert cards["059"]["imageLanguages"] == ["ko"]
    assert cards["060"]["imageLanguages"] == ["ja"]
    assert "imageLanguages" not in cards["091"]
    assert review == []


def test_a_mapped_number_tcgdex_has_no_text_for_is_named_by_the_mapping(tmp_path, monkeypatch):
    cards, review = _build_korean(tmp_path, monkeypatch, [
        _korean_card("061", "おとりよせボックス", None),
        _korean_card("063", "なかよしポフィン", "주문박스"),
    ], {"061": _number("063", "주문박스"), "063": _number("062", "절친 포핀")})
    assert cards["061"]["name"]["ko"] == "주문박스" and cards["061"]["effect"]["ko"] == "주문박스."
    assert cards["061"]["versions"][0]["printings"]["ko"]["localId"] == "063"
    assert cards["063"]["name"]["ko"] == "절친 포핀"
    assert "ko" not in cards["063"]["effect"]   # not the other card's text
    assert cards["063"]["versions"][0]["printings"]["ko"]["localId"] == "062"
    assert [(r["card"], r["languages"], r["reason"]) for r in review] == [
        ("SV4K-063", ["ko"], "TCGdex has no text of this language's card; named by mappings/market_numbers.json")]


def test_mapped_numbers_survive_tcgdex_moving_the_text_to_the_right_card(tmp_path, monkeypatch):
    cards, review = _build_korean(tmp_path, monkeypatch, [
        _korean_card("059", "カビゴンドール", "잠만보 인형"),   # fixed upstream, and spaced otherwise
        _korean_card("060", "大地の器", "대지의 그릇"),
    ], {"059": _number("060", "잠만보인형"), "060": _number("059", "대지의 그릇"), "077": _number("078", "없음")})
    assert {n: c["name"]["ko"] for n, c in cards.items()} == {"059": "잠만보 인형", "060": "대지의 그릇"}
    assert cards["059"]["versions"][0]["printings"]["ko"]["localId"] == "060"
    assert [(r["card"], r["reason"]) for r in review] == [
        ("SV4K-077", "in mappings/market_numbers.json but not in TCGdex")]


def test_a_promo_set_numbered_by_market_keeps_only_text_that_is_its_cards(tmp_path, monkeypatch):
    """Japan and Taiwan number asia/SV-P apart. TCGdex lays Taiwan's attacks out on the Japanese card of that number."""
    monkeypatch.setattr(import_tcgdex.tcgdex, "load_set_stamps", lambda: {})

    def promo(number, dex, ja, zh, attacks, **more):
        return {"id": f"SV-P-{number}", "localId": number, "set": "SV-P", "setFile": "SV-P", "folder": "data-asia",
                "serie": "SV", "category": "Pokemon", "dexId": [dex], "hp": 100, "languages": ["ja", "zh-tw"],
                "images": {}, "name": {"ja": ja, "zh-tw": zh}, "legacyVariants": False,
                "attacks": [{"cost": ["Colorless"], **({"damage": d} if d else {}),
                             "name": {k: v for k, v in (("ja", j), ("zh-tw", z)) if v}} for j, z, d in attacks],
                "variants": [{"type": "normal", "variantId": "v1"}], **more}

    raw = [
        promo("001", 25, "ピカチュウ", "皮卡丘", [("でんき", "電擊", "10")]),
        promo("002", 918, "ワナイダー", "新葉喵", [("いとでしばる", "小吸取", "30")]),
        promo("003", 59, "ウインディ", "操陷蛛", [("かみくだく", "千絲束縛", "60")], description={"zh-tw": "操陷蛛的說明"}),
        promo("004", 977, "ヘイラッシャ", "風速狗", [("ぶちかます", "0", "70")]),
        promo("005", 1008, "ミライドン", "吃吼霸", [("するどいキバ", "頭突", "40"), ("レーザー", None, "140")]),
        promo("006", 956, "クエスパトラ", "密勒頓", [("オーロラ", "銳利之牙", None), ("ちょうねんりき", None, "60")]),
    ]
    sets = [{"id": "SV-P", "file": "SV-P", "folder": "data-asia", "serie": "SV", "name": {"ja": "SV-P", "zh-tw": "SV-P"},
             "releaseDate": "2022-11-18", "cardCount": {"official": 0, "total": 6}}]
    dump, sets_path = _write_dump(tmp_path, [{"id": "SV", "folder": "data-asia", "name": {"ja": "SV"}}], sets, raw)
    numbers = {"002": _number("003", "操陷蛛"), "003": _number("004", "風速狗"), "004": _number("005", "吃吼霸"),
               "005": _number("006", "密勒頓")}
    _, _, files, review, _ = import_tcgdex.build(dump, sets_path, {}, market_numbers={"asia/SV-P": {"zh-tw": numbers}})
    cards = {c["localId"]: c for c in files["asia", "SV-P"]["cards"]}
    assert {n: c["name"].get("zh-tw") for n, c in cards.items()} == {
        "001": "皮卡丘", "002": "操陷蛛", "003": "風速狗", "004": "吃吼霸", "005": "密勒頓", "006": None}
    attacks = {n: [a["name"].get("zh-tw") for a in c["attacks"]] for n, c in cards.items()}
    assert attacks["002"] == ["千絲束縛"] and cards["002"]["description"]["zh-tw"] == "操陷蛛的說明"
    assert attacks["003"] == [None]              # TCGdex's "0" is no name
    assert attacks["004"] == ["頭突"]             # one attack, padded to the other card's two
    assert attacks["005"] == [None, None]         # cut short: which attack it names is not certain
    # 006's text went to 005, so Taiwan's printing of 006 is not known. 002's text names no mapped card.
    assert {(r["card"], r["reason"]) for r in review} == {
        ("SV-P-006", tcgdex.OTHER_CARD),
        ("SV-P-002", "left out this language's text: it names a card mappings/market_numbers.json does not have")}
    assert list(cards["006"]["versions"][0]["printings"]) == ["ja"]


def test_the_taiwanese_and_thai_promos_are_on_the_japanese_card_they_reprint():
    """Issue #58: SV-P-002 is Japan's Spidops, which Taiwan numbers 005 and Thailand 001."""
    sp = uuids.Spine.load()
    by_number = {c["localId"]: c for c in sp.cards["asia/SV-P"]["cards"]}
    spidops = by_number["002"]
    assert spidops["name"] == {"ja": "ワナイダー", "zh-tw": "操陷蛛", "th": "วาไนเดอร์"}
    assert {lang: own.get("localId") for lang, own in spidops["versions"][0]["printings"].items()} == {
        "ja": None, "zh-tw": "005", "th": "001"}
    assert "zh-tw" not in by_number["014"]["name"]   # Taiwan's 014 is Japan's 011


def test_a_printing_with_its_own_number_is_released_with_it_and_its_image(tmp_path):
    sp = write_spine(tmp_path, [card("zz1-59", versions=[{"finishes": ["nonfoil"], "printings": {"en": {}, "fr": {}}}])])
    c = sp.cards["international/zz1"]["cards"][0]
    c["imageLanguages"] = ["en", "fr"]
    c["versions"][0]["printings"]["fr"]["localId"] = "60"
    prints = spine_module.release_records(sp)["AllPrintings"]
    assert prints["international/zz1-59~en"]["localId"] == c["localId"]
    assert prints["international/zz1-59~fr"]["localId"] == "60"
    assert prints["international/zz1-59~en"]["image"].endswith(f"/{c['localId']}")
    assert prints["international/zz1-59~fr"]["image"].endswith("/60")


def test_two_cards_of_a_set_cannot_print_one_number_in_one_language(tmp_path):
    sp = write_spine(tmp_path, [card("zz1-1")])
    sp.sets["asia/SV4K"] = {"region": "asia", "set": "SV4K", "serie": "SV", "languages": {}, "tcgdex": {"name": {"ja": "x"}}}
    sp.cards["asia/SV4K"] = {"region": "asia", "set": "SV4K", "cards": [
        {"id": f"SV4K-{n}", "localId": n, "category": "Trainer", "name": {"ja": ja, "ko": ko},
         "versions": [{"finishes": ["nonfoil"], "printings": {"ja": {}, "ko": own}}]}
        for n, ja, ko, own in (("059", "カビゴンドール", "잠만보인형", {"localId": "060"}),
                               ("060", "大地の器", "대지의 그릇", {}))]}
    assert spine_module.language_integrity_errors(sp) == [
        "data/cards/asia/SV4K.json: SV4K-059 and SV4K-060 both have number 060 in ko"]
    sp.cards["asia/SV4K"]["cards"][1]["versions"][0]["printings"]["ko"]["localId"] = "059"
    assert spine_module.language_integrity_errors(sp) == []


def test_the_korean_sv4k_and_sv4m_printings_are_on_the_card_their_name_matches():
    """Issue #58: checked against pokemoncard.co.kr on 2026-12-16."""
    sp = uuids.Spine.load()
    want = {"asia/SV4K": {"059": ("060", "잠만보인형"), "060": ("059", "대지의 그릇"), "063": ("061", "기술머신 데볼루션"),
                          "066": ("064", "멜로코"), "087": ("085", "멜로코"), "092": ("091", "멜로코")},
            "asia/SV4M": {"061": ("063", "저주의 먼지떨이"), "065": ("066", "투로박사의 시나리오"), "087": ("086", "리파")},
            "asia/SV5K": {"061": ("063", "주문박스"), "063": ("062", "절친 포핀"), "090": ("092", "탐험가의 선도")}}
    for key, cards in want.items():
        by_number = {c["localId"]: c for c in sp.cards[key]["cards"]}
        for number, (korean, name) in cards.items():
            assert by_number[number]["name"]["ko"] == name
            assert by_number[number]["versions"][0]["printings"]["ko"]["localId"] == korean


def test_language_integrity_errors_catches_phantom_zh_cn_and_collisions(tmp_path):
    sp = write_spine(tmp_path / "sp", [card("zz1-1")])
    sp.sets["asia/SV7"] = {"region": "asia", "set": "SV7", "serie": "SV", "languages": {},
                           "tcgdex": {"name": {"ja": "ステラミラクル", "zh-tw": "星晶奇跡", "zh-cn": "星晶奇跡"},
                                      "releaseDate": {"ja": "2024-07-19", "zh-tw": "2024-08-02", "zh-cn": "2024-08-02"}}}
    sp.cards["asia/SV7"] = {"region": "asia", "set": "SV7", "cards": [
        {"id": "SV7-001", "localId": "001", "category": "Pokemon", "dexId": [165],
         "name": {"ja": "レディバ", "zh-tw": "芭瓢蟲", "zh-cn": "芭瓢蟲"},
         "versions": [{"finishes": ["nonfoil"], "printings": {"ja": {}, "zh-tw": {}, "zh-cn": {}}}]},
    ]}
    sp.sets["asia/SV-P"] = {"region": "asia", "set": "SV-P", "serie": "SV", "languages": {},
                            "tcgdex": {"name": {"ja": "SV-P", "zh-tw": "SV-P"}}}
    sp.cards["asia/SV-P"] = {"region": "asia", "set": "SV-P", "cards": [
        {"id": "SV-P-002", "localId": "002", "category": "Pokemon", "dexId": [918],
         "name": {"ja": "ワナイダー", "zh-tw": "新葉喵"},
         "versions": [{"finishes": ["nonfoil"], "printings": {"ja": {}, "zh-tw": {}}}]},
    ]}
    errs = spine_module.language_integrity_errors(sp)
    assert any("data/cards/asia/SV7.json: phantom zh-cn" in e for e in errs)
    assert any("data/cards/asia/SV-P.json: SV-P-002: colliding language(s) zh-tw" in e for e in errs)

    # Stripping the card's zh-cn but leaving the set's phantom zh-cn metadata still fails validation.
    sp.cards["asia/SV7"]["cards"][0]["name"].pop("zh-cn")
    sp.cards["asia/SV7"]["cards"][0]["versions"][0]["printings"].pop("zh-cn")
    sp.cards["asia/SV-P"]["cards"][0]["name"].pop("zh-tw")
    sp.cards["asia/SV-P"]["cards"][0]["versions"][0]["printings"].pop("zh-tw")
    errs2 = spine_module.language_integrity_errors(sp)
    assert errs2 == [
        "sets/sets.json: asia/SV7: phantom zh-cn tcgdex.name copied verbatim from zh-tw",
        "sets/sets.json: asia/SV7: phantom zh-cn tcgdex.releaseDate copied verbatim from zh-tw",
    ]

    # Fixing the set metadata too makes validation clean.
    sp.sets["asia/SV7"]["tcgdex"]["name"].pop("zh-cn")
    sp.sets["asia/SV7"]["tcgdex"]["releaseDate"].pop("zh-cn")
    assert spine_module.language_integrity_errors(sp) == []


def test_empty_language_home_cards_recover_and_non_parallel_sets_quarantine_unresolved(tmp_path, monkeypatch):
    monkeypatch.setattr(import_tcgdex.tcgdex, "load_set_stamps", lambda: {})
    series = [{"id": "S", "folder": "data-asia", "name": {"ja": "S"}}]
    sets = [{"id": "S-P", "file": "S-P", "folder": "data-asia", "serie": "S",
             "name": {"id": "Kartu Promo", "th": "การ์ดโปรโม"},
             "releaseDate": {"id": "2022-07-14", "th": "2022-05-11"}, "cardCount": {"official": 0}}]
    # 10 colliding ja+zh-tw cards trigger non-parallel detection on ("ja", "zh-tw"), plus:
    # - 1 unresolved ja+zh-tw card (quarantined by the set-level non-parallel rule)
    # - 1 agreeing ja+zh-tw Pikachu (preserved because both languages positively agree)
    # - 1 zh-tw-only card (preserved because it has no ja)
    # - 1 truly nameless card (stays in review)
    raw_cards = [
        {"id": f"S-P-{i:03d}", "localId": f"{i:03d}", "set": "S-P", "setFile": "S-P", "folder": "data-asia",
         "serie": "S", "category": "Pokemon", "dexId": [25], "rarity": "Promo", "languages": [], "images": {},
         "name": {"ja": "ピカチュウ", "zh-tw": "新葉喵"},
         "legacyVariants": False, "variants": [{"type": "normal", "variantId": "v1"}]}
        for i in range(1, 11)
    ] + [
        {"id": "S-P-085", "localId": "085", "set": "S-P", "setFile": "S-P", "folder": "data-asia", "serie": "S",
         "category": "Trainer", "rarity": "Promo", "languages": [], "images": {},
         "name": {"ja": "エール団のしたっぱ", "zh-tw": "萊希拉姆&噴火龍GX"},
         "legacyVariants": False, "variants": [{"type": "normal", "variantId": "v1"}]},
        {"id": "S-P-099", "localId": "099", "set": "S-P", "setFile": "S-P", "folder": "data-asia", "serie": "S",
         "category": "Pokemon", "dexId": [25], "rarity": "Promo", "languages": [], "images": {},
         "name": {"ja": "ピカチュウ", "zh-tw": "皮卡丘"},
         "legacyVariants": False, "variants": [{"type": "normal", "variantId": "v1"}]},
        {"id": "S-P-064", "localId": "064", "set": "S-P", "setFile": "S-P", "folder": "data-asia", "serie": "S",
         "category": "Pokemon", "rarity": "Promo", "languages": [], "images": {},
         "name": {"zh-tw": "破破舵輪VMAX"},
         "legacyVariants": False, "variants": [{"type": "normal", "variantId": "v1"}]},
        {"id": "S-P-999", "localId": "999", "set": "S-P", "setFile": "S-P", "folder": "data-asia", "serie": "S",
         "category": "Trainer", "rarity": "Promo", "languages": [], "images": {}, "name": {},
         "legacyVariants": False, "variants": [{"type": "normal", "variantId": "v1"}]},
    ]
    dump, sets_path = _write_dump(tmp_path, series, sets, raw_cards)
    _, _, files, review, _ = import_tcgdex.build(dump, sets_path, {})
    by_id = {c["id"]: c for c in files[("asia", "S-P")]["cards"]}
    assert "S-P-999" not in by_id
    assert any(r.get("card") == "S-P-999" and r.get("reason") == "named in no language its set is published in"
               for r in review)
    # Unresolved S-P-085 had zh-tw quarantined by the non-parallel set rule; agreeing S-P-099 kept both; S-P-064 kept zh-tw.
    assert list(by_id["S-P-085"]["versions"][0]["printings"]) == ["ja"]
    assert "zh-tw" not in by_id["S-P-085"]["name"]
    assert list(by_id["S-P-099"]["versions"][0]["printings"]) == ["ja", "zh-tw"]
    assert list(by_id["S-P-064"]["versions"][0]["printings"]) == ["zh-tw"]

    # Parallel set (e.g. 10 colliding + 20 agreeing -> 33% < 90%) does NOT trigger non-parallel quarantine.
    parallel_cards = [
        {"id": f"SV4K-{i:03d}", "category": "Pokemon", "dexId": [25], "languages": ["ja", "ko"],
         "name": {"ja": "ピカチュウ", "ko": "나오하" if i <= 10 else "피카츄"}}
        for i in range(1, 31)
    ] + [
        {"id": "SV4K-099", "category": "Trainer", "languages": ["ja", "ko"],
         "name": {"ja": "未登録トレーナー", "ko": "미등록트레이너"}},
    ]
    assert tcgdex.non_parallel_lang_pairs(parallel_cards) == set()
    assert "SV4K-099" not in tcgdex.set_colliding_languages(parallel_cards)

    # Even in a non-parallel ("ja", "zh-tw") set, a card whose per-card anchor is zh-tw (ja already flagged) must
    # keep zh-tw rather than stripping every published language.
    inverted_set = [
        {"id": f"S-P-{i:03d}", "category": "Pokemon", "dexId": [25], "languages": ["ja", "zh-tw"],
         "name": {"ja": "ピカチュウ", "zh-tw": "新葉喵"}}
        for i in range(1, 11)
    ] + [
        {"id": "S-P-900", "category": "Pokemon", "dexId": [25], "languages": ["ja", "zh-tw"],
         "name": {"ja": "ニャオハ", "zh-tw": "皮卡丘"}},
    ]
    assert tcgdex.set_colliding_languages(inverted_set)["S-P-900"] == ["ja"]


def test_canonical_language_enums_match_across_all_schemas_and_tools():
    import pkmjson
    import release_schema

    expected = list(pkmjson.LANGUAGES)
    cards = json.loads((pkmjson.ROOT / "schema" / "cards.schema.json").read_text(encoding="utf-8"))
    sets = json.loads((pkmjson.ROOT / "schema" / "sets.schema.json").read_text(encoding="utf-8"))
    series = json.loads((pkmjson.ROOT / "schema" / "series.schema.json").read_text(encoding="utf-8"))
    product = json.loads((pkmjson.ROOT / "schema" / "product.schema.json").read_text(encoding="utf-8"))
    translations = json.loads((pkmjson.ROOT / "schema" / "translations.schema.json").read_text(encoding="utf-8"))
    set_meta = json.loads((pkmjson.ROOT / "schema" / "set_metadata.schema.json").read_text(encoding="utf-8"))
    release = release_schema.schemas()

    assert cards["$defs"]["language"]["enum"] == expected
    assert cards["$defs"]["localizedText"]["propertyNames"]["$ref"] == "#/$defs/language"
    assert cards["$defs"]["card"]["properties"]["name"]["$ref"] == "#/$defs/localizedText"
    assert cards["$defs"]["card"]["properties"]["imageLanguages"]["items"]["$ref"] == "#/$defs/language"
    assert cards["$defs"]["version"]["properties"]["printings"]["propertyNames"]["enum"] == expected
    assert sets["$defs"]["set"]["properties"]["tcgdex"]["properties"]["name"]["propertyNames"]["enum"] == expected
    assert sets["$defs"]["set"]["properties"]["tcgdex"]["properties"]["releaseDate"]["anyOf"][1]["propertyNames"]["enum"] == expected
    assert sets["$defs"]["set"]["properties"]["tcgdex"]["properties"]["logos"]["propertyNames"]["enum"] == expected
    assert sets["$defs"]["set"]["properties"]["languages"]["propertyNames"]["enum"] == expected
    assert sets["$defs"]["language"]["properties"]["logoLanguage"]["enum"] == expected
    assert series["additionalProperties"]["properties"]["name"]["propertyNames"]["enum"] == expected
    assert product["$defs"]["release"]["properties"]["language"]["enum"] == expected
    assert translations["propertyNames"]["enum"] == expected
    assert set_meta["$defs"]["language"]["enum"] == expected
    assert release["AllCards"]["$defs"]["language"]["enum"] == expected
    assert release["AllOracles"]["$defs"]["language"]["enum"] == expected
    assert release["AllPrintings"]["$defs"]["record"]["properties"]["language"]["enum"] == expected
    assert release["AllTranslations"]["properties"]["data"]["propertyNames"]["enum"] == expected
    assert "pt-br" not in expected and "pt-pt" not in expected


def test_pt_br_normalizes_to_pt_preserves_uuids_recovers_b2a_and_keeps_pocket_image_urls(tmp_path, monkeypatch):
    monkeypatch.setattr(import_tcgdex.tcgdex, "load_set_stamps", lambda: {})
    series = [{"id": "tcgp", "folder": "data", "name": {"en": "Pokémon TCG Pocket", "pt-br": "Pokémon Estampas Ilustradas Pocket", "ko": "포켓몬 카드 게임 Pocket"}}]
    sets = [{"id": "B2a", "file": "B2a", "folder": "data", "serie": "tcgp",
             "name": {"en": "Paldean Wonders", "pt-br": "Maravilhas de Paldea", "ko": "팔데아 원더"},
             "releaseDate": "2026-02-26", "cardCount": {"official": 2}}]
    raw_cards = [
        {"id": "B2a-001", "localId": "001", "set": "B2a", "setFile": "B2a", "folder": "data", "serie": "tcgp",
         "category": "Pokemon", "dexId": [25], "languages": ["en", "pt-br", "ko"],
         "images": {"en": "https://assets.tcgdex.net/en/tcgp/B2a/001", "pt-br": "https://assets.tcgdex.net/pt-br/tcgp/B2a/001"},
         "name": {"en": "Pikachu", "pt-br": "Pikachu", "ko": "피카츄"},
         "attacks": [{"name": {"en": "Spark", "pt-br": "Faísca"}, "damage": 20}],
         "legacyVariants": False, "variants": [{"type": "normal", "variantId": "v1"}]},
        # Card whose set declared pt-br while the card itself used pt: normalizing unlocks pt printing.
        {"id": "B2a-002", "localId": "002", "set": "B2a", "setFile": "B2a", "folder": "data", "serie": "tcgp",
         "category": "Trainer", "languages": ["en"], "images": {},
         "name": {"en": "Iono", "pt": "Kissera"},
         "legacyVariants": False, "variants": [{"type": "normal", "variantId": "v2"}]},
    ]
    dump, sets_path = _write_dump(tmp_path, series, sets, raw_cards)
    out_series, out_sets, files, _, _ = import_tcgdex.build(dump, sets_path, {})

    assert "pt-br" not in out_series["international/tcgp"]["name"]
    assert out_series["international/tcgp"]["name"]["pt"] == "Pokémon Estampas Ilustradas Pocket"
    assert "pt-br" not in out_sets["international/B2a"]["tcgdex"]["name"]
    assert out_sets["international/B2a"]["tcgdex"]["name"]["pt"] == "Maravilhas de Paldea"
    by_id = {c["id"]: c for c in files[("international", "B2a")]["cards"]}
    assert list(by_id["B2a-001"]["versions"][0]["printings"]) == ["en", "pt", "ko"]
    assert by_id["B2a-001"]["imageLanguages"] == ["en", "pt"]
    assert by_id["B2a-001"]["attacks"][0]["name"] == {"en": "Spark", "pt": "Faísca"}
    assert list(by_id["B2a-002"]["versions"][0]["printings"]) == ["en", "pt"]

    # UUID preservation: a printing previously stamped under pt-br keeps its exact UUID when normalized to pt.
    old_card = {
        "id": "B2a-001", "localId": "001", "category": "Pokemon", "name": {"en": "Pikachu", "pt-br": "Pikachu"},
        "imageLanguages": ["en", "pt-br"],
        "versions": [{"finishes": ["nonfoil"], "identifiers": {"tcgdexVariantIds": {"nonfoil": "v1"}},
                      "printings": {"en": {}, "pt-br": {}}}],
    }
    before = uuids.Spine(
        families=[],
        series={"international/tcgp": {"region": "international", "serie": "tcgp", "name": {"en": "Pocket"}}},
        sets={"international/B2a": {"region": "international", "set": "B2a", "serie": "tcgp", "languages": {}}},
        cards={"international/B2a": {"region": "international", "set": "B2a", "cards": [old_card]}},
        registry_path=tmp_path / "before" / "data" / "uuids",
        sealed_path=tmp_path / "before" / "data" / "sealed",
    )
    before.stamp()
    prior_reg = uuids.load_registry(before.registry_path)
    old_pt_br_uuid = before.cards["international/B2a"]["cards"][0]["versions"][0]["printings"]["pt-br"]["uuid"]

    after = copy.deepcopy(before)
    after.cards["international/B2a"]["cards"] = [by_id["B2a-001"], by_id["B2a-002"]]
    after.stamp(before)
    after_reg = uuids.load_registry(after.registry_path)
    new_pt_uuid = after.cards["international/B2a"]["cards"][0]["versions"][0]["printings"]["pt"]["uuid"]
    assert new_pt_uuid == old_pt_br_uuid
    assert uuids.history_errors(prior_reg, after_reg) == []
    assert after_reg["printings"]["successors"] == {}

    # Release image URLs keep assets.tcgdex.net's pt-br path for Pocket Portuguese, and pt for paper TCG.
    _, all_printings = spine_module.all_cards_and_printings(after)
    assert all_printings["international/B2a-001~pt"]["image"] == "https://assets.tcgdex.net/pt-br/tcgp/B2a/001"
    assert spine_module.image("sv", "sv01", "001", "pt") == "https://assets.tcgdex.net/pt/sv/sv01/001"
    assert spine_module.language_integrity_errors(after) == []


def test_language_integrity_checks_aliases_and_game_scoped_regions(tmp_path):
    bad_card = {
        "id": "zz1-1", "localId": "1", "category": "Pokemon",
        "name": {"en": "Pikachu", "ko": "피카츄"},
        "attacks": [{"name": {"en": "Spark", "pt-br": "Faísca"}}],
        "versions": [{"finishes": ["nonfoil"], "printings": {"en": {}, "ko": {}}}],
    }
    sp = write_spine(tmp_path, [bad_card])
    sp.series["international/zz"]["name"]["pt-br"] = "Zz"
    sp.sets["international/zz1"]["languages"] = {"pt-br": {"name": "Zz"}, "ko": {"name": "Zz"}}
    sp.sets["international/zz1"]["tcgdex"] = {"name": {"en": "Zz", "pt-br": "Zz"}}
    errs = spine_module.language_integrity_errors(sp)
    assert "sets/series.json: international/zz: non-canonical language pt-br" in errs
    assert "sets/sets.json: international/zz1: non-canonical language pt-br in languages" in errs
    assert "sets/sets.json: international/zz1: language ko not allowed for international/tcg in languages" in errs
    assert "sets/sets.json: international/zz1: non-canonical language pt-br in tcgdex.name" in errs
    assert "data/cards/international/zz1.json: zz1-1: non-canonical language pt-br" in errs
    assert "data/cards/international/zz1.json: zz1-1: language ko not allowed for international/tcg" in errs

    # Under Pocket (serie == tcgp), Korean is valid in international once pt-br aliases are removed.
    sp.sets["international/zz1"]["serie"] = "tcgp"
    sp.series["international/zz"]["name"].pop("pt-br")
    sp.sets["international/zz1"]["languages"].pop("pt-br")
    sp.sets["international/zz1"]["tcgdex"]["name"].pop("pt-br")
    bad_card["attacks"][0]["name"].pop("pt-br")
    assert spine_module.language_integrity_errors(sp) == []

    # Asian set with phantom zh-cn copied verbatim from zh-tw in sets.json languages is caught.
    asia_sp = uuids.Spine(
        families=[],
        series={"asia/SV": {"region": "asia", "serie": "SV", "name": {"ja": "SV"}}},
        sets={"asia/SV8": {
            "region": "asia", "set": "SV8", "serie": "SV",
            "languages": {
                "ja": {"name": "超電ブレイカー", "logo": "https://example.com/ja.png", "logoSource": "pokemon-card.com"},
                "zh-tw": {"name": "超電突破", "logo": "https://example.com/ja.png", "logoSource": "pokemon-card.com", "logoLanguage": "ja"},
                "zh-cn": {"name": "超電突破", "logo": "https://example.com/ja.png", "logoSource": "pokemon-card.com", "logoLanguage": "ja"},
            },
        }},
        cards={"asia/SV8": {"region": "asia", "set": "SV8", "cards": [
            {"id": "SV8-001", "localId": "001", "category": "Pokemon", "name": {"ja": "ピカチュウ", "zh-tw": "皮卡丘"},
             "versions": [{"finishes": ["nonfoil"], "printings": {"ja": {}, "zh-tw": {}}}]},
        ]}},
        registry_path=tmp_path / "asia" / "uuids",
        sealed_path=tmp_path / "asia" / "sealed",
    )
    assert "sets/sets.json: asia/SV8: phantom zh-cn languages entry copied verbatim from zh-tw" in (
        spine_module.language_integrity_errors(asia_sp)
    )


def test_load_translations_merges_curated_languages_and_prefers_upstream(tmp_path):
    dump = tmp_path / "dump"
    dump.mkdir()
    (dump / "translations.json").write_text(json.dumps({
        "fr": {"category": {"Trainer": "Dresseur"}},
        "ja": {"category": {"Trainer": "Upstream Trainer"}},
    }), encoding="utf-8")
    extra = tmp_path / "extra.json"
    extra.write_text(json.dumps({
        "ja": {"category": {"Trainer": "トレーナーズ", "Energy": "エネルギー"}},
        "ko": {"category": {"Trainer": "트레이너스"}},
    }), encoding="utf-8")
    merged = tcgdex.load_translations(dump, extra)
    assert merged["fr"]["category"]["Trainer"] == "Dresseur"
    assert merged["ja"]["category"]["Trainer"] == "Upstream Trainer"
    assert merged["ja"]["category"]["Energy"] == "エネルギー"
    assert merged["ko"]["category"]["Trainer"] == "트레이너스"

    # Committed data/translations.json covers all 12 active card languages, and every curated key is a known enum key.
    committed = json.loads((tcgdex.ROOT / "data" / "translations.json").read_text(encoding="utf-8"))
    curated = json.loads((tcgdex.MAPPINGS / "translations.json").read_text(encoding="utf-8"))
    assert {"de", "es", "es-mx", "fr", "id", "it", "ja", "ko", "pt", "th", "zh-cn", "zh-tw"} <= set(committed)
    upstream_keys = {sec: set(committed["fr"].get(sec, ())) for sec in committed["fr"]}
    # Asian/modern card rarities present on cards even if upstream fr meta/translations lacks them:
    card_rarities = {
        c["rarity"]
        for p in (tcgdex.ROOT / "data" / "cards").glob("*/*.json")
        for c in json.loads(p.read_text(encoding="utf-8"))["cards"]
        if c.get("rarity")
    }
    upstream_keys["rarity"] |= card_rarities
    for lang, sections in curated.items():
        for sec, vals in sections.items():
            assert sec in upstream_keys, f"{lang}: unknown section {sec}"
            unknown = set(vals) - upstream_keys[sec]
            assert not unknown, f"{lang}.{sec}: unknown keys {sorted(unknown)}"
    # Asian TCGdex Ultra Rare maps to the SR tier (not UR).
    assert committed["ja"]["rarity"]["Ultra Rare"] == "スーパーレア"
    assert committed["ko"]["rarity"]["Ultra Rare"] == "슈퍼 레어"
    assert committed["th"]["rarity"]["Ultra Rare"] == "ซูเปอร์แรร์"


def test_canonical_release_date_and_card_data_status():
    assert tcgdex.canonical_release_date("2024-11-08", "international") == "2024-11-08"
    assert tcgdex.canonical_release_date("", "international") is None
    assert tcgdex.canonical_release_date({"ja": "2024-10-18", "zh-tw": "2024-11-01"}, "asia") == "2024-10-18"
    assert tcgdex.canonical_release_date({"ja": "", "zh-tw": "2024-11-01"}, "asia") == "2024-11-01"
    assert tcgdex.canonical_release_date({"id": "2019-08-09", "th": "2019-02-01"}, "asia") == "2019-02-01"
    assert tcgdex.canonical_release_date({"ja": ""}, "asia") is None
    assert tcgdex.canonical_release_date(None, "international") is None

    assert tcgdex.card_data_status(0, 150) == "empty"
    assert tcgdex.card_data_status(0, 0) == "empty"
    assert tcgdex.card_data_status(47, 48) == "partial"
    assert tcgdex.card_data_status(48, 48) == "complete"
    assert tcgdex.card_data_status(55, 48) == "complete"
    assert tcgdex.card_data_status(10, 0) == "unknown"
    assert tcgdex.card_data_status(10, None) == "unknown"


def test_set_metadata_overrides_backfill_series_rescue_duplicate_ids_and_stamp_status(tmp_path, monkeypatch):
    monkeypatch.setattr(import_tcgdex.tcgdex, "load_set_stamps", lambda: {})
    series = [
        {"id": "DP", "folder": "data-asia", "name": {}},
        {"id": "SM", "folder": "data-asia", "name": {"ja": "サン＆ムーン"}},
        {"id": "tcgp", "folder": "data", "name": {"en": "Pokémon TCG Pocket"}},
    ]
    sets = [
        {"id": "AC1a", "file": "AC1a", "folder": "data-asia", "serie": "SM",
         "name": {"zh-tw": "SET A"}, "releaseDate": {"zh-tw": "2019-10-09"}, "cardCount": {"official": 2}},
        # Duplicate-id sibling file copy-pasted from AC1a (with a card filed under it)
        {"id": "AC1a", "file": "AC1b", "folder": "data-asia", "serie": "SM",
         "name": {"zh-tw": "SET B"}, "releaseDate": "2019-10-09", "cardCount": {"official": 2}},
        # Duplicate-id sibling file with no cards yet
        {"id": "AC1a", "file": "AC1D", "folder": "data-asia", "serie": "SM",
         "name": {"zh-tw": "DECK"}, "releaseDate": "2019-10-09", "cardCount": {"official": 60}},
        # Open-ended promo set (official == 0) + phantom zh-cn on international Pocket set
        {"id": "A4a", "file": "A4a", "folder": "data", "serie": "tcgp",
         "name": {"en": "Secluded Springs", "zh-tw": "未知水域", "zh-cn": "未知水域"},
         "releaseDate": "2025-08-28", "cardCount": {"official": 0}},
    ]
    raw_cards = [
        {"id": "AC1a-001", "localId": "001", "set": "AC1a", "setFile": "AC1a", "folder": "data-asia", "serie": "SM",
         "category": "Pokemon", "dexId": [25], "languages": ["zh-tw"], "images": {},
         "name": {"zh-tw": "皮卡丘"}, "legacyVariants": False, "variants": [{"type": "normal", "variantId": "v1"}]},
        # Card filed under rescued duplicate-id set AC1b: remapped from AC1a-001 -> AC1b-001
        {"id": "AC1a-001", "localId": "001", "set": "AC1a", "setFile": "AC1b", "folder": "data-asia", "serie": "SM",
         "category": "Pokemon", "dexId": [133], "languages": ["zh-tw"], "images": {},
         "name": {"zh-tw": "伊布"}, "legacyVariants": False, "variants": [{"type": "normal", "variantId": "v2"}]},
        {"id": "A4a-001", "localId": "001", "set": "A4a", "setFile": "A4a", "folder": "data", "serie": "tcgp",
         "category": "Pokemon", "dexId": [25], "languages": ["en", "zh-tw"], "images": {},
         "name": {"en": "Pikachu", "zh-tw": "皮卡丘"},
         "legacyVariants": False, "variants": [{"type": "normal", "variantId": "v3"}]},
    ]
    dump, sets_path = _write_dump(tmp_path, series, sets, raw_cards)
    meta = {
        "seriesNames": {"asia/DP": {"ja": "DP"}, "asia/SM": {"ja": "ShouldNotOverwrite"}},
        "setNames": {},
        "duplicateSetIdOverrides": {"asia/AC1b": "AC1a", "asia/AC1D": "AC1a"},
    }
    out_series, out_sets, files, review, _ = import_tcgdex.build(dump, sets_path, {}, set_metadata=meta)
    assert out_series["asia/DP"]["name"] == {"ja": "DP"}
    assert out_series["asia/SM"]["name"] == {"ja": "サン＆ムーン"}
    assert {"asia/AC1a", "asia/AC1b", "asia/AC1D"} <= set(out_sets)
    assert [c["id"] for c in files[("asia", "AC1b")]["cards"]] == ["AC1b-001"]
    assert not any("declares the id of" in r.get("reason", "") for r in review)
    assert out_sets["asia/AC1a"]["releaseDate"] == "2019-10-09"
    assert out_sets["asia/AC1a"]["cardDataStatus"] == "partial"
    assert out_sets["asia/AC1b"]["cardDataStatus"] == "partial"
    assert out_sets["asia/AC1D"]["cardDataStatus"] == "empty"
    assert out_sets["international/A4a"]["cardDataStatus"] == "unknown"
    assert "zh-cn" not in out_sets["international/A4a"]["tcgdex"]["name"]
    assert any(r.get("region") == "international" and r.get("set") == "A4a" and r.get("language") == "zh-cn"
               for r in review)


def test_spine_card_errors_checks_series_names_release_date_and_card_data_status(tmp_path):
    sp = write_spine(tmp_path, [card("zz1-1")])
    sp.series["international/zz"]["name"] = {"en": ""}
    sp.sets["international/zz1"]["tcgdex"] = {"name": {"en": "Zz"}, "releaseDate": "2024-01-01",
                                              "cardCount": {"official": 2}}
    sp.sets["international/zz1"]["releaseDate"] = "2023-12-31"
    sp.sets["international/zz1"]["cardDataStatus"] = "complete"
    errs = spine_module.card_errors(sp)
    assert "sets/series.json: international/zz: empty name" in errs
    assert "sets/sets.json: international/zz1: releaseDate is '2023-12-31', not '2024-01-01'" in errs
    assert "sets/sets.json: international/zz1: cardDataStatus is 'complete', not 'partial'" in errs

    # Phantom zh-cn on an international Pocket set is caught by language_integrity_errors.
    sp.sets["international/zz1"]["serie"] = "tcgp"
    sp.sets["international/zz1"]["tcgdex"]["name"] = {"en": "Secluded Springs", "zh-tw": "未知水域", "zh-cn": "未知水域"}
    sp.sets["international/zz1"]["languages"] = {
        "en": {"name": "Secluded Springs", "source": "https://example.com/en"},
        "zh-tw": {"name": "未知水域", "source": "https://example.com/tw"},
        "zh-cn": {"name": "未知水域", "source": "https://example.com/cn"},
    }
    lang_errs = spine_module.language_integrity_errors(sp)
    assert "sets/sets.json: international/zz1: phantom zh-cn tcgdex.name copied verbatim from zh-tw" in lang_errs
    assert "sets/sets.json: international/zz1: phantom zh-cn languages entry copied verbatim from zh-tw" in lang_errs

    # Committed sets/series.json and sets/sets.json have no empty series names, no empty set languages,
    # and every set carries releaseDate, cardDataStatus, game, setType, and market.
    committed_series = json.loads((tcgdex.ROOT / "sets" / "series.json").read_text(encoding="utf-8"))
    committed_sets = json.loads((tcgdex.ROOT / "sets" / "sets.json").read_text(encoding="utf-8"))
    assert all(any(v for v in (s.get("name") or {}).values()) and s.get("game") in tcgdex.GAMES
               for s in committed_series.values())
    assert all(
        s.get("languages") and s.get("releaseDate") and s.get("cardDataStatus")
        and s.get("game") in tcgdex.GAMES and s.get("setType") in tcgdex.SET_TYPES
        and s.get("market") in tcgdex.MARKETS
        for s in committed_sets.values()
    )


def test_set_taxonomy_helpers_and_import_stamping(tmp_path, monkeypatch):
    assert tcgdex.set_game("tcgp") == "pocket"
    assert tcgdex.set_game("sv") == "tcg"
    assert tcgdex.set_type("international", "A1", "tcgp") == "pocket_expansion"
    assert tcgdex.set_type("international", "P-A", "tcgp") == "pocket_promo"
    assert tcgdex.set_type("international", "2024sv", "mc") == "mcdonalds"
    assert tcgdex.set_type("international", "tk-xy-p", "tk") == "trainer_kit"
    assert tcgdex.set_type("international", "pop1", "pop") == "pop"
    assert tcgdex.set_type("international", "np", "pop") == "promo"
    assert tcgdex.set_type("asia", "SV-P", "SV") == "promo"
    assert tcgdex.set_type("international", "sv01", "sv") == "expansion"
    assert tcgdex.set_type("international", "swsh9tg", "swsh", {"international/swsh9tg": "subset"}) == "subset"
    assert tcgdex.set_market("international", "A1", "tcgp") == "global"
    assert tcgdex.set_market("international", "sv01", "sv") == "international"
    assert tcgdex.set_market("asia", "SV1S", "SV") == "jp"
    assert tcgdex.set_market("asia", "CSV1C", "SV") == "cn"
    assert tcgdex.set_market("asia", "AC1a", "SM") == "tw"
    assert tcgdex.set_market("asia", "SV7s", "SV") == "sea"
    assert tcgdex.set_market("asia", "SC", "BW") == "jp"
    assert tcgdex.set_market("asia", "SDL", "S", {"asia/SDL": "tw"}) == "tw"
    assert tcgdex.symmetric_correspondences({"international/sv01": ["asia/SV1V", "asia/SV1S"]}) == {
        "asia/SV1S": ["international/sv01"],
        "asia/SV1V": ["international/sv01"],
        "international/sv01": ["asia/SV1S", "asia/SV1V"],
    }

    monkeypatch.setattr(import_tcgdex.tcgdex, "load_promo_map", lambda: {})
    monkeypatch.setattr(import_tcgdex.tcgdex, "load_set_stamps", lambda: {})
    series = [
        {"id": "sv", "folder": "data", "name": {"en": "Scarlet & Violet"}},
        {"id": "tcgp", "folder": "data", "name": {"en": "Pokémon TCG Pocket"}},
        {"id": "SV", "folder": "data-asia", "name": {"ja": "スカーレット&バイオレット"}},
    ]
    sets = [
        {"id": "sv01", "file": "sv01", "folder": "data", "serie": "sv",
         "name": {"en": "Scarlet & Violet"}, "releaseDate": "2023-03-31", "cardCount": {"official": 1}},
        {"id": "sv01sub", "file": "sv01sub", "folder": "data", "serie": "sv",
         "name": {"en": "Subset"}, "releaseDate": "2023-03-31", "cardCount": {"official": 1}},
        {"id": "P-A", "file": "P-A", "folder": "data", "serie": "tcgp",
         "name": {"en": "Promo-A"}, "releaseDate": "2024-10-30", "cardCount": {"official": 0}},
        {"id": "SV1S", "file": "SV1S", "folder": "data-asia", "serie": "SV",
         "name": {"ja": "スカーレットex"}, "releaseDate": "2023-01-20", "cardCount": {"official": 1}},
    ]
    dump, sets_path = _write_dump(tmp_path, series, sets, [])
    # Pre-seed a stale parentSet/correspondingSets on SV1S to confirm build() replaces owned fields cleanly.
    sets_path.write_text(json.dumps({
        "asia/SV1S": {"region": "asia", "set": "SV1S", "parentSet": "asia/stale", "languages": {}},
    }), encoding="utf-8")
    meta = {
        "seriesNames": {},
        "setNames": {},
        "duplicateSetIdOverrides": {},
        "setTypes": {"international/sv01sub": "subset"},
        "markets": {},
        "parentSets": {"international/sv01sub": "international/sv01"},
        "setCorrespondences": {"international/sv01": ["asia/SV1S"]},
    }
    out_series, out_sets, _, _, _ = import_tcgdex.build(dump, sets_path, {}, set_metadata=meta)
    assert out_series["international/sv"]["game"] == "tcg"
    assert out_series["international/tcgp"]["game"] == "pocket"
    assert out_sets["international/P-A"]["game"] == "pocket"
    assert out_sets["international/P-A"]["setType"] == "pocket_promo"
    assert out_sets["international/P-A"]["market"] == "global"
    assert out_sets["international/sv01"]["correspondingSets"] == ["asia/SV1S"]
    assert out_sets["asia/SV1S"]["correspondingSets"] == ["international/sv01"]
    assert "parentSet" not in out_sets["asia/SV1S"]
    assert out_sets["international/sv01sub"]["parentSet"] == "international/sv01"


def test_spine_taxonomy_validation_and_all_sets_uuids(tmp_path):
    sets = {
        "international/zz1": {
            "region": "international", "set": "zz1", "serie": "zz",
            "game": "tcg", "setType": "expansion", "market": "international",
            "correspondingSets": ["asia/ZZ1"],
            "releaseDate": "2024-01-01", "cardDataStatus": "complete", "languages": {},
        },
        "international/zz1sub": {
            "region": "international", "set": "zz1sub", "serie": "zz",
            "game": "tcg", "setType": "subset", "market": "international",
            "parentSet": "international/zz1",
            "releaseDate": "2024-01-01", "cardDataStatus": "empty", "languages": {},
        },
        "asia/ZZ1": {
            "region": "asia", "set": "ZZ1", "serie": "ZZ",
            "game": "tcg", "setType": "expansion", "market": "jp",
            "correspondingSets": ["international/zz1"],
            "releaseDate": "2024-01-01", "cardDataStatus": "empty", "languages": {},
        },
    }
    sp = write_spine(tmp_path, [card("zz1-1")], sets=sets)
    sp.series["asia/ZZ"] = {"region": "asia", "serie": "ZZ", "game": "tcg", "name": {"ja": "ZZ"}}
    sp.stamp()
    assert spine_module.card_errors(sp) == []

    # Release AllSets includes serie.game, parentSetUuid, and correspondingSetUuids, and validates against AllSets schema.
    from jsonschema import Draft202012Validator, FormatChecker

    import release_schema

    rel_sets = spine_module.all_sets(sp)
    assert rel_sets["international/zz1"]["serie"]["game"] == "tcg"
    assert rel_sets["international/zz1"]["correspondingSetUuids"] == [sp.sets["asia/ZZ1"]["uuid"]]
    assert rel_sets["asia/ZZ1"]["correspondingSetUuids"] == [sp.sets["international/zz1"]["uuid"]]
    assert rel_sets["international/zz1sub"]["parentSetUuid"] == sp.sets["international/zz1"]["uuid"]
    validator = Draft202012Validator(
        release_schema.schemas()["AllSets"], registry=release_schema.registry(), format_checker=FormatChecker(),
    )
    assert list(validator.iter_errors({"meta": {"version": "1.0.0", "date": "2024-01-01"}, "data": rel_sets})) == []
    # dependentRequired refuses missing parentSetUuid when parentSet is present.
    broken = {**rel_sets["international/zz1sub"]}
    broken.pop("parentSetUuid")
    assert list(validator.iter_errors({"meta": {"version": "1.0.0", "date": "2024-01-01"},
                                       "data": {"international/zz1sub": broken}}))

    # set_metadata_errors catches stale metadata, non-jp correspondence target, and pack_pools mismatch.
    meta_path = tmp_path / "set_metadata.json"
    pools_path = tmp_path / "pack_pools.json"
    meta_path.write_text(json.dumps({
        "seriesNames": {"asia/MISSING": {"ja": "x"}},
        "setNames": {},
        "duplicateSetIdOverrides": {},
        "setTypes": {"international/zz1sub": "subset"},
        "markets": {},
        "parentSets": {"international/zz1sub": "international/zz1"},
        "setCorrespondences": {"international/zz1": ["asia/ZZ1"]},
    }), encoding="utf-8")
    pools_path.write_text(json.dumps({"extraSets": {"international/zz1": ["zz1sub"]}}), encoding="utf-8")
    assert spine_module.set_metadata_errors(sp, meta_path, pools_path) == [
        f"{meta_path}: seriesNames names missing series asia/MISSING",
    ]
    sp.sets["asia/ZZ1"]["market"] = "sea"
    assert any("expected 'jp'" in e for e in spine_module.set_metadata_errors(sp, meta_path, pools_path))
    sp.sets["asia/ZZ1"]["market"] = "jp"
    # pack_pools.json mismatch with parentSet is caught.
    bad_pools = tmp_path / "bad_pools.json"
    bad_pools.write_text(json.dumps({"extraSets": {"international/zz1": ["zz1"]}}), encoding="utf-8")
    assert any("extraSets[international/zz1] child international/zz1" in e
               for e in spine_module.set_metadata_errors(sp, meta_path, bad_pools))

    # card_errors catches broken taxonomy invariants: non-subset parentSet, self-parent, subset-as-parent,
    # missing subset parent, asymmetric/same-region/unsorted correspondences, and Pocket type/market mismatches.
    sp.sets["international/zz1"]["parentSet"] = "international/zz1"
    sp.sets["international/zz1sub"]["parentSet"] = "international/zz1sub"
    sp.sets["international/zz1"]["correspondingSets"] = ["international/zz1sub", "asia/ZZ1"]
    sp.sets["asia/ZZ1"].pop("correspondingSets")
    sp.sets["international/zz1"]["market"] = "jp"
    sp.series["asia/ZZ"]["game"] = "pocket"
    sp.sets["international/p1"] = {
        "region": "international", "set": "p1", "serie": "tcgp",
        "game": "pocket", "setType": "expansion", "market": "international",
        "releaseDate": "2024-10-30", "cardDataStatus": "empty", "languages": {},
    }
    sp.series["international/tcgp"] = {"region": "international", "serie": "tcgp", "game": "pocket", "name": {"en": "P"}}
    errs = spine_module.card_errors(sp)
    assert "sets/series.json: asia/ZZ: game is 'pocket', not 'tcg'" in errs
    assert "sets/sets.json: international/zz1: non-subset (setType='expansion') must not carry parentSet" in errs
    assert "sets/sets.json: international/zz1: parentSet cannot reference itself" in errs
    assert "sets/sets.json: international/zz1sub: parentSet cannot reference itself" in errs
    assert "sets/sets.json: international/zz1: correspondingSets must be non-empty, unique, and sorted" in errs
    assert "sets/sets.json: international/zz1: correspondingSet international/zz1sub is in the same region" in errs
    assert "sets/sets.json: international/zz1: correspondingSet asia/ZZ1 does not link back to international/zz1" in errs
    assert "sets/sets.json: international/zz1: international TCG set must have market 'international', not 'jp'" in errs
    assert "sets/sets.json: international/p1: setType 'expansion' does not match game 'pocket'" in errs
    assert "sets/sets.json: international/p1: Pocket set must have market 'global', not 'international'" in errs
    sp.sets["international/zz1sub"].pop("parentSet")
    assert "sets/sets.json: international/zz1sub: subset is missing parentSet" in spine_module.card_errors(sp)
    sp.sets["international/zz1sub2"] = {
        "region": "international", "set": "zz1sub2", "serie": "zz",
        "game": "tcg", "setType": "subset", "market": "international",
        "parentSet": "international/zz1sub",
        "releaseDate": "2024-01-01", "cardDataStatus": "empty", "languages": {},
    }
    assert ("sets/sets.json: international/zz1sub2: parentSet international/zz1sub cannot itself be a subset"
            in spine_module.card_errors(sp))


def test_excluded_empty_sets_and_stale_tcgdex_pruning(tmp_path, monkeypatch):
    monkeypatch.setattr(tcgdex, "load_set_stamps", lambda: {})
    series = [{"id": "SM", "file": "SM", "folder": "data-asia", "name": {"ja": "サン&ムーン"}}]
    sets = [
        {"id": "SM1p", "file": "SM1p", "folder": "data-asia", "serie": "SM",
         "name": {"ja": "サン＆ムーン"}, "releaseDate": "2017-01-27", "cardCount": {"official": 1}},
        {"id": "SM1+", "file": "SM1+", "folder": "data-asia", "serie": "SM",
         "name": {"ja": "サン＆ムーン"}, "releaseDate": "2017-01-27", "cardCount": {"official": 1}},
    ]
    cards = [
        {"id": "SM1p-001", "localId": "001", "set": "SM1p", "setFile": "SM1p", "serie": "SM", "folder": "data-asia",
         "category": "Pokemon", "name": {"ja": "ピカチュウ"}, "hp": 60, "types": ["Lightning"],
         "languages": ["ja"], "images": {}, "variants": None, "legacyVariants": True, "legal": {}},
    ]
    dump, sets_path = _write_dump(tmp_path, series, sets, cards)
    # Pre-seed a deleted-upstream TCGdex set (has 'tcgdex') and a sealed-only non-TCGdex set (no 'tcgdex').
    sets_path.write_text(json.dumps({
        "asia/SM3+": {"region": "asia", "set": "SM3+", "serie": "SM",
                      "tcgdex": {"name": {"ja": "ひかる伝説"}}, "languages": {}},
        "asia/SEALEDONLY": {"region": "asia", "set": "SEALEDONLY", "game": "tcg",
                            "setType": "expansion", "market": "jp", "cardDataStatus": "empty", "languages": {}},
    }), encoding="utf-8")
    meta = {
        "seriesNames": {},
        "setNames": {},
        "duplicateSetIdOverrides": {},
        "excludedEmptySets": {
            "asia/SM1+": "duplicate of asia/SM1p",
            "asia/GONE": "already removed upstream; must not fail",
        },
        "setTypes": {},
        "markets": {},
        "parentSets": {},
        "setCorrespondences": {},
    }
    _, out_sets, _, review, _ = import_tcgdex.build(dump, sets_path, {}, set_metadata=meta)
    assert "asia/SM1p" in out_sets
    assert "asia/SM1+" not in out_sets
    assert "asia/SM3+" not in out_sets
    assert "asia/SEALEDONLY" in out_sets
    assert {"region": "asia", "set": "SM3+", "reason": "pruned TCGdex set absent from upstream dump"} in review
    assert not any(r.get("set") == "SM1+" for r in review)

    # If upstream adds a card to an excludedEmptySets entry, build() fails loudly instead of silently dropping it.
    cards_with_excluded = [
        *cards,
        {"id": "SM1+-001", "localId": "001", "set": "SM1+", "setFile": "SM1+", "serie": "SM", "folder": "data-asia",
         "category": "Pokemon", "name": {"ja": "ピカチュウ"}, "hp": 60, "types": ["Lightning"],
         "languages": ["ja"], "images": {}, "variants": None, "legacyVariants": True, "legal": {}},
    ]
    nonempty = tmp_path / "nonempty"
    nonempty.mkdir()
    dump2, sets_path2 = _write_dump(nonempty, series, sets, cards_with_excluded)
    with pytest.raises(SystemExit, match=r"excludes asia/SM1\+.*1 card"):
        import_tcgdex.build(dump2, sets_path2, {}, set_metadata=meta)

    # The guard also catches a card whose setFile is remapped onto an excluded key via duplicateSetIdOverrides.
    cards_remapped = [
        *cards,
        {"id": "SM1p-002", "localId": "002", "set": "SM1p", "setFile": "SM1+", "serie": "SM", "folder": "data-asia",
         "category": "Pokemon", "name": {"ja": "ライチュウ"}, "hp": 90, "types": ["Lightning"],
         "languages": ["ja"], "images": {}, "variants": None, "legacyVariants": True, "legal": {}},
    ]
    remapped_dir = tmp_path / "remapped"
    remapped_dir.mkdir()
    dump3, sets_path3 = _write_dump(remapped_dir, series, sets, cards_remapped)
    meta_override = {**meta, "duplicateSetIdOverrides": {"asia/SM1+": "SM1p"}}
    with pytest.raises(SystemExit, match=r"excludes asia/SM1\+.*1 card"):
        import_tcgdex.build(dump3, sets_path3, {}, set_metadata=meta_override)

    # set_metadata_errors flags an excludedEmptySets entry still live, and dangling/self tcgdex_renames targets.
    val_dir = tmp_path / "val"
    val_dir.mkdir()
    sp = write_spine(val_dir, [card("zz1-1")], sets={
        "international/zz1": {
            "region": "international", "set": "zz1", "serie": "zz",
            "game": "tcg", "setType": "expansion", "market": "international",
            "releaseDate": "2024-01-01", "cardDataStatus": "complete", "languages": {},
        },
    })
    sp.stamp()
    meta_path = tmp_path / "val" / "set_metadata.json"
    meta_path.write_text(json.dumps({
        "seriesNames": {}, "setNames": {}, "duplicateSetIdOverrides": {},
        "excludedEmptySets": {"international/zz1": "should have been excluded"},
        "setTypes": {}, "markets": {}, "parentSets": {}, "setCorrespondences": {},
    }), encoding="utf-8")
    ren_path = val_dir / "tcgdex_renames.json"
    ren_path.write_text(json.dumps({
        "series": {"international/old": "international/missing"},
        "sets": {"international/old1": "international/missing", "international/zz1": "international/zz1"},
    }), encoding="utf-8")
    errs = spine_module.set_metadata_errors(sp, meta_path, val_dir / "no_pools.json", ren_path)
    assert any("excludedEmptySets names live set international/zz1" in e for e in errs)
    assert any("series rename international/old -> international/missing targets missing series" in e for e in errs)
    assert any("sets rename international/old1 -> international/missing targets missing set" in e for e in errs)
    assert any("sets rename international/zz1 targets itself" in e for e in errs)




def test_a_name_a_market_number_gives_a_card_does_not_take_it_out_of_its_oracle():
    """A Trainer joins its English oracle only when every language's name is in trainer_energy_names.csv, so a name
    mappings/market_numbers.json adds has to be there too. 절친 포핀 was not, which split なかよしポフィン off."""
    names = tcgdex.load_trainer_energy_names()
    spine = uuids.Spine.load()
    cards = {f"{key}-{c['localId']}": uuids.card_view(c, body["region"], None)
             for key, body in spine.cards.items() for c in body["cards"]}
    unresolved = [(f"{key}-{number}", lang, entry["name"])
                  for key, langs in tcgdex.load_market_numbers().items() for lang, numbers in langs.items()
                  for number, entry in numbers.items() if (c := cards[f"{key}-{number}"])["category"] != "Pokemon"
                  if tcgdex.guess_en_te_name(c, names) is None]
    assert unresolved == []
    english = next(c for c in spine.cards["international/sv05"]["cards"] if c["id"] == "sv05-144")
    assert cards["asia/SV5K-063"]["oracleId"] == english["oracleId"]
