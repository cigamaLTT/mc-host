"""Quản lý world: dung lượng từng chiều, xoá Nether/End, tải world về, thay world bằng file zip."""
import os
import shutil
import zipfile

from . import maps, servers
from .util import UserError, dir_size, read_properties


def level_name(sdir):
    return read_properties(os.path.join(sdir, "server.properties")).get("level-name", "world") or "world"


def dimensions(sdir):
    level = level_name(sdir)
    w = os.path.join(sdir, level)
    out = []

    def add(did, label, rel, deletable):
        p = os.path.join(sdir, rel)
        if os.path.isdir(p):
            out.append({"id": did, "label": label, "path": rel, "size": dir_size(p), "deletable": deletable})

    if os.path.isdir(os.path.join(w, "dimensions", "minecraft", "overworld")):
        add("overworld", "Thế giới chính", f"{level}/dimensions/minecraft/overworld", False)
    elif os.path.isdir(w):
        size = sum(dir_size(os.path.join(w, x)) for x in ("region", "entities", "poi") if os.path.isdir(os.path.join(w, x)))
        out.append({"id": "overworld", "label": "Thế giới chính", "path": level, "size": size, "deletable": False})
    for did, label, cands in (
        ("nether", "Nether", [f"{level}/dimensions/minecraft/the_nether", f"{level}/DIM-1", f"{level}_nether"]),
        ("end", "The End", [f"{level}/dimensions/minecraft/the_end", f"{level}/DIM1", f"{level}_the_end"]),
    ):
        for rel in cands:
            if os.path.isdir(os.path.join(sdir, rel)):
                add(did, label, rel, True)
                break
    dims = os.path.join(w, "dimensions")
    if os.path.isdir(dims):
        for ns in sorted(os.listdir(dims)):
            for name in sorted(os.listdir(os.path.join(dims, ns))) if os.path.isdir(os.path.join(dims, ns)) else []:
                if ns == "minecraft" and name in ("overworld", "the_nether", "the_end"):
                    continue
                add(f"{ns}:{name}", f"Chiều tuỳ chỉnh {ns}:{name}", f"{level}/dimensions/{ns}/{name}", True)
    return out


def info(sid):
    d, meta, cfg = servers.load(sid)
    sdir = os.path.join(d, "server")
    level = level_name(sdir)
    exists = os.path.isdir(os.path.join(sdir, level))
    props = read_properties(os.path.join(sdir, "server.properties"))
    total = sum(dir_size(os.path.join(sdir, x)) for x in os.listdir(sdir)
                if x == level or x.startswith(level + "_")) if os.path.isdir(sdir) else 0
    return {"level": level, "exists": exists, "seed": props.get("level-seed", ""), "type": props.get("level-type", ""),
            "dims": dimensions(sdir) if exists else [], "total": total,
            "datapacks": sorted(x for x in os.listdir(os.path.join(sdir, level, "datapacks")) if not x.startswith("."))
            if os.path.isdir(os.path.join(sdir, level, "datapacks")) else [],
            "from_map": meta.get("source") == "map"}


def delete_dim(sid, did):
    _, running, _ = servers.status(sid)
    if running:
        raise UserError("Tắt server trước rồi mới xoá.")
    sdir = os.path.join(servers.sdir_of(sid), "server")
    dim = next((x for x in dimensions(sdir) if x["id"] == did), None)
    if not dim or not dim["deletable"]:
        raise UserError("Không xoá được chiều này. Muốn làm lại thế giới chính thì dùng Reset world.")
    p = os.path.realpath(os.path.join(sdir, dim["path"]))
    if not p.startswith(os.path.realpath(sdir) + os.sep):
        raise UserError("Đường dẫn không hợp lệ.")
    shutil.rmtree(p)


def stream_zip(sid, out):
    """Nén world (gồm _nether/_the_end nếu có) và ghi thẳng ra luồng, không tạo file tạm."""
    sdir = os.path.join(servers.sdir_of(sid), "server")
    level = level_name(sdir)
    roots = [x for x in sorted(os.listdir(sdir)) if (x == level or x.startswith(level + "_")) and os.path.isdir(os.path.join(sdir, x))]
    if not roots:
        raise UserError("Chưa có world.")
    _, running, _ = servers.status(sid)
    if running:
        servers.send_command(sid, "save-all flush")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=5) as z:
        for r in roots:
            for root, _, fns in os.walk(os.path.join(sdir, r)):
                for fn in fns:
                    if fn == "session.lock":
                        continue
                    p = os.path.join(root, fn)
                    try:
                        z.write(p, os.path.relpath(p, sdir))
                    except (FileNotFoundError, PermissionError):
                        pass


def replace_from_zip(sid, zpath):
    _, running, _ = servers.status(sid)
    if running:
        raise UserError("Tắt server trước rồi mới thay world.")
    info_ = maps.analyze_zip(zpath)
    sdir = os.path.join(servers.sdir_of(sid), "server")
    level = level_name(sdir)
    for extra in (f"{level}_nether", f"{level}_the_end"):
        shutil.rmtree(os.path.join(sdir, extra), ignore_errors=True)
    maps.extract_world(zpath, info_["root"], os.path.join(sdir, level))
    return info_
