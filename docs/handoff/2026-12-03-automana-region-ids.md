# Handoff to AutoMana: pkmjson card and printing ids carry the region (contract version 2, last part)

For the session working in the AutoMana repository. It covers the part of pkmjson issue 15 / issue 21 that changes an
existing value: every card's and printing's `id` becomes its key, with the region. **AutoMana changes first**: the gate
(`ArthurG-data/AutoMana#3878` / `#3751`, adding `_tcgdex_id` to `pkmjson_catalog.py`) is on AutoMana `main`.

## What changes in the release

| File | Record | `id` before | `id` after |
|---|---|---|---|
| `AllCards.json` | every card | `svp-159`, `ADV1-001` | `international/svp-159`, `asia/ADV1-001` |
| `AllPrintings.json` | every printing | `svp-159~en~pokemon-center` | `international/svp-159~en~pokemon-center` |

`id` now equals the record's key in `data`, as in `AllSets.json` and `AllProducts.json`. A card's TCGdex id is its `id`
without its region: `record["id"].removeprefix(f"{record['region']}/")`.

`meta.contractVersion` is `2` in `AllSets.json`, `AllCards.json`, `AllPrintings.json` and `AllProducts.json`. No loader
reads it. `AllOracles.json`, `AllUuids.json`, `AllTranslations.json` and `Uuids.json` keep the `meta` they had.

Nothing else changes to UUIDs: the keys, the UUIDs, `AllUuids.json` and `Uuids.json` are as before.

## What AutoMana reads

`src/automana/core/services/pokemon_catalog/pkmjson_catalog.py` uses `_tcgdex_id(card)` (shipped on AutoMana `main`) to
strip `f"{region}/"` from `card["id"]`, so the loader accepts both unprefixed and region-prefixed forms and produces
identical TCGdex card ids.

## Release & post-release checklist

1. AutoMana `main` has `_tcgdex_id` in `pkmjson_catalog.py` (confirmed).
2. Merge this PR; ships in the coordinated cutover release tag once publishing is re-enabled on pkmjson.
3. After the release ships, confirm the next AutoMana Pokémon load writes the same card and printing counts and TCGdex
   ids as before, and remove the two pkmjson exceptions from AutoMana's `docs/architecture/DATASET_UUID_CONTRACT.md` §
   Status per dataset.
