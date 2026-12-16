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
from pkmjson import MAPPINGS, ROOT, read_json


def _dummy_spine(cards_by_set: dict[str, dict], sets_by_key: dict[str, dict]) -> uuids.Spine:
    return uuids.Spine(families=[], series={}, sets=sets_by_key, cards=cards_by_set)


# --- tools/import_finishes.py matching helpers --------------------------------------------------------------------


def test_normalize_card_number_and_denominator():
    assert import_finishes.normalize_card_number("001/190") == "1"
    assert import_finishes.normalize_card_number("024a/119") == "24A"
    assert import_finishes.normalize_card_number("BW13") == "BW13"
    assert import_finishes.normalize_card_number("000") == "0"
    assert import_finishes.normalize_card_number("") is None
    assert import_finishes.number_denominator("001/028") == 28
    assert import_finishes.number_denominator("BW13") is None


def test_resolve_card_finishes_tier1_pid():
    card = {"id": "sm1-1", "localId": "1", "thirdParty": {"tcgplayer": 126872}}
    fin, reason = import_finishes.resolve_card_finishes(
        card, "international", 149, {126872: {"Normal", "Reverse Holofoil"}}, {},
    )
    assert fin == ["nonfoil", "reverse-holo"]
    assert reason == "pid"


def test_resolve_card_finishes_japanese_mirror_pair():
    card = {"id": "S4a-001", "localId": "001", "name": {"zh-tw": "木木梟"}}
    prods = {
        "1": [
            {"productId": 100, "name": "Rowlet - 001/190", "extendedData": [{"name": "Number", "value": "001/190"}]},
            {"productId": 101, "name": "Rowlet - 001/190 (Mirror Holofoil)", "extendedData": [{"name": "Number", "value": "001/190"}]},
        ],
    }
    fin, reason = import_finishes.resolve_card_finishes(
        card, "asia", 190, {100: {"Normal"}, 101: {"Holofoil"}}, prods,
    )
    assert fin == ["nonfoil", "reverse-holo"]
    assert reason == "mirror"


def test_resolve_card_finishes_mirror_guard_rejects_empty_plain_prices():
    """Never emit reverse-holo alone when the plain base product simply has no active TCGplayer price listings."""
    card = {"id": "SI-069", "localId": "069"}
    prods = {
        "69": [
            {"productId": 200, "name": "Salazzle", "extendedData": [{"name": "Number", "value": "069/414"}]},
            {"productId": 201, "name": "Salazzle (Mirror Holofoil)", "extendedData": [{"name": "Number", "value": "069/414"}]},
        ],
    }
    fin, reason = import_finishes.resolve_card_finishes(
        card, "asia", 414, {201: {"Holofoil"}}, prods,
    )
    assert fin is None
    assert reason == "ambiguous"

    # Mirror-only product with no plain base product at all is also refused.
    prods_only_mirror = {"13": [{"productId": 202, "name": "Tropius (Mirror Holofoil)", "extendedData": [{"name": "Number", "value": "013/414"}]}]}
    fin2, reason2 = import_finishes.resolve_card_finishes(
        {"id": "SI-013", "localId": "013"}, "asia", 414, {202: {"Holofoil"}}, prods_only_mirror,
    )
    assert fin2 is None
    assert reason2 == "unmatched"


def test_resolve_card_finishes_denominator_and_name_disambiguation():
    # Official denominator separates S8a (001/028) from sibling mini-set (001/004).
    card = {"id": "S8a-001", "localId": "001"}
    prods = {
        "1": [
            {"productId": 300, "name": "Pikachu", "extendedData": [{"name": "Number", "value": "001/028"}]},
            {"productId": 301, "name": "Pikachu (Mirror Holofoil)", "extendedData": [{"name": "Number", "value": "001/028"}]},
            {"productId": 302, "name": "Dhelmise VMAX", "extendedData": [{"name": "Number", "value": "001/004"}]},
        ],
    }
    fin, reason = import_finishes.resolve_card_finishes(
        card, "asia", 28, {300: {"Holofoil"}, 301: {"Holofoil"}}, prods,
    )
    assert fin == ["holo", "reverse-holo"]
    assert reason == "mirror"

    # Trainer Kit shared group disambiguates by English name.
    tk_card = {"id": "tk-xy-b-2", "localId": "2", "name": {"en": "Pidgeotto"}}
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
    card = {"id": "xya-107a", "localId": "107a", "name": {"en": "Professor Sycamore"}}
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
    data = read_json(cfg_path)
    assert len(data["cards"]) > 6000
    assert data["cards"]["international/sm1-1"] == ["nonfoil", "reverse-holo"]
    assert data["cards"]["asia/S4a-001"] == ["nonfoil", "reverse-holo"]


def test_finishes_errors_rejects_bad_order_missing_card_and_pocket(tmp_path: Path):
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
    assert any("missing card international/sm1-999" in e for e in errs)
    assert any("Pocket cards must not have fallback physical finishes" in e for e in errs)


def test_finishes_schema_present():
    assert (ROOT / "schema" / "finishes.schema.json").exists()
