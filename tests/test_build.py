"""The release build, the loss check and the one-command pipeline."""
import collections
import gzip
import hashlib
import json
import os
import subprocess
import sys

import pytest
from jsonschema import Draft202012Validator

import build
import check_losses
import import_pokepedia
import refresh
import release_schema
import uuids
from conftest import card, write_spine
from pkmjson import ROOT, Family

META = {"version": "9.9.9", "date": "2026-11-27"}


def _family(fid, languages=("en",)):
    return {"id": fid, "region": "international", "set": "zz1", "category": "booster_pack", "name": fid,
            "contentsStatus": "partial", "contents": {"pool": [{"set": "zz1"}]},
            "releases": [{"language": lang, "name": f"{fid} {lang}", "sources": ["https://example.com/"]}
                         for lang in languages]}


def _unused_sets(tmp_path, *set_ids):
    path = tmp_path / "sets.json"
    path.write_text(json.dumps({f"international/{s}": {"region": "international", "set": s, "languages": {}}
                                for s in set_ids}), encoding="utf-8")
    return path


def test_the_committed_data_builds_release_files_their_schemas_describe():
    files = build.outputs(uuids.Spine.load(), META)
    assert set(files) == {f"{n}{s}" for n in ("AllSets", "AllOracles", "AllCards", "AllPrintings", "AllProducts",
                                              "AllUuids", "AllTranslations") for s in (".json", ".schema.json")} | {"Uuids.json"}
    product = files["AllProducts.json"]["data"]["sv08-etb:fr"]
    assert {"uuid", "familyUuid", "familyId", "language"} <= set(product) and product["id"] == "sv08-etb:fr"
    sv08 = files["AllSets.json"]["data"]["international/sv08"]
    assert sv08["id"] == "international/sv08" and sv08["game"] == "tcg" and sv08["setType"] == "expansion"
    assert sv08["market"] == "international" and sv08["serie"]["game"] == "tcg"
    assert sv08["correspondingSets"] == ["asia/SV7a", "asia/SV8"]
    assert sv08["correspondingSetUuids"] == [files["AllSets.json"]["data"][k]["uuid"] for k in ("asia/SV7a", "asia/SV8")]
    swsh9tg = files["AllSets.json"]["data"]["international/swsh9tg"]
    assert swsh9tg["setType"] == "subset" and swsh9tg["parentSet"] == "international/swsh9"
    assert swsh9tg["parentSetUuid"] == files["AllSets.json"]["data"]["international/swsh9"]["uuid"]
    pocket_a1 = files["AllSets.json"]["data"]["international/A1"]
    assert pocket_a1["game"] == "pocket" and pocket_a1["setType"] == "pocket_expansion" and pocket_a1["market"] == "global"
    assert pocket_a1["serie"]["game"] == "pocket"
    promo = product["contents"]["cards"][0]
    printing = files["AllPrintings.json"]["data"]["international/svp-159~fr"]
    assert promo["printing"] == printing["uuid"] and printing["card"] == "international/svp-159"
    assert printing["tournamentLegal"] is True
    card = files["AllCards.json"]["data"]["international/svp-159"]
    assert printing["cardUuid"] == card["uuid"] and printing["oracleId"] == card["oracleId"]
    assert printing["illustrationId"] == card["illustrationId"]
    assert card["id"] == "international/svp-159" and printing["id"] == "international/svp-159~fr"
    # Contract version 2 is a mark on the four shared record files; standalone files keep their meta.
    assert {files[f"{n}.json"]["meta"].get("contractVersion") for n in release_schema.RECORD_FILES} == {2}
    assert "contractVersion" not in files["AllOracles.json"]["meta"]
    assert "contractVersion" not in files["AllUuids.json"]["meta"]
    assert "contractVersion" not in files["AllTranslations.json"]["meta"]
    assert "international/svp-159~fr" in card["printings"]
    ids = files["AllUuids.json"]["data"]
    assert ids["printings"][printing["uuid"]] == ["international/svp-159", "fr", ""]
    assert ids["cards"][card["uuid"]] == ["international/svp-159", card["oracleId"]]
    assert "international/svp-159" in ids["oracles"][card["oracleId"]]
    assert "international/svp-159" in ids["illustrations"][card["illustrationId"]]
    assert ids["productReleases"][product["uuid"]] == ["sv08-etb:fr", product["familyUuid"]]
    # Uuids.json, the registry the four datasets share: each record by its key, and what replaced a retired UUID.
    shared = files["Uuids.json"]["data"]
    assert shared["printings"][printing["uuid"]] == {"id": "international/svp-159~fr", "oracleId": card["oracleId"]}
    assert shared["products"][product["uuid"]] == {"id": "sv08-etb:fr"}
    assert shared["productFamilies"][product["familyUuid"]] == {"id": "sv08-etb"}
    assert shared["cards"][card["uuid"]] == {"id": "international/svp-159"}
    assert card["illustrationId"] in shared["illustrations"]
    galaxy = next(e for e in shared["printings"].values() if e.get("id") == "international/base3-17~en~galaxy-foil")
    assert galaxy["status"] == "retired" and shared["printings"][galaxy["successors"][0]]["id"] == "international/base3-17~en"
    # Oracle-level legalities, AllOracles.json, tournamentLegal flags, CardTrader ids, and enum translations.
    assert files["AllCards.json"]["data"]["international/bw3-67"]["legalities"]["expanded"] == "banned"
    assert files["AllCards.json"]["data"]["international/base1-95"]["legalities"]["standard"] == "legal"
    assert files["AllCards.json"]["data"]["international/A1-001"]["legalities"] == {"pocket": "legal"}
    assert files["AllPrintings.json"]["data"]["international/cel25cc-CC002~en"]["tournamentLegal"] is False
    oracles = files["AllOracles.json"]["data"]
    assert set(oracles) == set(ids["oracles"])
    switch_oracle = oracles[files["AllCards.json"]["data"]["international/base1-95"]["oracleId"]]
    assert switch_oracle["legalities"]["standard"] == "legal" and "international/base1-95" in switch_oracle["cards"]
    hoppip = files["AllPrintings.json"]["data"]["international/sv02-001~fr"]
    assert hoppip["identifiers"]["cardtraderIds"] == {"nonfoil": 248297, "reverse-holo": 248297}
    assert files["AllTranslations.json"]["data"]["fr"]["category"]["Trainer"] == "Dresseur"


def _spine(tmp_path, family_set="zz1"):
    pack = {**_family(f"{family_set}-pack", ("en", "fr")), "set": family_set,
            "contents": {"pool": [{"set": family_set}]}}
    return write_spine(tmp_path, [card("zz1-1")], [pack])


def test_a_build_is_the_same_every_time(tmp_path):
    whole = _spine(tmp_path)
    paths = dict(sets_path=tmp_path / "sets" / "sets.json", series_path=tmp_path / "sets" / "series.json")
    one = build.outputs(whole, META, **paths)
    assert one == build.outputs(whole, META, **paths)
    printing = one["AllPrintings.json"]["data"]["international/zz1-1~en"]
    assert printing["finishes"] == ["nonfoil"] and printing["setUuid"] == whole.sets["international/zz1"]["uuid"]
    assert printing["tournamentLegal"] is True


def test_invalid_data_stops_the_build_before_any_file_is_written(tmp_path):
    _spine(tmp_path, family_set="zz9")   # the pack's set is not in sets.json
    out = tmp_path / "dist"
    code = build.main(["--data", str(tmp_path / "data" / "sealed"), "--sets", str(tmp_path / "sets" / "sets.json"),
                       "--series", str(tmp_path / "sets" / "series.json"), "--cards", str(tmp_path / "data" / "cards"),
                       "--registry", str(tmp_path / "data" / "uuids"), "--out", str(out), "--date", "2026-11-27"])
    assert code == 1 and not out.exists()


def test_the_build_is_dated_by_the_data_not_the_day():
    assert build.data_date() == subprocess.run(
        ["git", "log", "-1", "--format=%cd", "--date=format-local:%Y-%m-%d", "--", "sets", "data",
         "mappings/formats.json", "mappings/mechanics.json", "mappings/illustrations.json"], cwd=ROOT,
        capture_output=True, text=True, env={**os.environ, "TZ": "UTC"}).stdout.strip()


def test_the_date_is_the_utc_day_of_the_commit(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "x.json").write_text("{}")
    late = {**os.environ, "GIT_AUTHOR_DATE": "2026-12-02T20:40:00-05:00", "GIT_COMMITTER_DATE": "2026-12-02T20:40:00-05:00"}
    for command in (["git", "init", "-q"], ["git", "add", "-A"],
                    ["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "data"]):
        subprocess.run(command, cwd=tmp_path, env=late, check=True)
    assert build.data_date(tmp_path) == "2026-12-03"


def test_the_assets_are_every_file_its_schemas_gzip_copies_and_their_sums(tmp_path):
    files = build.outputs(_spine(tmp_path), META, sets_path=tmp_path / "sets" / "sets.json",
                          series_path=tmp_path / "sets" / "series.json")
    assets = build.assets(files)
    assert assets == build.assets(files)   # the gzip copies hold no time
    shared = {"dataset_release.schema.json", "dataset_uuids.schema.json"}
    assert set(assets) == {*files, *shared, *(f"{n}.gz" for n in [*files, *shared]), "SHA256SUMS"}
    assert gzip.decompress(assets["Uuids.json.gz"]) == assets["Uuids.json"]
    assert gzip.decompress(assets["AllOracles.json.gz"]) == assets["AllOracles.json"]
    assert assets["dataset_release.schema.json"] == (release_schema.SHARED / "dataset_release.schema.json").read_bytes()
    sums = dict(reversed(line.split("  ")) for line in assets["SHA256SUMS"].decode().splitlines())
    assert set(sums) == set(assets) - {"SHA256SUMS"}
    assert all(hashlib.sha256(assets[n]).hexdigest() == h for n, h in sums.items())


def test_the_record_files_meet_the_shared_release_schema(tmp_path):
    files = build.outputs(_spine(tmp_path), META, sets_path=tmp_path / "sets" / "sets.json",
                          series_path=tmp_path / "sets" / "series.json")
    for name, shared in (("AllSets", "setsFile"), ("AllCards", "cardsFile"), ("AllPrintings", "printingsFile"),
                         ("AllProducts", "productsFile")):
        validator = Draft202012Validator({"$ref": f"dataset_release.schema.json#/$defs/{shared}"},
                                         registry=release_schema.registry())
        assert list(validator.iter_errors(files[f"{name}.json"])) == []
        assert "$id" not in files[f"{name}.schema.json"]
    uuids_schema = Draft202012Validator(release_schema.shared()["dataset_uuids.schema.json"],
                                        registry=release_schema.registry())
    assert list(uuids_schema.iter_errors(files["Uuids.json"])) == []
    # Standalone release files keep their own $id and meta.
    assert files["AllOracles.schema.json"]["$id"].endswith("/AllOracles.schema.json")
    assert files["AllOracles.json"]["meta"] == META
    assert files["AllUuids.schema.json"]["$id"].endswith("/AllUuids.schema.json")
    assert files["AllUuids.json"]["meta"] == META
    assert files["AllCards.json"]["meta"] == {**META, "contractVersion": 2}


def test_a_record_whose_id_is_not_its_key_is_refused():
    records = {"AllSets": {"international/zz1": {"id": "international/zz2"}},
               "AllCards": {"international/zz1-1": {"id": "international/zz1-1"}},
               "AllPrintings": {"international/zz1-1~en": {"id": "zz1-1~en"}}, "AllProducts": {"zz1-box:en": {}},
               "AllOracles": {"11111111-1111-5111-8111-111111111111": {"oracleId": "22222222-2222-5222-8222-222222222222"}}}
    assert release_schema.id_errors(records) == [
        "AllSets.json: international/zz1: id is international/zz2, not its key",
        "AllPrintings.json: international/zz1-1~en: id is zz1-1~en, not its key",
        "AllProducts.json: zz1-box:en: has no id",
        "AllOracles.json: 11111111-1111-5111-8111-111111111111: oracleId is 22222222-2222-5222-8222-222222222222, "
        "not 11111111-1111-5111-8111-111111111111"]


def test_a_loss_is_more_than_a_few_and_more_than_a_share():
    base = collections.Counter({"en releases": 100, "fr releases": 10, "sets": 3})
    assert check_losses.losses(base, collections.Counter({"en releases": 97, "fr releases": 7, "sets": 1})) == [
        "fr releases: 10 -> 7 (lost 3)"]
    assert check_losses.losses(base, collections.Counter({"en releases": 94, "fr releases": 10, "sets": 3})) == [
        "en releases: 100 -> 94 (lost 6)"]
    assert check_losses.losses(base, base + collections.Counter({"en releases": 50})) == []
    assert check_losses.changes(base, collections.Counter({"en releases": 150, "sets": 3, "de releases": 2})) == [
        "de releases: 0 -> 2", "en releases: 100 -> 150", "fr releases: 10 -> 0"]


def test_the_tally_counts_releases_per_language_and_families_per_set():
    count = check_losses.tally([Family(None, _family("zz1-pack", ("en", "fr")))],
                               {"international/zz1": {"languages": {"fr": {"name": "x", "logo": "y"}}}})
    assert count["en releases"] == 1 and count["fr releases"] == 1 and count["families in international/zz1"] == 1
    assert count["booster packs with a pool"] == 1 and count["fr set logos"] == 1


def test_the_pipeline_runs_each_importer_in_order_then_uuids_and_validate():
    steps = [[c[1].rsplit("/", 1)[-1], *c[2:]] for c in refresh.commands(refresh=True, online=True)]
    assert steps == [["import_tcgdex.py"], ["import_tcgplayer.py", "--refresh"], ["import_tcgplayer.py", "--category", "85", "--refresh"],
                     ["import_pokemon_card_jp.py", "--refresh"], ["import_pokepedia.py", "--refresh"],
                     ["import_sets.py", "--refresh"], ["import_pools.py", "--refresh"], ["uuids.py"],
                     ["validate.py", "--online"]]
    assert all(c[0] == sys.executable for c in refresh.commands(False, False))


@pytest.fixture
def catalog():
    pack = {"id": "xy1-booster-pack", "region": "international", "set": "xy1", "category": "booster_pack",
            "name": "p", "contents": {}, "releases": []}
    other = {**pack, "id": "xy3-booster-pack", "set": "xy3"}
    figure = {**pack, "id": "xy1-figure", "category": "other"}
    box = {**pack, "id": "xy1-box", "category": "collection_box",
           "contents": {"sealed": [{"product": "xy1-booster-pack", "count": 3}, {"product": "xy1-figure", "count": 1}],
                        "other": [{"name": "Coin", "count": 1}]},
           "releases": [{"language": "fr", "name": "Coffret", "sources": [import_pokepedia.PAGE + "Coffret"],
                         "contents": {"sealed": [{"product": "xy1-booster-pack", "count": 2},
                                                 {"product": "xy3-booster-pack", "count": 1}],
                                      "other": [{"name": "Black & White)", "count": 1}]}}]}
    return import_pokepedia.Catalog([Family(None, f) for f in (pack, other, figure, box)], {})


def test_a_french_release_follows_its_familys_contents_but_keeps_its_own_packs(catalog):
    changed = import_pokepedia.refresh_french_contents(catalog)
    box = catalog.by_id["xy1-box"].data
    assert [f.data["id"] for f in changed] == ["xy1-box"]
    assert box["releases"][0]["contents"] == {
        "sealed": [{"product": "xy1-booster-pack", "count": 2}, {"product": "xy3-booster-pack", "count": 1},
                   {"product": "xy1-figure", "count": 1}],
        "other": [{"name": "Coin", "count": 1}]}
    assert import_pokepedia.refresh_french_contents(catalog) == []
