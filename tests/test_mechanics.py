"""Gameplay normalization, strict card/release JSON Schema, Pokémon TCG mechanics, ruleBox, and multiCard tests."""
from __future__ import annotations

import copy
import json

import pytest
from jsonschema import Draft202012Validator, FormatChecker

import legality
import mechanics
import release_schema
import spine
import tcgdex
import uuids
from conftest import card, write_spine
from pkmjson import ROOT, read_json

# --- gameplay normalization -------------------------------------------------------------------------------------


def test_normalize_damage_weakness_and_resistance():
    assert tcgdex.normalize_damage(30) == "30"
    assert tcgdex.normalize_damage("30x") == "30×"
    assert tcgdex.normalize_damage("20＋") == "20+"
    assert tcgdex.normalize_damage("240－") == "240-"
    assert tcgdex.normalize_damage("?") == "?"
    assert tcgdex.normalize_damage("") is None
    assert tcgdex.normalize_damage("n/a") is None
    assert tcgdex.normalize_damage(None) is None

    assert tcgdex.normalize_weakness_value(None) == "×2"
    assert tcgdex.normalize_weakness_value("") == "×2"
    assert tcgdex.normalize_weakness_value("x2") == "×2"
    assert tcgdex.normalize_weakness_value("20") == "+20"
    assert tcgdex.normalize_weakness_value("+30") == "+30"

    assert tcgdex.normalize_resistance_value("−30") == "-30"
    assert tcgdex.normalize_resistance_value("－20") == "-20"
    assert tcgdex.normalize_resistance_value("₋30") == "-30"
    assert tcgdex.normalize_resistance_value("") is None
    assert tcgdex.normalize_resistance_value(None) is None


def test_normalize_card_gameplay_cleans_tcgdex_quirks_and_is_idempotent():
    dirty = {
        "id": "zz1-1",
        "localId": "1",
        "category": "Pokemon",
        "name": {"en": "Pikachu", "fr": ""},
        "stage": "Basic",
        "evolveFrom": {"en": "Pichu"},
        "trainerType": "Item",
        "energyType": "Normal",
        "illustrator": "   ",
        "regulationMark": "j",
        "hp": 60,
        "types": ["Lightning", "Lightning"],
        "dexId": [384.1],
        "attacks": [
            {"cost": ["Void"], "name": {"en": "Spark", "de": ""}, "damage": 20, "effect": {"en": ""}},
            {"cost": ["Lightning"], "name": {"en": "Slam"}, "damage": "30x"},
        ],
        "weaknesses": [{"type": "Fighting", "value": "x2"}],
        "resistances": [{"type": "Colorless"}],
        "boosters": [],
    }
    clean = tcgdex.normalize_card_gameplay(dirty, "international")
    assert clean["name"] == {"en": "Pikachu"}
    assert "evolveFrom" not in clean
    assert "trainerType" not in clean and "energyType" not in clean
    assert "illustrator" not in clean
    assert clean["regulationMark"] == "J"
    assert clean["types"] == ["Lightning"]
    assert clean["dexId"] == [384]
    assert clean["attacks"] == [
        {"name": {"en": "Spark"}, "damage": "20"},
        {"cost": ["Lightning"], "name": {"en": "Slam"}, "damage": "30×"},
    ]
    assert clean["weaknesses"] == [{"type": "Fighting", "value": "×2"}]
    assert "resistances" not in clean
    assert "boosters" not in clean
    # Idempotency check.
    assert tcgdex.normalize_card_gameplay(clean, "international") == clean

    # Restored Pokémon keep evolveFrom; Basic Energy drops copyright boilerplate & bogus hp=0.
    restored = tcgdex.normalize_card_gameplay(
        {"id": "xy3-1", "category": "Pokemon", "name": {"en": "Tyrunt"}, "stage": "RESTORED", "evolveFrom": {"en": "Jaw Fossil"}},
        "international",
    )
    assert restored["evolveFrom"] == {"en": "Jaw Fossil"}

    energy = tcgdex.normalize_card_gameplay(
        {"id": "M-P-011", "category": "Energy", "energyType": "Normal", "name": {"ja": "基本炎エネルギー"},
         "hp": 0, "stage": "Basic", "retreat": 0, "types": ["Fire", "Fire"], "regulationMark": "None",
         "effect": {"ja": "&copy; 2025 Pokémon. 無断転載はお断りします。"}},
        "asia",
    )
    assert energy["types"] == ["Fire"]
    for dropped in ("hp", "stage", "retreat", "regulationMark", "effect"):
        assert dropped not in energy

    # VSTAR / VMAX / V-UNION stage-vs-name normalization (before Basic evolveFrom cleanup).
    jp_vstar = tcgdex.normalize_card_gameplay(
        {"id": "S9-015", "category": "Pokemon", "stage": "VMAX", "name": {"ja": "リザードンVSTAR"}},
        "asia",
    )
    assert jp_vstar["stage"] == "VSTAR"

    arceus_vstar = tcgdex.normalize_card_gameplay(
        {"id": "30th-c-027", "category": "Pokemon", "stage": "Basic", "name": {"en": "Arceus VSTAR"},
         "evolveFrom": {"en": "Arceus V"}},
        "international",
    )
    assert arceus_vstar["stage"] == "VSTAR"
    assert arceus_vstar["evolveFrom"] == {"en": "Arceus V"}

    cn_vmax = tcgdex.normalize_card_gameplay(
        {"id": "SI-192", "category": "Pokemon", "stage": "Basic", "name": {"zh-tw": "仙子伊布VMAX"}},
        "asia",
    )
    assert cn_vmax["stage"] == "VMAX"

    vunion = tcgdex.normalize_card_gameplay(
        {"id": "swshp-SWSH215", "category": "Pokemon", "name": {"en": "Morpeko V-UNION"}},
        "international",
    )
    assert vunion["stage"] == "V-UNION"

    # Incomplete item, attack, and ability objects missing schema-required fields are dropped cleanly.
    incomplete = tcgdex.normalize_card_gameplay(
        {
            "id": "zz1-2",
            "category": "Pokemon",
            "name": {"en": "Pikachu"},
            "item": {"name": {"en": "Light Ball"}, "effect": {"en": ""}},
            "attacks": [
                {"cost": ["Lightning"], "name": {"en": ""}, "damage": "20"},
                {"name": {"en": "Quick Attack"}, "damage": "10+"},
            ],
            "abilities": [
                {"type": "Ability", "name": {"en": "Static"}, "effect": {"en": ""}},
                {"type": "Ability", "name": {"en": "Surge"}, "effect": {"en": "Draw a card."}},
            ],
        },
        "international",
    )
    assert "item" not in incomplete
    assert incomplete["attacks"] == [{"name": {"en": "Quick Attack"}, "damage": "10+"}]
    assert incomplete["abilities"] == [{"type": "Ability", "name": {"en": "Surge"}, "effect": {"en": "Draw a card."}}]

    # CARD_FIXES: mislabeled category, stage, and suffix.
    fixed_trainer = tcgdex.normalize_card_gameplay(
        {"id": "SV7s-205", "category": "Energy", "energyType": "Special", "suffix": "SP", "name": {"th": "ไบรอาร์"}},
        "asia",
    )
    assert fixed_trainer["category"] == "Trainer"
    assert fixed_trainer["trainerType"] == "Supporter"
    assert "energyType" not in fixed_trainer and "suffix" not in fixed_trainer

    fixed_lvx = tcgdex.normalize_card_gameplay(
        {"id": "swshp-SWSH135", "category": "Pokemon", "stage": "BREAK", "name": {"en": "Zacian"}},
        "international",
    )
    assert fixed_lvx["stage"] == "LEVEL-UP"

    fixed_latios = tcgdex.normalize_card_gameplay(
        {"id": "xyp-XY65", "category": "Pokemon", "stage": "Basic", "suffix": "EX", "name": {"en": "Latios"}},
        "international",
    )
    assert "suffix" not in fixed_latios


# --- strict JSON Schema checks ----------------------------------------------------------------------------------


def test_strict_cards_schema_rejects_untyped_or_unnormalized_gameplay_fields():
    schema = read_json(ROOT / "schema" / "cards.schema.json")
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    base_card = {
        "id": "zz1-1",
        "uuid": "00000000-0000-5000-8000-000000000001",
        "oracleId": "00000000-0000-5000-8000-000000000002",
        "illustrationId": "00000000-0000-5000-8000-000000000004",
        "localId": "1",
        "category": "Pokemon",
        "name": {"en": "Pikachu"},
        "hp": 60,
        "types": ["Lightning"],
        "stage": "Basic",
        "attacks": [{"cost": ["Lightning"], "name": {"en": "Spark"}, "damage": "20"}],
        "weaknesses": [{"type": "Fighting", "value": "×2"}],
        "resistances": [{"type": "Metal", "value": "-20"}],
        "versions": [{"finishes": ["nonfoil"], "printings": {"en": {"uuid": "00000000-0000-5000-8000-000000000003"}}}],
    }
    doc = {"region": "international", "set": "zz1", "cards": [base_card]}
    assert list(validator.iter_errors(doc)) == []

    bad_cases = [
        lambda c: c["attacks"][0].__setitem__("damage", 20),                 # int damage forbidden
        lambda c: c["weaknesses"][0].__setitem__("value", "x2"),             # ASCII x2 forbidden
        lambda c: c.__setitem__("resistances", []),                          # empty list forbidden
        lambda c: c.__setitem__("regulationMark", "None"),                   # invalid regulationMark
        lambda c: c.__setitem__("unknownField", True),                       # additionalProperties: false
        lambda c: c.__setitem__("types", ["Lightning", "Lightning"]),        # uniqueItems on types
    ]
    for mutate in bad_cases:
        copy_doc = copy.deepcopy(doc)
        mutate(copy_doc["cards"][0])
        assert list(validator.iter_errors(copy_doc)), "Expected schema rejection"


def test_release_schemas_have_no_untyped_pattern_properties_and_require_rule_box():
    schemas = release_schema.schemas()
    all_oracles = schemas["AllOracles"]
    oracle_rec = all_oracles["properties"]["data"]["additionalProperties"]
    assert "patternProperties" not in oracle_rec
    assert "ruleBox" in oracle_rec["required"]
    assert "mechanics" in oracle_rec["properties"]
    assert oracle_rec["properties"]["attacks"]["items"]["$ref"] == "#/$defs/attack"

    all_cards = schemas["AllCards"]
    card_rec = all_cards["$defs"]["record"]
    assert "patternProperties" not in card_rec
    assert "ruleBox" in card_rec["required"]
    assert "mechanics" in card_rec["properties"]
    assert "multiCard" in card_rec["properties"]

    mc_validator = Draft202012Validator(all_cards["$defs"]["multiCard"], format_checker=FormatChecker())
    u1 = "00000000-0000-5000-8000-000000000001"
    u2 = "00000000-0000-5000-8000-000000000002"
    u3 = "00000000-0000-5000-8000-000000000003"
    u4 = "00000000-0000-5000-8000-000000000004"
    valid_legend = {"type": "legend", "part": 2, "totalParts": 2,
                    "parts": ["international/hgss1-111", "international/hgss1-112"], "partUuids": [u1, u2]}
    assert list(mc_validator.iter_errors(valid_legend)) == []
    # legend must not allow part=3 or 4 parts; v-union must not allow totalParts=2.
    assert list(mc_validator.iter_errors({**valid_legend, "part": 3}))
    assert list(mc_validator.iter_errors({**valid_legend, "totalParts": 4}))
    assert list(mc_validator.iter_errors({
        "type": "v-union", "part": 1, "totalParts": 2,
        "parts": ["international/swshp-SWSH139", "international/swshp-SWSH140"], "partUuids": [u1, u2],
    }))
    valid_vu = {
        "type": "v-union", "part": 4, "totalParts": 4,
        "parts": [f"international/swshp-SWSH{i}" for i in range(139, 143)], "partUuids": [u1, u2, u3, u4],
    }
    assert list(mc_validator.iter_errors(valid_vu)) == []


# --- deterministic mechanics unit tests -------------------------------------------------------------------------


def test_card_mechanics_ex_vs_ex_bw_xy_and_mega_edge_cases():
    # Lowercase Pokémon ex across SV, ME, Pocket (even when TCGdex sets suffix="EX").
    assert mechanics.card_mechanics(
        {"category": "Pokemon", "name": {"en": "Pikachu ex"}, "suffix": "EX"}, {"serie": "sv"}
    ) == {"ex"}
    assert mechanics.card_mechanics(
        {"category": "Pokemon", "name": {"ja": "メガリザードンXex"}, "suffix": "EX"}, {"serie": "M"}
    ) == {"ex", "mega"}
    assert mechanics.card_mechanics(
        {"category": "Pokemon", "name": {"en": "Mega Venusaur ex"}, "suffix": "ex"}, {"serie": "me"}
    ) == {"ex", "mega"}
    # Japanese Yanmega ex / Meganium must NOT trigger mega!
    assert mechanics.card_mechanics(
        {"category": "Pokemon", "name": {"ja": "メガヤンマex"}, "suffix": "EX"}, {"serie": "M"}
    ) == {"ex"}
    assert mechanics.card_mechanics(
        {"category": "Pokemon", "name": {"en": "Meganium"}, "stage": "Stage2"}, {"serie": "me"}
    ) == set()
    # BW/XY uppercase Pokémon-EX and M <Name>-EX.
    assert mechanics.card_mechanics(
        {"category": "Pokemon", "name": {"en": "Mewtwo-EX", "fr": "Mewtwo-ex"}, "suffix": "EX"}, {"serie": "bw"}
    ) == {"ex-bw-xy"}
    assert mechanics.card_mechanics(
        {"category": "Pokemon", "name": {"en": "M Rayquaza EX"}, "stage": "MEGA", "suffix": "EX"}, {"serie": "xy"}
    ) == {"ex-bw-xy", "mega"}
    # TAG TEAM Mega Sableye & Tyranitar-GX is GX + TAG TEAM, NOT MEGA!
    assert mechanics.card_mechanics(
        {"category": "Pokemon", "name": {"en": "Mega Sableye & Tyranitar GX"}, "suffix": "GX"}, {"serie": "sm"}
    ) == {"gx", "tag-team"}
    # Trainer Tool starting with "Mega " is NOT MEGA!
    assert mechanics.card_mechanics(
        {"category": "Trainer", "name": {"en": "Mega Rayquaza Cap"}}, {"serie": "me"}
    ) == set()
    # VSTAR takes precedence over mislabeled stage="VMAX" as defense in depth.
    assert mechanics.card_mechanics(
        {"category": "Pokemon", "name": {"ja": "リザードンVSTAR"}, "stage": "VMAX"}, {"serie": "S"}
    ) == {"vstar"}


def test_card_mechanics_unown_and_owners_pokemon_negative_cases():
    # Unown V / C / G (English and Japanese) must NOT trigger V or SP.
    assert mechanics.card_mechanics({"category": "Pokemon", "name": {"en": "Unown V"}}) == set()
    assert mechanics.card_mechanics({"category": "Pokemon", "name": {"en": "Unown C"}}) == set()
    assert mechanics.card_mechanics({"category": "Pokemon", "name": {"en": "Unown G"}}) == set()
    assert mechanics.card_mechanics({"category": "Pokemon", "name": {"ja": "アンノーンG"}}) == set()
    assert mechanics.card_mechanics({"category": "Pokemon", "name": {"ja": "クロバットG"}}) == {"sp"}
    assert mechanics.has_rule_box({"category": "Pokemon", "name": {"en": "Unown V"}}) is False

    # Owner's Pokémon: English and Japanese positive + negative cases (including Holon region & Sunny Castform).
    assert "owners-pokemon" in mechanics.card_mechanics({"category": "Pokemon", "name": {"en": "Iono's Bellibolt ex"}})
    assert "owners-pokemon" in mechanics.card_mechanics({"category": "Pokemon", "name": {"ja": "タケシのダグトリオ"}})
    assert "owners-pokemon" not in mechanics.card_mechanics({"category": "Pokemon", "name": {"en": "Holon's Magneton"}})
    assert "owners-pokemon" not in mechanics.card_mechanics({"category": "Pokemon", "name": {"ja": "ホロンのコイル"}})
    assert "owners-pokemon" not in mechanics.card_mechanics({"category": "Pokemon", "name": {"ja": "日当たりの良いキャストフォーム"}})
    assert "owners-pokemon" not in mechanics.card_mechanics({"category": "Pokemon", "name": {"ja": "シブヤのピカチュウ"}})
    assert "owners-pokemon" not in mechanics.card_mechanics({"category": "Pokemon", "name": {"ja": "いたずら好きのピチュー"}})
    assert "owners-pokemon" not in mechanics.card_mechanics({"category": "Pokemon", "name": {"ja": "ネクロズマ あかつきのつばさGX"}})
    assert "owners-pokemon" not in mechanics.card_mechanics({"category": "Pokemon", "name": {"ja": "ポワルン ゆきぐものすがた"}})

    # Gold Star does NOT set ruleBox.
    star = {"category": "Pokemon", "name": {"en": "Greninja ☆"}}
    assert mechanics.card_mechanics(star) == {"gold-star"}
    assert mechanics.has_rule_box(star) is False

    # Single-language non-English typos (e.g. Italian Zygarde-GX on XY Zygarde-EX) do not misfire.
    zygarde = {"category": "Pokemon", "name": {"en": "Zygarde EX", "it": "Zygarde-GX"}, "suffix": "EX"}
    assert mechanics.card_mechanics(zygarde, {"serie": "xy"}) == {"ex-bw-xy"}


def test_mechanics_errors_catches_invalid_references_and_multi_card_violations(tmp_path):
    c1 = card("zz1-1", name="Ho-Oh LEGEND", suffix="Legend")
    c2 = card("zz1-2", name="Ho-Oh LEGEND", suffix="Legend")
    c3 = card("zz1-3", name="Pikachu")
    c4 = card("zz1-4", name="Lugia VSTAR", stage="VMAX")
    c5 = card("zz1-5", name="Lugia LEGEND", suffix="Legend")
    whole = write_spine(tmp_path, [c1, c2, c3, c4, c5], [])
    # Put c1 and c2 on the same oracle to trigger duplicate oracle check.
    oid = whole.cards["international/zz1"]["cards"][0]["oracleId"]
    whole.cards["international/zz1"]["cards"][1]["oracleId"] = oid

    bad_cfg = {
        "asOf": "2026-12-13",
        "sources": [{"name": "test", "url": "https://example.com"}],
        "oracleMechanics": {
            "tera": ["international/zz1-1", "international/zz1-2", "international/zz1-999"],
            "bogus-mech": ["international/zz1-3"],
        },
        "multiCard": [
            {"type": "legend", "parts": ["international/zz1-1", "international/zz1-3"]},
            {"type": "v-union", "parts": ["international/zz1-1", "international/zz1-2"]},
        ],
        "incompleteMultiCard": [
            "international/zz1-4",
            "international/zz1-1",
            "international/zz1-999",
        ],
    }
    path = tmp_path / "mechanics.json"
    path.write_text(json.dumps(bad_cfg), encoding="utf-8")

    errs = mechanics.mechanics_errors(whole, path, formats_path=tmp_path / "no-formats.json")
    joined = "\n".join(errs)
    assert "unknown mechanic 'bogus-mech'" in joined
    assert "names missing card international/zz1-999" in joined
    assert "for the same oracle" in joined
    assert "name ends in VSTAR but stage is 'VMAX'" in joined
    assert "does not carry mechanic 'legend'" in joined
    assert "has 2 parts, expected 4" in joined
    assert "repeats card international/zz1-1" in joined
    assert "incompleteMultiCard entry international/zz1-4 does not carry 'legend' or 'v-union'" in joined
    assert "incompleteMultiCard lists international/zz1-1 which is already in multiCard" in joined
    assert "international/zz1-5 carries legend/v-union but is in neither multiCard nor incompleteMultiCard" in joined


# --- committed dataset regression tests -------------------------------------------------------------------------


@pytest.fixture(scope="module")
def committed_spine():
    return uuids.Spine.load()


@pytest.fixture(scope="module")
def committed_mechanics(committed_spine):
    by_mech = mechanics.oracle_mechanics(committed_spine)
    by_multi = mechanics.card_multi_cards(committed_spine)
    by_leg = legality.oracle_legalities(committed_spine, mechanics_by_oracle=by_mech)
    key_to_card = {
        f"{body['region']}/{c['id']}": c
        for body in committed_spine.cards.values()
        for c in body["cards"]
    }
    return by_mech, by_multi, by_leg, key_to_card


def test_committed_mechanics_have_zero_errors(committed_spine):
    assert mechanics.mechanics_errors(committed_spine) == []


def test_committed_curated_and_deterministic_mechanics_spot_checks(committed_mechanics):
    by_mech, by_multi, by_leg, key_to_card = committed_mechanics

    def mechs_of(ck: str) -> tuple[list[str], bool]:
        return by_mech[key_to_card[ck]["oracleId"]]

    # Rule-box & non-rule-box spot checks across eras and Asia-only cards.
    assert mechs_of("international/dp6-79") == ([], False)                           # Unown V
    assert mechs_of("international/xyp-XY65") == ([], False)                         # Plain Latios (fixed)
    assert by_leg[key_to_card["international/xyp-XY65"]["oracleId"]]["glc"] == "legal"
    assert mechs_of("international/swshp-SWSH135") == (["lv-x"], True)               # Zacian LV.X (fixed)
    assert by_leg[key_to_card["international/swshp-SWSH135"]["oracleId"]]["glc"] == "not_legal"
    assert mechs_of("international/swshp-SWSH144") == (["gold-star"], False)         # Greninja ☆
    assert by_leg[key_to_card["international/swshp-SWSH144"]["oracleId"]]["glc"] == "legal"
    assert mechs_of("international/sm12-186") == (["tag-team"], False)               # Bellelba & Brycen-Man (Supporter)
    assert by_leg[key_to_card["international/sm12-186"]["oracleId"]]["glc"] == "legal"
    assert mechs_of("international/smp-SM246") == (["tag-team"], False)              # Sabrina & Brycen (Supporter)
    assert mechs_of("asia/S-P-142") == (["tag-team"], False)                         # JP Sabrina & Brycen (Supporter)
    assert mechs_of("asia/M6a-149") == (["sp"], False)                               # JP Crobat G (SP)
    assert mechs_of("asia/S9-015") == (["vstar"], True)                              # JP Charizard VSTAR (stage fixed)
    assert key_to_card["asia/S9-015"]["stage"] == "VSTAR"
    assert mechs_of("asia/S12-080") == (["vstar"], True)                             # JP Lugia VSTAR (stage fixed)
    assert key_to_card["international/30th-c-027"]["stage"] == "VSTAR"               # 30th Arceus VSTAR (stage fixed)
    assert "owners-pokemon" not in mechs_of("asia/PCG6-015")[0]                      # Sunny Castform (NOT Owner's)
    assert "owners-pokemon" not in mechs_of("international/ex11-21")[0]              # Holon's Magneton (NOT Owner's)
    assert "owners-pokemon" not in mechs_of("asia/PCG6-031")[0]                      # JP Holon's Magneton (NOT Owner's)
    assert key_to_card["international/sv01-257"]["types"] == ["Lightning"]           # Basic Energy retains types
    assert mechs_of("international/sm9-33") == (["gx", "tag-team"], True)            # Pikachu & Zekrom-GX
    assert mechs_of("international/cel25cc-CC013") == (["ex"], True)                 # Mew ex (lowercase ex)
    assert mechs_of("asia/SV-P-134") == (["ex-bw-xy"], True)                         # Dragonite-EX (uppercase EX)
    assert mechs_of("international/30th-c-004") == (["ex-bw-xy", "team-plasma"], True)
    assert mechs_of("international/bw7-137") == (["ace-spec"], False)                # Computer Search (BW ACE SPEC)
    assert mechs_of("international/sv05-157") == (["ace-spec"], False)               # Prime Catcher (SV ACE SPEC)
    assert mechs_of("international/sv03-125") == (["ex", "tera"], True)              # Charizard ex (Tera)
    assert mechs_of("asia/SV3-125") == (["ex", "tera"], True)                        # Asia unlinked Charizard ex (Tera)
    assert mechs_of("asia/SV8-031") == (["future"], False)                           # Asia Iron Bundle (Future)
    assert mechs_of("asia/S5I-036") == (["single-strike", "v"], True)                # Asia Single Strike Urshifu V
    assert mechs_of("asia/S8b-094") == (["rapid-strike", "v"], True)                 # Asia Rapid Strike Urshifu V
    assert mechs_of("asia/S6K-024") == (["rapid-strike", "v"], True)                 # Asia Zeraora V (Rapid Strike)
    assert mechs_of("international/swshp-SWSH136") == (["delta-species"], False)     # Mimikyu δ
    assert mechs_of("international/swshp-SWSH132") == (["prime"], False)             # Dragapult Prime
    assert mechs_of("international/hgssp-HGSS07") == (["prime"], False)              # Feraligatr Prime
    assert mechs_of("international/xy5-26") == (["ancient-trait"], False)            # Torchic (Ω Barrage)
    assert mechs_of("international/xy3-61") == (["restored"], False)                 # Tyrunt (Restored)
    assert "ultra-beast" in mechs_of("international/sm4-57")[0]                      # Buzzwole-GX
    assert "ultra-beast" in mechs_of("asia/SM4S-030")[0]                             # Asia Buzzwole-GX
    assert "ultra-beast" not in mechs_of("international/sm3-63")[0]                  # Plain Necrozma-GX (NOT UB)
    assert "ultra-beast" in mechs_of("international/sm5-63")[0]                      # Dawn Wings Necrozma-GX

    # Multi-card groups: 11 LEGEND pairs (22 cards) + 8 V-UNION sets (32 cards) = 54 linked cards.
    assert len(by_multi) == 54
    ho_oh_top = by_multi["international/hgss1-111"]
    assert ho_oh_top == {
        "type": "legend",
        "part": 1,
        "totalParts": 2,
        "parts": ["international/hgss1-111", "international/hgss1-112"],
        "partUuids": [key_to_card["international/hgss1-111"]["uuid"], key_to_card["international/hgss1-112"]["uuid"]],
    }
    pika_vu = by_multi["international/swshp-SWSH142"]
    assert pika_vu["type"] == "v-union" and pika_vu["part"] == 4 and pika_vu["totalParts"] == 4
    assert len(pika_vu["parts"]) == 4 and len(pika_vu["partUuids"]) == 4
    # Partial Asian single-card V-UNION entries get v-union mechanic without fabricated partner links.
    assert mechs_of("asia/S8a-025") == (["v-union"], True)
    assert "asia/S8a-025" not in by_multi


def test_release_records_emit_rule_box_mechanics_and_multi_card(tmp_path):
    ex_card = card("zz1-1", name="Pikachu ex", suffix="ex")
    plain_card = card("zz1-2", name="Pikachu")
    whole = write_spine(tmp_path, [ex_card, plain_card], [])
    by_mech = mechanics.oracle_mechanics(whole, {"oracleMechanics": {}, "multiCard": []})
    by_leg = legality.oracle_legalities(whole, mechanics_by_oracle=by_mech)
    oracles = spine.all_oracles(whole, by_leg, mechanics_by_oracle=by_mech)
    cards, _ = spine.all_cards_and_printings(whole, by_leg, mechanics_by_oracle=by_mech, multi_cards_by_card={})

    ex_rec = cards["international/zz1-1"]
    assert ex_rec["ruleBox"] is True and ex_rec["mechanics"] == ["ex"]
    assert oracles[ex_rec["oracleId"]]["ruleBox"] is True
    assert oracles[ex_rec["oracleId"]]["mechanics"] == ["ex"]

    plain_rec = cards["international/zz1-2"]
    assert plain_rec["ruleBox"] is False and "mechanics" not in plain_rec
    assert oracles[plain_rec["oracleId"]]["ruleBox"] is False
    assert "mechanics" not in oracles[plain_rec["oracleId"]]
