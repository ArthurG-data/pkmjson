"""Sets: the pokemon.com values sets.json keeps, and which pack is a set's own."""
from pathlib import Path

from import_sets import (
    TCGDEX_LANGUAGES,
    build_set_languages,
    is_phantom_zh_cn_brief,
    recorded_official,
    tcgdex_dump_source,
)
from pkmjson import ASIA_LANGUAGES, INTERNATIONAL_LANGUAGES, Family, plain_pack


def _pack(fid, set_id="sm6"):
    return Family(Path(f"{fid}.json"), {"id": fid, "region": "international", "set": set_id,
                                        "category": "booster_pack"})


def test_recorded_pokemon_com_values_are_kept_without_borrowed_logos():
    page = "https://www.pokemon.com/de/pokemon-sammelkartenspiel/karmesin-purpur-sturmische-funken"
    sets = {"international/sv08": {"region": "international", "set": "sv08", "languages": {
        "de": {"name": "Karmesin & Purpur – Stürmische Funken", "source": page, "releaseDate": "2024-11-08",
               "logo": "https://www.pokemon.com/static-assets/de.png", "logoSource": "pokemon.com"},
        "it": {"name": "Scarlatto e Violetto – Scintille Folgoranti", "source": page.replace("/de/", "/it/"),
               "logo": "https://www.pokemon.com/static-assets/de.png", "logoSource": "pokemon.com",
               "logoLanguage": "de"},
        "fr": {"name": "Étincelles Déferlantes", "source": "https://api.tcgdex.net/v2/fr/sets/sv08"}}}}
    assert recorded_official(sets) == {"sv08": {
        "de": {"name": "Karmesin & Purpur – Stürmische Funken", "releaseDate": "2024-11-08", "source": page,
               "logo": "https://www.pokemon.com/static-assets/de.png"},
        "it": {"name": "Scarlatto e Violetto – Scintille Folgoranti", "source": page.replace("/de/", "/it/")}}}


def test_a_sets_own_pack_is_not_its_3_card_pack():
    assert plain_pack([_pack("sm6-3-card-booster-pack"), _pack("sm6-booster-pack")]).data["id"] == "sm6-booster-pack"
    assert plain_pack([_pack("SM1+".lower().replace("+", "plus") + "-booster-pack", "SM1+")]).data["set"] == "SM1+"
    assert plain_pack([_pack("sm6-mini-booster-pack"), _pack("sm6-3-card-booster-pack")]) is None


def test_tcgdex_languages_cover_all_canonical_languages_and_block_phantom_zh_cn():
    assert set(TCGDEX_LANGUAGES["international"]) | set(TCGDEX_LANGUAGES["asia"]) == (
        set(INTERNATIONAL_LANGUAGES) | set(ASIA_LANGUAGES)
    )
    assert is_phantom_zh_cn_brief({"name": "超電突破"}, {"name": "超電突破"}, None)
    assert is_phantom_zh_cn_brief({"name": "超电突破"}, {"name": "超電突破"}, {"tcgdex": {"name": {"ja": "超電ブレイカー"}}})
    assert not is_phantom_zh_cn_brief({"name": "皮卡丘"}, {}, {"tcgdex": {"name": {"zh-cn": "皮卡丘"}}})


def test_build_set_languages_handles_pocket_phantom_zh_cn_dump_fallback_and_curated_names():
    dump_url = tcgdex_dump_source()
    assert dump_url.startswith("https://github.com/tcgdex/cards-database/tree/")

    # Pocket set: all 16 languages considered, phantom zh-cn blocked from both REST brief and tcgdex.name fallback.
    pocket_prev = {
        "region": "international", "set": "A4a", "serie": "tcgp",
        "tcgdex": {
            "name": {"en": "Secluded Springs", "ja": "未知なる水域", "zh-tw": "未知水域", "zh-cn": "未知水域"},
            "releaseDate": "2025-08-28",
            "logos": {"en": "https://assets.tcgdex.net/en/tcgp/A4a/logo"},
        },
    }
    tcgdex_api = {
        "en": {"A4a": {"name": "Secluded Springs", "logo": "https://assets.tcgdex.net/en/tcgp/A4a/logo"}},
        "zh-tw": {"A4a": {"name": "未知水域"}},
        "zh-cn": {"A4a": {"name": "未知水域"}},
    }
    langs, missing = build_set_languages(
        "international", "A4a", pocket_prev,
        tcgdex=tcgdex_api, official={}, japanese={}, images={}, curated_set_names={}, dump_source=dump_url,
    )
    assert missing == []
    assert set(langs) == {"en", "ja", "zh-tw"}
    assert "zh-cn" not in langs
    assert langs["en"]["source"] == "https://api.tcgdex.net/v2/en/sets/A4a"
    assert langs["ja"]["source"] == dump_url
    assert langs["ja"]["releaseDate"] == "2025-08-28"
    assert langs["ja"]["logoLanguage"] == "en"

    # Non-sealed rescued Asian set: falls back to tcgdex.name with pinned dump_source and per-language releaseDate.
    asia_prev = {
        "region": "asia", "set": "AC1b", "serie": "SM",
        "tcgdex": {
            "name": {"zh-tw": "眾星雲集組合篇 SET B"},
            "releaseDate": {"zh-tw": "2019-10-09", "th": "2019-11-01"},
            "symbol": "https://assets.tcgdex.net/univ/SM/AC1b/symbol",
        },
    }
    asia_langs, asia_missing = build_set_languages(
        "asia", "AC1b", asia_prev,
        tcgdex={}, official={}, japanese={}, images={}, curated_set_names={}, dump_source=dump_url,
    )
    assert asia_missing == []
    assert asia_langs == {
        "zh-tw": {
            "name": "眾星雲集組合篇 SET B",
            "source": dump_url,
            "releaseDate": "2019-10-09",
            "logo": "https://assets.tcgdex.net/univ/SM/AC1b/symbol.png",
            "logoSource": "tcgdex",
            "logoKind": "symbol",
        },
    }

    # Curated setNames fallback when upstream lacks any regional name.
    miscp_prev = {
        "region": "asia", "set": "miscp", "serie": "misc",
        "tcgdex": {"name": {"en": "Miscellaneous Promos"}, "releaseDate": "1999-01-01"},
    }
    curated = {"asia/miscp": {"ja": {"name": "その他プロモ", "source": "https://example.com/miscp.ts"}}}
    miscp_langs, miscp_missing = build_set_languages(
        "asia", "miscp", miscp_prev,
        tcgdex={}, official={}, japanese={}, images={}, curated_set_names=curated, dump_source=dump_url,
    )
    assert miscp_langs == {
        "ja": {"name": "その他プロモ", "source": "https://example.com/miscp.ts", "releaseDate": "1999-01-01"},
    }
    assert miscp_missing == ["asia/miscp:ja"]


def test_borrowed_logos_preserve_donor_logo_kind():
    from pkmjson import SETS, read_json

    for key, entry in read_json(SETS).items():
        langs = entry.get("languages") or {}
        for lang, info in langs.items():
            if donor_lang := info.get("logoLanguage"):
                donor = langs.get(donor_lang) or {}
                assert info.get("logoKind") == donor.get("logoKind"), f"{key}:{lang} logoKind drifted from {donor_lang}"
