"""Uuids.json, the UUID registry in the shape the four datasets share (AutoMana's docs/architecture/
DATASET_UUID_CONTRACT.md, registry format version 1), built from the release records and data/uuids/.

    {"meta": {"version", "date", "sources", "uuidsVersion": 1}, "data": {kind: {uuid: entry}}}

| kind | data/uuids/ | a live entry's `id` |
|---|---|---|
| `printings` | printings | the AllPrintings key, `<region>/<printing id>` |
| `oracles` | oracles | the oracle's fingerprint: its key in data/uuids/oracles.json without `fingerprint:` |
| `sets` | sets | the AllSets key, `<region>/<set>` |
| `products` | productReleases | the AllProducts key, `<family id>:<language>`: one product in one language |
| `cards` | cards | the AllCards key, `<region>/<card id>` |
| `series` | series | `<region>/<serie>`, as AllSets names a set's series |
| `productFamilies` | products | the family id: AllProducts' `familyId` |
| `illustrations` | illustrations | the artwork identity key (`art:<sha1>`, `card:<region>/<id>`, or `group:<name>`) |

The first four are the contract's, the others pkmjson's own. A live printing also has its `oracleId`.

`aliases` are the ids a record had before, in the form of `id`. data/uuids/ keeps them as identity keys and bridges:
a set's, card's or series' identity key is its id, a printing's names its card's UUID, language and version key,
so each key its card ever had gives one of its ids, and a release's names its family's UUID and its language. An
old id belongs to one UUID only: the one a bridge names, since a bridge says where an alias was last, else the one
an identity key names. An id a live record has is no other record's alias.

A UUID no record holds is retired: `{"status": "retired", "successors": [...]}`, with the successors data/uuids/
records (tools/uuids.py), and the id it had when one is known. A retired printing keeps its card's oracleId while
the card is live.

`retiredReasons` is no kind: {code: {"description", "printings": [UUID]}} says why each retired printing without a
successor left (uuids.RETIRED_REASONS). It is beside the kinds and not on the entry because the shared schema, which
the four datasets hold one copy of, lets a retired entry have no other field.

errors() is the build's check: the document against dataset_uuids.schema.json, and each live record in it once,
live, under its kind, with its id.
"""
from __future__ import annotations

import collections
import functools
import re

from jsonschema import Draft202012Validator, FormatChecker

import release_schema
import uuids
from pkmjson import printing_id

VERSION = 1
# {Uuids.json kind: data/uuids/ kind}
KINDS = {"printings": "printings", "oracles": "oracles", "sets": "sets", "products": "productReleases",
         "cards": "cards", "series": "series", "productFamilies": "products", "illustrations": "illustrations"}
OWN_KINDS = ("cards", "series", "productFamilies", "illustrations")
NATURAL = re.compile(r"^(international|asia)/")
MAX_ERRORS = release_schema.MAX_ERRORS


def live(records: dict[str, dict], series: dict, families: list[dict], oracles: dict[str, str],
         illustrations: dict[str, str] | None = None) -> dict[str, dict]:
    """{kind: {UUID: live entry}}. `records` are the release files' data ({"AllSets": ..., ...}), `series` is
    sets/series.json, `families` the product families, `oracles` {oracle UUID: its fingerprint}, and `illustrations`
    {illustration UUID: its identity key}."""
    return {
        "printings": {p["uuid"]: {"id": key, "oracleId": p["oracleId"]} for key, p in records["AllPrintings"].items()},
        "oracles": {u: {"id": fingerprint} for u, fingerprint in oracles.items()},
        "sets": {s["uuid"]: {"id": key} for key, s in records["AllSets"].items()},
        "products": {e["uuid"]: {"id": key} for key, e in records["AllProducts"].items()},
        "cards": {c["uuid"]: {"id": key} for key, c in records["AllCards"].items()},
        "series": {s["uuid"]: {"id": key} for key, s in series.items()},
        "productFamilies": {f["uuid"]: {"id": f["id"]} for f in families},
        "illustrations": {u: {"id": key} for u, key in (illustrations or {}).items()},
    }


def oracle_fingerprints(entries: dict) -> dict[str, str]:
    """{oracle UUID: fingerprint} from uuids.Spine.live()["oracles"], which is keyed by fingerprint."""
    return {e.targets[0][0]["oracleId"]: fingerprint for fingerprint, e in entries.items()}


def illustration_identities(entries: dict) -> dict[str, str]:
    """{illustration UUID: identity key} from uuids.Spine.live()["illustrations"]."""
    return {e.targets[0][0]["illustrationId"]: ident for ident, e in entries.items()}


def _reverse(part: dict[str, str], prefix: str = "") -> dict[str, list[str]]:
    """{UUID: the keys (with `prefix`, stripped of it) that name it}."""
    out: dict[str, list[str]] = collections.defaultdict(list)
    for key, u in sorted(part.items()):
        if key.startswith(prefix):
            out[u].append(key[len(prefix):])
    return out


def claims(kind: str, registry: dict) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """The ids data/uuids/ says each UUID of `kind` had: ([(id, UUID)] from identity keys, [(id, UUID)] from
    bridges). A bridge says where an alias was last, so it outranks an identity key that names another UUID."""
    part = registry[KINDS[kind]]
    keys, bridges = part["keys"], part["bridges"]
    if kind in ("sets", "cards", "series"):
        return list(keys.items()), [(a, u) for a, u in bridges.items() if NATURAL.match(a)]
    if kind == "oracles":
        return [(k.removeprefix("fingerprint:"), u) for k, u in keys.items() if k.startswith("fingerprint:")], []
    if kind == "illustrations":
        return list(keys.items()), []
    if kind == "printings":
        card_keys = _reverse(registry["cards"]["keys"])
        out = []
        for key, u in keys.items():
            card, lang, version = key.split(":", 2)
            out += [(printing_id(card_key, lang, {"key": version}), u) for card_key in card_keys.get(card, [])]
        return out, []
    if kind == "products":
        family = registry["products"]
        family_ids = _reverse({**family["keys"], **family["bridges"]}, "id:")
        out = []
        for key, u in keys.items():
            owner, _, lang = key.rpartition(":")
            out += [(f"{fid}:{lang}", u) for fid in family_ids.get(owner, [])]
        return out, [(a.removeprefix("id:"), u) for a, u in bridges.items() if a.startswith("id:")]
    if kind == "productFamilies":
        return ([(k.removeprefix("id:"), u) for k, u in keys.items() if k.startswith("id:")],
                [(a.removeprefix("id:"), u) for a, u in bridges.items() if a.startswith("id:")])
    raise KeyError(kind)


def _entries(kind: str, now: dict[str, dict], registry: dict, card_oracles: dict[str, str],
             live_cards: dict[str, str]) -> dict[str, dict]:
    part = registry[KINDS[kind]]
    live_ids = {e["id"] for e in now.values()}
    owner: dict[str, str] = {}
    for ranked in claims(kind, registry):   # identity keys first, then bridges, which win
        for x, u in sorted(ranked):
            if x not in live_ids:
                owner[x] = u
    ids = _reverse(owner)
    identities = _reverse(part["keys"]) if kind == "printings" else {}
    recorded = part.get("successors", {})
    uuids = set(part["keys"].values()) | set(part["bridges"].values()) | set(now) | set(recorded)
    out = {}
    for u in sorted(uuids):
        if u in now:
            entry = dict(now[u])
            if ids.get(u):
                entry["aliases"] = ids[u]
            out[u] = entry
            continue
        entry = {"status": "retired", "successors": sorted(recorded.get(u, []))}
        # a printing's identity keys all name its card: the card's UUID, then its language and version key
        card = identities[u][0].split(":", 1)[0] if identities.get(u) else None
        if had := ids.get(u):
            # the id it had under its card's current key, when its card is live, else the first
            last = next((x for x in had if card in live_cards and x.startswith(f"{live_cards[card]}~")), had[0])
            entry["id"] = last
            if rest := [x for x in had if x != last]:
                entry["aliases"] = rest
        if (oracle := card_oracles.get(card)) is not None:
            entry["oracleId"] = oracle
        out[u] = entry
    return out


def retired_reasons(printings: dict[str, dict], registry: dict) -> dict[str, dict]:
    """{code: {"description", "printings"}} for every retired printing of `printings` (Uuids.json's entries) without a
    successor. One the registry holds no reason for is only no longer listed."""
    recorded = registry["printings"].get("reasons", {})
    found = collections.defaultdict(list)
    for u, entry in sorted(printings.items()):
        if entry.get("status") == "retired" and not entry["successors"]:
            found[recorded.get(u, "not-listed")].append(u)
    return {code: {"description": uuids.RETIRED_REASONS[code], "printings": us} for code, us in sorted(found.items())}


def document(now: dict[str, dict], registry: dict, meta: dict, card_oracles: dict[str, str],
             live_cards: dict[str, str]) -> dict:
    """Uuids.json, from live() and the registry. `meta` is the release files' meta, `card_oracles` {card UUID:
    its oracleId} and `live_cards` {card UUID: its AllCards key} of the live cards."""
    data = {kind: _entries(kind, now[kind], registry, card_oracles, live_cards) for kind in KINDS}
    return {"meta": {**meta, "uuidsVersion": VERSION},
            "data": {**data, "retiredReasons": retired_reasons(data["printings"], registry)}}


def build(whole: uuids.Spine, records: dict[str, dict], registry: dict, meta: dict) -> tuple[dict, dict]:
    """(Uuids.json, live()) for the spine, its release records (spine.release_records) and its registry."""
    live_spine = whole.live()
    now = live(records, whole.series, [f.data for f in whole.families], oracle_fingerprints(live_spine["oracles"]),
               illustration_identities(live_spine["illustrations"]))
    cards = records["AllCards"]
    doc = document(now, registry, meta, {c["uuid"]: c["oracleId"] for c in cards.values()},
                   {c["uuid"]: key for key, c in cards.items()})
    return doc, now


@functools.cache
def _validators() -> tuple[Draft202012Validator, Draft202012Validator]:
    """The shared schema of the whole file, and its definition of a kind, for the kinds it leaves open."""
    shared = release_schema.shared()
    kind = {"$ref": "dataset_uuids.schema.json#/$defs/kind"}
    return tuple(Draft202012Validator(s, registry=release_schema.registry(), format_checker=FormatChecker())
                 for s in (shared["dataset_uuids.schema.json"], kind))


def _capped(found: list[str]) -> list[str]:
    return found[:MAX_ERRORS] + ([f"Uuids.json: and {len(found) - MAX_ERRORS} more"] if len(found) > MAX_ERRORS else [])


def errors(doc: dict, now: dict[str, dict]) -> list[str]:
    """What is wrong with `doc`, the Uuids.json built from live() `now`: the document against
    dataset_uuids.schema.json and pkmjson's own kinds against its kind, each live record not in it once, live,
    under its kind, with its id (and a printing its oracleId), a live entry no record has, a UUID in two kinds, a
    successor that is not a UUID of its kind, and an id two entries of a kind share. At most MAX_ERRORS of each."""
    schema, kind_schema = _validators()
    found = [f"Uuids.json: {e.json_path}: {e.message}" for e in schema.iter_errors(doc)]
    for kind in OWN_KINDS:
        found += [f"Uuids.json: $.data.{kind}{e.json_path[1:]}: {e.message}"
                  for e in kind_schema.iter_errors(doc.get("data", {}).get(kind, {}))]
    if found:
        return _capped(found)   # the checks below read the shape the schema describes
    data = doc["data"]
    out: list[str] = []
    for kind in KINDS:
        entries, mine = data.get(kind, {}), []
        for u, want in sorted(now[kind].items(), key=lambda kv: kv[1]["id"]):
            entry = entries.get(u)
            if entry is None:
                mine.append(f"Uuids.json {kind}: {want['id']}: its uuid {u} is missing")
            elif entry.get("status") == "retired":
                mine.append(f"Uuids.json {kind}: {want['id']}: its uuid {u} is retired")
            elif entry["id"] != want["id"] or entry.get("oracleId") != want.get("oracleId"):
                mine.append(f"Uuids.json {kind}: {want['id']}: its uuid {u} is given {entry['id']}"
                            + (f" and oracleId {entry.get('oracleId')}" if "oracleId" in want else ""))
        mine += [f"Uuids.json {kind}: {e['id']} ({u}) is live but no record has it"
                 for u, e in sorted(entries.items()) if e.get("status") != "retired" and u not in now[kind]]
        mine += [f"Uuids.json {kind}: {u} has the successor {s}, which is not a uuid of {kind}"
                 for u, e in sorted(entries.items()) for s in e.get("successors", []) if s not in entries]
        held = collections.Counter(x for e in entries.values() for x in [e.get("id"), *e.get("aliases", [])] if x)
        mine += [f"Uuids.json {kind}: id {x} is on {n} entries" for x, n in sorted(held.items()) if n > 1]
        out += _capped(mine)
    where: dict[str, list[str]] = collections.defaultdict(list)
    for kind in KINDS:
        for u in data.get(kind, {}):
            where[u].append(kind)
    out += _capped([f"Uuids.json: uuid {u} is in {' and '.join(k)}" for u, k in sorted(where.items()) if len(k) > 1])
    return out
