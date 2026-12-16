"""Deterministic artwork grouping (`illustrationId`) and optional offline pHash curation helper.

Scryfall provides three complementary grouping levels: `oracleId` (gameplay rules), `illustrationId` (same artwork
across reprints/languages/regions), and printing UUID (specific language and finish/promo version).

How `illustration_keys()` assigns each card a stable identity key (mapped to a UUIDv5 in `data/uuids/illustrations.json`):
1. Curated overrides in `mappings/illustrations.json` take precedence (`group:<group id>`), letting curators split
   distinct artworks by the same illustrator at the same rarity tier (e.g. Obsidian Flames vs Paldean Fates Charizard
   ex SAR by AKIRA EGAWA) or link identical artworks across missing/mismatched rarity or illustrator credits. Overridden
   credited cards still participate in bucket style inference and within-set ranking so adding an override never alters
   how remaining non-overridden cards are grouped.
2. Cards without an `illustrator` (and not in a curated group) receive a Trainer Kit key (`tk:<region>/<set>:<oracleId>`)
   within `trainer_kit` sets (where uncredited duplicates share artwork) or a card-scoped identity
   (`card:<region>/<id>`) elsewhere so uncredited Basic Energies, Trainers, and Asian sets never falsely merge.
3. Credited cards group by `(oracleId, normalized illustrator, art style)`, where `art style` separates regular
   standard-frame prints from Illustration Rares / Character Rares, Special Illustration Rares / Character Super Rares,
   Full Art Ultra Rares, Secret / Hyper / Crown Rares, Black & Gold Secret Rares, Japanese SM Trainer Rares, Shiny
   Rares, Shiny Ultra Rares, RGB Rares (`B`/`G`/`R`), and multi-card parts (LEGEND / V-UNION). Cards with missing or
   `"None"` rarity inherit an unambiguous style within their `(oracleId, illustrator)` bucket using set official card
   counts, and within-set collisions outside Trainer Kits and classic WOTC Holo/Non-Holo twins are disambiguated by set
   numbering order (so Regular vs Full Art GX or Rainbow vs Gold Secret Rares stay distinct and align across regions).

The offline CLI (`uv run python tools/illustrations.py`) is strictly for local curation (listing candidate multi-art
groups or comparing perceptual hashes of card images from `assets.tcgdex.net` when Pillow is installed); it is never
run during CI or `tools/validate.py`.
"""
from __future__ import annotations

import argparse
import collections
import functools
import hashlib
import io
import json
import re
import subprocess
import sys
import tarfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from jsonschema import Draft202012Validator, FormatChecker

import mechanics
from pkmjson import MAPPINGS, ROOT, read_json

ILLUSTRATIONS_PATH = MAPPINGS / "illustrations.json"
ILLUSTRATIONS_SCHEMA = ROOT / "schema" / "illustrations.schema.json"

# English Trainer Gallery / Galarian Gallery subsets whose TCGdex rarities use "Rare"/"Holo Rare" for CHR/CSR cards.
TG_GG_SETS = frozenset({"swsh9tg", "swsh10tg", "swsh11tg", "swsh12tg", "swsh12.5gg"})

# Sets whose "Secret Rare" cards are Black & Gold V/VMAX prints, distinct from Rainbow Rare "Secret Rare"/"Hyper rare"
# prints by the same illustrators in main SWSH expansions.
BLACK_GOLD_SECRET_SETS = frozenset({
    ("international", "swsh9tg"),
    ("international", "swsh10tg"),
    ("international", "swsh11tg"),
    ("international", "swsh12tg"),
    ("international", "swsh4.5sv"),
    ("asia", "S8b"),
})

# Japanese Sun & Moon expansions whose 4 Trainer Rare (TR) alt-art cards are labeled "Rare Holo" in TCGdex.
JP_TRAINER_RARE_SETS = frozenset({
    "SM9", "SM9a", "SM9b", "SM10", "SM10a", "SM10b", "SM11", "SM11a", "SM12",
})

# Classic WOTC sets that print identical-art Holo Rare and Non-Holo Rare (or Aquapolis a/b) twins at two set numbers.
WOTC_HOLO_TWIN_SETS = frozenset({
    "base2", "base3", "base5", "gym1", "gym2", "neo2", "ecard1", "ecard2", "ecard3",
})

# Canonical art-style tiers derived from TCGdex English rarity labels. `None` means unspecified/promo rarity, resolved
# against the other cards sharing the same `(oracleId, illustrator)`.
RARITY_STYLE: Mapping[str | None, str | None] = MappingProxyType({
    "Common": "standard",
    "Uncommon": "standard",
    "Rare": "standard",
    "Rare Holo": "standard",
    "Holo Rare": "standard",
    "Double rare": "standard",
    "Triple Rare": "standard",
    "Holo Rare V": "standard",
    "Holo Rare VMAX": "standard",
    "Holo Rare VSTAR": "standard",
    "ACE SPEC Rare": "standard",
    "Amazing Rare": "standard",
    "Radiant Rare": "standard",
    "Rare PRIME": "standard",
    "Rare Holo LV.X": "standard",
    "Rare Shining": "standard",
    "LEGEND": "standard",
    "Classic Collection": "standard",
    "One Diamond": "standard",
    "Two Diamond": "standard",
    "Three Diamond": "standard",
    "Four Diamond": "standard",
    "Illustration rare": "illustration-rare",
    "Character Rare": "illustration-rare",
    "One Star": "illustration-rare",
    "Special illustration rare": "special-illustration-rare",
    "Character Super Rare": "special-illustration-rare",
    "Three Star": "special-illustration-rare",
    "Ultra Rare": "ultra-rare",
    "Full Art Trainer": "ultra-rare",
    "Two Star": "ultra-rare",
    "Mega Attack Rare": "mega-attack-rare",
    "Black White Rare": "black-white-rare",
    "Futuristic Rare": "futuristic-rare",
    "Pikachu Rare": "pikachu-rare",
    "Hyper rare": "secret-rare",
    "Mega Hyper Rare": "secret-rare",
    "Secret Rare": "secret-rare",
    "Crown": "secret-rare",
    "Shiny rare": "shiny-rare",
    "Shiny rare V": "shiny-rare",
    "Shiny rare VMAX": "shiny-rare",
    "One Shiny": "shiny-rare",
    "Shiny Ultra Rare": "shiny-ultra-rare",
    "Two Shiny": "shiny-ultra-rare",
    "Promo": None,
    "None": None,
    None: None,
})

_NATURAL_RE = re.compile(r"\d+|\D+")


def _natural(local_id: str) -> tuple:
    return tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in _NATURAL_RE.findall(local_id))


def normalize_illustrator(illustrator: str | None) -> str | None:
    """Normalise an illustrator credit for grouping (case-folded, collapsed whitespace)."""
    if not isinstance(illustrator, str):
        return None
    cleaned = " ".join(illustrator.casefold().split())
    return cleaned or None


def _is_secret_number(local_id: str, official: int | None) -> bool | None:
    if not official or official <= 0:
        return None
    if local_id.isdigit():
        return int(local_id) > official
    return None


@dataclass(frozen=True)
class IllustrationOverrides:
    """Read-only curated illustration overrides from ``mappings/illustrations.json``."""
    card_to_group: Mapping[str, str]
    groups: Mapping[str, tuple[str, ...]]


EMPTY_OVERRIDES = IllustrationOverrides(MappingProxyType({}), MappingProxyType({}))


@functools.lru_cache(maxsize=4)
def load_illustrations(path: Path = ILLUSTRATIONS_PATH) -> IllustrationOverrides:
    """Load and validate ``mappings/illustrations.json`` as a read-only ``IllustrationOverrides``."""
    if not path.exists():
        return EMPTY_OVERRIDES
    raw = read_json(path)
    if not isinstance(raw, dict) or not isinstance(raw.get("groups"), dict):
        raise ValueError(f"{path}: expected a JSON object with a 'groups' object")
    card_to_group: dict[str, str] = {}
    groups: dict[str, tuple[str, ...]] = {}
    for group_id, entry in sorted(raw["groups"].items()):
        cards = entry.get("cards") if isinstance(entry, dict) else None
        if not isinstance(cards, list) or not cards or not all(isinstance(c, str) and "/" in c for c in cards):
            raise ValueError(f"{path}: group {group_id!r} must have a non-empty list of '<region>/<card id>' strings")
        seen_in_group: set[str] = set()
        for card_key in cards:
            if card_key in seen_in_group:
                raise ValueError(f"{path}: group {group_id!r} lists {card_key!r} twice")
            if card_key in card_to_group:
                raise ValueError(f"{path}: card {card_key!r} listed in both {card_to_group[card_key]!r} and {group_id!r}")
            seen_in_group.add(card_key)
            card_to_group[card_key] = group_id
        groups[group_id] = tuple(cards)
    return IllustrationOverrides(MappingProxyType(card_to_group), MappingProxyType(groups))


def _multi_card_parts(mech_cfg: dict | None = None) -> dict[str, int]:
    """{<region>/<card id>: 1-based part number} for complete LEGEND / V-UNION multi-card groups."""
    cfg = mechanics.load_mechanics() if mech_cfg is None else mech_cfg
    parts: dict[str, int] = {}
    for entry in cfg.get("multiCard") or ():
        for idx, card_key in enumerate(entry.get("parts") or (), start=1):
            parts[card_key] = idx
    return parts


def _base_style(card: dict, set_entry: dict, official: int | None, multi_part: int | None) -> str | None:
    rarity = card.get("rarity")
    region = set_entry.get("region")
    sid = set_entry.get("set")
    if rarity == "RGB Rare":
        style: str | None = f"rgb-rare:{card['localId'].lower()}"
    elif (region, sid) in BLACK_GOLD_SECRET_SETS and rarity == "Secret Rare":
        style = "black-gold-secret-rare"
    elif (region == "international" and sid == "sm12"
          and card["localId"].isdigit() and 237 <= int(card["localId"]) <= 248):
        # Cosmic Eclipse Character Rares (counterparts of Dream League SM11b-050..061) are labeled "Secret Rare".
        style = "illustration-rare"
    elif region == "asia" and sid == "SM8b" and rarity == "Ultra Rare" and card.get("category") == "Pokemon":
        # GX Ultra Shiny S/SSR Shiny Pokemon (161..243) are mislabeled "Ultra Rare"; match Hidden Fates sma "Shiny rare".
        style = "shiny-rare"
    elif region == "international" and sid == "sma" and rarity == "Shiny rare" and card.get("category") == "Trainer":
        # Hidden Fates Shiny Vault Full Art Trainers (SV81..SV86) are regular SR Trainers, not shiny Pokemon.
        style = "ultra-rare"
    elif region == "asia" and sid == "M1S" and rarity == "Secret Rare":
        # Mega Symphonia SR cards (076..086) are mislabeled "Secret Rare" instead of "Ultra Rare" (unlike M1L/M2..M5).
        style = "ultra-rare"
    elif (region == "asia" and sid in JP_TRAINER_RARE_SETS
          and rarity == "Rare Holo" and card.get("category") == "Trainer"):
        # Japanese Sun & Moon Trainer Rares (TR, 4 per SM9..SM12 expansion) are labeled "Rare Holo" in TCGdex.
        style = "trainer-rare"
    elif region == "international" and sid in TG_GG_SETS:
        if rarity in ("Rare", "Holo Rare"):
            style = "illustration-rare"
        elif rarity in ("Holo Rare V", "Holo Rare VMAX"):
            style = "special-illustration-rare"
        else:
            style = RARITY_STYLE.get(rarity)
    elif (region == "asia" and rarity == "Holo Rare"
          and _is_secret_number(card["localId"], official) is True):
        # TCGdex maps Japanese SWSH HR (Rainbow Hyper Rare) cards to "Holo Rare"; secret numbering identifies them.
        style = "secret-rare"
    else:
        style = RARITY_STYLE.get(rarity)
    if multi_part is not None:
        return f"{style or 'standard'}:part-{multi_part}"
    return style


def _art_key(oracle_id: str, illustrator: str, style: str) -> str:
    payload = {"oracle": oracle_id, "illustrator": illustrator, "style": style}
    digest = hashlib.sha1(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    return f"art:{digest}"


def _is_wotc_holo_twin_group(region: str, set_id: str, set_members: list[tuple[str, dict, dict]]) -> bool:
    if region != "international" or set_id not in WOTC_HOLO_TWIN_SETS:
        return False
    # Gym Heroes Trainer leaders (Brock, Erika, Lt. Surge, Misty) have distinct Holo vs Non-Holo artwork.
    if set_id == "gym1" and set_members[0][2].get("category") == "Trainer":
        return False
    # Jungle Electrode #18 (Non-Holo) was misprinted with Base Set's artwork, distinct from #2 (Holo).
    if set_id == "base2" and {c["localId"] for _, _, c in set_members} == {"2", "18"}:
        return False
    return True


def illustration_keys(
    cards: Mapping[str, dict],
    sets: Mapping[str, dict],
    overrides: IllustrationOverrides | None = None,
    mech_cfg: dict | None = None,
) -> dict[tuple[str, str], str]:
    """{(region, card id): illustration identity key} for every card in ``cards``.

    Requires ``card["oracleId"]`` to be populated on every card (called right after ``oracles`` in ``uuids.py``).
    Identity keys use one of four self-describing prefixes:
    - ``group:<name>``: curated override in ``mappings/illustrations.json``;
    - ``tk:<region>/<set>:<oracleId>``: uncredited duplicates within a ``trainer_kit`` set;
    - ``card:<region>/<card id>``: card-scoped identity (missing illustrator or ambiguous promo/secret);
    - ``art:<sha1>``: deterministic hash of ``(oracleId, normalized illustrator, resolved art style)``.
    """
    eff_overrides = load_illustrations() if overrides is None else overrides
    multi_parts = _multi_card_parts(mech_cfg)
    out: dict[tuple[str, str], str] = {}
    buckets: dict[tuple[str, str], list[tuple[str, str, dict, int | None, dict, str | None]]] = collections.defaultdict(list)

    for skey, body in cards.items():
        region = body["region"]
        set_entry = sets.get(skey) or {"region": region, "set": body["set"]}
        official = ((set_entry.get("tcgdex") or {}).get("cardCount") or {}).get("official")
        for card in body["cards"]:
            card_key = f"{region}/{card['id']}"
            if group_id := eff_overrides.card_to_group.get(card_key):
                out[region, card["id"]] = f"group:{group_id}"
            ill = normalize_illustrator(card.get("illustrator"))
            if ill is None:
                if (region, card["id"]) not in out:
                    if set_entry.get("setType") == "trainer_kit":
                        out[region, card["id"]] = f"tk:{skey}:{card['oracleId']}"
                    else:
                        out[region, card["id"]] = f"card:{card_key}"
                continue
            # Keep overridden credited cards in buckets so style inference and within-set ranking stay invariant.
            style = _base_style(card, set_entry, official, multi_parts.get(card_key))
            buckets[(card["oracleId"], ill)].append((region, skey, set_entry, official, card, style))

    for (oracle_id, ill), items in buckets.items():
        known_styles = {st for *_, st in items if st is not None}
        has_secret_standard = any(
            st == "standard" and _is_secret_number(c["localId"], off) is True
            for _, _, _, off, c, st in items
        )
        secs_in_bucket = {_is_secret_number(c["localId"], off) for _, _, _, off, c, _ in items}
        provisional: dict[str, list[tuple[str, str, dict, dict]]] = collections.defaultdict(list)

        for region, skey, set_entry, official, card, st in items:
            card_key = f"{region}/{card['id']}"
            sec = _is_secret_number(card["localId"], official)
            if st is not None:
                resolved: str | None = st
            elif len(known_styles) == 0:
                if True in secs_in_bucket and False in secs_in_bucket:
                    resolved = "secret-unknown" if sec else "standard"
                else:
                    resolved = "standard"
            elif len(known_styles) == 1:
                only = next(iter(known_styles))
                has_nonsecret_only = any(
                    s_ == only and _is_secret_number(c_["localId"], o_) is False
                    for _, _, _, o_, c_, s_ in items
                )
                if sec is True and only == "standard" and not has_secret_standard:
                    resolved = "secret-unknown"
                elif (sec is False and only != "standard"
                      and set_entry.get("setType") not in ("promo", "pocket_promo")
                      and not has_nonsecret_only):
                    resolved = "standard"
                else:
                    resolved = only
            else:
                if card.get("rarity") == "Promo" or set_entry.get("setType") in ("promo", "pocket_promo"):
                    out.setdefault((region, card["id"]), f"card:{card_key}")
                    continue
                if sec is False and "standard" in known_styles:
                    resolved = "standard"
                elif sec is True:
                    non_std = known_styles - {"standard"}
                    if len(non_std) == 1:
                        resolved = next(iter(non_std))
                    else:
                        out.setdefault((region, card["id"]), f"card:{card_key}")
                        continue
                else:
                    out.setdefault((region, card["id"]), f"card:{card_key}")
                    continue
            provisional[resolved].append((region, skey, set_entry, card))

        # Disambiguate cards sharing (oracleId, illustrator, style) within a single set (outside Trainer Kits and
        # classic WOTC Holo/Non-Holo twin sets, which legitimately print identical art at two set numbers).
        for resolved_style, members in provisional.items():
            by_set: dict[str, list[tuple[str, dict, dict]]] = collections.defaultdict(list)
            for region, skey, set_entry, card in members:
                by_set[skey].append((region, set_entry, card))
            for _skey, set_members in by_set.items():
                set_type = set_members[0][1].get("setType")
                set_id = set_members[0][1].get("set")
                reg = set_members[0][0]
                if (len(set_members) == 1 or set_type == "trainer_kit"
                        or _is_wotc_holo_twin_group(reg, set_id, set_members)):
                    for region, _, card in set_members:
                        out.setdefault((region, card["id"]), _art_key(oracle_id, ill, resolved_style))
                elif set_type in ("promo", "pocket_promo"):
                    for region, _, card in set_members:
                        out.setdefault((region, card["id"]), f"card:{region}/{card['id']}")
                else:
                    ordered = sorted(set_members, key=lambda item: (_natural(item[2]["localId"]), item[2]["id"]))
                    for rank, (region, _, card) in enumerate(ordered):
                        final_style = resolved_style if rank == 0 else f"{resolved_style}#{rank + 1}"
                        out.setdefault((region, card["id"]), _art_key(oracle_id, ill, final_style))

    return out


def illustration_errors(spine, path: Path | None = None) -> list[str]:
    """Validate ``mappings/illustrations.json`` against its schema and the spine, and check that every card carries
    a valid ``illustrationId`` consistent with ``illustration_keys()``."""
    cfg_path = ILLUSTRATIONS_PATH if path is None else path
    errors: list[str] = []
    if cfg_path.exists():
        schema = Draft202012Validator(read_json(ILLUSTRATIONS_SCHEMA), format_checker=FormatChecker())
        raw = read_json(cfg_path)
        schema_errs = [f"{cfg_path}: {e.json_path}: {e.message}" for e in schema.iter_errors(raw)]
        if schema_errs:
            return schema_errs
    try:
        overrides = load_illustrations(cfg_path)
    except (OSError, ValueError) as exc:
        return [str(exc)]

    card_meta: dict[str, tuple[str, str, str | None]] = {}
    for skey, body in spine.cards.items():
        game = (spine.sets.get(skey) or {}).get("game", "tcg")
        for card in body["cards"]:
            card_meta[f"{body['region']}/{card['id']}"] = (game, card["category"], card.get("illustrationId"))

    for group_id, card_keys in sorted(overrides.groups.items()):
        if list(card_keys) != sorted(card_keys):
            errors.append(f"{cfg_path}: group {group_id!r} cards must be sorted")
        games: set[str] = set()
        cats: set[str] = set()
        ill_ids: set[str | None] = set()
        for ck in card_keys:
            meta = card_meta.get(ck)
            if meta is None:
                errors.append(f"{cfg_path}: group {group_id!r} names missing card {ck}")
                continue
            games.add(meta[0])
            cats.add(meta[1])
            ill_ids.add(meta[2])
        if len(games) > 1:
            errors.append(f"{cfg_path}: group {group_id!r} mixes games {sorted(games)}")
        if len(cats) > 1:
            errors.append(f"{cfg_path}: group {group_id!r} mixes categories {sorted(cats)}")
        if None in ill_ids:
            errors.append(f"{cfg_path}: group {group_id!r} contains card(s) missing illustrationId")
        elif len(ill_ids) > 1:
            errors.append(f"{cfg_path}: group {group_id!r} cards span {len(ill_ids)} illustrationIds")
    return errors


def disjoint_illustration_uuid_errors(
    before_cards: Mapping[str, dict],
    after_cards: Mapping[str, dict],
) -> list[str]:
    """Flag any surviving ``illustrationId`` UUID whose card set became completely disjoint between two snapshots.

    Cards are matched by their stable ``uuid`` (falling back to ``<region>/<id>`` when absent) so valid set renames
    via ``mappings/tcgdex_renames.json`` do not trigger false positives. A UUID surviving with zero overlapping cards
    would silently point consumers at different artwork without retiring the old UUID or recording a successor.
    """
    before_ids: dict[str, set[str]] = collections.defaultdict(set)
    before_labels: dict[str, set[str]] = collections.defaultdict(set)
    for body in before_cards.values():
        region = body["region"]
        for card in body["cards"]:
            if uid := card.get("illustrationId"):
                label = f"{region}/{card['id']}"
                before_ids[uid].add(card.get("uuid") or label)
                before_labels[uid].add(label)
    after_ids: dict[str, set[str]] = collections.defaultdict(set)
    after_labels: dict[str, set[str]] = collections.defaultdict(set)
    for body in after_cards.values():
        region = body["region"]
        for card in body["cards"]:
            if uid := card.get("illustrationId"):
                label = f"{region}/{card['id']}"
                after_ids[uid].add(card.get("uuid") or label)
                after_labels[uid].add(label)

    errors: list[str] = []
    for uid in sorted(before_ids.keys() & after_ids.keys()):
        if before_ids[uid].isdisjoint(after_ids[uid]):
            was = ", ".join(sorted(before_labels[uid])[:4])
            now = ", ".join(sorted(after_labels[uid])[:4])
            errors.append(
                f"illustrationId {uid} survived with a disjoint card set (was [{was}], now [{now}])"
            )
    return errors


def disjoint_uuid_errors_since(ref: str, after_cards: Mapping[str, dict]) -> list[str]:
    """Run ``disjoint_illustration_uuid_errors`` against ``data/cards`` at git ref ``ref``."""
    resolved = subprocess.run(["git", "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], cwd=ROOT, capture_output=True)
    if resolved.returncode != 0:
        return [f"illustration continuity check: unknown git ref {ref!r}"]
    has_cards = subprocess.run(["git", "cat-file", "-e", f"{ref}:data/cards"], cwd=ROOT, capture_output=True)
    if has_cards.returncode != 0:
        return []
    archive = subprocess.run(["git", "archive", ref, "data/cards"], cwd=ROOT, capture_output=True)
    if archive.returncode != 0:
        detail = archive.stderr.decode("utf-8", errors="replace").strip()
        return [f"illustration continuity check: failed to archive data/cards at {ref!r}: {detail}"]
    before_cards: dict[str, dict] = {}
    with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
        for member in tar.getmembers():
            if not member.isfile() or not member.name.endswith(".json"):
                continue
            handle = tar.extractfile(member)
            if handle is None:
                continue
            body = json.load(handle)
            before_cards[f"{body['region']}/{body['set']}"] = body
    return disjoint_illustration_uuid_errors(before_cards, after_cards)


# --- optional offline pHash curation helper (never invoked in CI or validate.py) ----------------------------------


def _dhash(image_bytes: bytes, hash_size: int = 8) -> int:
    """64-bit difference hash (dHash) of the artwork crop (top ~55% of a Pokémon card image)."""
    try:
        from PIL import Image
    except ImportError as exc:
        raise SystemExit("Pillow is required for --phash (run with `uv run --with pillow python tools/illustrations.py ...`)") from exc
    with Image.open(io.BytesIO(image_bytes)) as img:
        w, h = img.size
        # Focus on the artwork window (roughly 10%..90% width, 12%..56% height) to ignore borders and text changes.
        crop = img.crop((int(w * 0.10), int(h * 0.12), int(w * 0.90), int(h * 0.56)))
        gray = crop.convert("L").resize((hash_size + 1, hash_size), Image.Resampling.LANCZOS)
        pixels = gray.tobytes()
    bits = 0
    for row in range(hash_size):
        offset = row * (hash_size + 1)
        for col in range(hash_size):
            bits = (bits << 1) | int(pixels[offset + col] > pixels[offset + col + 1])
    return bits


def _hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def _card_image_url(card: dict, set_entry: dict) -> str | None:
    import spine as spine_mod
    imgs = card.get("imageLanguages") or []
    serie = set_entry.get("serie")
    if not imgs or not serie:
        return None
    lang = "en" if "en" in imgs else ("ja" if "ja" in imgs else imgs[0])
    return f"{spine_mod.image(serie, set_entry['set'], card['localId'], lang)}/low.webp"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Inspect illustrationId groups or run an offline perceptual-hash check on candidate groups.",
    )
    parser.add_argument("--oracle", metavar="CARD_KEY",
                        help="Inspect every illustration group of the oracle containing <region>/<card id>")
    parser.add_argument("--candidates", action="store_true",
                        help="List multi-set illustration groups that share one (oracleId, illustrator, style) "
                             "across special-art tiers (candidates for curated splits)")
    parser.add_argument("--phash", action="store_true",
                        help="Fetch low-res card images from assets.tcgdex.net for --oracle and report pairwise dHash "
                             "Hamming distances (offline helper; requires Pillow)")
    parser.add_argument("--limit", type=int, default=30, help="Max candidate groups to print (default: 30)")
    args = parser.parse_args(argv)

    import uuids
    whole = uuids.Spine.load()

    if args.oracle:
        target_oid = None
        for body in whole.cards.values():
            for c in body["cards"]:
                if f"{body['region']}/{c['id']}" == args.oracle:
                    target_oid = c["oracleId"]
                    break
        if target_oid is None:
            print(f"card not found: {args.oracle}", file=sys.stderr)
            return 1
        members = []
        for skey, body in sorted(whole.cards.items()):
            s = whole.sets[skey]
            for c in body["cards"]:
                if c["oracleId"] == target_oid:
                    members.append((f"{body['region']}/{c['id']}", s, c))
        by_ill: dict[str, list[tuple[str, dict, dict]]] = collections.defaultdict(list)
        for ck, s, c in members:
            by_ill[c["illustrationId"]].append((ck, s, c))
        print(f"Oracle {target_oid}: {len(members)} cards across {len(by_ill)} illustrationIds")
        for ill_id, group in sorted(by_ill.items()):
            print(f"  {ill_id}:")
            for ck, _, c in group:
                print(f"    {ck:28} rar={str(c.get('rarity')):26} ill={c.get('illustrator')!r}")
        if args.phash:
            import urllib.request
            hashes: dict[str, int] = {}
            for ck, s, c in members:
                if url := _card_image_url(c, s):
                    try:
                        with urllib.request.urlopen(url, timeout=15) as resp:
                            hashes[ck] = _dhash(resp.read())
                    except Exception as exc:
                        print(f"  [skip {ck}: {exc}]", file=sys.stderr)
            keys = sorted(hashes)
            print("Pairwise dHash Hamming distances (<= 10 usually same art, >= 18 usually distinct):")
            for i, a in enumerate(keys):
                for b in keys[i + 1:]:
                    dist = _hamming(hashes[a], hashes[b])
                    print(f"  {dist:2d}  {a:28} <-> {b}")
        return 0

    if args.candidates:
        by_ill: dict[str, list[tuple[str, dict]]] = collections.defaultdict(list)
        for body in whole.cards.values():
            for c in body["cards"]:
                by_ill[c["illustrationId"]].append((f"{body['region']}/{c['id']}", c))
        special = {"Illustration rare", "Special illustration rare", "Ultra Rare", "Hyper rare", "Secret Rare"}
        flagged = [
            (ill_id, grp) for ill_id, grp in by_ill.items()
            if len({ck.rsplit("-", 1)[0] for ck, _ in grp}) >= 2
            and any(c.get("rarity") in special for _, c in grp)
            and len({ck.split("/", 1)[0] for ck, _ in grp}) == 1
        ]
        flagged.sort(key=lambda kv: (-len(kv[1]), kv[0]))
        print(f"Found {len(flagged)} same-region multi-set special-art illustration groups (showing up to {args.limit}):")
        for ill_id, grp in flagged[:args.limit]:
            sample = ", ".join(f"{ck}({c.get('rarity')})" for ck, c in grp)
            print(f"  {ill_id} [{grp[0][1].get('illustrator')}]: {sample}")
        return 0

    keys = illustration_keys(whole.cards, whole.sets)
    print(f"{len(keys)} cards across {len(set(keys.values()))} illustration keys")
    return 0


if __name__ == "__main__":
    sys.exit(main())
