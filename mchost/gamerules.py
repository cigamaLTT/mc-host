"""Đọc / đặt gamerule. Hỗ trợ cả world 26.x (data/minecraft/game_rules.dat) và world cũ (level.dat)."""
import gzip
import os
import struct
import threading
import time
import zlib

from . import servers
from .schema import gamerule_label
from .util import UserError, read_properties


def _parse_typed(buf):
    """Như parser NBT thường nhưng giữ kiểu tag của từng phần tử trong compound: {tên: (giá trị, tag)}."""
    pos = 0

    def rd(n):
        nonlocal pos
        b = buf[pos:pos + n]
        if len(b) < n:
            raise ValueError("NBT bị cụt")
        pos += n
        return b

    def rstr():
        return rd(struct.unpack(">H", rd(2))[0]).decode("utf-8", "replace")

    def payload(t):
        if t == 1: return struct.unpack(">b", rd(1))[0]
        if t == 2: return struct.unpack(">h", rd(2))[0]
        if t == 3: return struct.unpack(">i", rd(4))[0]
        if t == 4: return struct.unpack(">q", rd(8))[0]
        if t == 5: return struct.unpack(">f", rd(4))[0]
        if t == 6: return struct.unpack(">d", rd(8))[0]
        if t == 7: rd(struct.unpack(">i", rd(4))[0]); return None
        if t == 8: return rstr()
        if t == 9:
            et = rd(1)[0]
            n = struct.unpack(">i", rd(4))[0]
            return [payload(et) for _ in range(max(n, 0))]
        if t == 10:
            d = {}
            while True:
                tt = rd(1)[0]
                if tt == 0:
                    return d
                name = rstr()
                d[name] = (payload(tt), tt)
        if t == 11: rd(4 * struct.unpack(">i", rd(4))[0]); return None
        if t == 12: rd(8 * struct.unpack(">i", rd(4))[0]); return None
        raise ValueError(f"tag NBT lạ {t}")

    if rd(1)[0] != 10:
        raise ValueError("không phải NBT compound")
    rstr()
    return payload(10)


def _load(path):
    raw = open(path, "rb").read()
    for fn in (gzip.decompress, zlib.decompress):
        try:
            raw = fn(raw)
            break
        except Exception:
            pass
    return _parse_typed(raw)


def read_world_rules(sdir):
    """Trả về {tên: (giá trị, 'bool'|'int')} và kiểu đặt tên ('new' cho 26.x, 'old')."""
    level = read_properties(os.path.join(sdir, "server.properties")).get("level-name", "world")
    world = os.path.join(sdir, level)
    new = os.path.join(world, "data", "minecraft", "game_rules.dat")
    rules = {}
    if os.path.exists(new):
        root = _load(new)
        data = root.get("data", ({}, 10))[0]
        for k, (v, tag) in data.items():
            rules[k.split(":", 1)[-1]] = (bool(v), "bool") if tag == 1 else (v, "int")
        return rules, "new"
    lvl = os.path.join(world, "level.dat")
    if os.path.exists(lvl):
        root = _load(lvl)
        data = root.get("Data", ({}, 10))[0]
        gr = (data.get("GameRules") or ({}, 10))[0]
        for k, (v, _) in gr.items():
            s = str(v)
            rules[k] = (s == "true", "bool") if s in ("true", "false") else ((int(s), "int") if s.lstrip("-").isdigit() else (s, "text"))
        return rules, "old"
    return {}, None


def get(sid):
    d, meta, cfg = servers.load(sid)
    if cfg["type"] == "bedrock" or servers.TYPES[cfg["type"]].get("proxy"):
        return {"supported": False, "rules": [], "reason": "Loại server này không chỉnh gamerule ở đây được."}
    sdir = os.path.join(d, "server")
    try:
        rules, style = read_world_rules(sdir)
    except Exception as e:
        return {"supported": False, "rules": [], "reason": f"Không đọc được world: {e}"}
    wanted = cfg.get("gamerules", {})
    _, running, _ = servers.status(sid)
    out = []
    for name in sorted(set(rules) | set(wanted)):
        v, ty = rules.get(name, (None, None))
        if name in wanted:
            v = wanted[name]
            ty = ty or ("bool" if isinstance(v, bool) else "int")
        label, desc = gamerule_label(name)
        out.append({"name": name, "value": v, "type": ty, "label": label, "desc": desc,
                    "changed": name in wanted})
    return {"supported": True, "rules": out, "running": running, "style": style,
            "empty_reason": None if out else "World chưa được tạo. Bật server một lần để world sinh ra rồi quay lại đây."}


def _fmt(v):
    return ("true" if v else "false") if isinstance(v, bool) else str(int(v))


def set_rule(sid, name, value):
    if not name or not all(c.isalnum() or c in "_:" for c in name):
        raise UserError("Tên gamerule không hợp lệ.")
    d, meta, cfg = servers.load(sid)
    if isinstance(value, str):
        value = value == "true" if value in ("true", "false") else int(value)
    cfg.setdefault("gamerules", {})[name] = value
    servers.save_cfg(sid, cfg)
    _, running, _ = servers.status(sid)
    if running:
        servers.send_command(sid, f"gamerule {name} {_fmt(value)}")
        return "applied"
    return "saved"


def reset_rule(sid, name):
    d, meta, cfg = servers.load(sid)
    cfg.get("gamerules", {}).pop(name, None)
    servers.save_cfg(sid, cfg)


def apply_after_start(sid, log_offset):
    """Sau khi server báo Done, đặt lại các gamerule người dùng đã chọn lúc server tắt."""
    d, meta, cfg = servers.load(sid)
    rules = cfg.get("gamerules") or {}
    if not rules:
        return

    def go():
        if servers.wait_log(sid, log_offset, r"Done \(", 600):
            time.sleep(1)
            for name, v in rules.items():
                try:
                    servers.send_command(sid, f"gamerule {name} {_fmt(v)}")
                except Exception:
                    break
    threading.Thread(target=go, daemon=True).start()
