# Handoff to AutoMana: pkmjson's Uuids.json and release files (contract version 2, additive part)

For the session working in the AutoMana repository. It covers pkmjson issue 13 (`Uuids.json`, registry format
version 1) and the additive part of issue 15 (release files, wrapper and record ids, contract version 2). AutoMana has
nothing to change first: every change is a new file or a new field. It reads `AllUuids.json` as it did, and that file
does not change.

Every AutoMana path below is on `origin/dev` at commit `73c9ca279`. Read it with `git show origin/dev:<path>`; a line
number may have moved.

## Which release carries it

The first release after the pull request merges. pkmjson's `publish` job releases a patch when a merge leaves `sets/`,
`data/` or `mappings/sources.json` different from the latest release. The pull request adds the recorded successors to
`data/uuids/`, so merging it releases the next patch (v0.4.1 if nothing else is released first). The latest release
today is v0.4.0.

## What changes in the release

New files:

- `Uuids.json`, the registry in the shape the four datasets share: `{"meta": {"version", "date", "sources",
  "uuidsVersion": 1}, "data": {kind: {uuid: entry}}}`. The kinds are the contract's `printings`, `oracles`, `sets`
  and `products`, and pkmjson's own `cards`, `series` and `productFamilies`. `products` are the records of
  `AllProducts.json`: one product in one language, what `AllUuids.json` calls `productReleases`. `productFamilies`
  are the families `AllUuids.json` leaves out.
  - A live entry's `id` is the record's key: `international/svp-159~fr` for a printing, `international/sv08` for a
    set, `sv08-etb:fr` for a product. An oracle's `id` is its fingerprint (the sha1 of its rules text), not meant to be
    parsed.
  - 1,439 printings have `aliases`, the ids they had before. All are printings of sets the whole of which carries a
    stamp (30th Celebration, 25th Celebration, McDonald's), which lost the stamp's suffix when it left the version
    key: `international/30th-009~pt~30th-anniversary` is now `international/30th-009~pt`.
  - 669 UUIDs are retired, each with one successor: 503 printings TCGdex re-described in its data at f4c5c759 (it
    dropped the galaxy foil of the base sets' variants, and gave some plain cards a rainbow or gold foil, which changed
    their variant ids) and 166 oracles whose cards all sit in another oracle now, after TCGdex changed their text or pkmjson's grouping
    joined them. A retired printing keeps its `id` and
    its card's `oracleId`.
- `dataset_release.schema.json` and `dataset_uuids.schema.json`, copies of AutoMana's `docs/architecture/` files, byte
  for byte.
- A `.gz` of every JSON file (gzip with no time and no name, so a rebuild gives the same bytes), and `SHA256SUMS`.

New fields:

- Every set in `AllSets.json` has `id`, its key (`international/sv08`).
- Every product in `AllProducts.json` has `id`, its key (`sv08-etb:fr`).

Changed:

- `AllSets.schema.json`, `AllCards.schema.json`, `AllPrintings.schema.json` and `AllProducts.schema.json` now extend
  `dataset_release.schema.json` and have no `$id`.
- `meta.date` is the UTC day of the last commit that changed `sets/` or `data/`. It was that day in the committer's
  timezone.

Unchanged: `AllUuids.json` and `AllUuids.schema.json` (the schema is byte for byte v0.4.0's, the data the same apart
from what the data itself changes), and `AllTranslations.json`. A card's and a printing's `id` is still TCGdex's,
without the region (see § What waits).

## What AutoMana reads, and what moves

- `src/automana/core/repositories/app_integration/pkmjson/pkmjson_api_repository.py` downloads `AllProducts.json`,
  `AllSets.json`, `AllUuids.json`, `AllCards.json` and `AllPrintings.json` by name from `releases/latest/download/`.
  The new assets are files it never asks for.
- `src/automana/core/services/pokemon_catalog/pkmjson_contents.py` `check_envelope` checks `meta.version` and `data`.
  Both are as they were.
- `src/automana/core/services/pokemon_catalog/pkmjson_catalog.py` reads a set by its `set` and `region`, not by `id`.
  A product's new `id` equals its key, which the loader already uses.
- `src/automana/core/services/pokemon_catalog/pkmjson_uuids.py` reads `AllUuids.json`, which does not change.

Reading `Uuids.json` itself (printings, oracles, sets and products, and retired UUIDs with their successors) is
AutoMana issue 3692. It waits for this release only to have a file to read.

## What waits

A card's and a printing's `id` gains the region and becomes its key (`ADV1-001` becomes `asia/ADV1-001`), and
`meta.contractVersion` becomes `2`. AutoMana's loader reads a card's `id` as TCGdex's card id
(`pkmjson_catalog.py`, the banned sets and the merged catalog), so that pull request merges only after AutoMana issue
3751 is on prod, and is released by a hand-pushed `v0.5.0` tag straight after the merge
(`2026-12-03-automana-region-ids.md`).

## Order

None is needed for this release. AutoMana can deploy before or after it.
