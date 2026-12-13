"""Write sets/sets.json (each set's localized name, release date, and logo per language) and name booster packs after
their set.

Sources, best first:
- The names printed on the packs (en, de, it, es, fr) that sets.json already holds from pokemon.com's expansion
  pages, with their release dates and logos. pokemon.com's terms forbid downloading its content in bulk, so they are
  kept as recorded and not fetched again.
- pokemon-card.com, for Japanese: the name in 「…」 of a booster pack release import_pokemon_card_jp.py named.
- TCGdex REST API, then the pinned TCGdex cards-database dump (`tcgdex.name` / `tcgdex.logos` / `tcgdex.releaseDate`,
  citing the pinned commit in `mappings/sources.json`), then curated fallbacks in `mappings/set_metadata.json`.

Logos are links, never copies: TCGdex's logo for the language first, then the recorded pokemon.com logo, then (for
Japanese) the image of the pokemon-card.com product the set was named from. Languages without a logo of their own
borrow a sibling language's logo (home language first), else fall back to the set symbol when one exists.

Every set's plain booster pack then gets, in each language with an official name, a release named after the set, as
printed on the pack ("Karmesin & Purpur – Stürmische Funken"), citing the expansion page.

    uv run python tools/import_sets.py [--dry-run]
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
import urllib.parse
from collections.abc import Callable
from pathlib import Path

import uuids
from import_pokemon_card_jp import clean_title, key, official_products, pack_name, release_day
from net import Fetcher
from pkmjson import (
    ASIA_LANGUAGES,
    INTERNATIONAL_LANGUAGES,
    LANGUAGES,
    MAPPINGS,
    POCKET_SERIE,
    REVIEW,
    ROOT,
    SEALED,
    SETS,
    TCGDEX_API,
    Family,
    load,
    plain_pack,
    read_json,
    validate,
    write_family,
    write_json,
)
from tcgdex import load_set_metadata, set_market, set_type

POKEMON_COM = "https://www.pokemon.com"
TCGDEX_LANGUAGES = {"international": INTERNATIONAL_LANGUAGES, "asia": ASIA_LANGUAGES}
DATE_WINDOW_DAYS = 45


def tcgdex_dump_source(path: Path = MAPPINGS / "sources.json") -> str:
    """Pinned GitHub tree URL for the TCGdex cards-database commit that populated ``tcgdex.*`` fields."""
    info = read_json(path)["tcgdex"]
    return f"{info['repository'].rstrip('/')}/tree/{info['commit']}"


def recorded_official(sets: dict) -> dict[str, dict]:
    """{tcgdex set id: {lang: {name, releaseDate, source, logo}}}: the pokemon.com values a sets.json holds. A logo
    borrowed from another language is left out; it is chosen again."""
    found: dict[str, dict] = {}
    for entry in sets.values():
        for lang, value in entry["languages"].items():
            if entry["region"] != "international" or not value.get("source", "").startswith(POKEMON_COM):
                continue
            kept = {k: value[k] for k in ("name", "releaseDate", "source") if k in value}
            if value.get("logoSource") == "pokemon.com" and "logoLanguage" not in value:
                kept["logo"] = value["logo"]
            found.setdefault(entry["set"], {})[lang] = kept
    return found


def image_url(path: str) -> str:
    """A pokemon-card.com image path as a URL: some hold spaces and brackets ("pillow_img (2).png")."""
    return "https://www.pokemon-card.com" + urllib.parse.quote(path, safe="/%+")


def japanese_images(fetcher: Fetcher, families: list[Family], sets: dict) -> dict[str, str]:
    """pokemon-card.com shows no set logos, but each product's image carries one: the image of the product (pack,
    deck, special set) the set's Japanese release was named from, else of the pack named like the set. Keyed by set
    id."""
    products = [p for p in official_products(fetcher) if p.get("tumbsImg")]
    by_title: dict[str, str] = {}
    for p in products:   # a title sold twice keeps its first product's image
        by_title.setdefault(clean_title(p["productTitle"]), image_url(p["tumbsImg"]))
    by_pack = {}
    for p in products:
        if p["kind"] == "expansion" and "デラックス" not in p["productTitle"]:
            by_pack.setdefault(key(pack_name(p["productTitle"])), []).append(p)
    images = {}
    for set_id, brief in sets.items():
        # A name is only trusted with a date: TCGdex calls SV4a by SV3a's name.
        found = [p for p in by_pack.get(key(brief["name"]), [])
                 if brief.get("releaseDate") and release_day(p["releaseDate"])
                 and abs((dt.date.fromisoformat(release_day(p["releaseDate"])) -
                          dt.date.fromisoformat(brief["releaseDate"])).days) <= DATE_WINDOW_DAYS]
        if len(found) == 1:
            images[set_id] = image_url(found[0]["tumbsImg"])
    named = {}
    for family in sorted(families, key=lambda f: f.data["category"] != "booster_pack"):
        if family.data["region"] != "asia" or family.data["set"] in named:
            continue
        for release in family.data["releases"]:
            if release["language"] == "ja" and release["name"] in by_title:
                named[family.data["set"]] = by_title[release["name"]]
    return {**images, **named}


def japanese_names(families: list[Family]) -> dict[str, dict]:
    """The set name a booster pack's official Japanese name holds: 拡張パック「ストームエメラルダ」 -> ストームエメラルダ."""
    names = {}
    # A set with two booster packs named from pokemon-card.com takes the first by id, whatever order they load in.
    for family in sorted(families, key=lambda f: f.data["id"], reverse=True):
        if family.data["region"] != "asia" or family.data["category"] != "booster_pack":
            continue
        for release in family.data["releases"]:
            official = [s for s in release.get("sources", []) if "pokemon-card.com" in s]
            if release["language"] == "ja" and official and (m := re.findall(r"「([^」]+)」", release["name"])):
                names[family.data["set"]] = {"name": m[-1], "source": official[0]}
    return names


def is_phantom_zh_cn_brief(brief: dict, zh_tw_brief: dict, previous_entry: dict | None) -> bool:
    """True when TCGdex's zh-cn set summary is phantom (copied verbatim from zh-tw with no logo, or already stripped
    from ``previous_entry['tcgdex']['name']``)."""
    if not brief:
        return False
    if brief.get("name") and brief.get("name") == zh_tw_brief.get("name") and not brief.get("logo"):
        return True
    tcg_names = ((previous_entry or {}).get("tcgdex") or {}).get("name")
    return isinstance(tcg_names, dict) and "zh-cn" not in tcg_names


def build_set_languages(
    region: str,
    set_id: str,
    prev: dict,
    *,
    tcgdex: dict[str, dict[str, dict]],
    official: dict[str, dict],
    japanese: dict[str, dict],
    images: dict[str, str],
    curated_set_names: dict[str, dict],
    dump_source: str,
    fetch_symbol: Callable[[], str | None] | None = None,
) -> tuple[dict, list[str]]:
    """Build the ``languages`` map for one set and return ``(languages, missing_logo_keys)``."""
    key = f"{region}/{set_id}"
    tcg = prev.get("tcgdex") or {}
    tcg_names = tcg.get("name") or {}
    tcg_logos = tcg.get("logos") or {}
    tcg_rd = tcg.get("releaseDate")
    curated = curated_set_names.get(key) or {}
    langs = LANGUAGES if prev.get("serie") == POCKET_SERIE else TCGDEX_LANGUAGES[region]
    entry: dict[str, dict] = {}
    for lang in langs:
        value = dict((official.get(set_id) or {}).get(lang) or {}) if region == "international" else {}
        brief = (tcgdex.get(lang) or {}).get(set_id) or {}
        if lang == "zh-cn" and is_phantom_zh_cn_brief(
            brief, (tcgdex.get("zh-tw") or {}).get(set_id) or {}, prev,
        ):
            brief = {}
        if region == "asia" and lang == "ja" and set_id in japanese:
            value = dict(japanese[set_id])
        if not value.get("name") and brief.get("name"):
            value = {"name": brief["name"], "source": f"{TCGDEX_API}/{lang}/sets/{set_id}"}
        tcg_name = tcg_names.get(lang)
        if lang == "zh-cn" and tcg_name and tcg_name == tcg_names.get("zh-tw") and not tcg_logos.get("zh-cn"):
            tcg_name = None
        if not value.get("name") and tcg_name:
            value = {"name": tcg_name, "source": dump_source}
        if not value.get("name") and (override := curated.get(lang)):
            value = {"name": override["name"], "source": override["source"]}
        if brief.get("logo"):
            value.update(logo=brief["logo"] + ".png", logoSource="tcgdex")
        elif tcg_logos.get(lang):
            value.update(logo=tcg_logos[lang] + ".png", logoSource="tcgdex")
        elif value.get("logo"):
            value["logoSource"] = "pokemon.com"
        elif region == "asia" and lang == "ja" and set_id in images:
            value.update(logo=images[set_id], logoSource="pokemon-card.com", logoKind="product image")
        if value and "releaseDate" not in value:
            lang_rd = tcg_rd.get(lang) if isinstance(tcg_rd, dict) else tcg_rd
            if isinstance(lang_rd, str) and lang_rd:
                value["releaseDate"] = lang_rd
        if value:
            entry[lang] = value
    # A language without a logo of its own borrows a sibling language's (home language first), else falls back to the
    # set symbol when one exists; sets with neither are recorded in review/sets.json.
    home_lang = "en" if region == "international" else "ja"
    donors = sorted((v for v in entry.values() if v.get("logo") and "logoLanguage" not in v),
                    key=lambda v: v is not entry.get(home_lang))
    symbol = tcg.get("symbol")
    if not donors and not symbol and region == "international" and fetch_symbol is not None:
        symbol = fetch_symbol()
    missing_logo: list[str] = []
    for lang, value in entry.items():
        if value.get("logo"):
            continue
        if donors:
            donor_lang = next(k for k, v in entry.items() if v is donors[0])
            value.update(logo=donors[0]["logo"], logoSource=donors[0]["logoSource"], logoLanguage=donor_lang)
            if "logoKind" in donors[0]:
                value["logoKind"] = donors[0]["logoKind"]
        elif symbol:
            value.update(logo=symbol + ".png", logoSource="tcgdex", logoKind="symbol")
        else:
            missing_logo.append(f"{region}/{set_id}:{lang}")
    return entry, missing_logo


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data", default=SEALED, type=Path)
    parser.add_argument("--cache", default=ROOT / ".cache", type=Path)
    parser.add_argument("--out", default=SETS, type=Path)
    parser.add_argument("--review", default=REVIEW, type=Path)
    parser.add_argument("--refresh", action="store_true", help="fetch every page again")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    fetcher = Fetcher(args.cache, pause=0.3, refresh=args.refresh)
    tcgdex = {lang: {s["id"]: s for s in fetcher.get(f"{TCGDEX_API}/{lang}/sets") or []}
              for langs in TCGDEX_LANGUAGES.values() for lang in langs}

    families = load(args.data)
    previous = read_json(args.out) if args.out.exists() else {}
    official = recorded_official(previous)
    japanese = japanese_names(families)
    by_set: dict[tuple[str, str], list[Family]] = {}
    for family in families:
        by_set.setdefault((family.data["region"], family.data["set"]), []).append(family)

    ja_sets = {}
    for set_id, brief in tcgdex["ja"].items():
        detail = fetcher.get(f"{TCGDEX_API}/ja/sets/{set_id}") or {}
        ja_sets[set_id] = {"name": brief["name"], "releaseDate": detail.get("releaseDate")}
    images = japanese_images(Fetcher(args.cache, pause=1.0, refresh=args.refresh), families, ja_sets)
    set_metadata = load_set_metadata()
    curated_set_names = set_metadata.get("setNames") or {}
    dump_source = tcgdex_dump_source()
    # import_tcgdex.py owns the other keys of an entry (`serie`, `game`, `setType`, `market`, `parentSet`,
    # `correspondingSets`, `releaseDate`, `cardDataStatus`, `identifiers`, `tcgdex`); this tool populates `languages`
    # for every set in sets.json and every set a product family names.
    sets, missing_logo = dict(previous), []
    all_sets = sorted(set(by_set) | {(s["region"], s["set"]) for s in previous.values()})
    for region, set_id in all_sets:
        key = f"{region}/{set_id}"
        prev = previous.get(key) or {}
        entry, missing = build_set_languages(
            region, set_id, prev,
            tcgdex=tcgdex, official=official, japanese=japanese, images=images,
            curated_set_names=curated_set_names, dump_source=dump_source,
            fetch_symbol=lambda sid=set_id: (fetcher.get(f"{TCGDEX_API}/en/sets/{sid}") or {}).get("symbol"),
        )
        missing_logo.extend(missing)
        # A set no source names (one TCGplayer files products under that TCGdex does not list) is still listed, so
        # every family's set is in this file.
        sets[key] = {**(previous.get(key) or {
            "region": region, "set": set_id, "game": "tcg",
            "setType": set_type(region, set_id, None, set_metadata.get("setTypes")),
            "market": set_market(region, set_id, None, set_metadata.get("markets")),
            "cardDataStatus": "empty",
        }), "languages": entry}
    sets = dict(sorted(sets.items()))

    # Each set's plain booster pack takes the set's official name, as printed on the pack.
    renamed, changed = 0, {}
    for (region, set_id), members in by_set.items():
        pack = plain_pack(members)
        names = (official.get(set_id) or {}) if region == "international" else {}
        if pack is None or not names:
            continue
        for release in pack.data["releases"]:
            value = names.get(release["language"])
            if not value or release["name"] == value["name"]:
                continue
            release["name"] = value["name"]
            if value["source"] not in release["sources"]:
                release["sources"].append(value["source"])
            changed[pack.data["id"]] = pack
            renamed += 1

    print(f"{len(sets)} sets, {len(official)} with pokemon.com names, {len(japanese)} with pokemon-card.com names, "
          f"{len(missing_logo)} set languages without a logo, {renamed} booster pack releases renamed")
    if args.dry_run:
        return 0
    write_json(args.out, sets, indent=1)
    uuids.stamp(families)
    for family in changed.values():
        write_family(family)
    write_json(args.review / "sets.json", {"missing_logo": missing_logo}, indent=1)
    errors = validate(load(args.data), args.data)
    if errors:
        print("\n".join(errors[:50]), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
