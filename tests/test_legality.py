"""Oracle-level format legality, tournamentLegal printing flags, and AllOracles regression tests."""
from __future__ import annotations

import copy
import json

import pytest

import legality
import spine
import uuids
from conftest import card, write_spine
from pkmjson import printings


def _minimal_formats() -> dict:
    return {
        "asOf": "2026-09-25",
        "sources": [{"name": "test", "url": "https://example.com"}],
        "nonTournamentLegal": {
            "oversized": True,
            "setTypes": ["memorabilia"],
            "sets": [],
            "cards": [],
            "rarities": ["Classic Collection"],
            "promoCategories": ["player-name"],
            "promoTypes": ["japanese-back", "metal"],
        },
        "aceSpecCards": [],
        "formats": {
            "standard": {"game": "tcg", "region": "international", "markets": ["international"],
                         "series": ["zz"], "regulationMarks": ["H", "I", "J"], "banned": []},
            "expanded": {"game": "tcg", "region": "international", "markets": ["international"],
                         "series": ["zz"], "banned": []},
            "glc": {"game": "tcg", "region": "international", "markets": ["international"],
                    "series": ["zz"], "excludeRuleBox": True, "excludeAceSpec": True, "banned": []},
            "standardJp": {"game": "tcg", "region": "asia", "markets": ["jp"],
                           "series": ["ZZ"], "regulationMarks": ["H", "I", "J"], "banned": []},
            "extraJp": {"game": "tcg", "region": "asia", "markets": ["jp"],
                        "series": ["ZZ"], "banned": []},
            "pocket": {"game": "pocket", "region": "international", "markets": ["global"],
                       "series": ["tcgp"], "banned": []},
        },
    }


def test_is_tournament_legal_flags_non_legal_printings():
    rules = _minimal_formats()
    rules["nonTournamentLegal"]["sets"] = ["international/mfb"]
    rules["nonTournamentLegal"]["cards"] = ["international/xy12-112"]
    normal_set = {"region": "international", "set": "sv08", "setType": "expansion"}
    plain_card = {"id": "sv08-001", "rarity": "Common"}
    plain_print = {"id": "sv08-001~en", "language": "en", "versionKey": ""}

    assert legality.is_tournament_legal(plain_card, normal_set, plain_print, rules) is True
    assert legality.is_tournament_legal(plain_card, normal_set, {**plain_print, "oversized": True}, rules) is False
    assert legality.is_tournament_legal(
        plain_card, normal_set,
        {**plain_print, "promoTypes": [{"name": "jason-klaczynski", "category": "player-name"}]}, rules,
    ) is False
    assert legality.is_tournament_legal(
        plain_card, normal_set,
        {**plain_print, "promoTypes": [{"name": "metal", "category": "card-stock"}]}, rules,
    ) is False
    assert legality.is_tournament_legal(
        plain_card, normal_set,
        {**plain_print, "promoTypes": [{"name": "japanese-back", "category": "error"}]}, rules,
    ) is False
    assert legality.is_tournament_legal(
        plain_card, normal_set,
        {**plain_print, "promoTypes": [{"name": "worlds-2024", "category": "championship"}]}, rules,
    ) is True
    assert legality.is_tournament_legal(
        {"id": "M6a-137", "rarity": "Classic Collection"}, normal_set, plain_print, rules,
    ) is False
    assert legality.is_tournament_legal(
        plain_card, {"region": "international", "set": "mfb", "setType": "starter_deck"}, plain_print, rules,
    ) is False
    assert legality.is_tournament_legal(
        plain_card, {"region": "international", "set": "jumbo", "setType": "memorabilia"}, plain_print, rules,
    ) is False
    assert legality.is_tournament_legal(
        {"id": "xy12-112", "rarity": "Secret Rare"}, {"region": "international", "set": "xy12", "setType": "expansion"},
        plain_print, rules,
    ) is False


def test_has_rule_box_detects_all_glc_excluded_mechanics():
    assert legality.has_rule_box({"category": "Pokemon", "name": {"en": "Pikachu"}, "stage": "Basic"}) is False
    assert legality.has_rule_box({"category": "Pokemon", "name": {"en": "Pikachu ex"}, "suffix": "ex"}) is True
    assert legality.has_rule_box({"category": "Pokemon", "name": {"en": "Charizard GX"}, "stage": "Stage2"}) is True
    assert legality.has_rule_box({"category": "Pokemon", "name": {"en": "Greninja BREAK"}, "stage": "BREAK"}) is True
    assert legality.has_rule_box({"category": "Pokemon", "name": {"en": "Radiant Greninja"}, "rarity": "Radiant Rare"}) is True
    assert legality.has_rule_box({"category": "Trainer", "name": {"en": "Cyrus ◇"}, "rarity": "Rare"}) is True
    assert legality.has_rule_box({"category": "Energy", "name": {"en": "Super Boost Energy ◇"}, "rarity": "Rare"}) is True
    assert legality.has_rule_box({"category": "Energy", "name": {"en": "Prism Energy"}, "rarity": "Uncommon"}) is False
    assert legality.has_rule_box({"category": "Energy", "name": {"en": "V Guard Energy"}, "rarity": "Uncommon"}) is False


def test_format_errors_catches_missing_refs_and_duplicate_banned_oracles(tmp_path):
    whole = write_spine(tmp_path, [card("zz1-1"), card("zz1-2")], [])
    # Force both cards onto the same oracle to test duplicate ban detection.
    oid = whole.cards["international/zz1"]["cards"][0]["oracleId"]
    whole.cards["international/zz1"]["cards"][1]["oracleId"] = oid

    bad = _minimal_formats()
    bad["nonTournamentLegal"]["sets"] = ["international/missing"]
    bad["nonTournamentLegal"]["cards"] = ["international/zz1-999"]
    bad["aceSpecCards"] = ["international/zz1-998"]
    bad["formats"]["standard"]["series"] = ["nope"]
    bad["formats"]["standard"]["evergreenCards"] = ["international/zz1-997"]
    bad["formats"]["expanded"]["sets"] = ["international/missing2"]
    bad["formats"]["expanded"]["banned"] = ["international/zz1-1", "international/zz1-2"]
    bad["formats"]["standardJp"]["series"] = []
    bad["formats"]["extraJp"]["series"] = []
    bad["formats"]["pocket"]["series"] = []
    path = tmp_path / "formats.json"
    path.write_text(json.dumps(bad), encoding="utf-8")

    errs = legality.format_errors(whole, path)
    joined = "\n".join(errs)
    assert "nonTournamentLegal.sets names missing set international/missing" in joined
    assert "nonTournamentLegal.cards names missing card international/zz1-999" in joined
    assert "aceSpecCards names missing card international/zz1-998" in joined
    assert "formats.standard.series names missing series international/nope" in joined
    assert "formats.standard.evergreenCards names missing card international/zz1-997" in joined
    assert "formats.expanded.sets names missing set international/missing2" in joined
    assert "for the same oracle" in joined


def test_all_oracles_merges_localized_text_and_picks_newest_tournament_legal_canonical(tmp_path):
    old = card("zz1-1")
    old["category"] = "Trainer"
    old["name"] = {"en": "Old Switch", "fr": "Transfert"}
    old["effect"] = {"en": "Old wording", "fr": "Texte FR"}
    new = card("zz1-2")
    new["category"] = "Trainer"
    new["name"] = {"en": "Switch", "de": "Tausch"}
    new["effect"] = {"en": "New wording", "de": "Text DE"}
    non_legal = card("zz1-3")
    non_legal["category"] = "Trainer"
    non_legal["name"] = {"en": "Promo Switch"}
    non_legal["effect"] = {"en": "Non-legal wording"}
    non_legal["versions"][0]["oversized"] = True
    non_legal["versions"][0]["key"] = "|oversized"

    whole = write_spine(tmp_path, [old, new, non_legal], [])
    oid = whole.cards["international/zz1"]["cards"][0]["oracleId"]
    for c in whole.cards["international/zz1"]["cards"]:
        c["oracleId"] = oid
    rules = _minimal_formats()
    # Give zz1-2 a higher card key (same set/date) so it wins over zz1-1, while oversized zz1-3 loses.
    by_leg = legality.oracle_legalities(whole, rules)
    oracles = spine.all_oracles(whole, by_leg, rules)
    rec = oracles[oid]
    assert rec["oracleId"] == oid
    assert rec["canonicalCard"] == "international/zz1-2"
    assert rec["cards"] == ["international/zz1-1", "international/zz1-2", "international/zz1-3"]
    # New tournament-legal English wins over both older English and non-legal English; all languages merged.
    assert rec["name"] == {"en": "Switch", "fr": "Transfert", "de": "Tausch"}
    assert rec["effect"] == {"en": "New wording", "fr": "Texte FR", "de": "Text DE"}


@pytest.fixture(scope="module")
def committed_spine():
    return uuids.Spine.load()


@pytest.fixture(scope="module")
def committed_legality(committed_spine):
    rules = legality.load_formats()
    by_oracle = legality.oracle_legalities(committed_spine, rules)
    key_to_card = {
        f"{body['region']}/{c['id']}": (committed_spine.sets[skey], c)
        for skey, body in committed_spine.cards.items()
        for c in body["cards"]
    }
    return rules, by_oracle, key_to_card


def test_committed_formats_have_zero_errors(committed_spine):
    assert legality.format_errors(committed_spine) == []


def test_committed_classic_reprints_and_basic_energies(committed_legality):
    _, by_oracle, key_to_card = committed_legality

    # Classic staples reprinted in H/I/J are Standard- and Expanded-legal across every reprint.
    for key in ("international/base1-95", "international/bw5-102", "international/sve-001", "international/sve-008"):
        leg = by_oracle[key_to_card[key][1]["oracleId"]]
        assert leg == {
            "standard": "legal", "expanded": "legal", "glc": "legal", "standardJp": "legal", "extraJp": "legal",
        }, f"{key}: {leg}"

    # Basic Fairy Energy is NOT Standard-legal, but IS Expanded / GLC / ExtraJp legal.
    fairy = by_oracle[key_to_card["international/xy1-140"][1]["oracleId"]]
    assert fairy == {
        "standard": "not_legal", "expanded": "legal", "glc": "legal", "standardJp": "not_legal", "extraJp": "legal",
    }

    # Lowercase 'j' regulationMark typo on mep-051 still counts as J (Standard-legal).
    assert by_oracle[key_to_card["international/mep-051"][1]["oracleId"]]["standard"] == "legal"


def test_committed_banned_cards_and_glc_exclusions(committed_legality):
    _, by_oracle, key_to_card = committed_legality

    # Expanded + ExtraJp bans apply across alternate arts and Japanese counterparts.
    for key in ("international/bw3-67", "international/bw5-110", "international/bw5-62",
                "international/sm12-83", "asia/SM11a-023", "international/swsh7-83", "asia/SI-221"):
        leg = by_oracle[key_to_card[key][1]["oracleId"]]
        assert leg["expanded"] == "banned" and leg["extraJp"] == "banned", f"{key}: {leg}"

    # GLC banlist (independent of Expanded: Archeops/Sableye legal in GLC; DCE/Duskull/Raikou banned in GLC).
    assert by_oracle[key_to_card["international/bw3-67"][1]["oracleId"]]["glc"] == "legal"
    assert by_oracle[key_to_card["international/bw5-62"][1]["oracleId"]]["glc"] == "legal"
    for key in ("international/base1-96", "international/sm12-83", "international/swsh4-50", "international/xy4-93"):
        assert by_oracle[key_to_card[key][1]["oracleId"]]["glc"] == "banned"

    # GLC Rule Box & ACE SPEC exclusions (including BW ACE SPEC and missing-suffix GX cards).
    for key in ("international/swsh7-83", "international/sm11-237", "international/swsh10.5-004",
                "international/sm5-58", "international/sm5-120", "international/sm5-136",
                "international/xy8-12", "international/bw7-137", "international/sv05-157"):
        leg = by_oracle[key_to_card[key][1]["oracleId"]]
        assert leg["expanded"] == "legal" or leg["expanded"] == "banned"
        assert leg["glc"] == "not_legal", f"{key}: {leg}"


def test_committed_non_tournament_legal_printings_and_classic_collections(committed_legality):
    rules, by_oracle, key_to_card = committed_legality

    def all_tl(key: str) -> list[bool]:
        set_entry, c = key_to_card[key]
        return [legality.is_tournament_legal(c, set_entry, p, rules) for p in printings(c)]

    # Non-tournament-legal sets & Classic Collection reprints never qualify an oracle for Standard/Expanded.
    for key in ("international/cel25cc-CC002", "international/30th-c-001", "asia/M6a-137",
                "international/mfb-34", "international/miscp-001", "asia/miscp-001",
                "international/mep-Museum", "international/svp-500",
                "international/xy12-112", "asia/PMCG6-074", "international/basep-24", "asia/PMCG6-075"):
        assert all_tl(key) and not any(all_tl(key)), f"{key} should have no tournament-legal printings"

    # Base Set Charizard + Classic Collection prints are not_legal in all modern formats.
    assert by_oracle[key_to_card["international/base1-4"][1]["oracleId"]] == {
        "standard": "not_legal", "expanded": "not_legal", "glc": "not_legal",
        "standardJp": "not_legal", "extraJp": "not_legal",
    }
    # Oversized-only promos and Imakuni?'s Doduo are not_legal in all formats.
    for key in ("international/mep-Museum", "international/svp-500", "international/xy12-112"):
        assert all(v == "not_legal" for v in by_oracle[key_to_card[key][1]["oracleId"]].values())

    # World Championships decks (player-name) and metal / japanese-back prints are tournamentLegal=False,
    # while regular prints of the same cards remain tournamentLegal=True.
    se, c = key_to_card["international/sv03.5-205"]
    by_id = {p["id"]: legality.is_tournament_legal(c, se, p, rules) for p in printings(c)}
    assert by_id["sv03.5-205~en"] is True
    assert by_id["sv03.5-205~en~gold-foil+metal"] is False

    # Check a card with a player-name Worlds deck printing.
    found_worlds_false = False
    for set_entry, card_obj in key_to_card.values():
        for p in printings(card_obj):
            if any(pt.get("category") == "player-name" for pt in p.get("promoTypes") or ()):
                assert legality.is_tournament_legal(card_obj, set_entry, p, rules) is False
                found_worlds_false = True
                break
        if found_worlds_false:
            break
    assert found_worlds_false

    # Positive tournamentLegal checks: gold-border Meowth, Generations Imakuni?, Yokohama WCS23 Pikachu ex, Worlds promo.
    assert any(all_tl("international/base2-56"))
    assert all(all_tl("international/g1-63"))
    assert all(all_tl("asia/WCS23-001"))
    assert all(all_tl("international/svp-150"))


def test_committed_asian_and_pocket_legality_invariants(committed_legality):
    _, by_oracle, key_to_card = committed_legality

    # Asian H-mark card SV8-001 is Standard & Expanded & StandardJp & ExtraJp legal (never standard=True, expanded=False).
    sv8 = by_oracle[key_to_card["asia/SV8-001"][1]["oracleId"]]
    assert sv8 == {
        "standard": "legal", "expanded": "legal", "glc": "legal", "standardJp": "legal", "extraJp": "legal",
    }
    # Upstream TCGdex typo S7D-087 ('I' mark in 2021 S7D) is not standardJp-legal.
    assert by_oracle[key_to_card["asia/S7D-087"][1]["oracleId"]]["standardJp"] == "not_legal"

    # Zero paper TCG oracles report standard=legal with expanded=not_legal (or standardJp=legal with extraJp=not_legal).
    for leg in by_oracle.values():
        if "pocket" in leg:
            assert leg == {"pocket": "legal"}
        else:
            assert not (leg["standard"] == "legal" and leg["expanded"] == "not_legal")
            assert not (leg["standardJp"] == "legal" and leg["extraJp"] == "not_legal")

    # Pocket cards carry only {"pocket": "legal"} and no paper TCG format keys.
    assert by_oracle[key_to_card["international/A1-001"][1]["oracleId"]] == {"pocket": "legal"}


def test_committed_all_oracles_canonical_switch_and_pocket(committed_spine, committed_legality):
    rules, by_oracle, key_to_card = committed_legality
    oracles = spine.all_oracles(committed_spine, by_oracle, rules)
    assert len(oracles) == len(by_oracle)

    switch_oid = key_to_card["international/base1-95"][1]["oracleId"]
    switch = oracles[switch_oid]
    assert switch["game"] == "tcg" and switch["category"] == "Trainer"
    assert switch["name"]["en"] == "Switch" and "ja" in switch["name"] and "fr" in switch["name"]
    assert "international/base1-95" in switch["cards"]
    assert switch["canonicalCard"] != "international/base1-95"
    assert switch["legalities"]["standard"] == "legal"

    pocket_oid = key_to_card["international/A1-001"][1]["oracleId"]
    pocket = oracles[pocket_oid]
    assert pocket["game"] == "pocket" and pocket["legalities"] == {"pocket": "legal"}
    assert "international/A1-001" in pocket["cards"]


def test_committed_standard_jp_missing_reg_mark_fallback(committed_legality):
    _, by_oracle, key_to_card = committed_legality

    # JP M-P / SVLS cards missing upstream regulationMark inherit their sibling's H/I/J mark for standardJp.
    for key in ("asia/M-P-101", "asia/SVLS-014"):
        assert by_oracle[key_to_card[key][1]["oracleId"]]["standardJp"] == "legal", key

    # An explicit G-mark JP card with no H/I/J print stays not_legal in standardJp.
    assert by_oracle[key_to_card["asia/SV1S-001"][1]["oracleId"]]["standardJp"] == "not_legal"


def test_committed_all_oracles_sibling_field_fallback(committed_spine, committed_legality):
    rules, by_oracle, key_to_card = committed_legality
    oracles = spine.all_oracles(committed_spine, by_oracle, rules)

    # Incomplete newest canonical print falls back to sibling for valid text/type fields.
    lantern = oracles[key_to_card["international/me06-126"][1]["oracleId"]]
    assert lantern["canonicalCard"] == "international/me06-126"
    assert lantern.get("effect")

    nitro = oracles[key_to_card["international/me06-134"][1]["oracleId"]]
    assert nitro["canonicalCard"] == "international/me06-134"
    assert nitro.get("energyType") == "Special"
    assert nitro.get("effect")

    scroll = oracles[key_to_card["international/swsh7-158"][1]["oracleId"]]
    assert scroll["canonicalCard"] == "international/swsh7-158"
    assert scroll.get("attacks")

    # Category/stage guards prevent inheriting upstream junk from siblings.
    water = oracles[key_to_card["international/mee-011"][1]["oracleId"]]
    assert "effect" not in water
    ogres_mask = oracles[key_to_card["international/sv08.5-118"][1]["oracleId"]]
    assert "energyType" not in ogres_mask
    hitmonchan = oracles[key_to_card["international/bog-9"][1]["oracleId"]]
    assert "evolveFrom" not in hitmonchan


def test_format_errors_catches_unknown_ntl_vocabulary(tmp_path, committed_spine):
    bad = copy.deepcopy(legality.load_formats())
    bad["nonTournamentLegal"]["promoCategories"].append("player-names-typo")
    bad["nonTournamentLegal"]["promoTypes"].append("unknown-promo-type")
    bad["nonTournamentLegal"]["rarities"].append("Nonexistent Rarity")
    bad["nonTournamentLegal"]["setTypes"].append("nonexistent_set_type")
    path = tmp_path / "formats.json"
    path.write_text(json.dumps(bad), encoding="utf-8")
    errors = legality.format_errors(committed_spine, path)
    joined = "\n".join(errors)
    assert "player-names-typo" in joined
    assert "unknown-promo-type" in joined
    assert "Nonexistent Rarity" in joined
    assert "nonexistent_set_type" in joined


def test_legality_does_not_mutate_rules(committed_spine):
    rules = legality.load_formats()
    before = copy.deepcopy(rules)
    legality.oracle_legalities(committed_spine, rules)
    assert rules == before
