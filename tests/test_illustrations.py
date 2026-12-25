"""Artwork grouping (`illustrationId`), duplicate variant collision handling, promo hygiene, finishes=null tracking,
and marketplace ID scoping tests (Issue #30)."""
from __future__ import annotations

import collections
import copy
import json

from jsonschema import Draft202012Validator, FormatChecker

import illustrations
import import_tcgdex
import spine as spine_mod
import tcgdex
import uuids
import uuids_file
from conftest import card, write_spine
from pkmjson import MAPPINGS, ROOT, read_json

# --- deterministic artwork grouping (`tools/illustrations.py`) --------------------------------------------------


def _mk_card(cid: str, oracle_id: str, *, local_id: str | None = None, illustrator: str | None = "Mitsuhiro Arita",
             rarity: str | None = "Common", category: str = "Pokemon") -> dict:
    out: dict = {
        "id": cid,
        "oracleId": oracle_id,
        "localId": local_id or cid.split("-", 1)[1],
        "category": category,
        "name": {"en": "Pikachu"},
    }
    if illustrator is not None:
        out["illustrator"] = illustrator
    if rarity is not None:
        out["rarity"] = rarity
    return out


def _mk_set(region: str, set_id: str, *, set_type: str = "expansion", official: int | None = 100,
            game: str = "tcg") -> dict:
    entry: dict = {"region": region, "set": set_id, "game": game, "setType": set_type}
    if official is not None:
        entry["tcgdex"] = {"cardCount": {"official": official}}
    return entry


def test_normalize_illustrator_folds_case_and_whitespace():
    assert illustrations.normalize_illustrator("  5ban   Graphics ") == "5ban graphics"
    assert illustrations.normalize_illustrator("AKIRA\u3000EGAWA") == "akira egawa"
    assert illustrations.normalize_illustrator("   ") is None
    assert illustrations.normalize_illustrator(None) is None


def test_illustration_keys_group_same_art_across_sets_and_isolate_uncredited_cards():
    o1 = "00000000-0000-5000-8000-000000000001"
    cards = {
        "international/sv03": {
            "region": "international", "set": "sv03",
            "cards": [
                _mk_card("sv03-125", o1, illustrator="5ban Graphics", rarity="Double rare"),
                _mk_card("sv03-215", o1, illustrator="5ban Graphics", rarity="Ultra Rare"),
                _mk_card("sv03-228", o1, illustrator="5ban Graphics", rarity="Hyper rare"),
                _mk_card("sv03-223", o1, illustrator="AKIRA EGAWA", rarity="Special illustration rare"),
            ],
        },
        "asia/SV3": {
            "region": "asia", "set": "SV3",
            "cards": [
                _mk_card("SV3-066", o1, illustrator="5ban  graphics", rarity="Double rare"),
                _mk_card("SV3-099", o1, illustrator=None, rarity="Common"),
                _mk_card("SV3-100", o1, illustrator=None, rarity="Common"),
            ],
        },
    }
    sets = {
        "international/sv03": _mk_set("international", "sv03", official=197),
        "asia/SV3": _mk_set("asia", "SV3", official=108),
    }
    keys = illustrations.illustration_keys(cards, sets, overrides=illustrations.EMPTY_OVERRIDES, mech_cfg={})
    # Cross-region standard double rare shares the same art key despite whitespace/case differences.
    assert keys["international", "sv03-125"] == keys["asia", "SV3-066"]
    assert keys["international", "sv03-125"].startswith("art:")
    # Different art-style tiers stay distinct even for the same illustrator & oracle.
    assert len({
        keys["international", "sv03-125"],
        keys["international", "sv03-215"],
        keys["international", "sv03-228"],
        keys["international", "sv03-223"],
    }) == 4
    # Uncredited cards never falsely merge.
    assert keys["asia", "SV3-099"] == "card:asia/SV3-099"
    assert keys["asia", "SV3-100"] == "card:asia/SV3-100"


def test_illustration_keys_handle_tg_gg_asian_hr_rgb_and_multicard_parts():
    o_tg = "00000000-0000-5000-8000-000000000010"
    o_hr = "00000000-0000-5000-8000-000000000011"
    o_rgb = "00000000-0000-5000-8000-000000000012"
    o_leg = "00000000-0000-5000-8000-000000000013"
    cards = {
        "international/swsh9tg": {
            "region": "international", "set": "swsh9tg",
            "cards": [
                _mk_card("swsh9tg-TG01", o_tg, illustrator="Taira Akitsu", rarity="Rare"),
                _mk_card("swsh9tg-TG15", o_tg, illustrator="Taira Akitsu", rarity="Holo Rare V"),
            ],
        },
        "asia/S8b": {
            "region": "asia", "set": "S8b",
            "cards": [
                _mk_card("S8b-184", o_tg, illustrator="Taira Akitsu", rarity="Character Rare"),
                _mk_card("S8b-220", o_tg, illustrator="Taira Akitsu", rarity="Character Super Rare"),
            ],
        },
        "international/swsh11": {
            "region": "international", "set": "swsh11",
            "cards": [
                _mk_card("swsh11-197", o_hr, illustrator="5ban Graphics", rarity="Secret Rare"),
            ],
        },
        "asia/S11": {
            "region": "asia", "set": "S11",
            "cards": [
                _mk_card("S11-117", o_hr, illustrator="5ban Graphics", rarity="Holo Rare"),
            ],
        },
        "international/30th": {
            "region": "international", "set": "30th",
            "cards": [
                _mk_card("30th-B", o_rgb, illustrator="YOSHIROTTEN", rarity="RGB Rare"),
                _mk_card("30th-G", o_rgb, illustrator="YOSHIROTTEN", rarity="RGB Rare"),
            ],
        },
        "asia/M6a": {
            "region": "asia", "set": "M6a",
            "cards": [
                _mk_card("M6a-B", o_rgb, illustrator="YOSHIROTTEN", rarity="RGB Rare"),
                _mk_card("M6a-G", o_rgb, illustrator="YOSHIROTTEN", rarity="RGB Rare"),
            ],
        },
        "international/hgss1": {
            "region": "international", "set": "hgss1",
            "cards": [
                _mk_card("hgss1-111", o_leg, illustrator="Shinji Higuchi", rarity="LEGEND"),
                _mk_card("hgss1-112", o_leg, illustrator="Shinji Higuchi", rarity="LEGEND"),
            ],
        },
    }
    sets = {
        "international/swsh9tg": _mk_set("international", "swsh9tg", set_type="subset", official=30),
        "asia/S8b": _mk_set("asia", "S8b", official=184),
        "international/swsh11": _mk_set("international", "swsh11", official=196),
        "asia/S11": _mk_set("asia", "S11", official=100),
        "international/30th": _mk_set("international", "30th", official=100),
        "asia/M6a": _mk_set("asia", "M6a", official=100),
        "international/hgss1": _mk_set("international", "hgss1", official=123),
    }
    mech_cfg = {"multiCard": [{"type": "legend", "parts": ["international/hgss1-111", "international/hgss1-112"]}]}
    keys = illustrations.illustration_keys(cards, sets, overrides=illustrations.EMPTY_OVERRIDES, mech_cfg=mech_cfg)
    assert keys["international", "swsh9tg-TG01"] == keys["asia", "S8b-184"]
    assert keys["international", "swsh9tg-TG15"] == keys["asia", "S8b-220"]
    assert keys["international", "swsh9tg-TG01"] != keys["international", "swsh9tg-TG15"]
    # Asian secret-numbered Holo Rare aligns with international Secret Rare.
    assert keys["asia", "S11-117"] == keys["international", "swsh11-197"]
    # RGB Rare aligns per letter across regions and stays distinct across letters.
    assert keys["international", "30th-B"] == keys["asia", "M6a-B"]
    assert keys["international", "30th-G"] == keys["asia", "M6a-G"]
    assert keys["international", "30th-B"] != keys["international", "30th-G"]
    # LEGEND top and bottom halves stay distinct.
    assert keys["international", "hgss1-111"] != keys["international", "hgss1-112"]


def test_illustration_keys_disambiguate_within_set_except_trainer_kits_and_honor_overrides(tmp_path):
    o1 = "00000000-0000-5000-8000-000000000020"
    cards = {
        "international/exp1": {
            "region": "international", "set": "exp1",
            "cards": [
                _mk_card("exp1-10", o1, illustrator="5ban Graphics", rarity="Ultra Rare"),
                _mk_card("exp1-150", o1, illustrator="5ban Graphics", rarity="Ultra Rare"),
            ],
        },
        "international/tk1": {
            "region": "international", "set": "tk1",
            "cards": [
                _mk_card("tk1-1", o1, illustrator="Ken Sugimori", rarity="Common"),
                _mk_card("tk1-14", o1, illustrator="Ken Sugimori", rarity="Common"),
            ],
        },
        "international/svp": {
            "region": "international", "set": "svp",
            "cards": [
                _mk_card("svp-001", o1, illustrator="Ken Sugimori", rarity="Promo"),
                _mk_card("svp-002", o1, illustrator="Ken Sugimori", rarity="Promo"),
            ],
        },
    }
    sets = {
        "international/exp1": _mk_set("international", "exp1", official=140),
        "international/tk1": _mk_set("international", "tk1", set_type="trainer_kit", official=30),
        "international/svp": _mk_set("international", "svp", set_type="promo", official=200),
    }
    keys = illustrations.illustration_keys(cards, sets, overrides=illustrations.EMPTY_OVERRIDES, mech_cfg={})
    # Regular expansion with two Ultra Rares by same illustrator disambiguates (#1 vs #2).
    assert keys["international", "exp1-10"] != keys["international", "exp1-150"]
    # Trainer Kit duplicate deck copies share one illustration key.
    assert keys["international", "tk1-1"] == keys["international", "tk1-14"]
    # Promo set with multiple promos by same illustrator stays card-scoped.
    assert keys["international", "svp-001"] == "card:international/svp-001"
    assert keys["international", "svp-002"] == "card:international/svp-002"

    # Curated override merges or splits cards explicitly.
    cfg = tmp_path / "illustrations.json"
    cfg.write_text(json.dumps({
        "groups": {"pair-override": {"cards": ["international/svp-001", "international/svp-002"]}}
    }), encoding="utf-8")
    overrides = illustrations.load_illustrations(cfg)
    overridden = illustrations.illustration_keys(cards, sets, overrides=overrides, mech_cfg={})
    assert overridden["international", "svp-001"] == "group:pair-override"
    assert overridden["international", "svp-002"] == "group:pair-override"


def test_illustration_keys_systematic_set_rules_and_holo_twins():
    o_bg = "00000000-0000-5000-8000-000000000030"
    o_chr = "00000000-0000-5000-8000-000000000031"
    o_shiny = "00000000-0000-5000-8000-000000000032"
    o_tr_shiny = "00000000-0000-5000-8000-000000000033"
    o_m1s = "00000000-0000-5000-8000-000000000034"
    o_jptr = "00000000-0000-5000-8000-000000000035"
    o_nonsec = "00000000-0000-5000-8000-000000000036"
    o_wotc = "00000000-0000-5000-8000-000000000037"
    o_tk = "00000000-0000-5000-8000-000000000038"
    cards = {
        "international/swsh9": {
            "region": "international", "set": "swsh9",
            "cards": [_mk_card("swsh9-175", o_bg, illustrator="5ban Graphics", rarity="Secret Rare")],
        },
        "international/swsh9tg": {
            "region": "international", "set": "swsh9tg",
            "cards": [_mk_card("swsh9tg-TG29", o_bg, illustrator="5ban Graphics", rarity="Secret Rare")],
        },
        "asia/S8b": {
            "region": "asia", "set": "S8b",
            "cards": [_mk_card("S8b-279", o_bg, illustrator="5ban Graphics", rarity="Secret Rare")],
        },
        "international/sm12": {
            "region": "international", "set": "sm12",
            "cards": [_mk_card("sm12-237", o_chr, illustrator="Aya Kusube", rarity="Secret Rare")],
        },
        "asia/SM11b": {
            "region": "asia", "set": "SM11b",
            "cards": [_mk_card("SM11b-050", o_chr, illustrator="Aya Kusube", rarity="Character Rare")],
        },
        "asia/SM8b": {
            "region": "asia", "set": "SM8b",
            "cards": [
                _mk_card("SM8b-210", o_shiny, illustrator="5ban Graphics", rarity="Ultra Rare"),
                _mk_card("SM8b-151", o_tr_shiny, illustrator="Yusuke Ohmura", rarity="Ultra Rare", category="Trainer"),
            ],
        },
        "international/sma": {
            "region": "international", "set": "sma",
            "cards": [
                _mk_card("sma-SV50", o_shiny, illustrator="5ban Graphics", rarity="Shiny rare"),
                _mk_card("sma-SV81", o_tr_shiny, illustrator="Yusuke Ohmura", rarity="Shiny rare", category="Trainer"),
            ],
        },
        "asia/SM6b": {
            "region": "asia", "set": "SM6b",
            "cards": [_mk_card("SM6b-070", o_shiny, illustrator="5ban Graphics", rarity="Ultra Rare")],
        },
        "asia/M1S": {
            "region": "asia", "set": "M1S",
            "cards": [_mk_card("M1S-078", o_m1s, illustrator="5ban Graphics", rarity="Secret Rare")],
        },
        "international/me01": {
            "region": "international", "set": "me01",
            "cards": [_mk_card("me01-160", o_m1s, illustrator="5ban Graphics", rarity="Ultra Rare")],
        },
        "asia/SM10": {
            "region": "asia", "set": "SM10",
            "cards": [
                _mk_card("SM10-093", o_jptr, illustrator="Yoshinobu Saito", rarity="Rare Holo", category="Trainer"),
            ],
        },
        "international/sm2": {
            "region": "international", "set": "sm2",
            "cards": [
                _mk_card("sm2-130", o_jptr, illustrator="Yoshinobu Saito", rarity="Uncommon", category="Trainer"),
            ],
        },
        "asia/SV1S": {
            "region": "asia", "set": "SV1S",
            "cards": [
                _mk_card("SV1S-010", o_nonsec, illustrator="5ban Graphics", rarity=None),
            ],
        },
        "international/sv01": {
            "region": "international", "set": "sv01",
            "cards": [
                _mk_card("sv01-230", o_nonsec, illustrator="5ban Graphics", rarity="Ultra Rare"),
            ],
        },
        "international/base2": {
            "region": "international", "set": "base2",
            "cards": [
                _mk_card("base2-12", o_wotc, illustrator="Kagemaru Himeno", rarity="Rare Holo"),
                _mk_card("base2-28", o_wotc, illustrator="Kagemaru Himeno", rarity="Rare"),
            ],
        },
        "international/tk-xy-b": {
            "region": "international", "set": "tk-xy-b",
            "cards": [
                _mk_card("tk-xy-b-11", o_tk, illustrator=None, rarity="Common"),
                _mk_card("tk-xy-b-27", o_tk, illustrator=None, rarity="Common"),
            ],
        },
    }
    sets = {
        "international/swsh9": _mk_set("international", "swsh9", official=172),
        "international/swsh9tg": _mk_set("international", "swsh9tg", set_type="subset", official=30),
        "asia/S8b": _mk_set("asia", "S8b", official=184),
        "international/sm12": _mk_set("international", "sm12", official=236),
        "asia/SM11b": _mk_set("asia", "SM11b", official=49),
        "asia/SM8b": _mk_set("asia", "SM8b", official=150),
        "international/sma": _mk_set("international", "sma", set_type="subset", official=94),
        "asia/SM6b": _mk_set("asia", "SM6b", official=66),
        "asia/M1S": _mk_set("asia", "M1S", official=63),
        "international/me01": _mk_set("international", "me01", official=132),
        "asia/SM10": _mk_set("asia", "SM10", official=95),
        "international/sm2": _mk_set("international", "sm2", official=145),
        "asia/SV1S": _mk_set("asia", "SV1S", official=78),
        "international/sv01": _mk_set("international", "sv01", official=198),
        "international/base2": _mk_set("international", "base2", official=64),
        "international/tk-xy-b": _mk_set("international", "tk-xy-b", set_type="trainer_kit", official=30),
    }
    keys = illustrations.illustration_keys(cards, sets, overrides=illustrations.EMPTY_OVERRIDES, mech_cfg={})
    # Black & Gold Secret Rares align across S8b/swsh9tg and separate from main-set Rainbow Rare.
    assert keys["international", "swsh9tg-TG29"] == keys["asia", "S8b-279"]
    assert keys["international", "swsh9tg-TG29"] != keys["international", "swsh9-175"]
    # Cosmic Eclipse Character Rares align with Dream League Character Rares.
    assert keys["international", "sm12-237"] == keys["asia", "SM11b-050"]
    # SM8b Shiny Pokemon align with sma Shiny rare (distinct from SM6b Ultra Rare); sma Trainers align with SM8b Ultra Rare.
    assert keys["asia", "SM8b-210"] == keys["international", "sma-SV50"]
    assert keys["asia", "SM8b-210"] != keys["asia", "SM6b-070"]
    assert keys["international", "sma-SV81"] == keys["asia", "SM8b-151"]
    # M1S mislabeled Secret Rare aligns with me01 Ultra Rare.
    assert keys["asia", "M1S-078"] == keys["international", "me01-160"]
    # Japanese SM Trainer Rare separates from standard Trainer print.
    assert keys["asia", "SM10-093"] != keys["international", "sm2-130"]
    # Non-secret unrated card does not inherit secret-only Ultra Rare style.
    assert keys["asia", "SV1S-010"] != keys["international", "sv01-230"]
    # WOTC Holo/Non-Holo twins share one art key.
    assert keys["international", "base2-12"] == keys["international", "base2-28"]
    # Uncredited within-set Trainer Kit duplicates share one tk: key.
    assert keys["international", "tk-xy-b-11"] == keys["international", "tk-xy-b-27"]
    assert keys["international", "tk-xy-b-11"].startswith("tk:international/tk-xy-b:")


def test_illustration_errors_catch_unsorted_missing_and_mismatched_groups(tmp_path):
    whole = write_spine(tmp_path, [card("zz1-1", illustrator="Ken Sugimori"), card("zz1-2", illustrator="Mitsuhiro Arita")])
    bad_path = tmp_path / "bad.json"
    bad_path.write_text(json.dumps({
        "groups": {
            "unsorted-and-missing": {"cards": ["international/zz1-2", "international/zz1-1"]},
            "ghost": {"cards": ["international/zz1-999"]},
        }
    }), encoding="utf-8")
    errs = illustrations.illustration_errors(whole, bad_path)
    assert any("must be sorted" in e for e in errs)
    assert any("span 2 illustrationIds" in e for e in errs)
    assert any("names missing card international/zz1-999" in e for e in errs)


def test_illustration_uuids_bridge_on_rekey_and_retire_on_join(tmp_path):
    before = write_spine(tmp_path, [
        card("zz1-1", illustrator="Ken Sugimori"),
        card("zz1-2", illustrator="Mitsuhiro Arita"),
    ])
    c1_before, c2_before = before.cards["international/zz1"]["cards"]
    assert c1_before["illustrationId"] != c2_before["illustrationId"]

    # Re-keying zz1-2 to a fresh illustrator preserves its UUID via its card:<uuid> alias.
    rekeyed = copy.deepcopy(before)
    rekeyed.cards["international/zz1"]["cards"][1]["illustrator"] = "Kouki Saitou"
    rekeyed.stamp(before)
    assert rekeyed.cards["international/zz1"]["cards"][1]["illustrationId"] == c2_before["illustrationId"]

    # Joining zz1-2 into zz1-1's illustration (via Trainer Kit duplicate) retires U2 with successor U1.
    joined = copy.deepcopy(before)
    joined.sets["international/zz1"]["setType"] = "trainer_kit"
    joined.cards["international/zz1"]["cards"][1]["illustrator"] = "Ken Sugimori"
    joined.stamp(before)
    c1_after, c2_after = joined.cards["international/zz1"]["cards"]
    assert c1_after["illustrationId"] == c2_after["illustrationId"] == c1_before["illustrationId"]
    doc, now = uuids_file.build(
        joined, spine_mod.release_records(joined), uuids.load_registry(joined.registry_path),
        {"version": "9.9.9", "date": "2026-12-13"},
    )
    assert uuids_file.errors(doc, now) == []
    retired = doc["data"]["illustrations"][c2_before["illustrationId"]]
    assert retired["status"] == "retired" and retired["successors"] == [c1_before["illustrationId"]]


# --- duplicate (version_key, finish) merging & review logging ---------------------------------------------------


def test_duplicate_variants_merge_non_conflicting_third_party_and_report_conflicts():
    raw_variants = [
        {"type": "normal", "variantId": "v1", "thirdParty": {"tcgplayer": 100}},
        {"type": "normal", "variantId": "v1", "thirdParty": {"cardmarket": 200}},
        {"type": "holo", "variantId": "v2", "thirdParty": {"cardmarket": 301}},
        {"type": "holo", "variantId": "v2", "thirdParty": {"cardmarket": 302}},
    ]
    raw_card = {"id": "zz1-1", "variants": raw_variants}
    snapshot = copy.deepcopy(raw_variants)
    stats: collections.Counter = collections.Counter()
    collisions: list[dict] = []
    out = tcgdex.versions(raw_card, "en", {}, stats, collisions=collisions)

    # Raw input variants are never mutated in place.
    assert raw_variants == snapshot
    assert stats["duplicate variants"] == 2
    assert list(out) == [""]
    assert out[""]["finishes"]["nonfoil"]["thirdParty"] == {"tcgplayer": 100, "cardmarket": 200}
    assert out[""]["finishes"]["holo"]["thirdParty"] == {"cardmarket": 301}
    assert len(collisions) == 2
    assert collisions[0]["finish"] == "nonfoil" and collisions[0]["mergedThirdParty"] == {"cardmarket": 200}
    assert collisions[1]["finish"] == "holo" and collisions[1]["conflictingThirdParty"] == {"cardmarket": [301, 302]}

    review: list[dict] = []
    import_tcgdex._append_collision_reviews(
        "international", "zz1-1",
        [(lang, c) for lang in ("en", "fr") for c in collisions],
        review,
    )
    assert len(review) == 2
    by_finish = {r["finish"]: r for r in review}
    assert by_finish["nonfoil"]["languages"] == ["en", "fr"]
    assert "merged non-conflicting thirdParty IDs" in by_finish["nonfoil"]["reason"]
    assert by_finish["nonfoil"]["mergedThirdParty"] == {"cardmarket": 200}
    assert "conflicting thirdParty IDs" in by_finish["holo"]["reason"]
    assert by_finish["holo"]["conflictingThirdParty"] == {"cardmarket": [301, 302]}


# --- promo-type categorization, finishes=null tracking, and marketplace scoping ---------------------------------


def test_marketplace_ids_enforce_home_tcgplayer_and_exclude_zh_cn_cardmarket_cardtrader():
    version = {
        "promos": [],
        "keyed": [],
        "oversized": False,
        "finishes": {"nonfoil": {"thirdParty": {"tcgplayer": 10, "cardmarket": 20, "cardtrader": 30}}},
    }
    # International: TCGplayer on en only; Cardmarket/CardTrader shared across en/fr/de.
    assert tcgdex.marketplace_ids({}, "international", "en", version) == {
        "tcgplayerProductIds": {"nonfoil": 10},
        "cardmarketProductIds": {"nonfoil": 20},
        "cardtraderIds": {"nonfoil": 30},
    }
    assert tcgdex.marketplace_ids({}, "international", "fr", version) == {
        "cardmarketProductIds": {"nonfoil": 20},
        "cardtraderIds": {"nonfoil": 30},
    }
    # Asia: TCGplayer on ja only; zh-cn never inherits cardmarket/cardtrader.
    assert tcgdex.marketplace_ids({}, "asia", "ja", version) == {
        "tcgplayerProductIds": {"nonfoil": 10},
        "cardmarketProductIds": {"nonfoil": 20},
        "cardtraderIds": {"nonfoil": 30},
    }
    assert tcgdex.marketplace_ids({}, "asia", "zh-tw", version) == {
        "cardmarketProductIds": {"nonfoil": 20},
        "cardtraderIds": {"nonfoil": 30},
    }
    assert tcgdex.marketplace_ids({}, "asia", "zh-cn", version) == {}


def test_cards_schema_and_variant_hygiene_reject_uncategorized_and_misscoped_ids(tmp_path):
    schema = read_json(ROOT / "schema" / "cards.schema.json")
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    doc = {
        "region": "international",
        "set": "zz1",
        "cards": [{
            "id": "zz1-1",
            "uuid": "00000000-0000-5000-8000-000000000001",
            "oracleId": "00000000-0000-5000-8000-000000000002",
            "illustrationId": "00000000-0000-5000-8000-000000000003",
            "localId": "1",
            "category": "Pokemon",
            "name": {"en": "Pikachu"},
            "versions": [{
                "key": "mystery",
                "promoTypes": [{"name": "mystery", "category": "uncategorized"}],
                "finishes": ["nonfoil"],
                "printings": {"en": {"uuid": "00000000-0000-5000-8000-000000000004"}},
            }],
        }],
    }
    assert list(validator.iter_errors(doc)), "cards.schema.json must reject category='uncategorized'"

    # variant_hygiene_errors catches uncategorized promoType, unknown pair, non-home tcgplayer, and zh-cn cardmarket.
    bad_card = card("zz1-1", versions=[
        {
            "key": "mystery",
            "promoTypes": [{"name": "mystery", "category": "uncategorized"}],
            "finishes": ["nonfoil"],
            "printings": {
                "en": {},
                "fr": {"identifiers": {"tcgplayerProductIds": {"nonfoil": 123}}},
            },
        },
        {
            "key": "staff",
            "promoTypes": [{"name": "staff", "category": "wrong-cat"}],
            "finishes": None,
            "printings": {"en": {}},
        },
    ])
    whole = write_spine(tmp_path, [bad_card])
    # Also inject an asia zh-cn printing carrying cardmarketProductIds.
    asia_card = card("ZZ1-1", versions=[{
        "finishes": None,
        "printings": {"zh-cn": {"uuid": "00000000-0000-5000-8000-000000000099",
                                "identifiers": {"cardmarketProductIds": {"nonfoil": 999}}}},
    }])
    asia_card["uuid"] = "00000000-0000-5000-8000-000000000098"
    asia_card["oracleId"] = "00000000-0000-5000-8000-000000000097"
    asia_card["illustrationId"] = "00000000-0000-5000-8000-000000000096"
    whole.cards["asia/ZZ1"] = {"region": "asia", "set": "ZZ1", "cards": [asia_card]}

    errs = spine_mod.variant_hygiene_errors(whole)
    assert any("uncategorized promoType 'mystery'" in e for e in errs)
    assert any("promoType ('staff', 'wrong-cat') is not in promo_types.csv" in e for e in errs)
    assert any("tcgplayerProductIds on non-home language 'fr'" in e for e in errs)
    assert any("cardmarketProductIds must not appear on zh-cn printing" in e for e in errs)

    stats = spine_mod.variant_completeness_stats(whole)
    assert stats["totalVersions"] == 3
    assert stats["nullFinishVersions"] == 2
    assert stats["knownFinishVersions"] == 1
    assert stats["setsWithNullFinishes"] == 2
    assert stats["byRegion"]["international"] == {"total": 2, "null": 1, "setsWithNull": 1}
    assert stats["byRegion"]["asia"] == {"total": 1, "null": 1, "setsWithNull": 1}


def test_overrides_do_not_alter_non_overridden_cards():
    o_gx = "00000000-0000-5000-8000-000000000101"
    o_pr = "00000000-0000-5000-8000-000000000102"
    cards = {
        "international/sm4": {
            "region": "international", "set": "sm4",
            "cards": [
                _mk_card("sm4-90", o_gx, illustrator="5ban Graphics", rarity="Ultra Rare"),
                _mk_card("sm4-108", o_gx, illustrator="5ban Graphics", rarity="Ultra Rare"),
            ],
        },
        "international/sm5": {
            "region": "international", "set": "sm5",
            "cards": [
                _mk_card("sm5-116", o_gx, illustrator="5ban Graphics", rarity="Ultra Rare"),
            ],
        },
        "international/sv01": {
            "region": "international", "set": "sv01",
            "cards": [
                _mk_card("sv01-189", o_pr, illustrator="kirisAki", rarity="Rare", category="Trainer"),
                _mk_card("sv01-240", o_pr, illustrator="kirisAki", rarity="Ultra Rare", category="Trainer"),
            ],
        },
        "asia/SVD": {
            "region": "asia", "set": "SVD",
            "cards": [
                _mk_card("SVD-135", o_pr, illustrator="kirisAki", rarity=None, category="Trainer"),
            ],
        },
    }
    sets = {
        "international/sm4": _mk_set("international", "sm4", official=111),
        "international/sm5": _mk_set("international", "sm5", official=156),
        "international/sv01": _mk_set("international", "sv01", official=198),
        "asia/SVD": _mk_set("asia", "SVD", official=139),
    }
    base = illustrations.illustration_keys(cards, sets, overrides=illustrations.EMPTY_OVERRIDES, mech_cfg={})
    overrides = illustrations.IllustrationOverrides(
        {"international/sm4-90": "silvally-reg", "international/sv01-189": "pr-sada"},
        {"silvally-reg": ("international/sm4-90",), "pr-sada": ("international/sv01-189",)},
    )
    with_ov = illustrations.illustration_keys(cards, sets, overrides=overrides, mech_cfg={})
    # Overriding sm4-90 must not collapse sm4-108 onto rank-0 sm5-116.
    assert with_ov["international", "sm4-108"] == base["international", "sm4-108"]
    assert with_ov["international", "sm4-108"] != with_ov["international", "sm5-116"]
    # Overriding sv01-189 must not remove "standard" from known_styles for unrated SVD-135.
    assert with_ov["asia", "SVD-135"] == base["asia", "SVD-135"]
    assert not with_ov["asia", "SVD-135"].startswith("card:")


def test_wotc_holo_twins_exclude_gym1_trainers_and_jungle_electrode():
    o_brock = "00000000-0000-5000-8000-000000000201"
    o_gio = "00000000-0000-5000-8000-000000000202"
    o_elec = "00000000-0000-5000-8000-000000000203"
    o_vap = "00000000-0000-5000-8000-000000000204"
    cards = {
        "international/gym1": {
            "region": "international", "set": "gym1",
            "cards": [
                _mk_card("gym1-15", o_brock, local_id="15", illustrator="Ken Sugimori", rarity="Holo Rare", category="Trainer"),
                _mk_card("gym1-98", o_brock, local_id="98", illustrator="Ken Sugimori", rarity="Rare", category="Trainer"),
            ],
        },
        "international/gym2": {
            "region": "international", "set": "gym2",
            "cards": [
                _mk_card("gym2-18", o_gio, local_id="18", illustrator="Ken Sugimori", rarity="Holo Rare", category="Trainer"),
                _mk_card("gym2-104", o_gio, local_id="104", illustrator="Ken Sugimori", rarity="Rare", category="Trainer"),
            ],
        },
        "international/base2": {
            "region": "international", "set": "base2",
            "cards": [
                _mk_card("base2-2", o_elec, local_id="2", illustrator="Mitsuhiro Arita", rarity="Rare"),
                _mk_card("base2-18", o_elec, local_id="18", illustrator="Mitsuhiro Arita", rarity="Rare"),
                _mk_card("base2-12", o_vap, local_id="12", illustrator="Kagemaru Himeno", rarity="Rare"),
                _mk_card("base2-28", o_vap, local_id="28", illustrator="Kagemaru Himeno", rarity="Rare"),
            ],
        },
    }
    sets = {
        "international/gym1": _mk_set("international", "gym1", official=132),
        "international/gym2": _mk_set("international", "gym2", official=132),
        "international/base2": _mk_set("international", "base2", official=64),
    }
    keys = illustrations.illustration_keys(cards, sets, overrides=illustrations.EMPTY_OVERRIDES, mech_cfg={})
    # Gym Heroes Trainer leaders and Jungle Electrode #2/#18 have distinct artwork.
    assert keys["international", "gym1-15"] != keys["international", "gym1-98"]
    assert keys["international", "base2-2"] != keys["international", "base2-18"]
    # Gym Challenge Trainer leaders and standard Jungle Holo/Non-Holo twins share artwork.
    assert keys["international", "gym2-18"] == keys["international", "gym2-104"]
    assert keys["international", "base2-12"] == keys["international", "base2-28"]


def test_disjoint_illustration_uuid_errors():
    uid_shifted = "b0927c47-12d2-5403-a900-b7c8eb275aab"
    uid_kept = "00000000-0000-5000-8000-000000000301"
    uid_retired = "00000000-0000-5000-8000-000000000302"
    uid_new = "00000000-0000-5000-8000-000000000303"
    uid_renamed = "00000000-0000-5000-8000-000000000305"
    card_uuid_renamed = "00000000-0000-5000-8000-000000000405"
    before = {
        "international/swsh12.5": {
            "region": "international", "set": "swsh12.5",
            "cards": [
                {"id": "swsh12.5-011", "uuid": "00000000-0000-5000-8000-000000000401", "illustrationId": uid_shifted},
                {"id": "swsh12.5-012", "uuid": "00000000-0000-5000-8000-000000000402", "illustrationId": uid_kept},
                {"id": "swsh12.5-013", "uuid": "00000000-0000-5000-8000-000000000403", "illustrationId": uid_retired},
            ],
        },
        "international/30th": {
            "region": "international", "set": "30th",
            "cards": [{"id": "30th-001", "uuid": card_uuid_renamed, "illustrationId": uid_renamed}],
        },
        "asia/S-P": {
            "region": "asia", "set": "S-P",
            "cards": [{"id": "S-P-158", "uuid": "00000000-0000-5000-8000-000000000404", "illustrationId": "00000000-0000-5000-8000-000000000304"}],
        },
    }
    after = {
        "international/swsh12.5": {
            "region": "international", "set": "swsh12.5",
            "cards": [
                {"id": "swsh12.5-011", "uuid": "00000000-0000-5000-8000-000000000401", "illustrationId": uid_new},
                {"id": "swsh12.5-012", "uuid": "00000000-0000-5000-8000-000000000402", "illustrationId": uid_kept},
                {"id": "swsh12.5-013", "uuid": "00000000-0000-5000-8000-000000000403", "illustrationId": uid_new},
            ],
        },
        # Valid set rename: card id changes from 30th-001 to 30th-renamed-001, card uuid stays the same.
        "international/30th-renamed": {
            "region": "international", "set": "30th-renamed",
            "cards": [{"id": "30th-renamed-001", "uuid": card_uuid_renamed, "illustrationId": uid_renamed}],
        },
        "asia/S-P": {
            "region": "asia", "set": "S-P",
            "cards": [{"id": "S-P-158", "uuid": "00000000-0000-5000-8000-000000000404", "illustrationId": uid_shifted}],
        },
    }
    errs = illustrations.disjoint_illustration_uuid_errors(before, after)
    assert len(errs) == 1
    assert uid_shifted in errs[0]
    assert "international/swsh12.5-011" in errs[0] and "asia/S-P-158" in errs[0]

    # An unresolvable git ref must fail loudly rather than passing silently.
    bad_ref_errs = illustrations.disjoint_uuid_errors_since("nonexistent-git-ref-for-test", after)
    assert len(bad_ref_errs) == 1 and "unknown git ref" in bad_ref_errs[0]


# --- committed dataset assertions -------------------------------------------------------------------------------


def test_committed_dataset_illustrations_and_variant_hygiene():
    whole = uuids.Spine.load()
    assert illustrations.illustration_errors(whole) == []
    assert spine_mod.variant_hygiene_errors(whole) == []

    # Curated overrides must never alter how non-overridden cards are grouped.
    ov = illustrations.load_illustrations()
    with_ov = illustrations.illustration_keys(whole.cards, whole.sets, ov)
    without_ov = illustrations.illustration_keys(whole.cards, whole.sets, illustrations.EMPTY_OVERRIDES)
    assert all(
        with_ov[r, cid] == without_ov[r, cid]
        for (r, cid) in with_ov
        if f"{r}/{cid}" not in ov.card_to_group
    )

    # Zero uncategorized promo types in promo_types.csv.
    promo_map = tcgdex.load_promo_map(MAPPINGS / "promo_types.csv")
    assert all(cat != "uncategorized" for _, cat in promo_map.values())
    promo_names = {name for name, _ in promo_map.values()}
    for key in (
        "1st-place", "2nd-place", "3rd-place", "4th-place", "game-on", "build-a-bear", "toys-r-us",
        "crosshatch-foil", "firework-foil", "greatball-foil", "ultraball-foil",
        "ross-cawthon", "worlds-2011", "worlds-2026",
    ):
        assert key in promo_names

    by_key = {
        f"{body['region']}/{c['id']}": c
        for body in whole.cards.values()
        for c in body["cards"]
    }
    # Standard Charizard ex prints share illustrationId across regions and reprints.
    assert by_key["international/sv03-125"]["illustrationId"] == by_key["asia/SV3-066"]["illustrationId"]
    assert by_key["international/sv03-125"]["illustrationId"] == by_key["international/sv04.5-054"]["illustrationId"]
    # Curated Charizard ex special-art groups align cross-region and split same-illustrator SARs cleanly.
    full_art = {by_key[k]["illustrationId"] for k in ("asia/SV3-125", "asia/SV3s-203", "international/sv03-215")}
    hyper_rare = {by_key[k]["illustrationId"] for k in ("asia/SV3-139", "international/sv03-228")}
    obf_sar = {by_key[k]["illustrationId"] for k in ("asia/SV3-134", "asia/SV3s-220", "international/sv03-223")}
    paf_sar = {by_key[k]["illustrationId"] for k in ("asia/SV4a-349", "international/sv04.5-234")}
    assert len(full_art) == len(hyper_rare) == len(obf_sar) == len(paf_sar) == 1
    assert len(full_art | hyper_rare | obf_sar | paf_sar | {by_key["international/sv03-125"]["illustrationId"]}) == 5

    # RGB Rare aligns pairwise across regions and stays distinct across B/G/R.
    assert by_key["asia/M6a-B"]["illustrationId"] == by_key["international/30th-B"]["illustrationId"]
    assert by_key["asia/M6a-G"]["illustrationId"] == by_key["international/30th-G"]["illustrationId"]
    assert by_key["asia/M6a-R"]["illustrationId"] == by_key["international/30th-R"]["illustrationId"]
    assert len({by_key[f"international/30th-{x}"]["illustrationId"] for x in ("B", "G", "R")}) == 3

    # Systematic set rules: Black & Gold, Cosmic Eclipse CHR, SM8b/sma Shiny & Trainers, JP SM TR, WOTC twins, TK.
    assert by_key["international/swsh9tg-TG29"]["illustrationId"] == by_key["asia/S8b-282"]["illustrationId"]
    assert by_key["international/swsh9tg-TG29"]["illustrationId"] != by_key["international/swsh5-167"]["illustrationId"]
    assert by_key["international/sm12-237"]["illustrationId"] == by_key["asia/SM11b-050"]["illustrationId"]
    assert by_key["international/sma-SV81"]["illustrationId"] == by_key["asia/SM8b-151"]["illustrationId"]
    assert by_key["asia/SM10-093"]["illustrationId"] != by_key["international/sm2-130"]["illustrationId"]
    assert by_key["international/base2-12"]["illustrationId"] == by_key["international/base2-28"]["illustrationId"]
    assert by_key["international/base2-2"]["illustrationId"] != by_key["international/base2-18"]["illustrationId"]
    for holo, nonholo in (("gym1-15", "gym1-98"), ("gym1-16", "gym1-100"), ("gym1-17", "gym1-101"), ("gym1-18", "gym1-102")):
        assert by_key[f"international/{holo}"]["illustrationId"] != by_key[f"international/{nonholo}"]["illustrationId"]
    assert by_key["international/tk-xy-b-11"]["illustrationId"] == by_key["international/tk-xy-b-27"]["illustrationId"]

    # Curated pHash-verified overrides: Teal/Gold HRs, high-class alt-arts + promos, col1/pop splits, typos & secrets.
    assert by_key["international/sv04.5-243"]["illustrationId"] == by_key["asia/SV4a-358"]["illustrationId"]
    assert by_key["international/sv04.5-243"]["illustrationId"] != by_key["international/sv01-253"]["illustrationId"]
    assert by_key["international/sv08.5-180"]["illustrationId"] == by_key["asia/SV8a-237"]["illustrationId"]
    assert by_key["international/sv08.5-180"]["illustrationId"] != by_key["international/sv07-173"]["illustrationId"]
    assert by_key["asia/SV7-133"]["illustrationId"] == by_key["international/sv07-173"]["illustrationId"]
    assert by_key["asia/SV4a-114"]["illustrationId"] == by_key["international/svp-029"]["illustrationId"]
    assert by_key["asia/SV4a-114"]["illustrationId"] != by_key["international/sv01-125"]["illustrationId"]
    assert by_key["asia/S8b-120"]["illustrationId"] == by_key["international/swsh12.5-101"]["illustrationId"]
    assert by_key["asia/S8b-120"]["illustrationId"] != by_key["international/swsh7-111"]["illustrationId"]
    assert by_key["international/col1-22"]["illustrationId"] != by_key["international/hgss3-10"]["illustrationId"]
    assert by_key["international/pop8-14"]["illustrationId"] != by_key["international/dp2-52"]["illustrationId"]
    assert by_key["international/sv01-240"]["illustrationId"] == by_key["asia/SV1S-099"]["illustrationId"]
    assert by_key["international/sv01-241"]["illustrationId"] == by_key["asia/SV1V-098"]["illustrationId"]
    assert len({
        by_key["international/sv01-240"]["illustrationId"],
        by_key["international/sv01-241"]["illustrationId"],
        by_key["international/swsh1-201"]["illustrationId"],
    }) == 3
    assert by_key["asia/SVEL-018"]["illustrationId"] == by_key["international/sv01-189"]["illustrationId"]
    assert by_key["asia/SVB-007"]["illustrationId"] == by_key["international/sv01-190"]["illustrationId"]
    assert by_key["asia/SVEM-019"]["illustrationId"] == by_key["international/sv01-190"]["illustrationId"]
    assert by_key["asia/SVHM-020"]["illustrationId"] == by_key["international/sv01-190"]["illustrationId"]
    assert by_key["asia/SV11B-084"]["illustrationId"] == by_key["international/sv10.5b-085"]["illustrationId"]
    assert by_key["international/sm4-108"]["illustrationId"] != by_key["international/sm5-116"]["illustrationId"]
    assert by_key["asia/SC1b-019"]["illustrationId"] == by_key["international/swsh1-9"]["illustrationId"]
    assert by_key["asia/SC1b-154"]["illustrationId"] == by_key["international/swsh1-187"]["illustrationId"]
    assert by_key["asia/SV3s-202"]["illustrationId"] == by_key["international/sv03-213"]["illustrationId"]
    assert by_key["asia/SV3s-207"]["illustrationId"] == by_key["international/sv03-217"]["illustrationId"]
    assert by_key["asia/SV3s-197"]["illustrationId"] == by_key["international/sv04-219"]["illustrationId"]
    assert by_key["asia/SV4s-144"]["illustrationId"] == by_key["international/svp-065"]["illustrationId"]
    assert by_key["asia/S-P-158"]["illustrationId"] == by_key["international/swsh12.5-011"]["illustrationId"]
    assert by_key["international/np-29"]["illustrationId"] == by_key["international/basep-50"]["illustrationId"]
    assert by_key["international/xy9-105"]["illustrationId"] == by_key["international/tk-xy-n-14"]["illustrationId"]
    assert by_key["international/xy9-105"]["illustrationId"] != by_key["international/bw2-95"]["illustrationId"]
    assert by_key["international/ex6-103"]["illustrationId"] == by_key["international/ex9-89"]["illustrationId"]
    assert by_key["asia/S12-114"]["illustrationId"] == by_key["international/swsh12-192"]["illustrationId"]
    assert by_key["asia/S12-112"]["illustrationId"] == by_key["international/swsh12-188"]["illustrationId"]

    # Duplicate variant merge recovered Cardmarket ID 868187 on hgss2-82 ross-cawthon.
    hgss2_82 = by_key["international/hgss2-82"]
    ross = next(v for v in hgss2_82["versions"] if v.get("key") == "ross-cawthon")
    assert ross["identifiers"]["cardmarketProductIds"] == {"nonfoil": 868187}

    # review/tcgdex.json records duplicate collisions including merged and conflicting thirdParty entries.
    review = read_json(ROOT / "review" / "tcgdex.json")
    dup_reviews = [r for r in review if "duplicate (versionKey, finish)" in (r.get("reason") or "")]
    assert dup_reviews
    assert any(r.get("card") == "hgss2-82" and r.get("mergedThirdParty") == {"cardmarket": 868187} for r in dup_reviews)
    assert any(r.get("conflictingThirdParty") for r in dup_reviews)

    # finishes: null metrics are tracked across both regions.
    completeness = spine_mod.variant_completeness_stats(whole)
    assert completeness["totalVersions"] > completeness["nullFinishVersions"] > 0
    assert completeness["setsWithNullFinishes"] > 0
    assert {"asia", "international"} <= set(completeness["byRegion"])
