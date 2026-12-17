# Mappings

Lookup tables the import tools read. Each row is a fact another source states; nothing here is copied prose.

- `tcgplayer_groups.json`: TCGplayer group id → TCGdex set (`region`, `set`). Exported on 2026-10-21 from
  AutoMana's catalogue, which maps groups by voting with the singles whose TCGdex variant names the TCGplayer
  product. Groups TCGplayer made for products TCGdex has no set for are left out.
- `cardmarket_sealed.json`: TCGplayer sealed product id → Cardmarket product id, exported on 2026-10-21 from
  AutoMana's Cardmarket matcher (name tiers within a set, ambiguous matches dropped). Cardmarket sells every
  language of a sealed product under one id, so the id is written on the product family.
- `pack_pools.json`: hand-kept input of `tools/import_pools.py`. `extraSets` maps `<region>/<set>` to the TCGdex sets,
  filed apart from it, that a booster pack of that set also holds: `international/sm115` → `sma` (Hidden Fates Shiny
  Vault), `swsh4.5` → `swsh4.5sv`, `cel25` → `cel25cc`, `swsh12.5` → `swsh12.5gg` (Galarian Gallery), the Trainer
  Galleries `swsh9tg` to `swsh12tg`, and `ex10` → `exu` (Unown Collection). Add a subset only when TCGdex lists it as
  a set id of its own and it is not already part of the main set (Legendary Treasures already holds its Radiant
  Collection cards). `pools` maps a family id to the sets it holds instead of its own set: the 30th Celebration
  Classic Collection pack holds `30th-c`, not `30th`. The regular 30th packs stay `30th`, since no source says they
  hold Classic Collection cards. `skip` maps a family id to why it gets no pool: bundles of packs from several sets that
  TCGplayer files under a promo set. The tool refuses a mapped id TCGdex does not list.
- `sources.json`: the TCGdex cards-database commit the card spine is built from. `tools/sync_tcgdex.sh` checks it out,
  and `--latest` moves it to the latest commit of master. `build.py` writes it into each release file's
  `meta.sources`.
- `promo_types.csv`: what each TCGdex variant attribute that is not a finish is, as a promo type and its category
  (`stamp,pokemon-center,pokemon-center,stamp`). Copied from AutoMana's table. A printing's version key and id are
  built from these names. Renaming one keeps the printing's UUID, through its TCGdex variant ids.
- `set_stamps.json`: `{"<region>/<set>": "<promo type>"}`, the stamp every card of a set carries: the McDonald's
  sets (`mcdonalds`, `25th-celebration`) and 30th Celebration with its Classic Collection (`30th-anniversary`). It tells no two printings apart,
  so it stays one of the printing's promo types but is left out of its version key, as Scryfall lists a stamp in
  `promo_types` without making it a printing of its own. `tools/import_tcgdex.py` refuses a set TCGdex does not
  list, a stamp that is not a promo type of `promo_types.csv`, and a card whose variants differ only by its set's
  stamp. Changing an entry keeps the printings' UUIDs, through their TCGdex variant ids.
- `tcgdex_renames.json`: ids TCGdex changed, `{"sets": {"<region>/<old>": "<region>/<new>"}, "series": {...}}`. The
  renamed set keeps its UUID, and so do its cards. Empty until TCGdex renames something.
- `market_numbers.json`: the cards a market numbers otherwise than Japan, `{"sets": {"<region>/<set>": {"<language>":
  {"<card number>": {"localId", "name", "source"}}}}}`. The key is the card's number in pkmjson. `localId` is the
  number that language prints, `name` the name it prints, and `source` the page that shows both. `asia/SV4K` `ko` `059`
  has `localId` `060`: the text TCGdex files as Korean 060 is card 059's. `tools/import_tcgdex.py` moves it there and
  writes `localId` on the printing. A text filed under a mapped card that has none of the mapped names is left
  out and listed in `review/tcgdex.json`. An entry TCGdex has no text for still gets its name and printing
  (`asia/SV5K` `ko` `063`). Covers `SV4K`, `SV4M` and `SV5K` in Korean, and `SV-P` in Traditional Chinese and Thai.
  The name of a Trainer or Energy must also be in `trainer_energy_names.csv`, or the card leaves its English oracle.
- `species_names.csv`: Pokédex species id (`dex_id`) → official species name (`name`) in 9 languages (`de`, `en`, `es`,
  `fr`, `it`, `ja`, `ko`, `zh-cn`, `zh-tw`) for all 1,025 species, exported from
  `PokeAPI/pokeapi@5787c890a4d0650e4c624bf1d17e5e7286b4500c` (`data/v2/csv/pokemon_species_names.csv`,
  `local_language_id` `3=ko, 4=zh-tw, 5=fr, 6=de, 7=es, 8=it, 9=en, 11=ja, 12=zh-cn`; Thai `th` is not covered by
  PokéAPI). Used only by `tools/tcgdex.py` (`guess_dex`) to compute `neutral_fingerprint` for Pokémon cards whose
  TCGdex entry omits `dexId`; never written onto card files.
- `oracle_splits.json`: curated oracle grouping overrides for Trainer and Energy cards, read only by
  `tools/tcgdex.py` (`load_oracle_splits`) and checked by `tools/validate.py`. `splits` isolates historical or
  multi-card prints (both English and Asian) that share an English name with a materially different card and have no
  official international erratum in the Play! Pokémon TCG Errata
  (`https://www.pokemon.com/static-assets/content-assets/cms2/pdf/trading-card-game/tcg_errata.pdf`, checked
  against the 2026-08-17 revision; e.g. *Alph Lithograph* ONE–FOUR, classic *Master Ball* vs ACE SPEC, Base Set
  *Super Potion*, Neo Genesis *Super Rod*, *Pokémon Fan Club* Bench vs hand), so all other same-name English reprints
  and officially errata'd prints group into one oracle per `(game, category, canonical name)` (folding SV-era
  `Basic <Type> Energy` into `<Type> Energy` and collapsing character subtitles on *Professor's Research* and
  *Boss's Orders*, with Basic vs Special Energy separated automatically by rules text). `trainerTypeFixes` overrides
  upstream TCGdex `trainerType` typos (`international/ecard1-139` *Dual Ball*, `asia/M1S-061`–`062`, `asia/SV3s-155`,
  `asia/SVF-024`) for oracle grouping only without mutating card files. `enNameOverrides` supplies the canonical
  English name for individual non-English cards whose TCGdex name is ambiguous or omits a symbol (`asia/SM8-092`
  *Lusamine ◇*, where TCGdex omits `◇`; `asia/E1-051` *Power Charge*; `asia/PCG1-081` *EXP. ALL*).
- `trainer_energy_names.csv`: non-English Trainer and Energy card name (`category`, `lang`, `name`) → canonical
  English card name (`en_name`) across `ja`, `zh-tw`, `zh-cn`, `id`, `th`, and `ko` (2,352 rows). Built from
  Pokémon-verified 1:1 aligned TCGplayer Pokémon Japan set catalogues (category 85 via `mappings/tcgplayer_groups.json`),
  Bulbapedia TCG card pages (`jname` and `{{Langtable}}` templates), multi-language propagation across non-promo
  Asian sets, and curated verified entries (Basic Energies, Prism Star cards, vintage `PMCG`–`PCG` names, and recent
  Mega/SV energies). Basic Energy rows retain the `Basic <Type> Energy` prefix so `tools/tcgdex.py` (`guess_en_te_name`)
  separates Asian Basic Energies from Special *Darkness Energy* / *Metal Energy* even when TCGdex mislabels
  `energyType`; cards where any language fails to resolve or languages disagree (upstream multi-language card
  corruptions) stay unlinked. Used only for oracle grouping; never written onto card files. Checked by `tools/validate.py`.
- `translations.json`: curated official Pokémon TCG enum labels for the 7 active card languages that TCGdex's upstream
  `meta/translations` omits (`es-mx`, `id`, `ja`, `ko`, `th`, `zh-cn`, `zh-tw`). Covers the core card and variant
  enums (`abilityType`, `category`, `energyType`, `rarity`, `stage`, `suffix`, `trainerType`, `types`, `variantSize`,
  `variantType`), verified against official card text in the repository (e.g. `es-mx` `Partidario`/`Pelea`, `th`
  `ร่าง1`/`ร่าง2`, Asian `SR` vs `UR` rarity tiers). Merged into `data/translations.json` by `tools/tcgdex.py`
  (`load_translations`), where upstream TCGdex entries always win per key; unmapped keys (such as promo-specific
  `variantStamp`, `variantFoil`, `variantSubtype`) fall back to English. Checked against `schema/translations.schema.json`
  by `tools/validate.py`.
- `set_metadata.json`: curated set metadata overrides and taxonomy mappings read by `tools/import_tcgdex.py` and
  `tools/import_sets.py`, checked against `schema/set_metadata.schema.json` and cross-checked against the spine and
  `mappings/pack_pools.json` by `tools/validate.py`.
  - `seriesNames` backfills empty upstream TCGdex series names (`asia/DP`, `asia/DPt`; upstream always wins per
    language).
  - `setNames` supplies a fallback regional name when upstream lacks one: `asia/miscp` (whose only card is Japanese
    *Ancient Mew*, `エンシェントミュウ`) is named only `en: "Miscellaneous Promos"` in pinned upstream
    `data-asia/Miscellaneous/Miscellaneous Promos.ts`, so `その他プロモ` is a pkmjson-curated Japanese translation
    matching sibling series `asia/misc` (`その他`).
  - `duplicateSetIdOverrides` rescues the 7 distinct Asian sets (`AC1D`, `AC1b`, `AC3D`, `AC3b`, `AS5b`, `AS6D`,
    `CBB1C`) whose upstream TCGdex `.ts` file accidentally declares a sibling set's `id`, giving each its true file name
    as set id (forward-compatible when TCGdex fixes the upstream typo).
  - `setTypes` overrides `setType` for sets not covered by deterministic series/id rules (`special`, `subset`,
    `starter_deck`, `energy`, `memorabilia`, and non-`*-P` `promo` sets). In Asia, High Class Packs, Concept Packs
    (`CP*`), themed special packs (`SV2a`, `S10b`, `SM3p`, `SMP2`, `M2a`, `M6a`, `CBB*C`, etc.) are `special`, while
    standard Japanese Enhanced Expansion Packs (強化拡張パック, e.g. `SV1a`, `SV5a`, `SV6a`, `SM6a`) remain
    `expansion`.
  - `markets` overrides `market` for sets whose code prefix does not uniquely identify their market (`asia/SDL`,
    `asia/SDM`, `asia/SDP` -> `tw`). `jp` denotes a Japan-line set code (including Japan-launched decks whose TCGdex
    metadata only carries `zh-tw`/`th`/`id` names, and sets also localized to Korean — check `languages["ko"]` for
    Korean availability); `cn` includes the 15 empty TCGdex `CS*` placeholder files whose upstream template copied
    `SV1a`.
  - `parentSets` maps each subset (`setType: "subset"`) to its parent set (`international/swsh9tg` ->
    `international/swsh9`, etc.); only `subset` sets may carry `parentSet`, and the 9 `mappings/pack_pools.json`
    `extraSets` subsets are cross-checked against it (`rc` has no booster-pack extraSets entry and `30th-c` has its own
    pack pool).
  - `setCorrespondences` maps international sets to their canonical Japanese (`market: "jp"`) counterpart set(s)
    (`international/sv01` -> `["asia/SV1S", "asia/SV1V"]`), expanded symmetrically onto both sides in `sets/sets.json`.
    Open-ended promo lines (`svp`/`SV-P`, `swshp`/`S-P`, `mep`/`M-P`) and non-JP Asian markets (`sea`/`cn`/`tw`) are
    deliberately excluded.
- `formats.json`: curated format legality rules, non-tournament-legal printing rules, BW ACE SPEC list, and
  oracle-level banlists read by `tools/legality.py` and checked against `schema/formats.schema.json` and the spine by
  `tools/validate.py`.
  - `nonTournamentLegal` marks printings `tournamentLegal: false` on `AllPrintings.json` (oversized/jumbo cards,
    `memorabilia` sets, World Championships deck prints carrying `player-name` promo types, Classic Collection reprints
    in `cel25cc`/`30th-c` and `rarity: "Classic Collection"` inside `asia/M6a`, `mfb` *My First Battle*, `miscp`
    *Ancient Mew*, `metal` and `japanese-back` variants, and joke cards explicitly printed "cannot be used at official
    tournaments" such as `xy12-112` / `PMCG6-074` *Imakuni?'s Doduo*, `basep-24` *Birthday Pikachu*, and `PMCG6-075`
    *_____'s Chansey*). Non-tournament-legal printings cannot qualify an oracle for any tournament format.
  - `aceSpecCards` lists the 13 Black & White ACE SPEC seed cards (which TCGdex tags `rarity: "Rare"` rather than
    `"ACE SPEC Rare"`), resolved to `oracleId` so all prints are excluded from Gym Leader Challenge (`glc`).
  - `formats` defines `standard` (2026 Play! Pokémon rotation: `H`/`I`/`J` in `sv`/`me` + 8 evergreen Basic Energies),
    `expanded` (BW onward including BW+ Trainer Kits & McDonald's, minus the 27 official banned oracles), `glc` (Gym
    Leader Challenge: BW onward excluding Rule Box Pokémon/Prism Star and ACE SPEC cards, minus the 13 official banned
    oracles), `standardJp` (2026 Japan Standard: `H`/`I`/`J` in `asia` `market: "jp"` `SV`/`M` + 8 Basic Energies),
    `extraJp` (Japan Extra: `asia` `market: "jp"` BW onward, minus the 27 official JP banned oracles), and `pocket`
    (Pokémon TCG Pocket, emitted as the sole format key on Pocket oracles/cards). Every banlist and evergreen entry is
    a natural `<region>/<card id>` key resolved to `oracleId` so reprints, alternate arts, and cross-region prints stay
    in lockstep.
  - Scope and coverage notes: `standardJp` and `extraJp` evaluate whether a qualifying `market: "jp"` print exists in
    this dataset; because TCGdex currently has sparse Japanese BW/XY card coverage, older JP-legal cards absent from
    `data/cards/asia/` report `not_legal`, whereas oracle-wide bans still report `banned`. When an in-scope card omits
    `regulationMark` upstream (e.g. `asia/M-P` or `asia/SVLS` promos), `tools/legality.py` falls back to a regulation
    mark carried by another tournament-legal print of the same oracle without overriding explicit marks. Legality is
    modeled at the oracle level without future tournament-legal-date gating, and JP Standard's print-level restriction
    on unmarked older Pokémon reprints (vs Trainers/Energy) is not tracked per print.
- `mechanics.json`: curated seed card keys for Pokémon TCG mechanics that TCGdex does not expose structurally on card
  data, plus complete multi-card sets, read by `tools/mechanics.py` and checked against `schema/mechanics.schema.json`
  and the spine by `tools/validate.py`.
  - `oracleMechanics` maps canonical all-lowercase kebab-case mechanic tags (`tera`, `ancient`, `future`,
    `single-strike`, `rapid-strike`, `fusion-strike`, `team-plasma`, BW `ace-spec`, the `tag-team` Supporters, and
    rare upstream TCGdex omissions such as `delta-species` `international/swshp-SWSH136` and 4 `prime` promos) to one
    seed `<region>/<card id>` key per oracle. Seeds are resolved to `oracleId` and merged with deterministic rules in
    `tools/mechanics.py` (`ex`, `ex-bw-xy`, `mega`, `gx`, `tag-team` Pokémon-GX, `v`, `vmax`, `vstar`, `v-union`,
    `break`, `lv-x`, `legend`, `prime`, `sp`, `radiant`, `prism-star`, SV/ME `ace-spec`, `delta-species`,
    `ancient-trait`, `gold-star`, `shining`, `restored`, `ultra-beast`, `owners-pokemon`) to stamp `mechanics` and
    `ruleBox` onto `AllOracles.json` and `AllCards.json` (and drive `excludeRuleBox` / `excludeAceSpec` in
    `tools/legality.py`). Built against MIT-licensed `PokemonTCG/pokemon-tcg-data` and audited for Asia-only prints.
  - `multiCard` lists all 11 complete 2-card LEGEND pairs and all 8 complete 4-card V-UNION sets (ordered by set
    number within a single set), emitted onto `AllCards.json` as `multiCard` (`type`, `part`, `totalParts`, `parts`,
    `partUuids`). `incompleteMultiCard` explicitly waives the 4 partial single-card Asian V-UNION entries
    (`asia/S8a-025`, `SP5-001/005/009`), which carry `v-union` and `ruleBox: true` without fabricating missing partner
    keys; `mechanics_errors()` rejects any other ungrouped `legend` or `v-union` card.
- `illustrations.json`: curated artwork grouping overrides read by `tools/illustrations.py` and checked against
  `schema/illustrations.schema.json` and the spine by `tools/validate.py`. `groups` maps a kebab-case group id to the
  sorted `<region>/<card id>` keys that share one `illustrationId` (`group:<id>`), letting curators split distinct
  artworks drawn by the same illustrator at the same rarity tier (e.g. Obsidian Flames vs Paldean Fates *Charizard ex*
  SAR, Paldean Fates Teal & Prismatic Evolutions Gold Hyper Rares, High-Class Pack alt-art ex/V/VMAX/GX reprints,
  *Call of Legends* / POP Series / promo redraws, and multi-era Trainer redraws) or link identical artworks where
  upstream TCGdex omits rarity or illustrator metadata or misspells illustrator names. All other credited cards group
  deterministically by `(oracleId, normalized illustrator, art style)` (including set-level rules for Black & Gold
  Secret Rares, Cosmic Eclipse Character Rares, `SM8b`/`sma` Shiny Vault, `M1S` SR, Japanese `SM9`–`SM12` Trainer
  Rares, and classic WOTC Holo/Non-Holo twins) with within-set disambiguation, while uncredited within-set Trainer Kit
  duplicates share `tk:<region>/<set>:<oracleId>` and other uncredited cards stay card-scoped (`card:<region>/<id>`).
  Optional offline perceptual-hash comparison is available via
  `uv run --with pillow python tools/illustrations.py --oracle <card key> --phash` (never invoked in CI).
- `finishes.json`: fallback physical card finishes (`nonfoil`, `holo`, `reverse-holo`) derived from TCGplayer
  (`tcgcsv.com` `/products` and `/prices`) by `tools/import_finishes.py`, read by `tools/import_tcgdex.py` strictly as
  a fallback when upstream TCGdex omits variant data (`detailed_variants(card)` is falsy). Upstream TCGdex variants
  always take precedence when present, fallback finishes appear identically to upstream legacy variants on card
  records, and digital-only Pokémon TCG Pocket sets are excluded. For Japan-line (`market: "jp"`) Asian sets whose
  TCGdex files currently hold only `zh-tw`/`th`/`id` printings (e.g. `S4a`, `SI`, `S8a`, `S4`, `SVD`), finishes come
  from TCGplayer's Japanese category (category 85) and are shared across the version's languages (matching TCGdex's own
  shared-version model on `SV4a`/`S12a`), with every card-number match identity-verified against species/Trainer/Energy
  names and divergent-numbering regional decks refused. Checked against `schema/finishes.schema.json` and the spine by
  `tools/validate.py`.
- `images.json`: verified live `assets.tcgdex.net` card image languages omitted from TCGdex's stale
  `assets.tcgdex.net/datas.json` index, generated by `tools/import_images.py` (HTTP `HEAD` check verifying `200 OK`
  `image/*` with non-zero length) and merged as a union with upstream `datas.json` (restricted to the card's own
  canonical `languages`) by `tools/import_tcgdex.py`. Keeps `daily.yml` 100% offline, deduplicates automatically if
  upstream `datas.json` catches up, and tolerates stale keys as a non-fatal warning in `tools/validate.py`. Checked
  against `schema/images.schema.json` by `tools/validate.py`.
