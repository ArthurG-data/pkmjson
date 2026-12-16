"""Validate the whole dataset: the products, the card spine, sets/, the mappings and the UUID registry. Exit 1 on any
problem.

    python tools/validate.py              # schemas, ids, layout, nested products, links to the spine, UUIDs, and
                                          # each release record's id against its key
    python tools/validate.py --since REF  # also: no UUID data/uuids/ gave at git ref REF was dropped or changed
    python tools/validate.py --online     # also check every product's cards against the TCGdex API
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import illustrations
import legality
import mechanics
import release_schema
import spine
import uuids
from pkmjson import CARDS, SEALED, SERIES, SETS, UUIDS, file_errors, validate, validate_cards

MISSING_UUID_MARKERS = (
    "'uuid' is a required property",
    "'oracleId' is a required property",
    "'illustrationId' is a required property",
    "has no uuid",
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data", default=SEALED, type=Path)
    parser.add_argument("--cards", default=CARDS, type=Path)
    parser.add_argument("--sets", default=SETS, type=Path)
    parser.add_argument("--series", default=SERIES, type=Path)
    parser.add_argument("--registry", default=UUIDS, type=Path)
    parser.add_argument("--since", metavar="REF", help="git ref whose data/uuids/ the current one must extend")
    parser.add_argument("--online", action="store_true", help="check cards against the TCGdex API")
    args = parser.parse_args(argv)
    whole = uuids.Spine.load(args.data, args.series, args.sets, args.cards, args.registry)
    errors = file_errors(args.sets, registry=args.registry, series_path=args.series)
    errors += validate(whole.families, args.data, sets=whole.sets)
    if not errors:
        errors += spine.errors(whole, uuids.load_registry(args.registry))
    if not errors:
        errors += (spine.oracle_split_errors(whole) + spine.trainer_energy_name_errors(whole)
                   + spine.language_integrity_errors(whole) + spine.set_metadata_errors(whole)
                   + spine.variant_hygiene_errors(whole) + spine.finishes_errors(whole)
                   + spine.images_errors(whole) + legality.format_errors(whole)
                   + mechanics.mechanics_errors(whole) + illustrations.illustration_errors(whole))
    if not errors:
        errors += release_schema.id_errors(spine.release_records(whole))
    if args.since:
        errors += uuids.history_errors(uuids.registry_at(args.since), uuids.load_registry(args.registry))
        if args.cards.resolve() == CARDS.resolve():
            errors += illustrations.disjoint_uuid_errors_since(args.since, whole.cards)
    if not errors and args.online:
        errors = validate_cards(whole.families, args.data)
    if any(any(m in err for m in MISSING_UUID_MARKERS) for err in errors):
        if not any("tools/uuids.py" in err and "import chain" in err for err in errors):
            errors.append("records are missing UUIDs: run the import chain (tools/refresh.py), then tools/uuids.py")
    for error in errors:
        print(error, file=sys.stderr)
    if not errors:
        for label, tool, stale in (
            ("mappings/finishes.json", "tools/import_finishes.py", spine.stale_finishes(whole)),
            ("mappings/images.json", "tools/import_images.py", spine.stale_images(whole)),
        ):
            if stale:
                sample = ", ".join(stale[:5])
                suffix = f" (+{len(stale) - 5} more)" if len(stale) > 5 else ""
                print(
                    f"warning: {label} has {len(stale)} stale key(s) absent from the spine "
                    f"({sample}{suffix}); re-run {tool} to prune",
                    file=sys.stderr,
                )
    cards = sum(len(b["cards"]) for b in whole.cards.values())
    vc = spine.variant_completeness_stats(whole)
    by_reg = ", ".join(f"{r}: {d['null']}" for r, d in sorted(vc["byRegion"].items()))
    print(f"{len(whole.sets)} sets, {cards} cards, {len(whole.families)} products, "
          f"{vc['nullFinishVersions']}/{vc['totalVersions']} versions with finishes=null "
          f"({vc['setsWithNullFinishes']} sets; {by_reg}), {len(errors)} problems")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
