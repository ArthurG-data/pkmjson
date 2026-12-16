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
    assert import_images.asset_language is spine.asset_language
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


class _FakeResponse:
    def __init__(self, status: int, headers: dict[str, str] | None = None) -> None:
        self.status = status
        self._headers = {k.lower(): v for k, v in (headers or {}).items()}

    def read(self) -> bytes:
        return b""

    def getheader(self, name: str) -> str | None:
        return self._headers.get(name.lower())


class _FakeConn:
    def __init__(self, outcomes: list[_FakeResponse | Exception]) -> None:
        self._outcomes = outcomes
        self.closed = False

    def request(self, method: str, path: str, headers: dict[str, str] | None = None) -> None:
        self.last_request = (method, path)

    def getresponse(self) -> _FakeResponse:
        item = self._outcomes.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def close(self) -> None:
        self.closed = True


def test_head_prober_statuses_and_retry(monkeypatch):
    def run_prober(outcomes: list[_FakeResponse | Exception]) -> tuple[bool | None, list[_FakeConn]]:
        conns: list[_FakeConn] = []
        queue = list(outcomes)

        def factory(host: str, timeout: float = 10.0) -> _FakeConn:
            c = _FakeConn(queue)
            conns.append(c)
            return c

        monkeypatch.setattr(import_images.http.client, "HTTPSConnection", factory)
        prober = import_images._HeadProber()
        return prober.exists("/en/me/30th/001/low.webp"), conns

    # 200 image/webp with non-zero length -> True
    ok, _ = run_prober([_FakeResponse(200, {"Content-Type": "image/webp", "Content-Length": "4321"})])
    assert ok is True

    # 200 with non-image content-type -> False
    ok, _ = run_prober([_FakeResponse(200, {"Content-Type": "text/html", "Content-Length": "100"})])
    assert ok is False

    # 200 with zero Content-Length -> False
    ok, _ = run_prober([_FakeResponse(200, {"Content-Type": "image/webp", "Content-Length": "0"})])
    assert ok is False

    # 404 and 410 -> definite False
    ok, _ = run_prober([_FakeResponse(404)])
    assert ok is False
    ok, _ = run_prober([_FakeResponse(410)])
    assert ok is False

    # 403 and 500 -> transient None (never permanently cached as negative)
    ok, conns = run_prober([_FakeResponse(403), _FakeResponse(403)])
    assert ok is None
    assert len(conns) == 2 and all(c.closed for c in conns)

    ok, conns = run_prober([_FakeResponse(503), _FakeResponse(503)])
    assert ok is None
    assert len(conns) == 2

    # Retry succeeds after dropped keep-alive connection
    ok, conns = run_prober([
        ConnectionResetError("peer closed"),
        _FakeResponse(200, {"Content-Type": "image/webp", "Content-Length": "999"}),
    ])
    assert ok is True
    assert len(conns) == 2 and conns[0].closed and not conns[1].closed


def _write_fixture(
    tmp_path: Path,
    raw_cards: list[dict],
    sets_data: dict[str, dict],
    cards_files: dict[tuple[str, str], list[dict]],
) -> tuple[Path, Path, Path]:
    dump = tmp_path / "dump"
    dump.mkdir(exist_ok=True)
    (dump / "series.jsonl").write_text("", encoding="utf-8")
    (dump / "sets.jsonl").write_text("", encoding="utf-8")
    (dump / "cards.jsonl").write_text("\n".join(json.dumps(c) for c in raw_cards) + "\n", encoding="utf-8")
    sets_path = tmp_path / "sets.json"
    sets_path.write_text(json.dumps(sets_data), encoding="utf-8")
    cards_root = tmp_path / "cards"
    for (region, set_id), cards in cards_files.items():
        d = cards_root / region
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{set_id}.json").write_text(
            json.dumps({"region": region, "set": set_id, "cards": cards}),
            encoding="utf-8",
        )
    return dump, sets_path, cards_root


def test_build_records_only_verified_missing_images_and_respects_cache(tmp_path: Path):
    raw_cards = [
        {"folder": "data-asia", "set": "SM8b", "setFile": "SM8b", "id": "SM8b-001", "localId": "001",
         "name": {"ja": "フシギダネ"}, "languages": ["ja"], "images": {}},
        {"folder": "data-asia", "set": "SM8b", "setFile": "SM8b", "id": "SM8b-002", "localId": "002",
         "name": {"ja": "フシギソウ"}, "languages": ["ja"], "images": {"ja": "https://assets.tcgdex.net/ja/SM/SM8b/002"}},
        {"folder": "data-asia", "set": "SM8b", "setFile": "SM8b", "id": "SM8b-003", "localId": "003",
         "name": {"ja": "フシギバナ"}, "languages": ["ja"], "images": {}},
    ]
    dump, sets_path, cards_root = _write_fixture(
        tmp_path,
        raw_cards,
        {"asia/SM8b": {"region": "asia", "set": "SM8b", "serie": "SM", "game": "tcg"}},
        {("asia", "SM8b"): [
            {"id": c["id"], "localId": c["localId"], "versions": [{"finishes": None, "printings": {"ja": {}}}]}
            for c in raw_cards
        ]},
    )

    probed: list[str] = []

    def stub_probe(path: str) -> bool | None:
        probed.append(path)
        return path == "/ja/SM/SM8b/001/low.webp"

    cache: dict[str, bool] = {}
    resolved, stats = import_images.build(dump, sets_path, cards_root, stub_probe, cache, workers=1)
    # SM8b-002 is already in upstream datas.json so it is neither probed nor written to mappings/images.json.
    assert sorted(probed) == ["/ja/SM/SM8b/001/low.webp", "/ja/SM/SM8b/003/low.webp"]
    assert resolved == {"asia/SM8b-001": ["ja"]}
    assert stats["probed"] == 2
    assert cache == {"/ja/SM/SM8b/001/low.webp": True, "/ja/SM/SM8b/003/low.webp": False}

    # Re-running with populated cache hits cache and performs zero new probes.
    probed.clear()
    resolved2, stats2 = import_images.build(dump, sets_path, cards_root, stub_probe, cache, workers=1)
    assert probed == []
    assert resolved2 == resolved
    assert stats2["cache_hits"] == 2


def test_build_preserves_previous_on_probe_error_and_main_refuses_overwrite(tmp_path: Path, monkeypatch):
    raw_cards = [
        {"folder": "data-asia", "set": "SM8b", "setFile": "SM8b", "id": f"SM8b-{i:03d}", "localId": f"{i:03d}",
         "name": {"ja": f"Card {i}"}, "languages": ["ja"], "images": {}}
        for i in range(1, 21)
    ]
    dump, sets_path, cards_root = _write_fixture(
        tmp_path,
        raw_cards,
        {"asia/SM8b": {"region": "asia", "set": "SM8b", "serie": "SM", "game": "tcg"}},
        {("asia", "SM8b"): [
            {"id": c["id"], "localId": c["localId"], "versions": [{"finishes": None, "printings": {"ja": {}}}]}
            for c in raw_cards
        ]},
    )

    previous = {"asia/SM8b-001": ["ja"], "asia/SM8b-002": ["ja"]}
    cache: dict[str, bool] = {}

    def flaky_probe(path: str) -> bool | None:
        if path.endswith("/001/low.webp"):
            return None  # transient outage: must preserve previous and stay out of cache
        if path.endswith("/002/low.webp"):
            return False  # confirmed 404: removed and cached as False
        return False

    resolved, stats = import_images.build(
        dump, sets_path, cards_root, flaky_probe, cache, previous=previous, workers=1,
    )
    assert resolved == {"asia/SM8b-001": ["ja"]}
    assert stats["errors"] == 1
    assert stats["preserved"] == 1
    assert "/ja/SM/SM8b/001/low.webp" not in cache
    assert cache["/ja/SM/SM8b/002/low.webp"] is False

    # main() must refuse to overwrite mappings/images.json and exit non-zero when any probe errors.
    out_path = tmp_path / "images.json"
    out_path.write_text(json.dumps({"cards": previous}), encoding="utf-8")
    cache_path = tmp_path / "cache.json"
    monkeypatch.setattr(import_images._HeadProber, "exists", lambda self, path: flaky_probe(path))

    rc = import_images.main([
        "--dump", str(dump),
        "--sets", str(sets_path),
        "--cards", str(cards_root),
        "--out", str(out_path),
        "--cache", str(cache_path),
        "--refresh",
        "--workers", "1",
    ])
    assert rc == 1
    assert read_json(out_path) == {"cards": previous}
    saved_cache = read_json(cache_path)
    assert "/ja/SM/SM8b/001/low.webp" not in saved_cache
    assert saved_cache["/ja/SM/SM8b/002/low.webp"] is False


def test_build_sampling_and_exhaustive_modes(tmp_path: Path):
    raw_cards = [
        {"folder": "data-asia", "set": "SM9", "setFile": "SM9", "id": f"SM9-{i:03d}", "localId": f"{i:03d}",
         "name": {"ja": f"Card {i}"}, "languages": ["ja"], "images": {}}
        for i in range(1, 21)
    ]
    dump, sets_path, cards_root = _write_fixture(
        tmp_path,
        raw_cards,
        {"asia/SM9": {"region": "asia", "set": "SM9", "serie": "SM", "game": "tcg"}},
        {("asia", "SM9"): [
            {"id": c["id"], "localId": c["localId"], "versions": [{"finishes": None, "printings": {"ja": {}}}]}
            for c in raw_cards
        ]},
    )

    # All 8 samples return False -> remaining 12 cards are skipped.
    probed: list[str] = []

    def all_missing(path: str) -> bool | None:
        probed.append(path)
        return False

    resolved, stats = import_images.build(dump, sets_path, cards_root, all_missing, {}, workers=1)
    assert resolved == {}
    assert len(probed) == 8
    assert stats["skipped_set_langs"] == 1
    assert stats["scanned_set_langs"] == 0

    # Exhaustive mode probes all 20 cards even when all return False.
    probed.clear()
    resolved_ex, stats_ex = import_images.build(
        dump, sets_path, cards_root, all_missing, {}, exhaustive=True, workers=1,
    )
    assert resolved_ex == {}
    assert len(probed) == 20
    assert stats_ex["skipped_set_langs"] == 0
    assert stats_ex["scanned_set_langs"] == 1

    # When one sample returns True, Phase 2 scans every remaining card without re-probing Phase 1 items.
    probed.clear()

    def first_exists(path: str) -> bool | None:
        probed.append(path)
        return path.endswith("/001/low.webp")

    resolved_hit, stats_hit = import_images.build(dump, sets_path, cards_root, first_exists, {}, workers=1)
    assert resolved_hit == {"asia/SM9-001": ["ja"]}
    assert len(probed) == 20
    assert len(set(probed)) == 20
    assert stats_hit["scanned_set_langs"] == 1


def test_build_respects_duplicate_set_id_overrides(tmp_path: Path, monkeypatch):
    # Two sets share raw set id "SV1"; duplicateSetIdOverrides remaps setFile "SV1b" -> card id "SV1b-001".
    monkeypatch.setattr(
        tcgdex,
        "load_set_metadata",
        lambda *a, **kw: {"duplicateSetIdOverrides": {"asia/SV1b": "SV1"}},
    )
    raw_cards = [
        {"folder": "data-asia", "set": "SV1", "setFile": "SV1b", "id": "SV1-001", "localId": "001",
         "name": {"ja": "A"}, "languages": ["ja"], "images": {"ja": "https://assets.tcgdex.net/ja/SV/SV1b/001"}},
        {"folder": "data-asia", "set": "SV1", "setFile": "SV1b", "id": "SV1-002", "localId": "002",
         "name": {"ja": "B"}, "languages": ["ja"], "images": {}},
    ]
    dump, sets_path, cards_root = _write_fixture(
        tmp_path,
        raw_cards,
        {"asia/SV1b": {"region": "asia", "set": "SV1b", "serie": "SV", "game": "tcg"}},
        {("asia", "SV1b"): [
            {"id": "SV1b-001", "localId": "001", "versions": [{"finishes": None, "printings": {"ja": {}}}]},
            {"id": "SV1b-002", "localId": "002", "versions": [{"finishes": None, "printings": {"ja": {}}}]},
        ]},
    )

    probed: list[str] = []

    def stub_probe(path: str) -> bool | None:
        probed.append(path)
        return True

    resolved, _ = import_images.build(dump, sets_path, cards_root, stub_probe, {}, workers=1)
    assert probed == ["/ja/SV/SV1b/002/low.webp"]
    assert resolved == {"asia/SV1b-002": ["ja"]}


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


def test_import_tcgdex_build_applies_images_map_by_card_key(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(tcgdex, "load_set_stamps", lambda *a, **kw: {})
    dump = tmp_path / "dump"
    dump.mkdir()
    (dump / "series.jsonl").write_text(
        json.dumps({"folder": "data", "id": "me", "file": "Mega", "name": {"en": "Mega Evolution"}}) + "\n",
        encoding="utf-8",
    )
    (dump / "sets.jsonl").write_text(
        json.dumps({
            "folder": "data", "id": "30th", "file": "30th", "serie": "me", "serieFile": "Mega",
            "name": {"en": "30th Anniversary", "fr": "30e Anniversaire"},
            "releaseDate": "2026-01-01", "cardCount": {"official": 1},
        }) + "\n",
        encoding="utf-8",
    )
    (dump / "cards.jsonl").write_text(
        json.dumps({
            "folder": "data", "set": "30th", "setFile": "30th", "id": "30th-001", "localId": "001",
            "category": "Pokemon", "name": {"en": "Pikachu", "fr": "Pikachu"},
            "languages": ["en", "fr"], "images": {}, "legacyVariants": True, "variants": {"normal": True},
        }) + "\n",
        encoding="utf-8",
    )
    sets_path = tmp_path / "sets.json"
    sets_path.write_text("{}", encoding="utf-8")

    _, _, card_files, _, _ = import_tcgdex.build(
        dump, sets_path, {},
        set_metadata={"setTypes": {"international/30th": "special"}, "markets": {"international/30th": "international"}},
        finishes_map={},
        images_map={"international/30th-001": ("fr", "en")},
    )
    cards = card_files[("international", "30th")]["cards"]
    assert len(cards) == 1
    assert cards[0]["imageLanguages"] == ["en", "fr"]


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
