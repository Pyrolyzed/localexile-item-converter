#!/usr/bin/env python3
"""Turn an item copied from Path of Exile, Path of Building or Craft of Exile into an All The Commands item code.

The code is the JSON object the Item Creator's Import button reads from the clipboard. Bases, modifiers and their
wording come from LocalExile itself (`GameServer.Gateway.exe crafter`), so the ids and values are the ones your
server knows.

    py item_to_atc.py              converts the item(s) on the clipboard and puts the code(s) back on it
    py item_to_atc.py item.txt     converts a file ("-" reads standard input)

Accepted text:
  * Path of Exile: Ctrl+C, and Ctrl+Alt+C (advanced: names each modifier, so hybrids are exact).
  * Path of Building: the item's text (Copy, or the Edit box), {range:...} and {crafted}/{fractured} tags included.
  * Craft of Exile: its copied item text, cluster jewels named by their type included.
Several items in one text become one code per line, which Import also takes.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
CACHE = SCRIPT_DIR / "catalog.jsonl"
NUM = r"([+-]?\d+(?:\.\d+)?)"

# The value shown on the item -> the stat's value: the inverse of each stat description handler.
INVERSE = {
    "negate": lambda x: -x,
    "canonical_stat": lambda x: x,
    "divide_by_one_hundred": lambda x: x * 100,
    "divide_by_one_hundred_2dp": lambda x: x * 100,
    "divide_by_one_hundred_2dp_if_required": lambda x: x * 100,
    "divide_by_one_thousand": lambda x: x * 1000,
    "divide_by_two_0dp": lambda x: x * 2,
    "divide_by_three": lambda x: x * 3,
    "divide_by_four": lambda x: x * 4,
    "divide_by_five": lambda x: x * 5,
    "divide_by_six": lambda x: x * 6,
    "divide_by_ten_0dp": lambda x: x * 10,
    "divide_by_ten_1dp": lambda x: x * 10,
    "divide_by_ten_1dp_if_required": lambda x: x * 10,
    "divide_by_twenty": lambda x: x * 20,
    "divide_by_fifty": lambda x: x * 50,
    "double": lambda x: x / 2,
    "times_twenty": lambda x: x / 20,
    "multiply_by_four": lambda x: x / 4,
    "deciseconds_to_seconds": lambda x: x * 10,
    "locations_to_metres": lambda x: x * 10,
    "per_minute_to_per_second": lambda x: x * 60,
    "per_minute_to_per_second_0dp": lambda x: x * 60,
    "per_minute_to_per_second_1dp": lambda x: x * 60,
    "per_minute_to_per_second_2dp": lambda x: x * 60,
    "per_minute_to_per_second_2dp_if_required": lambda x: x * 60,
    "milliseconds_to_seconds": lambda x: x * 1000,
    "milliseconds_to_seconds_0dp": lambda x: x * 1000,
    "milliseconds_to_seconds_1dp": lambda x: x * 1000,
    "milliseconds_to_seconds_2dp": lambda x: x * 1000,
    "milliseconds_to_seconds_2dp_if_required": lambda x: x * 1000,
}
# A description whose text the client builds itself: never on a copied item.
SKIPPED_DESC_STATS = {"local_jewel_expansion_passive_node_index"}

INFLUENCES = {"shaper item": "shaper", "elder item": "elder", "crusader item": "crusader",
              "redeemer item": "redeemer", "hunter item": "hunter", "warlord item": "warlord"}
STATE_LINES = {"mirrored": "mirrored", "split": "split", "synthesised item": "synthesised"}
IGNORED_LINES = {"fractured item", "searing exarch item", "eater of worlds item", "unidentified", "corrupted",
                 "veiled", "foulborn", "--------"}
PROPERTY = re.compile(
    r"^(Item Class|Rarity|Item Level|Quality|Sockets|Level|LevelReq|Implicits|Requirements|Requires|Str|Dex|Int|"
    r"Unique ID|Stack Size|Armour|Evasion Rating|Evasion|Energy Shield|Ward|Chance to Block|Block|Physical Damage|"
    r"Elemental Damage|Chaos Damage|Fire Damage|Cold Damage|Lightning Damage|Critical Strike Chance|"
    r"Attacks per Second|Weapon Range|Radius|Limited to|Note|Prefix|Suffix|Crafted|Selected Variant|Has Alt Variant|"
    r"Variant|League|Source|Catalyst|CatalystQuality|Talisman Tier|Map Tier|Item Quantity|Item Rarity|"
    r"Monster Pack Size|Experience|Cost|Reservation|Cast Time|Cooldown Time|Mana Cost|Souls Per Use|"
    r"Can Store|Lasts|Consumes|Currently has|Recovers|Uses|Charges|Area Level|Allocated Crucible|Memory Strands|"
    r"Cluster Jewel Skill|Cluster Jewel Node Count|Item class|ArmourBasePercentile|EvasionBasePercentile|"
    r"EnergyShieldBasePercentile|WardBasePercentile|Shaper|Elder|Corrupted|Mirrored)\s*:", re.I)
ADVANCED_HEADER = re.compile(r"^\{ (.+) \}$")
POB_TAG = re.compile(r"^\{([^}]*)\}")
GAME_MARKER = re.compile(r"\s*\((implicit|crafted|fractured|enchant|scourge|crucible|augmented|unmet)\)\s*$", re.I)
SHOWN_RANGE = re.compile(r"(?<=\d)\((-?\d+(?:\.\d+)?)-(-?\d+(?:\.\d+)?)\)")
POB_RANGE = re.compile(r"(?<![\d)])\((-?\d+(?:\.\d+)?)-(-?\d+(?:\.\d+)?)\)")
PLACEHOLDER = re.compile(r"\{(\d*)(?::[^}]*)?\}")


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("–", "-").replace("−", "-")).strip().lower()


def words(text: str) -> set[str]:
    return set(re.findall(r"[a-z]+", text.lower())) - {"and", "of", "the", "a", "with", "while", "you", "have"}


# ---------------------------------------------------------------------------------------------------- catalog


@dataclass
class Variant:
    regex: re.Pattern
    literal: str  # its longest piece of fixed text: a cheap test before the regex
    slots: list[int]  # the stat index of each captured number
    when: list[str]
    handlers: dict[int, list[str]]


@dataclass
class Desc:
    stats: list[str]
    variants: list[Variant]


class Catalog:
    def __init__(self, lines: list[dict]):
        self.mods: dict[str, dict] = {}
        self.pools: dict[int, set[str]] = {}
        self.bases: list[dict] = []
        self.descs: list[Desc] = []
        self.unknown_handlers: set[str] = set()
        for o in lines:
            kind = o.get("type")
            if kind == "mod":
                self.mods[o["id"]] = o
            elif kind == "pool":
                self.pools[o["id"]] = set(o["mods"])
            elif kind == "base":
                self.bases.append(o)
            elif kind == "desc" and not SKIPPED_DESC_STATS.intersection(o["stats"]):
                self.descs.append(Desc(o["stats"], [self._variant(v) for v in o["variants"]]))

        self.desc_of_stat = {s: i for i, d in enumerate(self.descs) for s in d.stats}
        # A mod's lines: the descriptions of its stats, each once, in the order of its stats.
        self.mod_descs: dict[str, list[int]] = {}
        self.mods_by_desc: dict[int, list[str]] = {}
        for mid, m in self.mods.items():
            ds: list[int] = []
            for s in m["stats"]:
                d = self.desc_of_stat.get(s["id"])
                if d is not None and d not in ds:
                    ds.append(d)
            self.mod_descs[mid] = ds
            for d in ds:
                self.mods_by_desc.setdefault(d, []).append(mid)

        self.bases_by_name: dict[str, list[dict]] = {}
        for b in self.bases:
            self.bases_by_name.setdefault(norm(b["name"]), []).append(b)
        self.clusters = [b for b in self.bases if b.get("cluster")]

    def _variant(self, v: dict) -> Variant:
        text = v["text"]
        parts, slots, pos, nxt, literals = [], [], 0, 0, []

        def fixed(piece: str) -> str:  # spacing differs between sources: any run of spaces matches any other
            return r"\s*".join(re.escape(w) for w in re.split(r"\s+", piece.lower()))

        for m in PLACEHOLDER.finditer(text):
            literals.append(text[pos:m.start()])
            parts.append(fixed(text[pos:m.start()]))
            idx = int(m.group(1)) if m.group(1) else nxt
            nxt = idx + 1
            parts.append(NUM)
            slots.append(idx)
            pos = m.end()
        literals.append(text[pos:])
        parts.append(fixed(text[pos:]))
        pattern = "".join(parts)
        handlers: dict[int, list[str]] = {}
        for name, stat in v["handlers"]:
            handlers.setdefault(stat - 1, []).append(name)
            if name not in INVERSE:
                self.unknown_handlers.add(name)
        literal = max((norm(x) for x in literals), key=len)
        return Variant(re.compile("^" + pattern + "$", re.I), literal, slots, v["when"], handlers)

    def parse_line(self, text: str) -> list[tuple[int, dict[int, float]]]:
        """Every description the line can be: (description, {stat index: the stat's value})."""
        line = norm(text)
        found = []
        for di, d in enumerate(self.descs):
            for v in d.variants:
                if v.literal and v.literal not in line:
                    continue
                m = v.regex.match(line)
                if not m:
                    continue
                values: dict[int, float] = {}
                ok = True
                for slot, raw in zip(v.slots, m.groups()):
                    x = float(raw)
                    for h in reversed(v.handlers.get(slot, [])):
                        x = INVERSE.get(h, lambda y: y)(x)
                    if slot in values and abs(values[slot] - x) > 1e-6:
                        ok = False
                    values[slot] = x
                for i, cond in enumerate(v.when):
                    if i in values and not holds(cond, values[i]):
                        ok = False
                if ok:
                    found.append((di, values))
                    break  # the first variant that fits is the one the game shows
        return found

    def base_by_name(self, text: str) -> dict | None:
        key = norm(text)
        for prefix in ("superior ", "synthesised ", "foulborn "):
            if key.startswith(prefix) and key not in self.bases_by_name:
                key = key[len(prefix):]
        if key in self.bases_by_name:
            return pick_base(self.bases_by_name[key])
        # A magic item: its base is inside its name ("Virile Vaal Regalia of the Rainbow").
        best = None
        for name in self.bases_by_name:
            if re.search(r"(^|\s)" + re.escape(name) + r"($|\s)", key) and (best is None or len(name) > len(best)):
                best = name
        return pick_base(self.bases_by_name[best]) if best else None


def pick_base(bases: list[dict]) -> dict:
    return sorted(bases, key=lambda b: ("Royale" in b["id"], not b.get("pool"), bases.index(b)))[0]


def holds(cond: str, v: float) -> bool:
    if cond == "#":
        return True
    if cond.startswith("!"):
        return v != float(cond[1:])
    if "|" in cond:
        lo, hi = cond.split("|")
        return (lo == "#" or v >= float(lo)) and (hi == "#" or v <= float(hi))
    return v == float(cond)


def find_localexile(given: str | None) -> Path:
    for p in [given, os.environ.get("LOCALEXILE"), SCRIPT_DIR.parent.parent / "LocalExile", SCRIPT_DIR.parent / "LocalExile"]:
        if p and (Path(p) / "app" / "GameServer.Gateway.exe").exists():
            return Path(p)
    sys.exit("LocalExile not found: pass --localexile <folder> (the one with app\\GameServer.Gateway.exe).")


def load_catalog(localexile: str | None, refresh: bool) -> Catalog:
    root = None
    if refresh or not CACHE.exists():
        root = find_localexile(localexile)
    else:
        try:
            root = find_localexile(localexile)
        except SystemExit:
            pass  # no LocalExile here: the cached catalog still works
    if root is not None:
        sources = [root / "app" / "GameServer.Gateway.dll", root / "data" / "world.db"]
        newest = max((p.stat().st_mtime for p in sources if p.exists()), default=0)
        if refresh or not CACHE.exists() or CACHE.stat().st_mtime < newest:
            print(f"Reading LocalExile's item data from {root}...", file=sys.stderr)
            run = subprocess.run([str(root / "app" / "GameServer.Gateway.exe"), "crafter"], cwd=root,
                                 capture_output=True, text=True, encoding="utf-8")
            lines = [l for l in run.stdout.splitlines() if l.startswith("{")]
            if run.returncode != 0 or not lines:
                sys.exit(f"GameServer.Gateway.exe crafter failed ({run.returncode}): {run.stderr.strip()[-500:]}")
            CACHE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with CACHE.open(encoding="utf-8") as f:
        return Catalog([json.loads(l) for l in f if l.startswith("{")])


# ---------------------------------------------------------------------------------------------------- item text


@dataclass
class Line:
    text: str
    section: str  # explicit, implicit, enchant, scourge
    group: int  # the ----- section it is in
    fractured: bool = False
    crafted: bool = False
    block: int | None = None  # its Ctrl+Alt+C modifier header
    flagged: bool = False  # a marker or tag says it is a modifier
    cands: list = field(default_factory=list)


@dataclass
class Block:
    kind: str  # prefix, suffix, implicit, enchant, unique, other
    name: str | None


@dataclass
class Item:
    rarity: str = ""
    header: list[str] = field(default_factory=list)
    item_class: str = ""
    ilvl: int | None = None
    quality: int = 0
    sockets: str | None = None
    corrupted: bool = False
    states: list[str] = field(default_factory=list)
    gem_level: int | None = None
    eldritch: bool = False  # Searing Exarch / Eater of Worlds implicits
    lines: list[Line] = field(default_factory=list)
    blocks: list[Block] = field(default_factory=list)


def split_items(text: str) -> list[str]:
    items, current, prev = [], [], ""
    for line in text.replace("\r\n", "\n").split("\n"):
        starts = line.startswith("Item Class:") or (line.startswith("Rarity:") and not prev.startswith("Item Class:"))
        if starts and any(l.strip() for l in current):
            items.append("\n".join(current))
            current = []
        current.append(line)
        if line.strip():
            prev = line
    if any(l.strip() for l in current):
        items.append("\n".join(current))
    return items


def parse_item(text: str) -> Item:
    item = Item()
    lines = [l.strip() for l in text.split("\n")]
    i = 0
    while i < len(lines) and not lines[i].lower().startswith("rarity:"):
        if lines[i].startswith("Item Class:"):
            item.item_class = lines[i].split(":", 1)[1].strip()
        i += 1
    if i == len(lines):
        raise ValueError("no \"Rarity:\" line: not an item's text")
    item.rarity = lines[i].split(":", 1)[1].strip().lower()
    i += 1
    while i < len(lines) and lines[i] and lines[i] != "--------" and not PROPERTY.match(lines[i]) \
            and not lines[i].startswith("{") and len(item.header) < 2:
        item.header.append(lines[i])
        i += 1

    group, block, pob_implicits, saw_gem_level = 0, None, 0, False
    for raw in lines[i:]:
        if not raw:
            continue
        low = raw.lower()
        if raw == "--------":
            group += 1
            block = None
            continue
        if m := ADVANCED_HEADER.match(raw):
            item.blocks.append(parse_block(m.group(1)))
            block = len(item.blocks) - 1
            continue
        if low in INFLUENCES:
            item.states.append(INFLUENCES[low])
            continue
        if low in STATE_LINES:
            item.states.append(STATE_LINES[low])
            continue
        if low == "corrupted":
            item.corrupted = True
            continue
        if low in ("searing exarch item", "eater of worlds item"):
            item.eldritch = True
        if low in IGNORED_LINES:
            continue
        if m := PROPERTY.match(raw):
            key, value = m.group(1).lower(), raw[m.end():].strip()
            number = re.search(r"\d+", value)
            if key == "item level" and number:
                item.ilvl = int(number.group())
            elif key == "quality" and number:
                item.quality = int(number.group())
            elif key == "sockets" and value:
                item.sockets = re.sub(r"-", "", value).strip()
            elif key == "implicits" and number:
                pob_implicits = int(number.group())
            elif key == "level" and number and item.rarity == "gem" and not saw_gem_level:
                item.gem_level, saw_gem_level = int(number.group()), True
            elif key in ("corrupted",) and value.lower() in ("true", "yes"):
                item.corrupted = True
            continue
        item.lines.append(parse_mod_line(raw, group, block, item, pob_implicits > 0))
        if pob_implicits > 0:
            pob_implicits -= 1
    return item


def parse_block(text: str) -> Block:
    low = text.lower()
    name = m.group(1) if (m := re.search(r'"([^"]+)"', text)) else None
    if "implicit" in low:
        kind = "implicit"
    elif "enchant" in low:
        kind = "enchant"
    elif "prefix" in low:
        kind = "prefix"
    elif "suffix" in low:
        kind = "suffix"
    elif "unique" in low:
        kind = "unique"
    else:
        kind = "other"
    return Block(kind, name)


def parse_mod_line(raw: str, group: int, block: int | None, item: Item, pob_implicit: bool) -> Line:
    text, tags = raw, []
    while m := POB_TAG.match(text):
        tags.append(m.group(1).lower())
        text = text[m.end():]
    markers = []
    while m := GAME_MARKER.search(text):
        markers.append(m.group(1).lower())
        text = text[:m.start()]
    text = text.replace(" — Unscalable Value", "").strip()
    text = SHOWN_RANGE.sub("", text)  # Ctrl+Alt+C: "+114(100-119)"
    roll = next((float(t.split(":", 1)[1]) for t in tags if t.startswith("range:")), 0.5)
    text = POB_RANGE.sub(lambda m: pob_value(m, roll), text)  # Path of Building: "+(100-119)" at its {range:}

    kind = item.blocks[block].kind if block is not None else None
    if "enchant" in markers or "enchant" in tags or kind == "enchant" or (pob_implicit and "crafted" in tags):
        section = "enchant"
    elif "scourge" in markers or "scourge" in tags:
        section = "scourge"
    elif "implicit" in markers or kind == "implicit" or pob_implicit or "implicit" in tags:
        section = "implicit"
    else:
        section = "explicit"
    return Line(text, section, group, fractured="fractured" in markers or "fractured" in tags,
                crafted="crafted" in markers or "crafted" in tags, block=block,
                flagged=bool(markers or tags or block is not None or pob_implicit))


def pob_value(m: re.Match, roll: float) -> str:
    lo, hi = m.group(1), m.group(2)
    places = max(len(x.split(".")[1]) if "." in x else 0 for x in (lo, hi))
    value = float(lo) + (float(hi) - float(lo)) * roll
    scale = 10 ** places
    value = math.floor(value * scale + 0.5) / scale
    return f"{value:.{places}f}"


# ---------------------------------------------------------------------------------------------------- matching


@dataclass
class Choice:
    mod: str
    lines: list[int]
    values: list[int]
    cost: float
    in_range: bool = True


UNEXPLAINED = 2000  # the cost of a line no modifier makes
OVER_LIMIT = 500  # the cost of each prefix or suffix past the item's limit


def resolve(cat: Catalog, lines: list[Line], idx: list[int], pool: set[str] | None, gens: set[int] | None,
            ilvl: int, blocks: list[Block], crafted_pool: set[str], limit: int | None = None,
            favoured: set[str] = frozenset()) -> tuple[list[Choice], list[int]]:
    """The modifiers that make lines `idx` at the least cost, and the lines no modifier makes. `limit`: the most
    prefixes, and the most suffixes, the item can have."""
    options: dict[tuple, Choice] = {}
    for i in idx:
        line = lines[i]
        block = blocks[line.block] if line.block is not None else None
        for d, _ in line.cands:
            for mid in cat.mods_by_desc.get(d, ()):
                m = cat.mods[mid]
                if gens and m["generation"] not in gens:
                    continue
                taken = {d: i}
                for d2 in cat.mod_descs[mid]:
                    if d2 in taken:
                        continue
                    near = [j for j in idx if j not in taken.values() and lines[j].block == line.block
                            and any(c[0] == d2 for c in lines[j].cands)]
                    if not near:
                        break
                    taken[d2] = min(near, key=lambda j: abs(j - i))
                else:
                    key = (mid, tuple(sorted(taken.values())))
                    if key not in options:
                        options[key] = cost(cat, mid, taken, lines, pool, ilvl, crafted_pool, favoured)
                        # Ctrl+Alt+C names the modifier and says prefix or suffix: another one only when that one
                        # cannot make the lines.
                        if block and block.name and norm(m["name"]) != norm(block.name):
                            options[key].cost += 400
                        if block and block.kind in ("prefix", "suffix") and \
                                m["generation"] != (1 if block.kind == "prefix" else 2):
                            options[key].cost += 400

    # The cheapest set of modifiers that explains every line (a line left out costs UNEXPLAINED): always settle the
    # first line not yet explained, remembering each (lines explained, prefixes, suffixes) already worked out.
    bit = {i: 1 << n for n, i in enumerate(idx)}
    by_line: dict[int, list[Choice]] = {i: [] for i in idx}
    for c in options.values():
        by_line[min(c.lines)].append(c)
    for i in by_line:
        by_line[i] = sorted(by_line[i], key=lambda c: c.cost)[:12]
    for c in options.values():
        c.mask = sum(bit[i] for i in c.lines)
    memo: dict[tuple, tuple[float, tuple]] = {}

    def best(mask: int, pre: int, suf: int) -> tuple[float, tuple]:
        key = (mask, pre, suf)
        if key in memo:
            return memo[key]
        first = next((i for i in idx if not mask & bit[i]), None)
        if first is None:
            return 0.0, ()
        rest = best(mask | bit[first], pre, suf)
        result = (UNEXPLAINED + rest[0], rest[1])
        # Options are listed under their first line, but a hybrid may start on an earlier line already explained
        # in another way: look at every option that covers this line.
        for c in [c for j in idx for c in by_line[j] if bit[first] & c.mask]:
            if c.mask & mask:
                continue
            gen = cat.mods[c.mod]["generation"]
            p, s = pre + (gen == 1), suf + (gen == 2)
            extra = OVER_LIMIT if limit is not None and ((gen == 1 and p > limit) or (gen == 2 and s > limit)) else 0
            sub = best(mask | c.mask, p, s)
            total = c.cost + extra + sub[0]
            if total < result[0]:
                result = (total, (c,) + sub[1])
        memo[key] = result
        return result

    chosen = sorted(best(0, 0, 0)[1], key=lambda c: min(c.lines))
    used = {i for c in chosen for i in c.lines}
    return chosen, [i for i in idx if i not in used]


def cost(cat: Catalog, mid: str, taken: dict[int, int], lines: list[Line], pool: set[str] | None, ilvl: int,
         crafted_pool: set[str], favoured: set[str]) -> Choice:
    """How unlikely it is that modifier `mid` makes these lines: 10 when nothing speaks against it."""
    m = cat.mods[mid]
    shown: dict[str, float] = {}
    for d, i in taken.items():
        values = next(v for dd, v in lines[i].cands if dd == d)
        for slot, x in values.items():
            shown[cat.descs[d].stats[slot]] = x
    c, values, in_range = 10.0, [], True
    for st in m["stats"]:
        lo, hi = sorted((st["min"], st["max"]))
        x = shown.get(st["id"])
        if x is None:  # a stat the item does not show (an Eldritch implicit's presence...)
            values.append(st["max"])
            c += 20
            continue
        values.append(int(round(x)))
        if not lo - 1e-6 <= x <= hi + 1e-6:
            in_range = False
            c += 1000 + 100 * min(abs(x - lo), abs(x - hi)) / (abs(hi - lo) + 1)
    if pool is not None and mid not in pool:
        c += 300
    if mid in favoured:
        c -= 5
    if m["level"] > ilvl:
        c += 50
    crafted = any(lines[i].crafted for i in taken.values())
    if mid in crafted_pool:
        c += -5 if crafted else 150
    elif crafted:
        c += 100
    c += 15 * (len(taken) - 1)  # a hybrid only when separate modifiers explain its lines less well
    c -= m["level"] / 10000  # the same lines and range from two tiers: the higher one
    return Choice(mid, sorted(taken.values()), values, c, in_range)


def mod_entry(choice: Choice, lines: list[Line], section: str) -> dict:
    e: dict = {"id": choice.mod}
    if section == "implicit":
        e["s"] = "i"
    elif section == "enchant":
        e["s"] = "e"
    elif section == "scourge":
        e["s"] = "s"
    e["v"] = choice.values
    if section == "explicit" and any(lines[i].fractured for i in choice.lines):
        e["f"] = True
    return e


def convert(cat: Catalog, item: Item, passives: int | None) -> tuple[dict, list[str]]:
    warnings: list[str] = []
    name = item.header[0] if item.header else ""
    base_line = item.header[-1] if item.header else ""

    if item.rarity == "gem":
        code = {"gem": name}
        if item.gem_level:
            code["level"] = item.gem_level
        if item.quality:
            code["quality"] = item.quality
        return code, warnings
    if item.rarity not in ("normal", "magic", "rare", "unique"):
        return {"item": name}, warnings
    if item.rarity == "unique":
        code: dict = {"unique": name}
        if item.ilvl:
            code["ilvl"] = item.ilvl
        if item.corrupted:
            code["corrupted"] = True
        warnings.append(f"{name}: a unique is made by name, so its values are rolled again.")
        return code, warnings

    ilvl = item.ilvl or 100
    for line in item.lines:
        line.cands = cat.parse_line(line.text)

    base = cat.base_by_name(base_line) if base_line else None
    if base is None and len(item.header) == 2 and item.rarity in ("normal", "magic"):
        base = cat.base_by_name(item.header[0])
    cluster_by_theme = base is None and any(norm(base_line) == norm(t["name"]) or words(base_line) & words(t["name"])
                                            for b in cat.clusters for t in b["cluster"]["themes"])
    if base is None and not cluster_by_theme:
        if not item.lines and item.rarity == "normal":
            return {"item": base_line}, warnings
        raise ValueError(f"no base called \"{base_line}\" in LocalExile's item data")

    mods: list[dict] = []
    remaining = list(range(len(item.lines)))
    if (base and base.get("cluster")) or cluster_by_theme:
        base, enchants, remaining, theme_pool = cluster(cat, item, base, base_line, remaining, ilvl, passives, warnings)
        mods += enchants
    else:
        theme_pool = set()

    explicit_pool = set(cat.pools.get(base.get("pool", 0), ())) | theme_pool
    crafted_pool = set(cat.pools.get(base.get("crafted", 0), ()))
    for state in item.states:
        explicit_pool |= cat.pools.get(base.get("influence", {}).get(state, -1), set())
    own_implicits = set(base.get("implicits", []))
    implicit_pool = own_implicits | cat.pools.get(base.get("corrupted", 0), set())
    implicit_gens = {3, 5}
    if item.eldritch:
        implicit_pool |= cat.pools.get(base.get("eldritch", 0), set())
        implicit_gens |= {28, 29}
    jewel = "jewel" in base.get("class", "").lower()
    limit = {"magic": 1, "rare": 2 if jewel else 3}.get(item.rarity)

    sections = [("enchant", None, None, None), ("implicit", implicit_pool, implicit_gens, None),
                ("scourge", None, None, None), ("explicit", explicit_pool | crafted_pool, {1, 2}, limit)]
    for section, pool, gens, cap in sections:
        idx = [i for i in remaining if item.lines[i].section == section]
        if not idx:
            continue
        chosen, left = resolve(cat, item.lines, idx, pool, gens, ilvl, item.blocks, crafted_pool, cap, own_implicits)
        if left and gens:  # anything the section's own modifiers cannot make: any modifier that fits
            more, left = resolve(cat, item.lines, left, pool, None, ilvl, item.blocks, crafted_pool, None,
                                 own_implicits)
            chosen = sorted(chosen + more, key=lambda c: min(c.lines))
        for c in chosen:
            mods.append(mod_entry(c, item.lines, section))
            m = cat.mods[c.mod]
            if not c.in_range:
                warnings.append(f"{c.mod}: {', '.join(map(str, c.values))} is outside its roll range "
                                f"({', '.join(f'{s['min']}-{s['max']}' for s in m['stats'])}); kept as copied.")
        for i in left:
            line = item.lines[i]
            matched_groups = {item.lines[j].group for j in range(len(item.lines)) if item.lines[j].cands}
            if line.cands:
                warnings.append(f"No {section} modifier makes \"{line.text}\": left out.")
            elif line.flagged or line.group in matched_groups:
                warnings.append(f"Not understood: \"{line.text}\": left out.")

    code: dict = {"base": base["id"], "rarity": item.rarity, "ilvl": ilvl}
    if item.quality:
        code["quality"] = item.quality
    if item.corrupted:
        code["corrupted"] = True
    if item.states:
        code["states"] = item.states
    if item.sockets:
        code["sockets"] = item.sockets
    code["mods"] = mods
    return code, warnings


def cluster(cat: Catalog, item: Item, base: dict | None, base_line: str, remaining: list[int], ilvl: int,
            passives: int | None, warnings: list[str]):
    """A cluster jewel: its size and theme (from its base, its enchantments, a Craft of Exile type name or its
    notables), its enchantments, the lines left for its affixes and the theme's affix pool."""
    count = sockets = None
    granted: dict[str, float] = {}
    rest = []
    for i in remaining:
        t = norm(item.lines[i].text)
        if m := re.match(r"^adds (\d+) passive skills?$", t):
            count = int(m.group(1))
        elif m := re.match(r"^(\d+) added passive skills? (?:is a|are) jewel sockets?$", t):
            sockets = int(m.group(1))
        elif m := re.match(r"^added small passive skills grant: (.+)$", t):
            for d, values in cat.parse_line(m.group(1)):
                for slot, x in values.items():
                    granted[cat.descs[d].stats[slot]] = x
        else:
            rest.append(i)

    candidates = []
    for b in ([base] if base else cat.clusters):
        for t in b["cluster"]["themes"]:
            if granted and any(granted.get(s["id"]) != s["value"] for s in t["stats"]):
                continue
            candidates.append((b, t))
    if not candidates:
        raise ValueError("no cluster jewel type grants " + ", ".join(f"{k} {v:g}" for k, v in granted.items()))

    def fit(bt):
        b, t = bt
        pool = cat.pools.get(t["pool"], set()) | cat.pools.get(b["pool"], set())
        chosen, left = resolve(cat, item.lines, [i for i in rest if item.lines[i].section == "explicit"], pool, {1, 2},
                               ilvl, item.blocks, set(), 2)
        s = -sum(c.cost for c in chosen) - UNEXPLAINED * len(left)
        s -= 3000 * sum(1 for c in chosen if c.mod not in pool)
        if norm(t["name"]) == norm(base_line):
            s += 5000
        s += 200 * len(words(t["name"]) & words(base_line))
        return s

    best = max(candidates, key=fit) if len(candidates) > 1 else candidates[0]
    base, theme = best
    c = base["cluster"]
    if not granted and norm(theme["name"]) != norm(base_line) and norm(base["name"]) != norm(base_line):
        warnings.append(f"\"{base_line}\" taken as the {base['name']} type \"{theme['name']}\" (from its notables "
                        f"and name).")
    lo, hi = c["passives"]["min"], c["passives"]["max"]
    if passives is not None:
        count = passives
    if count is None:
        count = lo
        warnings.append(f"The text does not say how many passives it adds: {count} (it can be {lo}-{hi}; "
                        f"--passives N changes it).")
    elif not lo <= count <= hi:
        warnings.append(f"{count} passives is outside a {base['name']}'s {lo}-{hi}; kept as given.")
    enchants = [{"id": c["passives"]["mod"], "s": "e", "v": [theme["value"], count]}]
    socket_mods = {s["count"]: s["mod"] for s in c["sockets"]}
    if sockets is None and socket_mods:
        sockets = max(socket_mods)
    if sockets:
        mod = socket_mods.get(sockets)
        if mod:
            enchants.append({"id": mod, "s": "e", "v": [st["max"] for st in cat.mods[mod]["stats"]]})
        else:
            warnings.append(f"A {base['name']} cannot have {sockets} jewel socket(s): left out.")
    return base, enchants, rest, cat.pools.get(theme["pool"], set())


# ---------------------------------------------------------------------------------------------------- clipboard


def read_clipboard() -> str:
    run = subprocess.run(["powershell", "-NoProfile", "-Command",
                          "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-Clipboard -Raw"],
                         capture_output=True, text=True, encoding="utf-8")
    return run.stdout or ""


def write_clipboard(text: str) -> None:
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    "[Console]::InputEncoding=[Text.Encoding]::UTF8; Set-Clipboard -Value ([Console]::In.ReadToEnd())"],
                   input=text, text=True, encoding="utf-8", check=True)


def import_file() -> Path:
    return Path(os.environ["LOCALAPPDATA"]) / "LocalExile" / "all-the-commands" / "import.txt"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file", nargs="?", help="a file with the item text; - for standard input; none: the clipboard")
    ap.add_argument("--passives", type=int, help="a cluster jewel's passive count when the text does not say it")
    ap.add_argument("--localexile", help="the LocalExile folder (default: LOCALEXILE, or ..\\..\\LocalExile)")
    ap.add_argument("--refresh", action="store_true", help="read LocalExile's item data again")
    ap.add_argument("--no-copy", action="store_true", help="do not put the code(s) on the clipboard")
    ap.add_argument("--import-file", action="store_true",
                    help="also write the code(s) to All The Commands' import.txt, which Import reads when the "
                         "clipboard has no code")
    ap.add_argument("--pretty", action="store_true", help="print each code indented (the clipboard keeps one line)")
    args = ap.parse_args()

    if args.file == "-":
        text = sys.stdin.read()
    elif args.file:
        text = Path(args.file).read_text(encoding="utf-8-sig")
    else:
        text = read_clipboard()
    if not text.strip():
        print("Nothing to convert: copy an item first (Ctrl+C in game, or its text in Path of Building or Craft "
              "of Exile).", file=sys.stderr)
        return 1

    cat = load_catalog(args.localexile, args.refresh)
    if cat.unknown_handlers:
        print(f"Note: values with {', '.join(sorted(cat.unknown_handlers))} are read as shown.", file=sys.stderr)

    codes, failed = [], 0
    for chunk in split_items(text):
        try:
            item = parse_item(chunk)
            code, warnings = convert(cat, item, args.passives)
        except ValueError as e:
            first = next((l.strip() for l in chunk.splitlines() if l.strip() and not l.startswith("Item Class")), "")
            print(f"Not converted ({first}): {e}", file=sys.stderr)
            failed += 1
            continue
        for w in warnings:
            print(f"Warning: {w}", file=sys.stderr)
        codes.append(json.dumps(code, separators=(",", ":")))
        print(json.dumps(code, indent=2) if args.pretty else codes[-1])
    if not codes:
        return 1
    joined = "\n".join(codes)
    if not args.no_copy:
        write_clipboard(joined)
        print(f"{len(codes)} code(s) copied: click Import in All The Commands' Item Creator.", file=sys.stderr)
    if args.import_file:
        path = import_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(joined + "\n", encoding="utf-8")
        print(f"Written to {path}.", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
