"""Write the release assets to dist/: the release files, the schema of each, the two shared schemas, a gzip copy of
each and SHA256SUMS.

    uv run python tools/build.py --version 0.2.0 [--date 2026-11-27]

The release files are AllSets, AllOracles, AllCards, AllPrintings, AllProducts, Uuids, AllUuids and AllTranslations,
each with its schema beside it (AllSets.schema.json, ...; Uuids.json's is dataset_uuids.schema.json). The four record
files' schemas extend dataset_release.schema.json, and a release ships both shared schemas as schema/release/ copies
them (tools/release_schema.py). AllOracles is the Scryfall-style oracle_cards file, one record per oracleId. Uuids.json
is the UUID registry in the shape the four datasets share (tools/uuids_file.py). AllUuids is the registry as pkmjson
published it before, unchanged until its readers have moved. SHA256SUMS lists every other asset, one line each.

It refuses to build invalid data, or a file its schema does not describe, and then writes nothing: dist/ holds the
files of one build or of none. meta.sources names the TCGdex commit the cards come from.

meta.date is the date of the data, not of the build: by default the UTC day of the last commit that changed sets/,
data/ or mappings/formats.json, so building one commit twice, on any day and in any timezone, writes the same bytes
and the same SHA256SUMS. That needs the commit history: a release job checks out all of it.
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import hashlib
import json
import subprocess
import sys
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

import net
import release_schema
import spine
import uuids
import uuids_file
from pkmjson import (
    CARDS,
    MAPPINGS,
    ROOT,
    SEALED,
    SERIES,
    SETS,
    TRANSLATIONS,
    UUIDS,
    dumps,
    file_errors,
    read_json,
    validate,
)

DIST = ROOT / "dist"


class Invalid(Exception):
    """The data or the files built from it are not valid: nothing is written."""


def data_date(root: Path = ROOT) -> str:
    """The UTC day of the last commit that changed sets/, data/, mappings/formats.json, mappings/mechanics.json, or
    mappings/illustrations.json; today when git cannot say. A commit made at 20:40 -05:00 on 2 December is dated 3 December."""
    try:
        shown = subprocess.run(
            ["git", "log", "-1", "--format=%ct", "--", "sets", "data", "mappings/formats.json",
             "mappings/mechanics.json", "mappings/illustrations.json"],
            cwd=root, capture_output=True, text=True, check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        shown = ""
    if not shown:
        return dt.datetime.now(dt.UTC).date().isoformat()
    return dt.datetime.fromtimestamp(int(shown), dt.UTC).date().isoformat()


def _capped(name: str, found: list[str], most: int = release_schema.MAX_ERRORS) -> list[str]:
    return found[:most] + ([f"{name}: and {len(found) - most} more"] if len(found) > most else [])


def outputs(whole: uuids.Spine, meta: dict, sets_path: Path = SETS, series_path: Path = SERIES,
            translations_path: Path = TRANSLATIONS) -> dict[str, dict]:
    """{file name: document} for every release file and schema, or Invalid."""
    errors = file_errors(sets_path, registry=whole.registry_path, series_path=series_path,
                         translations_path=translations_path)
    errors += validate(whole.families, whole.sealed_path, sets=whole.sets)
    registry = uuids.load_registry(whole.registry_path)
    if not errors:
        errors = spine.errors(whole, registry)
    if errors:
        raise Invalid("refusing to build:\n" + "\n".join(errors[:50]))
    data = spine.release_records(whole)
    cards, prints = data["AllCards"], data["AllPrintings"]
    registry_file, now = uuids_file.build(whole, data, registry, meta)
    data["AllUuids"] = spine.all_uuids(whole.sets, cards, prints, data["AllProducts"], whole.series)
    data["AllTranslations"] = read_json(translations_path)
    documents = {**release_schema.documents(data, meta),
                 **{name: {"meta": meta, "data": records}
                    for name, records in data.items() if name not in release_schema.RECORD_FILES}}
    schemas = release_schema.schemas()
    errors = release_schema.id_errors(data)
    for name, doc in documents.items():
        validator = Draft202012Validator(schemas[name], registry=release_schema.registry(),
                                         format_checker=FormatChecker())
        errors += _capped(f"{name}.json", [f"{name}.json: {e.json_path}: {e.message}" for e in validator.iter_errors(doc)])
    errors += uuids_file.errors(registry_file, now)
    if errors:
        raise Invalid("refusing to build: the release files do not match their schemas:\n" + "\n".join(errors[:50]))
    return {**{f"{n}.json": d for n, d in documents.items()}, "Uuids.json": registry_file,
            **{f"{n}.schema.json": s for n, s in schemas.items()}}


def assets(files: dict[str, dict]) -> dict[str, bytes]:
    """{asset name: bytes} for everything a release attaches: each file of outputs(), the shared schemas as
    schema/release/ holds them, a gzip copy of each, and SHA256SUMS, one line per other asset. The gzip copies hold
    no time and no file name, so the same files always give the same bytes."""
    # The schemas indented, the data compact: AllPrintings alone is over 100 MB indented.
    out = {name: (dumps(doc) if name.endswith(".schema.json")
                  else json.dumps(doc, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
           for name, doc in files.items()}
    out |= {name: (release_schema.SHARED / name).read_bytes() for name in release_schema.SHARED_FILES}
    out |= {f"{name}.gz": gzip.compress(data, mtime=0) for name, data in out.items()}
    out["SHA256SUMS"] = "".join(f"{hashlib.sha256(data).hexdigest()}  {name}\n"
                                for name, data in sorted(out.items())).encode("utf-8")
    return out


def sources() -> dict[str, str]:
    """The snapshot each source was read at, as mappings/sources.json pins it."""
    pinned = read_json(MAPPINGS / "sources.json")
    return {"tcgdex": pinned["tcgdex"]["commit"]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data", default=SEALED, type=Path)
    parser.add_argument("--sets", default=SETS, type=Path)
    parser.add_argument("--series", default=SERIES, type=Path)
    parser.add_argument("--cards", default=CARDS, type=Path)
    parser.add_argument("--registry", default=UUIDS, type=Path)
    parser.add_argument("--translations", default=TRANSLATIONS, type=Path)
    parser.add_argument("--out", default=DIST, type=Path)
    parser.add_argument("--version", default="0.0.0-dev")
    parser.add_argument("--date", type=dt.date.fromisoformat, help="meta.date; default: the day sets/ or data/ last changed")
    args = parser.parse_args(argv)
    meta = {"version": args.version, "date": args.date.isoformat() if args.date else data_date(),
            "sources": sources()}
    try:
        files = outputs(uuids.Spine.load(args.data, args.series, args.sets, args.cards, args.registry), meta,
                        args.sets, args.series, args.translations)
    except Invalid as error:
        print(error, file=sys.stderr)
        return 1
    written = assets(files)
    args.out.mkdir(parents=True, exist_ok=True)
    for name, data in written.items():
        net.write_atomic(args.out / name, data)
    counts = {name: len(files[f"{name}.json"]["data"]) for name in (*release_schema.RECORD_FILES, "AllOracles")}
    retired = sum(e.get("status") == "retired" for kind in files["Uuids.json"]["data"].values() for e in kind.values())
    print(", ".join(f"{n} {name}" for name, n in counts.items()) + f", {retired} retired UUIDs, "
          f"{len(written)} assets dated {meta['date']} -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
