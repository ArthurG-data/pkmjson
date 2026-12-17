# Handoff to AutoMana: the Asian printings v0.5.0 retired by mistake (#58)

For the session that works on AutoMana's Pokémon loader. Nothing here has to ship before the pkmjson release: every
change of shape is additive.

## What was wrong

v0.5.0 retired 1,032 Asian printings as phantoms. 933 of them are: TCGdex had copied Japanese text into `zh-cn`. The
other 99 (80 `zh-tw`, 18 `ko`, 1 `th`) carried the name of a real card, on the wrong card. Some markets number a card
otherwise than Japan does, and TCGdex files their text by the market's own number. Korea's `SV4K` 059 is 대지의 그릇,
which Japan numbers 060.

`mappings/market_numbers.json` now says which card each of those texts belongs to, with the page that shows it.

## What the release changes

| | `ko` | `zh-tw` | `th` | Total |
|---|---:|---:|---:|---:|
| Of the 99, live again under the UUID they had | 18 | 34 | 0 | 52 |
| Of the 99, still retired, reason `other-card` | 0 | 46 | 1 | 47 |
| Printings that get a UUID for the first time | 1 | 25 | 1 | 27 |
| Printings in the release, v0.5.4 | 1,345 | 7,874 | 3,330 | 171,671 (all languages) |
| Printings in the release, after | 1,364 | 7,933 | 3,331 | 171,750 (all languages) |

- **A UUID still names the same card and language.** `asia/SV4K-059~ko` is `d86d818e-801e-5e01-b47a-9dc737b83be8` as
  before v0.5.0, and is the Korean カビゴンドール. Its name is now 잠만보인형, where v0.4.3 said 대지의 그릇. A
  CardTrader price stored on it was matched by card first and language second, so it stays where it is.
- **`AllPrintings[].localId` can differ from `AllCards[].localId`.** It is the number that language prints:
  `asia/SV4K-059~ko` has `060`. It differs on 86 printings (26 `ko`, 59 `zh-tw`, 1 `th`). Ids and keys still use the
  card's number.
- **`Uuids.json` has `data.retiredReasons`**: `{code: {"description", "printings": [uuid]}}`. Every retired printing
  with empty `successors` is under one code. `never-printed` holds the 933 and `other-card` the 47. `not-listed`
  (TCGdex dropped the printing) is for later and has no entry now. The entries themselves are unchanged, because the
  shared schema allows no other field on them. `parse_uuids_document()` ignores a section it does not know.
- No set, card, oracle, illustration or product UUID changed.

## The 47 that stay retired

`SV-P` is the promo set, and each market numbers it as it goes. The text on these 47 belonged to another card. Where
that card is known, the text moved to it and is published there. No source says that the card the UUID names was
printed in that language.

They have no successor on purpose. The printing their text moved to is another card, and a successor would send a price
stored on the old UUID to it.

21 Taiwanese promos have no Japanese `SV-P` card and stay out: 024, 025, 026, 037, 038, 039, 042, 051, 052, 053, 054,
055, 057, 066, 078, 081, 082, 083, 084, 085 and 086. TCGdex gives them the Japanese card's HP, attacks and illustrator,
so they need cards of their own, with facts read from the Taiwanese cards. `review/tcgdex.json` lists the texts left
out.

## To do in AutoMana

1. **Do not run `retire_unsourced_printings` on the 99** before this release is loaded (AutoMana#4054 says so too).
2. **Clear the 52 stale rows in `card_catalog.dataset_uuid_retired`**, with the migration in § Clearing the stale rows.
   The loader only inserts and updates, so a restored UUID keeps the row v0.5.0 gave it, with `successors = '{}'`.
   `printing_retire_repository.py` takes such a row as proof that the printing is retired. Nothing else is affected:
   the UUID lookup finds a live identifier before it looks at this table.
3. **After the load, check** that `ko` has 1,364 printings, `zht` 7,933 and `th` 3,331, plus whatever rows of the 47
   AutoMana still stores.
4. Optional: store the printing's `localId`, and match CardTrader and Cardmarket listings in Korean and Chinese by
   it. `pkmjson_catalog.py` reads the card's number only.
5. Optional: read `retiredReasons`, and drop a price only when the reason is `never-printed`.

## Clearing the stale rows

Prod takes changes only through Flyway, so this is a migration in `migrations/core/`, named with
`date -u +V%Y%m%d%H%M%S`. It runs as `automana_admin`, which may delete; `app_celery` may not.

**Deploy it only after `pkmjson_contents_pipeline` has loaded the new release.** While v0.5.4 is the loaded release, its
`Uuids.json` still lists the 52 as retired, so a load can put the rows back, and Flyway does not run the migration
twice. This returns a row once the new release is loaded (`asia/SV5K-061~ko`, a UUID no earlier release has):

```sql
SELECT 1 FROM card_catalog.card_external_identifier WHERE value = '3d1b626a-df55-56a6-9a1d-b3ce74a328bc';
```

```sql
SET lock_timeout = '3s';

-- pkmjson#58: v0.5.0 retired these 52 printings by mistake and a later release has them live again. The loader never
-- deletes from this table, so their rows are removed once, here.
DELETE FROM card_catalog.dataset_uuid_retired
 WHERE identifier_name = 'pkmjson_printing_uuid'
   AND successors = '{}'
   AND uuid IN (
    '2d571ffd-3473-5442-ad84-7158585d1f9e',  -- asia/SV-P-002~zh-tw
    '9d9a3c49-7acf-5f9b-8684-f497469dd4d0',  -- asia/SV-P-003~zh-tw
    '04c125e2-b6ef-5e22-8bcb-00caedf75cfa',  -- asia/SV-P-004~zh-tw
    '7dd551d8-9ba0-5ff2-ad91-4f1703c3d809',  -- asia/SV-P-005~zh-tw
    'bfaa33ee-2b84-55f5-bf01-f1055a586bda',  -- asia/SV-P-006~zh-tw
    '447011f8-6f64-530e-a38e-f61707cc3c99',  -- asia/SV-P-007~zh-tw
    '492f94eb-dd40-5db0-a92f-4031bbf8f898',  -- asia/SV-P-008~zh-tw
    'c6fdb35a-52af-5d84-8bb5-40563b25aa56',  -- asia/SV-P-009~zh-tw
    'adeed041-94d0-5822-96db-a22195cb154d',  -- asia/SV-P-010~zh-tw
    '7e6c9394-c3bf-5bf5-845b-3803ae01d017',  -- asia/SV-P-011~zh-tw
    '23408510-3f2f-50c8-9a9e-4652fadc0c67',  -- asia/SV-P-012~zh-tw
    'c7ae8d99-5b58-59c6-967d-30a5084e3e0e',  -- asia/SV-P-013~zh-tw
    '9399e092-919e-5e65-8dca-7162e94bebf8',  -- asia/SV-P-023~zh-tw
    '2492ba6a-f629-5c8f-b4bb-4005aea819c2',  -- asia/SV-P-024~zh-tw
    '5aecaa65-7a93-5a4b-a75c-851ced1cf68e',  -- asia/SV-P-025~zh-tw
    'd4c61a0d-3565-5c7e-88ab-c45845e17296',  -- asia/SV-P-026~zh-tw
    '70f43bdc-d228-5268-9c3b-821d07be0bd9',  -- asia/SV-P-027~zh-tw
    '873c2faa-3b1f-52d9-848a-655505356e83',  -- asia/SV-P-028~zh-tw
    '38232fde-f124-5ac7-959e-46d3fc45fad8',  -- asia/SV-P-029~zh-tw
    '19257d21-da06-541c-8a08-7827feabcf69',  -- asia/SV-P-035~zh-tw
    'a84cc261-ff58-516c-8c5e-2dc410e48a7c',  -- asia/SV-P-048~zh-tw
    '4ef8a1a7-ccb9-5294-ac42-ae90df5fcaa3',  -- asia/SV-P-049~zh-tw
    'efe6bf98-21a4-5510-99f8-a9add3130ee6',  -- asia/SV-P-050~zh-tw
    '1ab83f74-2967-5a7e-8666-f690873de8cd',  -- asia/SV-P-051~zh-tw
    'f272f041-03e8-58a6-9b75-0086508a4794',  -- asia/SV-P-052~zh-tw
    'bebb9123-09d8-55c1-89ab-f57cd69cdaa8',  -- asia/SV-P-053~zh-tw
    '4178d6e9-02d7-5ed3-9f35-77b55d850c6b',  -- asia/SV-P-054~zh-tw
    '06d8ff0c-c321-578a-88fc-dfcd86efdf30',  -- asia/SV-P-055~zh-tw
    '77521a23-8f87-5a7d-9e13-1b1ec3663d3c',  -- asia/SV-P-089~zh-tw
    '3bcdf278-fe70-5ce7-8a3b-6a752a49bb00',  -- asia/SV-P-090~zh-tw
    'e015b221-c83e-5272-ad8a-4e9c5084a1c7',  -- asia/SV-P-091~zh-tw
    'ee27fff3-597c-58ad-ab38-b267ee076ae9',  -- asia/SV-P-092~zh-tw
    'f7f079ba-1b52-530d-9bcd-6dab8b927ed3',  -- asia/SV-P-093~zh-tw
    '9ca9da24-8970-5ac7-949e-7355cf050e03',  -- asia/SV-P-098~zh-tw
    'd86d818e-801e-5e01-b47a-9dc737b83be8',  -- asia/SV4K-059~ko
    '4a421474-9392-500a-b533-6414711aec7a',  -- asia/SV4K-060~ko
    '745c4c81-dd31-59ae-a63c-185cfc348826',  -- asia/SV4K-061~ko
    '5d81cd88-9cda-5308-acec-ebc67b816ba2',  -- asia/SV4K-062~ko
    '47d93a4d-afea-5e95-82bf-5c7b9f86cf49',  -- asia/SV4K-063~ko
    '73addf67-572c-50f2-8dbd-2ec2fae0fdd8',  -- asia/SV4K-064~ko
    '2fe7237a-db3e-5133-a1a5-fa74f6daa010',  -- asia/SV4K-065~ko
    'bfafaadb-96f9-5d6b-86e7-8959363bdea1',  -- asia/SV4K-066~ko
    '35b1c2e2-226a-5998-8269-d42dd3c2437a',  -- asia/SV4K-085~ko
    'd3ab3760-9f0f-585e-b393-7ae968ea26d8',  -- asia/SV4K-086~ko
    '55578d26-7bab-5ab8-84a7-98ed24045f2c',  -- asia/SV4K-087~ko
    '94b8d8ac-f6e1-5da0-a945-f019dda1e522',  -- asia/SV4M-061~ko
    '18e7469b-8d4c-5b58-963e-9427f3940644',  -- asia/SV4M-063~ko
    '0d6b6c9c-fd10-5c40-9f04-0028362a8b8b',  -- asia/SV4M-065~ko
    'ded8c1b0-644f-57f8-9cdb-661bea645266',  -- asia/SV4M-066~ko
    'c175af6b-0ed6-56a3-b1cf-8b3f633aa3b2',  -- asia/SV4M-086~ko
    '8965fcf0-1286-56f1-ab92-bf2de4129b57',  -- asia/SV4M-087~ko
    '9a536266-d2ca-5231-9dc7-e4a33953f8c7'   -- asia/SV5K-063~ko
   );
```

Run as a `SELECT count(*)` with the same `WHERE`, it should give 52 before and 0 after. The table's comment says that
rows are never deleted; this is a correction, not a new habit. If pkmjson brings more UUIDs back later, have the loader
delete the rows of the UUIDs its `Uuids.json` lists as live.

## Sources

The 26 Korean numbers come from pokemoncard.co.kr. Of the 60 `SV-P` ones, 52 come from asia.pokemon-card.com and 8 from
Bulbapedia (Taiwan 059 to 065, Thailand 001). Two are weaker than the rest: Taiwan's 014 and 015 (Japan's 011 and 012)
were told apart from other reprints of the same name and artist by the product they came in.
