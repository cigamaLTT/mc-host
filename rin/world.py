"""Read-only access to the files of a Minecraft Java server: NBT, region files, terrain."""
import collections
import glob
import gzip
import io
import json
import math
import os
import re
import struct
import zipfile
import zlib

SECRET_FILES = re.compile(r"(^|/)(banned-ips\.json|console\.fifo|\.[^/]+)$|(token|secret|password|\.key|\.pem)", re.I)
SECRET_LINES = re.compile(r"(?im)^(\s*[\w.\-]*(?:password|secret|token|server-ip|seed)[\w.\-]*\s*[=:]).*$")
IP = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b")
WHISPER = re.compile(r"(?m)^.*(?:issued server command|whispers to|\[Rin →).*$")


def redact(text):
    return IP.sub("<ip>", SECRET_LINES.sub(r"\1 <hidden>", WHISPER.sub("<private line>", text)))


def nbt(data):
    """Parse uncompressed NBT into plain Python values."""
    s = io.BytesIO(data)

    def num(fmt):
        return struct.unpack(">" + fmt, s.read(struct.calcsize(fmt)))[0]

    def string():
        return s.read(num("H")).decode("utf-8", "replace")

    def value(tag):
        if 1 <= tag <= 6:
            return num("bhiqfd"[tag - 1])
        if tag in (7, 11, 12):
            n, fmt = num("i"), {7: "b", 11: "i", 12: "q"}[tag]
            return list(struct.unpack(f">{n}{fmt}", s.read(n * struct.calcsize(fmt))))
        if tag == 8:
            return string()
        if tag == 9:
            kind, n = num("b"), num("i")
            return [value(kind) for _ in range(n)]
        if tag == 10:
            out = {}
            while True:
                kind = num("b")
                if kind == 0:
                    return out
                key = string()
                out[key] = value(kind)
        raise ValueError("bad NBT")

    kind = num("b")
    string()
    return value(kind)


def chunk(path, index):
    with open(path, "rb") as f:
        f.seek(index * 4)
        entry = f.read(4)
        if len(entry) < 4 or not int.from_bytes(entry[:3], "big"):
            return None
        f.seek(int.from_bytes(entry[:3], "big") * 4096)
        length, kind = struct.unpack(">ib", f.read(5))
        raw = f.read(length - 1)
    if kind == 1:
        return nbt(gzip.decompress(raw))
    return nbt(zlib.decompress(raw) if kind == 2 else raw) if kind in (2, 3) else None


def dimension_dir(world, dimension):
    name = dimension.strip('"')
    if name.endswith("the_nether"):
        return os.path.join(world, "DIM-1")
    if name.endswith("the_end"):
        return os.path.join(world, "DIM1")
    if name.endswith("overworld"):
        return world
    ns, _, key = name.partition(":")
    if not re.fullmatch(r"[a-z0-9_.\-]+", ns) or not re.fullmatch(r"[a-z0-9_\-]+", key):
        raise ValueError("Unknown dimension.")
    return os.path.join(world, "dimensions", ns, key)


def plain_name(raw):
    try:
        v = json.loads(raw)
    except (ValueError, TypeError):
        return str(raw)
    return v if isinstance(v, str) else str(v.get("text", "")) if isinstance(v, dict) else ""


def _saved(world, folder, key):
    for path in sorted(glob.glob(os.path.join(world, "**", folder, "r.*.mca"), recursive=True)):
        where = os.path.relpath(os.path.dirname(os.path.dirname(path)), world)
        where = {".": "overworld", "DIM-1": "the_nether", "DIM1": "the_end"}.get(where, os.path.basename(where))
        for i in range(1024):
            try:
                data = chunk(path, i)
            except (ValueError, OSError, zlib.error, struct.error, EOFError):
                continue
            for e in (data or {}).get(key, []):
                yield where, e


def entities(world):
    """(dimension, entity) for every entity saved on disk, riders included."""
    for where, e in _saved(world, "entities", "Entities"):
        stack = [e]
        while stack:
            e = stack.pop()
            stack += e.get("Passengers", [])
            yield where, e


def block_entities(world):
    """(dimension, block entity): chests, signs, command blocks... Slow on big worlds."""
    yield from _saved(world, "region", "block_entities")


def find_saved(world, name):
    """Named entities saved on disk, in any dimension, loaded or not."""
    found, wanted = [], name.casefold()
    for path in glob.glob(os.path.join(world, "**", "entities", "r.*.mca"), recursive=True):
        for i in range(1024):
            try:
                data = chunk(path, i)
            except (ValueError, OSError, zlib.error, struct.error, EOFError):
                continue
            stack = list((data or {}).get("Entities", []))
            while stack:
                e = stack.pop()
                stack += e.get("Passengers", [])
                if "CustomName" in e and plain_name(e["CustomName"]).casefold() == wanted:
                    x, y, z = (round(n) for n in e["Pos"])
                    where = os.path.relpath(os.path.dirname(os.path.dirname(path)), world)
                    found.append({"type": e.get("id"), "x": x, "y": y, "z": z,
                                  "dimension": "overworld" if where == "." else where,
                                  "health": e.get("Health")})
                    if len(found) >= 5:
                        return found
    return found


def column(sections, x, z):
    """(height, block) of the highest non-air block at local x, z."""
    for sec in sections:  # highest first
        states = sec.get("block_states", {})
        palette = [p["Name"] for p in states.get("palette", [])]
        if not palette or all(p.endswith("air") for p in palette):
            continue
        data = states.get("data")
        bits = max(4, (len(palette) - 1).bit_length())
        per = 64 // bits
        for y in range(15, -1, -1):
            i = y * 256 + z * 16 + x
            n = ((data[i // per] & (2 ** 64 - 1)) >> (i % per * bits)) & ((1 << bits) - 1) if data else 0
            if not palette[n].endswith("air"):
                return sec["Y"] * 16 + y, palette[n]
    return None


def terrain(world, dimension, px, pz, radius=48, step=4):
    """Surface around a point, summarised for each of nine directions (north is -z)."""
    base = os.path.join(dimension_dir(world, dimension), "region")
    cache, areas = {}, collections.defaultdict(list)
    for x in range(math.floor(px) - radius, math.floor(px) + radius + 1, step):
        for z in range(math.floor(pz) - radius, math.floor(pz) + radius + 1, step):
            key = (x >> 4, z >> 4)
            if key not in cache:
                path = os.path.join(base, f"r.{key[0] >> 5}.{key[1] >> 5}.mca")
                try:
                    data = chunk(path, (key[0] & 31) + (key[1] & 31) * 32)
                except (ValueError, OSError, zlib.error, struct.error, EOFError):
                    data = None
                cache[key] = sorted((data or {}).get("sections", []), key=lambda s: -s["Y"])
            top = column(cache[key], x & 15, z & 15)
            if top:
                ns = "" if z < pz - radius / 3 else "south" if z > pz + radius / 3 else ""
                ns = "north" if z < pz - radius / 3 else ns
                ew = "west" if x < px - radius / 3 else "east" if x > px + radius / 3 else ""
                areas[(ns + " " + ew).strip() or "here"].append(top)
    out = {}
    for area, tops in areas.items():
        heights = [h for h, _ in tops]
        common = collections.Counter(b.split(":")[-1] for _, b in tops).most_common(5)
        out[area] = {"height": [min(heights), round(sum(heights) / len(heights)), max(heights)],
                     "surface": {b: f"{100 * n // len(tops)}%" for b, n in common}}
    return out


def inside(root, path):
    """Resolve a path the model asked for; never leaves the server folder."""
    root = os.path.realpath(root)
    full = os.path.realpath(os.path.join(root, str(path).lstrip("/") or "."))
    if full != root and not full.startswith(root + os.sep):
        raise ValueError("Outside the server folder.")
    if SECRET_FILES.search(os.path.relpath(full, root)):
        raise ValueError("That file is private.")
    return full


def list_files(root, path="."):
    full = inside(root, path)
    if full.endswith((".zip", ".jar")):
        with zipfile.ZipFile(full) as z:
            return z.namelist()[:500]
    return sorted(n + "/" if os.path.isdir(os.path.join(full, n)) else n for n in os.listdir(full))[:500]


def read_file(root, path, member="", pattern="", offset=0):
    """Text of a server file, a gzip log, an NBT .dat, or a member of a zip/jar. Secrets are hidden."""
    full = inside(root, path)
    if member:
        with zipfile.ZipFile(full) as z, z.open(member) as f:
            data = f.read(2 << 20)
    elif full.endswith(".mca"):
        raise ValueError("Region files are read with the terrain and find tools.")
    else:
        with open(full, "rb") as f:
            data = f.read(8 << 20)
        if data[:2] == b"\x1f\x8b":
            data = gzip.decompress(data)
    if full.endswith((".dat", ".dat_old", ".nbt")):
        parsed = nbt(data)
        if isinstance(parsed, dict):  # the world seed gives away every secret place
            parsed.get("Data", {}).pop("WorldGenSettings", None)
        text = json.dumps(parsed, ensure_ascii=False, indent=1)
    else:
        text = data.decode("utf-8", "replace")
    text = redact(text)
    if pattern:
        words = pattern.casefold()
        text = "\n".join(line for line in text.splitlines() if words in line.casefold())
    offset = max(0, int(offset))
    part = text[offset:offset + 6000]
    more = f"\n... more, call again with offset={offset + 6000}" if len(text) > offset + 6000 else ""
    return part + more if part else "(nothing)"


def _boxes(node):
    """Every {position: {x, z ranges}, dimension} inside an advancement's criteria."""
    if isinstance(node, dict):
        pos = node.get("position")
        if isinstance(pos, dict) and all(isinstance(pos.get(k), dict) for k in "xz"):
            yield node.get("dimension", "minecraft:overworld"), pos
        for v in node.values():
            yield from _boxes(v)
    elif isinstance(node, list):
        for v in node:
            yield from _boxes(v)


def landmarks(world):
    """advancement id -> (name, dimension, x, z) for places the datapacks detect by position."""
    found = {}
    for pack in glob.glob(os.path.join(world, "datapacks", "*.zip")):
        try:
            with zipfile.ZipFile(pack) as z:
                for entry in z.namelist():
                    m = re.search(r"data/([^/]+)/advancements/(.+)\.json$", entry)
                    if not m:
                        continue
                    try:
                        data = json.loads(z.read(entry))
                        dim, pos = next(_boxes(data["criteria"]))
                        show = data["display"]
                        text = show.get("description", "")
                        text = text.get("text", "") if isinstance(text, dict) else str(text)
                        title = show["title"]
                        title = title.get("text", "") if isinstance(title, dict) else str(title)
                        name = text.split("Discovered ", 1)[1].strip(" .") if "Discovered " in text else title
                        x, ze = ((pos[k].get("min", 0) + pos[k].get("max", 0)) / 2 for k in "xz")
                        found[f"{m[1]}:{m[2]}"] = (name, dim, x, ze)
                    except (ValueError, KeyError, StopIteration, TypeError, AttributeError):
                        continue
        except (OSError, zipfile.BadZipFile):
            continue
    return found


def compass(dx, dz):
    """Direction of an offset; north is -z."""
    names = ["north", "north east", "east", "south east", "south", "south west", "west", "north west"]
    return names[round(math.degrees(math.atan2(dx, -dz)) / 45) % 8]


def how_far(blocks):
    for limit, words in ((16, "right here"), (80, "very close"), (300, "a short walk"), (1000, "a long walk"),
                         (3000, "far away")):
        if blocks < limit:
            return words
    return "very far, across the land"


def side(yaw, dx, dz):
    """Where an offset lies for someone facing yaw (0 = south, 90 = west)."""
    turn = (math.degrees(math.atan2(-dx, dz)) - yaw + 180) % 360 - 180
    if abs(turn) <= 45:
        return "ahead of them"
    if abs(turn) >= 135:
        return "behind them"
    return "to their right" if turn > 0 else "to their left"


def near_place(places, dimension, x, z):
    """'a short walk north of X' using the closest known landmark, or None."""
    here = [(math.hypot(x - px, z - pz), name, px, pz) for name, dim, px, pz in places
            if dim.split(":")[-1] == dimension.strip('"').split(":")[-1]]
    if not here:
        return None
    d, name, px, pz = min(here)
    if d < 80:
        return f"at {name}"
    return f"{how_far(d)} {compass(x - px, z - pz)} of {name}"


def search_data(world, keywords, limit=12000):
    """Lines of the map's own datapacks (books, advancements, scripts) that mention a keyword."""
    words = [w.casefold() for w in keywords.split() if len(w) > 2]
    found, size = [], 0
    for pack in sorted(glob.glob(os.path.join(world, "datapacks", "*.zip"))):
        try:
            with zipfile.ZipFile(pack) as z:
                for entry in z.namelist():
                    if not entry.endswith((".json", ".mcfunction", ".txt")):
                        continue
                    for line in z.read(entry).decode("utf-8", "replace").splitlines():
                        low = line.casefold()
                        at = next((low.find(w) for w in words if w in low), -1)
                        if at < 0:
                            continue
                        piece = f"{entry}: {line[max(0, at - 150):at + 350].strip()}"
                        found.append(piece)
                        size += len(piece)
                        if size >= limit:
                            return found
        except (OSError, zipfile.BadZipFile):
            continue
    return found
