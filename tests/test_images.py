"""Tests for verified live image languages mapping (mappings/images.json, tools/import_images.py, tcgdex/spine)."""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import import_images
import import_tcgdex
import spine
import tcgdex
import uuids
from pkmjson import CARDS, MAPPINGS, ROOT, SEALED, SERIES, SETS, UUIDS, read_json


def _dummy_spine(cards_by_set: dict[str, dict], sets_by_key: dict[str, dict]) -> uuids.Spine:
    return uuids.Spine(families=[], series={}, sets=sets_by_key, cards=cards_by_set)


def test_asset_language_and_path():
    assert import_images.asset_language("me", "en") == "en"
    assert import_images.asset_language("tcgp", "pt") == "pt-br"
    assert import_images.asset_language("sv", "pt") == "pt"
    assert import_images.asset_path("SM", "SM8b", "206", "ja") == "/ja/SM/SM8b/206/low.webp"
    assert import_images.asset_path("tcgp", "A4", "001", "pt") == "/pt-br/tcgp/A4/001/low.webp"


def test_sample_indices():
    assert import_images.sample_indices(5, max_samples=8) == [0, 1, 2, 3, 4]
    idx = import_images.sample_indices(100, max_samples=8)
    assert len(idx) == 8
    assert idx[0] == 0
    assert idx[-1] == 99


def test_build_records_only_verified_missing_images_and_respects_cache(tmp_path: Path):
    dump = tmp_path / "dump"
    dump.mkdir()
    (dump / "series.jsonl").write_text("", encoding="utf-8")
    (dump / "sets.jsonl").write_text("", encoding="utf-8")
    raw_cards = [
        {"folder": "data-asia", "set": "SM8b", "setFile": "SM8b", "id": "SM8b-001", "localId": "001",
         "name": {"ja": "フシギダネ"}, "languages": ["ja"], "images": {}},
        {"folder": "data-asia", "set": "SM8b", "setFile": "SM8b", "id": "SM8b-002", "localId": "002",
         "name": {"ja": "フシギソウ"}, "languages": ["ja"], "images": {"ja": "https://assets.tcgdex.net/ja/SM/SM8b/002"}},
        {"folder": "data-asia", "set": "SM8b", "setFile": "SM8b", "id": "SM8b-003", "localId": "003",
         "name": {"ja": "フシギバナ"}, "languages": ["ja"], "images": {}},
    ]
    (dump / "cards.jsonl").write_text("\n".join(json.dumps(c) for c in raw_cards) + "\n", encoding="utf-8")

    sets_path = tmp_path / "sets.json"
    sets_path.write_text(json.dumps({
        "asia/SM8b": {"region": "asia", "set": "SM8b", "serie": "SM", "game": "tcg"},
    }), encoding="utf-8")

    cards_dir = tmp_path / "cards" / "asia"
    cards_dir.mkdir(parents=True)
    (cards_dir / "SM8b.json").write_text(json.dumps({
        "region": "asia",
        "set": "SM8b",
        "cards": [
            {"id": c["id"], "localId": c["localId"], "versions": [{"finishes": None, "printings": {"ja": {}}}]}
            for c in raw_cards
        ],
    }), encoding="utf-8")

    probed: list[str] = []

    def stub_probe(path: str) -> bool | None:
        probed.append(path)
        return path == "/ja/SM/SM8b/001/low.webp"

    cache: dict[str, bool] = {}
    resolved, stats = import_images.build(dump, sets_path, tmp_path / "cards", stub_probe, cache, workers=1)
    # SM8b-002 is already in upstream datas.json so it is neither probed nor written to mappings/images.json.
    assert sorted(probed) == ["/ja/SM/SM8b/001/low.webp", "/ja/SM/SM8b/003/low.webp"]
    assert resolved == {"asia/SM8b-001": ["ja"]}
    assert stats["probed"] == 2
    assert cache == {"/ja/SM/SM8b/001/low.webp": True, "/ja/SM/SM8b/003/low.webp": False}

    # Re-running with populated cache hits cache and performs zero new probes.
    probed.clear()
    resolved2, stats2 = import_images.build(dump, sets_path, tmp_path / "cards", stub_probe, cache, workers=1)
    assert probed == []
    assert resolved2 == resolved
    assert stats2["cache_hits"] == 2


def test_card_record_unions_extra_images_and_filters_to_card_languages():
    card = {
        "id": "30th-001",
        "localId": "001",
        "category": "Pokemon",
        "name": {"en": "Bulbasaur", "fr": "Bulbizarre"},
        "languages": ["en", "fr"],
        "images": {"en": "https://assets.tcgdex.net/en/me/30th/001"},
        "legacyVariants": True,
        "variants": {"normal": True},
    }
    promo_map = tcgdex.load_promo_map()
    rec = import_tcgdex.card_record(
        card, "international", promo_map, Counter(), extra_images=("fr", "de"),
    )
    # 'de' is ignored because it is not in card["languages"]; canonical order of card["languages"] is preserved.
    assert rec["imageLanguages"] == ["en", "fr"]


def test_images_errors_accepts_live_mapping():
    cfg_path = MAPPINGS / "images.json"
    assert cfg_path.exists()
    whole = uuids.Spine.load(SEALED, SERIES, SETS, CARDS, UUIDS)
    assert spine.images_errors(whole) == []
    assert spine.stale_images(whole) == []
    cards = read_json(cfg_path)["cards"]
    assert len(cards) > 4000
    assert cards["asia/SM8b-206"] == ["ja"]
    assert "en" in cards["international/30th-001"]


def test_images_errors_rejects_unsorted_and_tolerates_stale_keys(tmp_path: Path):
    sets = {"international/30th": {"region": "international", "set": "30th", "game": "tcg"}}
    cards = {"international/30th": {"region": "international", "set": "30th", "cards": [{"id": "30th-001"}]}}
    whole = _dummy_spine(cards, sets)

    bad = tmp_path / "images.json"
    bad.write_text(json.dumps({
        "cards": {
            "international/30th-001": ["fr", "en"],
            "international/30th-999": ["en"],
        },
    }), encoding="utf-8")

    errs = spine.images_errors(whole, path=bad)
    assert any("must be sorted" in e for e in errs)
    assert not any("30th-999" in e for e in errs)
    assert spine.stale_images(whole, path=bad) == ["international/30th-999"]


def test_images_schema_present():
    assert (ROOT / "schema" / "images.schema.json").exists()
