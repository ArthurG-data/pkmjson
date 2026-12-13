"""Sets: the pokemon.com values sets.json keeps, and which pack is a set's own."""
from pathlib import Path

from import_sets import TCGDEX_LANGUAGES, is_phantom_zh_cn_brief, recorded_official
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


def test_borrowed_logos_preserve_donor_logo_kind():
    from pkmjson import SETS, read_json

    for key, entry in read_json(SETS).items():
        langs = entry.get("languages") or {}
        for lang, info in langs.items():
            if donor_lang := info.get("logoLanguage"):
                donor = langs.get(donor_lang) or {}
                assert info.get("logoKind") == donor.get("logoKind"), f"{key}:{lang} logoKind drifted from {donor_lang}"

