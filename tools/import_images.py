"""Build mappings/images.json: verified live assets.tcgdex.net image languages omitted from datas.json.

    uv run python tools/import_images.py [--dump .cache/tcgdex] [--refresh] [--exhaustive] [--dry-run]

TCGdex's ``assets.tcgdex.net/datas.json`` index (read by ``tools/dump_tcgdex.ts``) omits several thousand live card
images that actually return HTTP 200 ``image/webp`` on ``assets.tcgdex.net`` (including Japanese Sun & Moon / Sword &
Shield / Mega sets such as SM1..SM12a, SM8b, S5I..S8b, M1S, M4, plus international 30th, me06, mep, A4 fr, swshp).

This tool probes ``HEAD https://assets.tcgdex.net/<asset_lang>/<serie>/<set>/<localId>/low.webp`` for cards whose
languages are absent from upstream ``datas.json``. By default, zero-coverage ``(set, lang)`` pairs with more than 12
missing cards are pre-sampled at up to 8 evenly spaced cards and scanned in full only if at least one sample is live
(pass ``--exhaustive`` to probe every missing ``(card, lang)`` without pre-sampling). Probe results (200 vs 404/410)
are cached in ``.cache/tcgdex_image_probes.json``; cached negatives require ``--refresh`` to re-check if TCGdex later
uploads images. Verified live ``<region>/<card id> -> [languages]`` are written to ``mappings/images.json`` (refusing
to overwrite if any probe errored), and ``tools/import_tcgdex.py`` merges them as a union with upstream ``datas.json``
(restricted to the card's own canonical ``languages``) so ``daily.yml`` stays 100% offline.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import http.client
import sys
import threading
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import tcgdex
from pkmjson import CARDS, MAPPINGS, ROOT, SETS, asset_language, read_json, write_json

ASSETS_HOST = "assets.tcgdex.net"
OUT_PATH = MAPPINGS / "images.json"
DEFAULT_CACHE = ROOT / ".cache" / "tcgdex_image_probes.json"
USER_AGENT = "pkmjson/0.5 (+https://github.com/ArthurG-data/pkmjson)"


def asset_path(serie: str, set_id: str, local_id: str, lang: str) -> str:
    return f"/{asset_language(serie, lang)}/{serie}/{set_id}/{local_id}/low.webp"


def sample_indices(count: int, max_samples: int = 8) -> list[int]:
    """Up to ``max_samples`` evenly spaced indices covering ``[0, count - 1]``."""
    if count <= max_samples:
        return list(range(count))
    return sorted({round(i * (count - 1) / (max_samples - 1)) for i in range(max_samples)})


class _HeadProber:
    """Thread-safe keep-alive HTTPS HEAD prober for ``assets.tcgdex.net``."""

    def __init__(self, host: str = ASSETS_HOST, timeout: float = 10.0) -> None:
        self._host = host
        self._timeout = timeout
        self._local = threading.local()

    def _conn(self) -> http.client.HTTPSConnection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = http.client.HTTPSConnection(self._host, timeout=self._timeout)
            self._local.conn = conn
        return conn

    def _reset(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
            self._local.conn = None

    def exists(self, path: str) -> bool | None:
        """Return True for HTTP 200 image/* with non-zero length, False for 404/410, None on transient error."""
        for attempt in range(2):
            try:
                conn = self._conn()
                conn.request("HEAD", path, headers={"User-Agent": USER_AGENT})
                resp = conn.getresponse()
                resp.read()
                if resp.status == 200:
                    ctype = (resp.getheader("Content-Type") or "").lower()
                    clen = resp.getheader("Content-Length")
                    size_ok = clen is None or (clen.isdigit() and int(clen) > 0)
                    return ctype.startswith("image/") and size_ok
                if resp.status in (404, 410):
                    return False
                self._reset()
            except Exception:
                self._reset()
                if attempt == 1:
                    return None
        return None


def _load_upstream_images(dump: Path) -> dict[str, set[str]]:
    """<region>/<card id> -> canonical image languages already present in the TCGdex dump (datas.json)."""
    id_overrides = tcgdex.load_set_metadata().get("duplicateSetIdOverrides") or {}
    _, _, raw_cards = tcgdex.load_dump(dump)
    out: dict[str, set[str]] = defaultdict(set)
    for raw in raw_cards:
        region = tcgdex.region_of(raw["folder"])
        set_id = raw["set"]
        card_id = raw["id"]
        if id_overrides.get(f"{region}/{raw['setFile']}") == set_id:
            set_id = raw["setFile"]
            card_id = f"{set_id}-{raw['localId']}"
        norm = tcgdex.normalize_card_languages(raw)
        imgs = norm.get("images") or {}
        if isinstance(imgs, dict):
            out[f"{region}/{card_id}"].update(imgs.keys())
    return out


def build(
    dump: Path,
    sets_path: Path,
    cards_dir: Path,
    probe_fn: Callable[[str], bool | None],
    cache: dict[str, bool] | None = None,
    *,
    previous: Mapping[str, Sequence[str]] | None = None,
    exhaustive: bool = False,
    workers: int = 16,
) -> tuple[dict[str, list[str]], Counter]:
    """Probe missing card-language image URLs and return ({card_key: sorted_langs}, stats)."""
    sets = read_json(sets_path)
    upstream = _load_upstream_images(dump)
    probe_cache = {} if cache is None else cache
    prev_langs = {ck: set(langs) for ck, langs in (previous or {}).items()}
    stats: Counter = Counter()

    # Group missing (card_key, serie, set_id, local_id) by (skey, lang) and track whether upstream or previous has any.
    missing_by_set_lang: dict[tuple[str, str], list[tuple[str, str, str, str]]] = defaultdict(list)
    active_set_lang: set[tuple[str, str]] = set()

    for path in sorted(cards_dir.rglob("*.json")):
        body = read_json(path)
        region, set_id = body["region"], body["set"]
        skey = f"{region}/{set_id}"
        serie = (sets.get(skey) or {}).get("serie")
        if not serie:
            continue
        for card in body["cards"]:
            card_key = f"{region}/{card['id']}"
            up_langs = upstream.get(card_key, set())
            prev_card_langs = prev_langs.get(card_key, set())
            # A language with its own number is left out: TCGdex files another card's image under this card's number.
            card_langs = list(dict.fromkeys(lang for v in card["versions"] for lang, own in v["printings"].items()
                                            if "localId" not in own))
            for lang in card_langs:
                if lang in up_langs:
                    active_set_lang.add((skey, lang))
                else:
                    missing_by_set_lang[skey, lang].append((card_key, serie, set_id, card["localId"]))
                    if lang in prev_card_langs:
                        active_set_lang.add((skey, lang))

    def _run_batch(items: list[tuple[str, str, str]]) -> list[tuple[str, str, bool | None]]:
        """items: [(card_key, lang, url_path)]."""
        results: list[tuple[str, str, bool | None]] = []
        to_fetch: list[tuple[str, str, str]] = []
        for ck, lang, upath in items:
            if upath in probe_cache:
                stats["cache_hits"] += 1
                results.append((ck, lang, probe_cache[upath]))
            else:
                to_fetch.append((ck, lang, upath))
        if to_fetch:
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
                futs = {ex.submit(probe_fn, upath): (ck, lang, upath) for ck, lang, upath in to_fetch}
                for fut in concurrent.futures.as_completed(futs):
                    ck, lang, upath = futs[fut]
                    ok = fut.result()
                    if ok is not None:
                        probe_cache[upath] = ok
                        stats["probed"] += 1
                    else:
                        stats["errors"] += 1
                    results.append((ck, lang, ok))
        return results

    found: dict[str, set[str]] = defaultdict(set)
    full_scan_sets: set[tuple[str, str]] = set()
    preprobe_items: list[tuple[tuple[str, str], str, str, str]] = []

    for (skey, lang), entries in sorted(missing_by_set_lang.items()):
        if exhaustive or (skey, lang) in active_set_lang or len(entries) <= 12:
            full_scan_sets.add((skey, lang))
        else:
            for idx in sample_indices(len(entries), max_samples=8):
                ck, serie, sid, lid = entries[idx]
                preprobe_items.append(((skey, lang), ck, lang, asset_path(serie, sid, lid, lang)))

    # Phase 1: sample-probe zero-coverage (set, lang) pairs to identify sets with live images.
    attempted_phase1: set[tuple[str, str]] = set()
    if preprobe_items:
        pre_map = {(ck, lang): sl for sl, ck, lang, _ in preprobe_items}
        for ck, lang, ok in _run_batch([(ck, lang, upath) for _, ck, lang, upath in preprobe_items]):
            attempted_phase1.add((ck, lang))
            if ok:
                full_scan_sets.add(pre_map[ck, lang])
                found[ck].add(lang)

    stats["skipped_set_langs"] = len(missing_by_set_lang) - len(full_scan_sets)
    stats["scanned_set_langs"] = len(full_scan_sets)

    # Phase 2: probe every remaining missing card in active (set, lang) pairs.
    remaining: list[tuple[str, str, str]] = []
    for sl in sorted(full_scan_sets):
        skey, lang = sl
        for ck, serie, sid, lid in missing_by_set_lang[sl]:
            if (ck, lang) not in attempted_phase1:
                remaining.append((ck, lang, asset_path(serie, sid, lid, lang)))

    for ck, lang, ok in _run_batch(remaining):
        if ok:
            found[ck].add(lang)
        elif ok is None and lang in prev_langs.get(ck, ()):
            found[ck].add(lang)
            stats["preserved"] += 1

    resolved = {ck: sorted(langs) for ck, langs in sorted(found.items()) if langs}
    stats["resolved_cards"] = len(resolved)
    stats["resolved_printings"] = sum(len(v) for v in resolved.values())
    return resolved, stats


def _diff_summary(previous: Mapping[str, list[str]], current: Mapping[str, list[str]]) -> str:
    added = len(current.keys() - previous.keys())
    removed = len(previous.keys() - current.keys())
    changed = sum(1 for k in previous.keys() & current.keys() if previous[k] != current[k])
    return f"+{added} added, -{removed} removed, ~{changed} changed"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dump", default=tcgdex.DUMP, type=Path)
    parser.add_argument("--sets", default=SETS, type=Path)
    parser.add_argument("--cards", default=CARDS, type=Path)
    parser.add_argument("--out", default=OUT_PATH, type=Path)
    parser.add_argument("--cache", default=DEFAULT_CACHE, type=Path)
    parser.add_argument("--refresh", action="store_true", help="ignore cached probe results and re-probe assets.tcgdex.net")
    parser.add_argument("--exhaustive", action="store_true", help="probe every missing (card, lang) without set pre-sampling")
    parser.add_argument("--workers", type=int, default=16)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if not (args.dump / "cards.jsonl").exists():
        print(f"no TCGdex dump in {args.dump}: run tools/sync_tcgdex.sh", file=sys.stderr)
        return 1
    cache: dict[str, bool] = {}
    if not args.refresh and args.cache.exists():
        raw_cache = read_json(args.cache)
        if isinstance(raw_cache, dict):
            cache = {k: bool(v) for k, v in raw_cache.items()}
    previous = (read_json(args.out).get("cards") or {}) if args.out.exists() else {}
    prober = _HeadProber()
    cards, stats = build(
        args.dump, args.sets, args.cards, prober.exists, cache,
        previous=previous, exhaustive=args.exhaustive, workers=args.workers,
    )
    args.cache.parent.mkdir(parents=True, exist_ok=True)
    write_json(args.cache, dict(sorted(cache.items())), indent=0)
    summary = ", ".join(f"{k}={v}" for k, v in sorted(stats.items()))
    print(f"verified {len(cards)} cards / {stats['resolved_printings']} card-languages ({summary})")
    if previous:
        print(f"diff against {args.out}: {_diff_summary(previous, cards)}")
    if stats["errors"]:
        print(
            f"aborting write to {args.out}: {stats['errors']} probe error(s); re-run to retry failed URLs",
            file=sys.stderr,
        )
        return 1
    if args.dry_run:
        return 0
    write_json(args.out, {"cards": cards}, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
