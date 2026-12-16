"""Tests for fallback finishes mapping (mappings/finishes.json, tools/import_finishes.py, tcgdex/spine integration)."""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import import_finishes
import import_tcgdex
import spine
import tcgdex
import uuids
from pkmjson import CARDS, MAPPINGS, ROOT, SEALED, SERIES, SETS, UUIDS, read_json


def _dummy_spine(cards_by_set: dict[str, dict], sets_by_key: dict[str, dict]) -> uuids.Spine:
    return uuids.Spine(families=[], series={}, sets=sets_by_key, cards=cards_by_set)


# --- tools/import_finishes.py matching helpers --------------------------------------------------------------------


def test_normalize_card_number_and_denominator():
    assert import_finishes.normalize_card_number("001/190") == "1"
    assert import_finishes.normalize_card_number("024a/119") == "24A"
    assert import_finishes.normalize_card_number("BW13") == "BW13"
    assert import_finishes.normalize_card_number("BW04") == "BW4"
    assert import_finishes.normalize_card_number("BW004") == "BW4"
    assert import_finishes.normalize_card_number("000") == "0"
    assert import_finishes.normalize_card_number("") is None
    assert import_finishes.number_denominator("001/028") == 28
    assert import_finishes.number_denominator("BW13") is None


def test_product_matches_identity_normalizations():
    assert import_finishes.product_matches_identity(["Poké Ball"], "Poke Ball - 089/100", is_pokemon=False)
    assert import_finishes.product_matches_identity(["PokéStop"], "PokStop - 068/078", is_pokemon=False)
    assert import_finishes.product_matches_identity(["Wash Water Energy"], "Wash W Energy - 165/185", is_pokemon=False)
    assert import_finishes.product_matches_identity(
        ["Unit Energy GrassFireWater"], "Unit Energy GRW - 171/156", is_pokemon=False,
    )
    assert import_finishes.product_matches_identity(["Fairy Charm Lightning"], "Fairy Charm L - 172/214", is_pokemon=False)
    assert import_finishes.product_matches_identity(["Fairy Charm Dragon"], "Fairy Charm O - 116/131", is_pokemon=False)
    assert import_finishes.product_matches_identity(["ナッシー[Exeggutor]"], "Exeggutor - 109/108", is_pokemon=True)
    assert import_finishes.product_matches_identity(
        ["Head Ringer Team Flare Hyper Gear"], "Head Ringer (Team Flare Hyper Gear) - 97/119", is_pokemon=False,
    )
    assert import_finishes.product_matches_identity(["Basic Fire Energy"], "Fire Energy - 002", is_pokemon=False)
    assert import_finishes.product_matches_identity(["N"], "N - 105a/124", is_pokemon=False)
    assert not import_finishes.product_matches_identity(["N"], "Nest Ball - 012/053", is_pokemon=False)
    assert import_finishes.product_matches_identity(
        ["Pikachu", "Zekrom"], "Pikachu & Zekrom-GX - 033/095", is_pokemon=True,
    )
    assert not import_finishes.product_matches_identity(["Pikachu", "Zekrom"], "Pikachu-GX - 033/095", is_pokemon=True)
    # Whole-word boundaries prevent Energy type confusion and Pokémon prefix/substring false positives.
    assert not import_finishes.product_matches_identity(["Fire Energy"], "Water Energy - 002", is_pokemon=False)
    assert not import_finishes.product_matches_identity(["Basic Fire Energy"], "Water Energy - 002", is_pokemon=False)
    assert not import_finishes.product_matches_identity(["Grass Energy"], "Fighting Energy - 005", is_pokemon=False)
    assert not import_finishes.product_matches_identity(["Grass Energy"], "Lightning Energy - 004", is_pokemon=False)
    assert not import_finishes.product_matches_identity(["Lightning Energy"], "Metal Energy - 008", is_pokemon=False)
    assert not import_finishes.product_matches_identity(["Mew"], "Mewtwo-EX - 061/162", is_pokemon=True)
    assert not import_finishes.product_matches_identity(["Abra"], "Kadabra - 064/165", is_pokemon=True)
    assert not import_finishes.product_matches_identity(["Porygon"], "Porygon2 - 100/135", is_pokemon=True)


def test_resolve_card_finishes_tier1_pid():
    card = {"id": "sm1-1", "localId": "1", "thirdParty": {"tcgplayer": 126872}}
    fin, reason = import_finishes.resolve_card_finishes(
        card, "international", 149, {126872: {"Normal", "Reverse Holofoil"}}, {},
    )
    assert fin == ["nonfoil", "reverse-holo"]
    assert reason == "pid"


def test_resolve_card_finishes_tier1_asia_preserves_mirror_sibling():
    card = {"id": "S4a-001", "localId": "001", "category": "Pokemon", "thirdParty": {"tcgplayer": 100}}
    prods = {
        "1": [
            {"productId": 100, "name": "Rowlet - 001/190", "extendedData": [{"name": "Number", "value": "001/190"}]},
            {"productId": 101, "name": "Rowlet - 001/190 (Mirror Holofoil)", "extendedData": [{"name": "Number", "value": "001/190"}]},
        ],
    }
    fin, reason = import_finishes.resolve_card_finishes(
        card, "asia", 190, {100: {"Normal"}, 101: {"Holofoil"}}, prods, expected_names=["Rowlet"],
    )
    assert fin == ["nonfoil", "reverse-holo"]
    assert reason == "pid"


def test_resolve_card_finishes_rejects_normal_only_foil_booster_rarity():
    """Reject TCGplayer Normal-only catalog errors on guaranteed-foil booster rarities, but allow deck/Evolutions prints."""
    cramorant_prod = {
        "productId": 571070,
        "name": "Cramorant V - 155/190",
        "extendedData": [{"name": "Number", "value": "155/190"}, {"name": "Rarity", "value": "Double Rare"}],
    }
    fin, reason = import_finishes.resolve_card_finishes(
        {"id": "S4a-155", "localId": "155", "category": "Pokemon"},
        "asia",
        190,
        {571070: {"Normal"}},
        {"155": [cramorant_prod]},
        expected_names=["Cramorant"],
    )
    assert fin is None
    assert reason == "foil-rarity-normal-mismatch"

    # Unrarified Japanese deck V reprints (e.g. SVF-002 Lumineon V) are genuinely non-holo.
    deck_v_prod = {
        "productId": 588960,
        "name": "Lumineon V",
        "extendedData": [{"name": "Number", "value": "002/038"}],
    }
    fin2, reason2 = import_finishes.resolve_card_finishes(
        {"id": "SVF-002", "localId": "002", "category": "Pokemon"},
        "asia",
        38,
        {588960: {"Normal"}},
        {"2": [deck_v_prod]},
        expected_names=["Lumineon"],
    )
    assert fin2 == ["nonfoil"]
    assert reason2 == "number"


def test_resolve_card_finishes_single_candidate_identity_mismatch_rejected():
    """Tier 2 must verify card identity even when only one product shares the card number."""
    # asia/SV-P-56 (Cyclizar) vs "Atticus - 056/SV-P"
    fin, reason = import_finishes.resolve_card_finishes(
        {"id": "SV-P-56", "localId": "56", "category": "Pokemon"},
        "asia",
        None,
        {900: {"Normal"}},
        {"56": [{"productId": 900, "name": "Atticus - 056/SV-P", "extendedData": [{"name": "Number", "value": "056/SV-P"}]}]},
        expected_names=["Cyclizar"],
    )
    assert fin is None
    assert reason == "name-mismatch"

    # international/tk-xy-n-29 (Switch) vs "Granbull (#29)"
    fin2, reason2 = import_finishes.resolve_card_finishes(
        {"id": "tk-xy-n-29", "localId": "29", "category": "Trainer", "name": {"en": "Switch"}},
        "international",
        30,
        {901: {"Normal"}},
        {"29": [{"productId": 901, "name": "Granbull (#29)", "extendedData": [{"name": "Number", "value": "29/30"}]}]},
    )
    assert fin2 is None
    assert reason2 == "name-mismatch"

    # Card with no resolvable English identity is refused rather than matched on number alone.
    fin3, reason3 = import_finishes.resolve_card_finishes(
        {"id": "E2-090", "localId": "090", "category": "Trainer", "name": {"ja": "闇のエネルギー"}},
        "asia",
        92,
        {902: {"Normal"}},
        {"90": [{"productId": 902, "name": "Darkness Energy - 090/092", "extendedData": [{"name": "Number", "value": "090/092"}]}]},
        expected_names=[],
    )
    assert fin3 is None
    assert reason3 == "no-identity"


def test_build_refuses_divergent_numbering_set_as_a_whole(tmp_path: Path):
    """When most number-matched cards in a set fail identity, refuse Tier 2 for the whole set (even lucky hits)."""
    dump = tmp_path / "dump"
    dump.mkdir()
    (dump / "series.jsonl").write_text("", encoding="utf-8")
    (dump / "sets.jsonl").write_text("", encoding="utf-8")
    raw_cards = [
        {"folder": "data-asia", "set": "SVHM", "setFile": "SVHM", "id": "SVHM-001", "localId": "001",
         "category": "Pokemon", "dexId": [457], "name": {"zh-tw": "霓虹魚V"}, "legacyVariants": True, "variants": None},
        {"folder": "data-asia", "set": "SVHM", "setFile": "SVHM", "id": "SVHM-002", "localId": "002",
         "category": "Pokemon", "dexId": [25], "name": {"zh-tw": "皮卡丘"}, "legacyVariants": True, "variants": None},
        {"folder": "data-asia", "set": "SVHM", "setFile": "SVHM", "id": "SVHM-003", "localId": "003",
         "category": "Pokemon", "dexId": [836], "name": {"zh-tw": "逐電犬"}, "legacyVariants": True, "variants": None},
        {"folder": "data-asia", "set": "SVHM", "setFile": "SVHM", "id": "SVHM-004", "localId": "004",
         "category": "Pokemon", "dexId": [1008], "name": {"zh-tw": "密勒頓ex"}, "legacyVariants": True, "variants": None},
    ]
    (dump / "cards.jsonl").write_text("\n".join(json.dumps(c) for c in raw_cards) + "\n", encoding="utf-8")

    sets_path = tmp_path / "sets.json"
    sets_path.write_text(json.dumps({
        "asia/SVHM": {"region": "asia", "set": "SVHM", "game": "tcg", "identifiers": {"tcgplayerGroupIds": [23811]}},
    }), encoding="utf-8")

    cards_dir = tmp_path / "cards" / "asia"
    cards_dir.mkdir(parents=True)
    (cards_dir / "SVHM.json").write_text(json.dumps({
        "region": "asia",
        "set": "SVHM",
        "cards": [
            {"id": c["id"], "localId": c["localId"], "category": c["category"], "dexId": c["dexId"], "name": c["name"]}
            for c in raw_cards
        ],
    }), encoding="utf-8")

    class _StubFetcher:
        def get(self, url: str) -> dict:
            if url.endswith("/products"):
                return {"results": [
                    # Lucky hit on #001 (Lumineon V), wrong cards on #002..#004.
                    {"productId": 1, "name": "Lumineon V - 001/053", "extendedData": [{"name": "Number", "value": "001/053"}]},
                    {"productId": 2, "name": "Raichu - 002/053", "extendedData": [{"name": "Number", "value": "002/053"}]},
                    {"productId": 3, "name": "Radiant Greninja - 003/053", "extendedData": [{"name": "Number", "value": "003/053"}]},
                    {"productId": 4, "name": "Beheeyem - 004/053", "extendedData": [{"name": "Number", "value": "004/053"}]},
                ]}
            return {"results": [
                {"productId": 1, "subTypeName": "Holofoil"},
                {"productId": 2, "subTypeName": "Normal"},
                {"productId": 3, "subTypeName": "Holofoil"},
                {"productId": 4, "subTypeName": "Normal"},
            ]}

    resolved, stats = import_finishes.build(dump, sets_path, tmp_path / "cards", _StubFetcher())  # type: ignore[arg-type]
    assert resolved == {}
    assert stats["skipped_divergent_set"] == 1
    assert stats["outcome:name-mismatch"] == 3


def test_resolve_card_finishes_japanese_mirror_pair():
    card = {"id": "S4a-001", "localId": "001", "category": "Pokemon", "name": {"zh-tw": "木木梟"}}
    prods = {
        "1": [
            {"productId": 100, "name": "Rowlet - 001/190", "extendedData": [{"name": "Number", "value": "001/190"}]},
            {"productId": 101, "name": "Rowlet - 001/190 (Mirror Holofoil)", "extendedData": [{"name": "Number", "value": "001/190"}]},
        ],
    }
    fin, reason = import_finishes.resolve_card_finishes(
        card, "asia", 190, {100: {"Normal"}, 101: {"Holofoil"}}, prods, expected_names=["Rowlet"],
    )
    assert fin == ["nonfoil", "reverse-holo"]
    assert reason == "mirror"


def test_resolve_card_finishes_mirror_guard_rejects_empty_plain_prices():
    """Never emit reverse-holo alone when the plain base product simply has no active TCGplayer price listings."""
    card = {"id": "SI-069", "localId": "069", "category": "Pokemon"}
    prods = {
        "69": [
            {"productId": 200, "name": "Salazzle", "extendedData": [{"name": "Number", "value": "069/414"}]},
            {"productId": 201, "name": "Salazzle (Mirror Holofoil)", "extendedData": [{"name": "Number", "value": "069/414"}]},
        ],
    }
    fin, reason = import_finishes.resolve_card_finishes(
        card, "asia", 414, {201: {"Holofoil"}}, prods, expected_names=["Salazzle"],
    )
    assert fin is None
    assert reason == "ambiguous"

    # Mirror-only product with no plain base product at all is also refused.
    prods_only_mirror = {"13": [{"productId": 202, "name": "Tropius (Mirror Holofoil)", "extendedData": [{"name": "Number", "value": "013/414"}]}]}
    fin2, reason2 = import_finishes.resolve_card_finishes(
        {"id": "SI-013", "localId": "013", "category": "Pokemon"},
        "asia",
        414,
        {202: {"Holofoil"}},
        prods_only_mirror,
        expected_names=["Tropius"],
    )
    assert fin2 is None
    assert reason2 == "unmatched"


def test_resolve_card_finishes_denominator_and_name_disambiguation():
    # Official denominator separates S8a (001/028) from sibling mini-set (001/004).
    card = {"id": "S8a-001", "localId": "001", "category": "Pokemon"}
    prods = {
        "1": [
            {"productId": 300, "name": "Pikachu", "extendedData": [{"name": "Number", "value": "001/028"}]},
            {"productId": 301, "name": "Pikachu (Mirror Holofoil)", "extendedData": [{"name": "Number", "value": "001/028"}]},
            {"productId": 302, "name": "Pikachu", "extendedData": [{"name": "Number", "value": "001/004"}]},
        ],
    }
    fin, reason = import_finishes.resolve_card_finishes(
        card, "asia", 28, {300: {"Holofoil"}, 301: {"Holofoil"}, 302: {"Normal"}}, prods, expected_names=["Pikachu"],
    )
    assert fin == ["holo", "reverse-holo"]
    assert reason == "mirror"

    # Trainer Kit shared group disambiguates by English name.
    tk_card = {"id": "tk-xy-b-2", "localId": "2", "category": "Pokemon", "name": {"en": "Pidgeotto"}}
    tk_prods = {
        "2": [
            {"productId": 400, "name": "Metal Energy (#2)", "extendedData": [{"name": "Number", "value": "2/30"}]},
            {"productId": 401, "name": "Pidgeotto (#2)", "extendedData": [{"name": "Number", "value": "2/30"}]},
        ],
    }
    fin2, reason2 = import_finishes.resolve_card_finishes(
        tk_card, "international", 30, {401: {"Normal"}}, tk_prods,
    )
    assert fin2 == ["nonfoil"]
    assert reason2 == "number"


def test_resolve_card_finishes_explicit_finish_split():
    card = {"id": "xya-107a", "localId": "107a", "category": "Trainer", "name": {"en": "Professor Sycamore"}}
    prods = {
        "107A": [
            {"productId": 500, "name": "Professor Sycamore - 107a/122 (Holofoil)", "extendedData": [{"name": "Number", "value": "107a/122"}]},
            {"productId": 501, "name": "Professor Sycamore - 107a/122 (Non-Holo)", "extendedData": [{"name": "Number", "value": "107a/122"}]},
        ],
    }
    fin, reason = import_finishes.resolve_card_finishes(
        card, "international", None, {500: {"Holofoil"}, 501: {"Normal"}}, prods,
    )
    assert fin == ["nonfoil", "holo"]
    assert reason == "explicit-finish-split"


# --- tcgdex.py & import_tcgdex.py fallback integration ------------------------------------------------------------


def test_detailed_variants_upstream_wins_over_fallback():
    legacy_with_flags = {"legacyVariants": True, "variants": {"normal": False, "holo": True}}
    assert tcgdex.detailed_variants(legacy_with_flags, ("nonfoil", "reverse-holo")) == [
        {"type": "holo", "variantId": tcgdex.GENERATED},
    ]

    detailed_with_variants = {"legacyVariants": False, "variants": [{"type": "holo", "variantId": "abc123"}]}
    assert tcgdex.detailed_variants(detailed_with_variants, ("nonfoil",)) == [
        {"type": "holo", "variantId": "abc123"},
    ]

    detailed_empty = {"legacyVariants": False, "variants": []}
    assert tcgdex.detailed_variants(detailed_empty, ("nonfoil",)) == [
        {"type": "normal", "variantId": tcgdex.GENERATED},
    ]


def test_detailed_variants_and_grouped_versions_use_fallback_when_absent():
    card = {
        "id": "sm1-1",
        "localId": "1",
        "category": "Pokemon",
        "name": {"en": "Caterpie", "fr": "Chenipan"},
        "languages": ["en", "fr"],
        "legacyVariants": True,
        "variants": None,
        "thirdParty": {"tcgplayer": 126872, "cardmarket": 295306},
    }
    promo_map = tcgdex.load_promo_map()
    versions = import_tcgdex.grouped_versions(
        card, "international", promo_map, Counter(), fallback_finishes=("nonfoil", "reverse-holo"),
    )
    assert len(versions) == 1
    v = versions[0]
    assert v["finishes"] == ["nonfoil", "reverse-holo"]
    assert v["identifiers"] == {"cardmarketProductIds": {"nonfoil": 295306, "reverse-holo": 295306}}
    assert "tcgdexVariantIds" not in v["identifiers"]
    assert v["printings"]["en"]["identifiers"] == {"tcgplayerProductIds": {"nonfoil": 126872, "reverse-holo": 126872}}
    assert v["printings"]["fr"] == {}


# --- spine.finishes_errors validation -----------------------------------------------------------------------------


def test_finishes_errors_accepts_live_mapping():
    cfg_path = MAPPINGS / "finishes.json"
    assert cfg_path.exists()
    whole = uuids.Spine.load(SEALED, SERIES, SETS, CARDS, UUIDS)
    assert spine.finishes_errors(whole) == []
    assert spine.stale_finishes(whole) == []
    cards = read_json(cfg_path)["cards"]
    assert len(cards) > 6000
    assert cards["international/sm1-1"] == ["nonfoil", "reverse-holo"]
    assert cards["asia/S4a-001"] == ["nonfoil", "reverse-holo"]
    assert cards["international/bwp-BW04"] == ["holo"]
    assert cards["international/bwp-BW05"] == ["holo"]
    # Divergent regional decks, number-only mismatches, and Normal-only Double Rare errors must not appear.
    assert not any(k.startswith(("asia/SVHK-", "asia/SVHM-")) for k in cards)
    for bad_key in ("asia/SV-P-56", "international/tk-xy-n-29", "asia/SK-030", "asia/S-P-064", "asia/S4a-155"):
        assert bad_key not in cards


def test_finishes_errors_rejects_bad_order_and_pocket_while_tolerating_stale_keys(tmp_path: Path):
    sets = {
        "international/sm1": {"region": "international", "set": "sm1", "game": "tcg"},
        "international/A1": {"region": "international", "set": "A1", "game": "pocket"},
    }
    cards = {
        "international/sm1": {"region": "international", "set": "sm1", "cards": [{"id": "sm1-1"}]},
        "international/A1": {"region": "international", "set": "A1", "cards": [{"id": "A1-001"}]},
    }
    whole = _dummy_spine(cards, sets)

    bad = tmp_path / "finishes.json"
    bad.write_text(json.dumps({
        "cards": {
            "international/sm1-1": ["reverse-holo", "nonfoil"],
            "international/sm1-999": ["nonfoil"],
            "international/A1-001": ["nonfoil"],
        },
    }), encoding="utf-8")

    errs = spine.finishes_errors(whole, path=bad)
    assert any("canonical order" in e for e in errs)
    assert any("Pocket cards must not have fallback physical finishes" in e for e in errs)
    assert not any("sm1-999" in e for e in errs)
    assert spine.stale_finishes(whole, path=bad) == ["international/sm1-999"]


def test_finishes_schema_present():
    assert (ROOT / "schema" / "finishes.schema.json").exists()
