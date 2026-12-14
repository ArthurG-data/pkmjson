"""The JSON schemas of the release files, dist/All*.json, built from the schemas in schema/.

A release file is {"meta": {"version", "date", "sources"}, "data": {key: record}}. AllProducts' records are the
families flattened per language (pkmjson.flatten), and AllSets' are sets/sets.json as it is. Building these from
schema/ keeps the two from drifting apart. build.py checks each file against its schema and writes the schema beside
the file, so a reader can check a download.

The four record files, AllSets, AllCards, AllPrintings and AllProducts, extend dataset_release.schema.json, the
schema AutoMana shares with the other three datasets (docs/architecture/DATASET_UUID_CONTRACT.md in AutoMana): each
record extends its setRecord, cardRecord, printingRecord or productRecord, and the file its wrapper. schema/release/
holds unchanged copies of it and of dataset_uuids.schema.json, Uuids.json's schema, and a release ships both. These
four schemas have no $id: a reader resolves their $ref by registering the two copies under their file names, as
registry() does. AllUuids and AllTranslations keep the schemas they had.
"""
from __future__ import annotations

import copy
import functools

from referencing import Registry, Resource

from pkmjson import ROOT, read_json

BASE = "https://github.com/ArthurG-data/pkmjson/schema/release"
SHARED = ROOT / "schema" / "release"
SHARED_FILES = ("dataset_release.schema.json", "dataset_uuids.schema.json")
RECORD_FILES = ("AllSets", "AllCards", "AllPrintings", "AllProducts")
# Errors listed per file: a field gone wrong on every printing would otherwise list 172,000 lines.
MAX_ERRORS = 20
# meta.contractVersion of the four record files: AutoMana's docs/architecture/DATASET_UUID_CONTRACT.md.
CONTRACT_VERSION = 2
SOURCES = {"description": "The snapshot of each source the data was built from: the TCGdex cards-database commit.",
           "type": "object", "additionalProperties": {"type": "string"}}


def _source(name: str) -> dict:
    return read_json(ROOT / "schema" / name)


@functools.cache
def shared() -> dict[str, dict]:
    """{file name: schema} of the two shared schemas, as schema/release/ copies them."""
    return {name: read_json(SHARED / name) for name in SHARED_FILES}


@functools.cache
def registry() -> Registry:
    """The two shared schemas under their file names, which the release schemas' $ref name."""
    return Registry().with_resources((name, Resource.from_contents(schema)) for name, schema in shared().items())


def _record(shared_record: str, record: dict) -> dict:
    """`record` extending the shared record of that name. It is closed with unevaluatedProperties, which sees the
    fields the $ref brings, where additionalProperties would refuse them."""
    record = {k: v for k, v in record.items() if k != "additionalProperties"}
    return {"$ref": f"dataset_release.schema.json#/$defs/{shared_record}", **record, "unevaluatedProperties": False}


def _file(title: str, record: dict, defs: dict, keys: str) -> dict:
    """A record file in the shared wrapper: its records keyed by a key matching `keys`, each `record`."""
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": title,
        "$ref": "dataset_release.schema.json#/$defs/file",
        "properties": {
            "meta": {"type": "object", "properties": {"sources": SOURCES}},
            "data": {"type": "object", "propertyNames": {"pattern": keys},
                     "additionalProperties": {"$ref": "#/$defs/record"}},
        },
        "$defs": {**defs, "record": record},
    }



def _release(name: str, title: str, record: dict, defs: dict, keys: str) -> dict:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": f"{BASE}/{name}.schema.json",
        "title": title,
        "type": "object",
        "additionalProperties": False,
        "required": ["meta", "data"],
        "properties": {
            "meta": {"type": "object", "additionalProperties": False, "required": ["version", "date"],
                     "properties": {"version": {"type": "string", "minLength": 1},
                                    "date": {"description": "The day the data last changed.", "type": "string",
                                             "format": "date"},
                                    "sources": SOURCES}},
            "data": {"type": "object", "propertyNames": {"pattern": keys}, "additionalProperties": record},
        },
        "$defs": defs,
    }


def schemas() -> dict[str, dict]:
    """{release file name: its schema}."""
    product = _source("product.schema.json")
    family, defs = product["properties"], copy.deepcopy(product["$defs"])
    release = defs["release"]["properties"]
    pool = copy.deepcopy(defs["poolSet"])
    pool["required"] = ["set", "region"]
    entry = {
        "description": "One product in one language.",
        "type": "object",
        "additionalProperties": False,
        "required": ["id", "uuid", "familyUuid", "familyId", "language", "region", "set", "category", "name",
                     "releaseDate", "identifiers", "contentsStatus", "contents", "sources"],
        "properties": {
            "id": {"description": "Its key: <family id>:<language>.", "type": "string",
                   "pattern": r"^[a-z0-9.-]+:[a-z-]+$"},
            "uuid": {**release["uuid"], "description": "The release's UUID: this product in this language."},
            "familyUuid": {**family["uuid"], "description": "The UUID of the family, the product in every language."},
            "familyId": family["id"],
            "language": release["language"],
            "region": family["region"],
            "set": family["set"],
            "category": family["category"],
            "name": release["name"],
            "releaseDate": {"anyOf": [release["releaseDate"], {"type": "null"}]},
            "identifiers": {"type": "object", "additionalProperties": False, "properties": {
                **family["identifiers"]["properties"], **release["identifiers"]["properties"]}},
            "contentsStatus": family["contentsStatus"],
            "contents": {"type": "object", "additionalProperties": False, "required": ["sealed", "cards", "other"],
                         "properties": {
                             "sealed": {"type": "array", "items": {
                                 "type": "object", "additionalProperties": False, "required": ["product", "count"],
                                 "properties": {"product": {"description": "The AllProducts key of the product "
                                                                           "inside, in the same language.",
                                                            "type": "string", "pattern": r"^[a-z0-9.-]+:[a-z-]+$"},
                                                "count": {"type": "integer", "minimum": 1}}}},
                             "cards": {"type": "array", "items": {"$ref": "#/$defs/cardItem"}},
                             "other": {"type": "array", "items": {"$ref": "#/$defs/otherItem"}},
                             "pool": {"type": "array", "minItems": 1, "items": {"$ref": "#/$defs/releasePoolSet"}}}},
            "sources": release["sources"],
            "notes": family["notes"],
        },
    }
    defs["releasePoolSet"] = pool
    defs["cardItem"]["properties"]["printing"] = {**release["uuid"], "description": "The UUID of the printing the "
                                                  "card is, in the release's language (else the home language's)."}
    pool["properties"]["setUuid"] = family["uuid"] | {"description": "The set's UUID."}
    pool["required"] = ["set", "region", "setUuid"]
    sets = _source("sets.schema.json")
    set_record = copy.deepcopy(sets["$defs"]["set"])
    set_record["properties"] = {"id": {"description": "Its key: <region>/<set>.", "type": "string",
                                       "pattern": "^(international|asia)/"}, **set_record["properties"]}
    set_record["required"] = ["id", *set_record.get("required", [])]
    set_record["properties"]["serie"] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["id", "uuid", "game", "name"],
        "properties": {
            "id": {"type": "string"},
            "uuid": family["uuid"],
            "game": {"enum": ["tcg", "pocket"]},
            "name": {"type": "object"},
        },
    }
    set_record["properties"]["parentSetUuid"] = family["uuid"] | {"description": "The UUID of parentSet."}
    set_record["properties"]["correspondingSetUuids"] = {
        "description": "The UUIDs of correspondingSets, in the same order.",
        "type": "array",
        "minItems": 1,
        "uniqueItems": True,
        "items": family["uuid"],
    }
    set_record["dependentRequired"] = {
        "parentSet": ["parentSetUuid"],
        "parentSetUuid": ["parentSet"],
        "correspondingSets": ["correspondingSetUuids"],
        "correspondingSetUuids": ["correspondingSets"],
    }
    cards = _source("cards.schema.json")
    card_defs = cards["$defs"]
    mechanics_schema = _source("mechanics.schema.json")
    shared_card_defs = {
        name: copy.deepcopy(card_defs[name])
        for name in ("language", "localizedText", "pokemonType", "heldItem", "attack", "ability", "weakness", "resistance")
    }
    mechanic_def = copy.deepcopy(mechanics_schema["$defs"]["mechanic"])
    mechanics_prop = {
        "description": "Sorted canonical all-lowercase kebab-case Pokémon TCG mechanics carried by this card/oracle.",
        "type": "array",
        "minItems": 1,
        "uniqueItems": True,
        "items": {"$ref": "#/$defs/mechanic"},
    }
    rule_box_prop = {
        "description": "Whether this card/oracle carries a Rule Box (EX, ex — including Pokémon TCG Pocket ex — MEGA, "
                       "GX, V, VMAX, VSTAR, V-UNION, BREAK, LV.X, LEGEND, Radiant, or Prism Star). GLC exclusion "
                       "applies only to paper TCG.",
        "type": "boolean",
    }
    card = copy.deepcopy(card_defs["card"])
    uuid = family["uuid"]
    natural = {"type": "string", "pattern": "^(international|asia)/"}
    multi_card_def = {
        "description": "Multi-card linkage for complete 2-card LEGEND pairs and 4-card V-UNION sets.",
        "type": "object",
        "additionalProperties": False,
        "required": ["type", "part", "totalParts", "parts", "partUuids"],
        "properties": {
            "type": {"enum": ["legend", "v-union"]},
            "part": {"type": "integer", "minimum": 1, "maximum": 4},
            "totalParts": {"enum": [2, 4]},
            "parts": {
                "description": "Ordered AllCards keys of every card in this multi-card group.",
                "type": "array",
                "minItems": 2,
                "maxItems": 4,
                "uniqueItems": True,
                "items": natural,
            },
            "partUuids": {
                "description": "Card UUIDs of parts, in the same order.",
                "type": "array",
                "minItems": 2,
                "maxItems": 4,
                "uniqueItems": True,
                "items": uuid,
            },
        },
        "allOf": [
            {
                "if": {"properties": {"type": {"const": "legend"}}},
                "then": {
                    "properties": {
                        "part": {"maximum": 2},
                        "totalParts": {"const": 2},
                        "parts": {"minItems": 2, "maxItems": 2},
                        "partUuids": {"minItems": 2, "maxItems": 2},
                    },
                },
            },
            {
                "if": {"properties": {"type": {"const": "v-union"}}},
                "then": {
                    "properties": {
                        "part": {"maximum": 4},
                        "totalParts": {"const": 4},
                        "parts": {"minItems": 4, "maxItems": 4},
                        "partUuids": {"minItems": 4, "maxItems": 4},
                    },
                },
            },
        ],
    }
    legality_val = {"enum": ["legal", "banned", "not_legal"]}
    legalities = {
        "description": "Oracle-level format legalities (Scryfall-style). Paper TCG carries the five paper formats; "
                       "Pokémon TCG Pocket carries only 'pocket'.",
        "oneOf": [
            {
                "type": "object",
                "additionalProperties": False,
                "required": ["standard", "expanded", "glc", "standardJp", "extraJp"],
                "properties": {f: legality_val for f in ("standard", "expanded", "glc", "standardJp", "extraJp")},
            },
            {
                "type": "object",
                "additionalProperties": False,
                "required": ["pocket"],
                "properties": {"pocket": legality_val},
            },
        ],
    }
    card["properties"].pop("versions")
    card["properties"].pop("imageLanguages")
    card["properties"].update(
        id={"description": "Its key: <region>/<TCGdex card id>. TCGdex's card id is the id without its region.",
            "type": "string", "pattern": "^(international|asia)/[^/]+-[^/]+$"},
        region=family["region"], set=family["set"], setUuid=uuid,
        ruleBox=rule_box_prop,
        mechanics=mechanics_prop,
        multiCard={"$ref": "#/$defs/multiCard"},
        legalities={"$ref": "#/$defs/legalities"},
        printings={"description": "The AllPrintings keys of the card's printings.",
                   "type": "array", "items": {"type": "string"}},
    )
    card["required"] = ["uuid", "id", "region", "set", "setUuid", "oracleId", "illustrationId", "localId", "category",
                        "name", "ruleBox", "legalities", "printings"]
    version = card_defs["version"]["properties"]
    printing = {
        "type": "object", "additionalProperties": False,
        "required": ["uuid", "id", "cardUuid", "oracleId", "illustrationId", "card", "region", "set", "setUuid",
                     "localId", "language", "versionKey", "finishes", "tournamentLegal"],
        "properties": {
            "uuid": uuid,
            "id": {"description": "Its key: <region>/<card id>~<language>[~<promo types>].",
                   "type": "string", "pattern": "^(international|asia)/[^/~]+~[^/~]+(~[^/~]+)?$"},
            "cardUuid": uuid, "oracleId": uuid, "illustrationId": uuid,
            "card": {"description": "The AllCards key of the card.", "type": "string"},
            "region": family["region"], "set": family["set"], "setUuid": uuid, "localId": {"type": "string"},
            "language": copy.deepcopy(version["printings"]["propertyNames"]), "versionKey": {"type": "string"},
            "promoTypes": version["promoTypes"], "oversized": version["oversized"], "finishes": version["finishes"],
            "identifiers": version["identifiers"],
            "tournamentLegal": {"type": "boolean",
                                "description": "Whether this printing is legal for sanctioned tournament play "
                                               "(false for oversized, Worlds decks, Classic Collection, My First Battle, "
                                               "metal, Ancient Mew, etc.)."},
            "image": {"type": "string", "format": "uri"},
        },
    }
    keys = {"region": "^(international|asia)/"}
    oracle_gameplay_fields = (
        "hp", "types", "stage", "suffix", "evolveFrom", "retreat", "trainerType", "energyType",
        "dexId", "effect", "item", "attacks", "abilities", "weaknesses", "resistances",
    )
    oracle = {
        "description": "One gameplay card (oracleId): canonical gameplay fields, mechanics/ruleBox, oracle-level "
                       "legalities, and its AllCards keys.",
        "type": "object",
        "additionalProperties": False,
        "required": ["oracleId", "game", "category", "name", "ruleBox", "legalities", "canonicalCard", "cards"],
        "properties": {
            "oracleId": uuid,
            "game": {"enum": ["tcg", "pocket"]},
            "category": copy.deepcopy(card_defs["card"]["properties"]["category"]),
            "name": copy.deepcopy(card_defs["card"]["properties"]["name"]),
            "ruleBox": rule_box_prop,
            "mechanics": mechanics_prop,
            "legalities": {"$ref": "#/$defs/legalities"},
            "canonicalCard": {**natural, "description": "The AllCards key of the canonical representative print."},
            "cards": {"description": "Sorted AllCards keys of every print sharing this oracleId.", "type": "array",
                      "minItems": 1, "uniqueItems": True, "items": natural},
            **{f: copy.deepcopy(card_defs["card"]["properties"][f]) for f in oracle_gameplay_fields},
        },
    }
    pair = {"type": "array", "prefixItems": [natural, uuid], "items": False, "minItems": 2}
    by_uuid = {"type": "object", "propertyNames": {"format": "uuid"}}
    uuids_doc = {
        "$schema": "https://json-schema.org/draft/2020-12/schema", "$id": f"{BASE}/AllUuids.schema.json",
        "title": "pkmjson AllUuids: every UUID and the natural key of its record",
        "type": "object", "additionalProperties": False, "required": ["meta", "data"],
        "properties": {
            "meta": _release("AllUuids", "", {}, {}, "")["properties"]["meta"],
            "data": {"type": "object", "additionalProperties": False,
                     "required": ["series", "sets", "cards", "printings", "oracles", "illustrations", "productReleases"],
                     "properties": {
                         "series": {**by_uuid, "additionalProperties": natural},
                         "sets": {**by_uuid, "additionalProperties": natural},
                         "cards": {**by_uuid, "additionalProperties": pair},
                         "printings": {**by_uuid, "additionalProperties": {
                             "type": "array", "prefixItems": [natural, {"type": "string"}, {"type": "string"}],
                             "items": False, "minItems": 3}},
                         "oracles": {**by_uuid, "additionalProperties": {"type": "array", "minItems": 1,
                                                                          "items": natural}},
                         "illustrations": {**by_uuid, "additionalProperties": {"type": "array", "minItems": 1,
                                                                                "items": natural}},
                         "productReleases": {**by_uuid, "additionalProperties": {
                             "type": "array", "prefixItems": [{"type": "string", "pattern": ":"}, uuid],
                             "items": False, "minItems": 2}}}},
        },
    }
    translations = _source("translations.schema.json")
    all_translations = _release("AllTranslations", "pkmjson AllTranslations: per language, the localized word "
                                "for each English enum value", translations["additionalProperties"], {},
                                translations["propertyNames"]["pattern"])
    all_translations["properties"]["data"]["propertyNames"] = copy.deepcopy(translations["propertyNames"])
    oracle_defs = {**shared_card_defs, "mechanic": mechanic_def, "legalities": legalities}
    card_release_defs = {**shared_card_defs, "mechanic": mechanic_def, "multiCard": multi_card_def, "legalities": legalities}
    all_oracles = _release("AllOracles", "pkmjson AllOracles: every gameplay card (oracleId) with canonical "
                           "gameplay fields, mechanics, format legalities, and print keys", oracle, oracle_defs,
                           uuid["pattern"])
    return {
        "AllUuids": uuids_doc,
        "AllTranslations": all_translations,
        "AllOracles": all_oracles,
        "AllCards": _file("pkmjson AllCards: every TCGdex card, with its oracle id, mechanics and legalities",
                          _record("cardRecord", card), card_release_defs, keys["region"]),
        "AllPrintings": _file("pkmjson AllPrintings: every card in every language and version",
                              _record("printingRecord", printing), {}, keys["region"]),
        "AllProducts": _file("pkmjson AllProducts: every product in every language",
                             _record("productRecord", entry), defs, r"^[a-z0-9.-]+:[a-z-]+$"),
        "AllSets": _file("pkmjson AllSets: every set, its series, its TCGdex facts and its printed name and logo per "
                         "language", _record("setRecord", set_record), sets["$defs"], sets["propertyNames"]["pattern"]),
    }


def documents(records: dict[str, dict], meta: dict) -> dict[str, dict]:
    """{record file: {"meta": meta and contractVersion 2, "data": its records}} for the four record files. A release
    meets contract version 2: these files, Uuids.json and every record's id."""
    meta = {**meta, "contractVersion": CONTRACT_VERSION}
    return {name: {"meta": meta, "data": records[name]} for name in RECORD_FILES}


def id_errors(records: dict[str, dict]) -> list[str]:
    """Each record of the release record files whose id (or oracleId for AllOracles) is not its key. JSON Schema
    cannot compare the two."""
    out = []
    for name in RECORD_FILES:
        found = []
        for key, record in records[name].items():
            if record.get("id") != key:
                found.append(f"{name}.json: {key}: " + (f"id is {record['id']}, not its key" if "id" in record
                                                        else "has no id"))
        out += found[:MAX_ERRORS] + ([f"{name}.json: and {len(found) - MAX_ERRORS} more"] if len(found) > MAX_ERRORS else [])
    if "AllOracles" in records:
        found = []
        for key, record in records["AllOracles"].items():
            if record.get("oracleId") != key:
                found.append(f"AllOracles.json: {key}: " + (f"oracleId is {record['oracleId']}, not {key}"
                                                            if "oracleId" in record else "has no oracleId"))
        out += found[:MAX_ERRORS] + ([f"AllOracles.json: and {len(found) - MAX_ERRORS} more"]
                                     if len(found) > MAX_ERRORS else [])
    return out
