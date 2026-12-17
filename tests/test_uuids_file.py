"""Uuids.json: the UUID registry in the shape the four datasets share, built from the release records and
data/uuids/."""
import copy

import spine as spine_module
import tcgdex
import uuids
import uuids_file
from conftest import card, write_spine
from pkmjson import printings

META = {"version": "9.9.9", "date": "2026-11-27"}


def _version(key, variant):
    return {**({"key": key, "promoTypes": [{"name": key, "category": "foil"}]} if key else {}),
            "finishes": ["nonfoil"], "identifiers": {"tcgdexVariantIds": {"nonfoil": variant}}, "printings": {"en": {}}}


def _pack():
    return {"id": "zz1-pack", "region": "international", "set": "zz1", "category": "booster_pack", "name": "Pack",
            "contentsStatus": "partial", "contents": {"pool": [{"set": "zz1"}]},
            "releases": [{"language": lang, "name": f"Pack {lang}", "sources": ["https://example.com/"]}
                         for lang in ("en", "fr")]}


def _build(whole):
    doc, now = uuids_file.build(whole, spine_module.release_records(whole), uuids.load_registry(whole.registry_path),
                                META)
    assert uuids_file.errors(doc, now) == []
    return doc["data"]


def test_each_record_is_live_under_its_kind_with_its_key_as_id(tmp_path):
    whole = write_spine(tmp_path, [card("zz1-1")], [_pack()])
    data = _build(whole)
    c = whole.cards["international/zz1"]["cards"][0]
    printing = printings(c)[0]
    family = whole.families[0].data
    assert data["printings"] == {printing["uuid"]: {"id": "international/zz1-1~en", "oracleId": c["oracleId"]}}
    assert data["cards"] == {c["uuid"]: {"id": "international/zz1-1"}}
    assert data["sets"] == {whole.sets["international/zz1"]["uuid"]: {"id": "international/zz1"}}
    assert data["series"] == {whole.series["international/zz"]["uuid"]: {"id": "international/zz"}}
    assert data["products"] == {r["uuid"]: {"id": f"zz1-pack:{r['language']}"} for r in family["releases"]}
    assert data["productFamilies"] == {family["uuid"]: {"id": "zz1-pack"}}
    fingerprint, = data["oracles"][c["oracleId"]].values()
    assert len(fingerprint) == 40
    illustration_key, = data["illustrations"][c["illustrationId"]].values()
    assert illustration_key.startswith(("art:", "card:", "group:"))


def test_a_retired_printing_keeps_its_id_and_oracle_and_names_its_successor(tmp_path):
    before = write_spine(tmp_path, [card("zz1-1", versions=[_version("galaxy-foil", "a")])])
    after = copy.deepcopy(before)
    after.cards["international/zz1"]["cards"][0]["versions"] = [_version("", "b")]
    after.stamp(before)
    data = _build(after)
    c = after.cards["international/zz1"]["cards"][0]
    old, new = printings(before.cards["international/zz1"]["cards"][0])[0]["uuid"], printings(c)[0]["uuid"]
    assert data["printings"][old] == {"status": "retired", "successors": [new],
                                      "id": "international/zz1-1~en~galaxy-foil", "oracleId": c["oracleId"]}
    assert data["printings"][new] == {"id": "international/zz1-1~en", "oracleId": c["oracleId"]}


def test_a_printing_retired_for_no_other_says_why(tmp_path):
    before = write_spine(tmp_path, [card(f"zz1-{n}", versions=[
        {"finishes": ["nonfoil"], "printings": {"en": {}, "fr": {}, "de": {}}}]) for n in (1, 2)])
    one, two = before.cards["international/zz1"]["cards"]
    gone = {(c["id"], lang): c["versions"][0]["printings"][lang]["uuid"] for c in (one, two) for lang in ("fr", "de")}
    after = copy.deepcopy(before)
    for c in after.cards["international/zz1"]["cards"]:
        for lang in ("fr", "de"):
            del c["versions"][0]["printings"][lang]
    after.stamp(before)
    registry = uuids.load_registry(after.registry_path)
    review = [{"region": "international", "card": "zz1-1", "languages": ["fr"], "reason": tcgdex.OTHER_CARD},
              {"region": "international", "set": "zz1", "language": "de", "cards": 2, "reason": tcgdex.COPIED_TEXT}]
    uuids.record_reasons(after, registry, review)
    uuids.save_registry(registry, after.registry_path)
    reasons = _build(after)["retiredReasons"]
    assert {code: r["printings"] for code, r in reasons.items()} == {
        "other-card": [gone["zz1-1", "fr"]], "never-printed": sorted([gone["zz1-1", "de"], gone["zz1-2", "de"]]),
        "not-listed": [gone["zz1-2", "fr"]]}
    assert all(r["description"] for r in reasons.values())

    # A reason outlives the review entry it came from, and ends when the printing is live again.
    uuids.record_reasons(after, registry, [])
    assert registry["printings"]["reasons"][gone["zz1-1", "fr"]] == "other-card"
    uuids.record_reasons(before, registry, review)
    assert registry["printings"]["reasons"] == {}


def test_every_printing_retired_for_no_other_has_a_reason_in_the_committed_data():
    """Issue #58: a reader can tell a printing that never existed from one whose card does."""
    whole = uuids.Spine.load()
    data = _build(whole)
    alone = {u for u, e in data["printings"].items() if e.get("status") == "retired" and not e["successors"]}
    reasons = {code: r["printings"] for code, r in data["retiredReasons"].items()}
    assert sorted(u for us in reasons.values() for u in us) == sorted(alone)
    assert {code: len(us) for code, us in reasons.items()}.items() >= {"never-printed": 933, "other-card": 47}.items()
    assert all(data["printings"][u]["id"].startswith("asia/SV-P-") for u in reasons["other-card"])


def test_a_rekeyed_printing_lists_the_id_it_had_as_an_alias(tmp_path):
    before = write_spine(tmp_path, [card("zz1-1", versions=[_version("staff", "a")])])
    after = copy.deepcopy(before)
    after.cards["international/zz1"]["cards"][0]["versions"] = [_version("staff-stamp", "a")]
    after.stamp(before)
    u = printings(after.cards["international/zz1"]["cards"][0])[0]["uuid"]
    assert _build(after)["printings"][u]["aliases"] == ["international/zz1-1~en~staff"]


def test_an_oracle_joined_to_another_is_retired_under_its_old_fingerprint(tmp_path):
    before = write_spine(tmp_path, [card("zz1-1"), card("zz1-2", attack="Thunder Jolt")])
    after = copy.deepcopy(before)
    after.cards["international/zz1"]["cards"][1]["attacks"][0]["name"] = {"en": "Thunder Shock"}
    after.stamp(before)
    one, two = (c["oracleId"] for c in before.cards["international/zz1"]["cards"])
    data = _build(after)
    assert data["oracles"][two]["status"] == "retired" and data["oracles"][two]["successors"] == [one]
    assert data["oracles"][two]["id"] != data["oracles"][one]["id"]


def test_an_old_id_a_live_record_has_now_is_no_alias(tmp_path):
    registry = uuids.empty()
    registry["sets"]["keys"] = {"international/zz1": "00000000-0000-5000-8000-000000000001"}
    registry["sets"]["bridges"] = {"international/zz1": "00000000-0000-5000-8000-000000000002",
                                   "tcgplayer:7": "00000000-0000-5000-8000-000000000002"}
    now = {"international/zz1": "00000000-0000-5000-8000-000000000001"}
    entries = uuids_file._entries("sets", {u: {"id": k} for k, u in now.items()}, registry, {}, {})
    assert entries == {"00000000-0000-5000-8000-000000000001": {"id": "international/zz1"},
                       "00000000-0000-5000-8000-000000000002": {"status": "retired", "successors": []}}


def test_errors_name_a_missing_a_wrong_and_an_orphan_entry(tmp_path):
    whole = write_spine(tmp_path, [card("zz1-1")], [_pack()])
    doc, now = uuids_file.build(whole, spine_module.release_records(whole), uuids.load_registry(whole.registry_path),
                                META)
    (card_uuid, _), = doc["data"]["cards"].items()
    printing_uuid, = doc["data"]["printings"]
    del doc["data"]["cards"][card_uuid]
    doc["data"]["printings"][printing_uuid]["id"] = "international/zz1-1~fr"
    doc["data"]["series"]["00000000-0000-5000-8000-000000000009"] = {"id": "international/yy"}
    doc["data"]["sets"][printing_uuid] = {"status": "retired", "successors": [card_uuid]}
    errors = uuids_file.errors(doc, now)
    assert f"Uuids.json cards: international/zz1-1: its uuid {card_uuid} is missing" in errors
    assert any(e.startswith(f"Uuids.json printings: international/zz1-1~en: its uuid {printing_uuid} is given "
                            "international/zz1-1~fr") for e in errors)
    assert "Uuids.json series: international/yy (00000000-0000-5000-8000-000000000009) is live but no record has it" in errors
    assert f"Uuids.json sets: {printing_uuid} has the successor {card_uuid}, which is not a uuid of sets" in errors
    assert f"Uuids.json: uuid {printing_uuid} is in printings and sets" in errors


def test_errors_check_the_document_against_the_shared_schema(tmp_path):
    whole = write_spine(tmp_path, [card("zz1-1")])
    doc, now = uuids_file.build(whole, spine_module.release_records(whole), uuids.load_registry(whole.registry_path),
                                META)
    del doc["meta"]["uuidsVersion"]
    (u, _), = doc["data"]["cards"].items()
    doc["data"]["cards"][u]["status"] = "live"
    errors = uuids_file.errors(doc, now)
    assert any("'uuidsVersion' is a required property" in e for e in errors)
    assert any(e.startswith("Uuids.json: $.data.cards") for e in errors)
