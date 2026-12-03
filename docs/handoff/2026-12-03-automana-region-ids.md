# Handoff to AutoMana: pkmjson card and printing ids carry the region (contract version 2, last part)

For the session working in the AutoMana repository. It covers the part of pkmjson issue 15 that changes an existing
value: every card's and printing's `id` becomes its key, with the region. **AutoMana changes first**: this ships only
after AutoMana issue 3751 is on prod.

Every AutoMana path below is on `origin/dev` at commit `73c9ca279`.

## What changes in the release

| File | Record | `id` before | `id` after |
|---|---|---|---|
| `AllCards.json` | every card, 42,356 in v0.4.0 | `svp-159`, `ADV1-001` | `international/svp-159`, `asia/ADV1-001` |
| `AllPrintings.json` | every printing, 172,259 in v0.4.0 | `svp-159~en~pokemon-center` | `international/svp-159~en~pokemon-center` |

`id` now equals the record's key in `data`, as in `AllSets.json` and `AllProducts.json` since the release before. A
card's TCGdex id is its `id` without its region: `record["id"].removeprefix(f"{record['region']}/")`.

`meta.contractVersion` is `2` in `AllSets.json`, `AllCards.json`, `AllPrintings.json` and `AllProducts.json`. No loader
reads it. `AllUuids.json`, `AllTranslations.json` and `Uuids.json` keep the `meta` they had.

Nothing else changes: the keys, the UUIDs, `AllUuids.json` and `Uuids.json` are as before.

## What AutoMana reads

`src/automana/core/services/pokemon_catalog/pkmjson_catalog.py` reads a card's `id` as TCGdex's card id, at line 133
(the banned card ids per format) and line 155 (the card in the merged catalog). With the region in it, every Pokémon
card would get a prefixed TCGdex id. AutoMana issue 3751 makes the loader strip the record's own region, so it reads
either form.

## Order

1. AutoMana issue 3751 merges and is on prod: the loader accepts both forms.
2. Merge the pkmjson pull request. A merge that changes only code releases nothing, and the next merge that changes
   data (the daily TCGdex refresh) would release it as a patch, so:
3. Push an annotated tag straight after the merge, on the merge commit: `git tag -a v0.5.0 -m "..." && git push origin
   v0.5.0`. CI's `release` job builds and attaches the files.
4. The next nightly load reads v0.5.0. Check that it loads the same card and printing rows as the release before.
