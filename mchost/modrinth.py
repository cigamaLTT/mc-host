"""Cài plugin / mod / datapack / modpack từ Modrinth (có tự cài phụ thuộc)."""
import json
import os
import shutil
import urllib.parse
import zipfile

from . import servers
from .installers import TYPES
from .util import UPLOADS, UserError, download, http_json, read_properties, safe_join

API = "https://api.modrinth.com/v2"
CONTENT_LABEL = {"mod": "Mod", "plugin": "Plugin", "datapack": "Datapack"}


def _q(**params):
    return urllib.parse.urlencode({k: json.dumps(v) if isinstance(v, (list, dict)) else v for k, v in params.items()})


def content_dir(sid):
    d, meta, cfg = servers.load(sid)
    sdir = os.path.join(d, "server")
    kind = TYPES[cfg["type"]]["content"]
    if kind == "mod":
        return os.path.join(sdir, "mods"), kind
    if kind == "plugin":
        return os.path.join(sdir, "plugins"), kind
    if kind == "datapack":
        level = read_properties(os.path.join(sdir, "server.properties")).get("level-name", "world")
        return os.path.join(sdir, level, "datapacks"), kind
    raise UserError("Loại server này không cài thêm nội dung từ Modrinth được.")


def search(sid, query="", offset=0):
    _, meta, cfg = servers.load(sid)
    ti = TYPES[cfg["type"]]
    kind = ti["content"]
    if not kind:
        raise UserError("Loại server này không cài thêm nội dung từ Modrinth được.")
    facets = [[f"project_type:{kind}"]]
    if kind != "datapack":
        facets.append([f"categories:{l}" for l in ti["loaders"]])
    if not ti.get("proxy") and cfg.get("version"):
        facets.append([f"versions:{cfg['version']}"])
    if kind == "mod":
        facets.append(["server_side:required", "server_side:optional"])
    url = f"{API}/search?" + _q(query=query, facets=facets, limit=20, offset=int(offset),
                                index="relevance" if query else "downloads")
    d = http_json(url)
    installed = {v.get("project_id") for v in cfg.get("content", {}).values()}
    return {"total": d.get("total_hits", 0), "kind": kind, "hits": [{
        "id": h["project_id"], "slug": h["slug"], "title": h["title"], "desc": h.get("description", ""),
        "downloads": h.get("downloads", 0), "icon": h.get("icon_url"), "author": h.get("author"),
        "installed": h["project_id"] in installed,
    } for h in d.get("hits", [])]}


def _compatible_versions(pid, cfg):
    ti = TYPES[cfg["type"]]
    params = {"loaders": ti["loaders"]}
    if not ti.get("proxy") and cfg.get("version"):
        params["game_versions"] = [cfg["version"]]
    return http_json(f"{API}/project/{pid}/version?" + _q(**params))


def _pick(vs):
    rel = [v for v in vs if v.get("version_type") == "release"]
    return (rel or vs)[0] if vs else None


def install(sid, pid, version_id=None, _seen=None):
    """Cài một project (và các phụ thuộc bắt buộc). Trả về danh sách file đã cài."""
    _seen = _seen if _seen is not None else set()
    if pid in _seen:
        return []
    _seen.add(pid)
    _, meta, cfg = servers.load(sid)
    target, kind = content_dir(sid)
    if version_id:
        v = http_json(f"{API}/version/{version_id}")
    else:
        v = _pick(_compatible_versions(pid, cfg))
    if not v:
        label = f"bản {cfg.get('version')}" if not TYPES[cfg["type"]].get("proxy") else "proxy này"
        raise UserError(f"Không có phiên bản nào hợp với {TYPES[cfg['type']]['label']} {label}.")
    f = next((x for x in v["files"] if x.get("primary")), v["files"][0])
    os.makedirs(target, exist_ok=True)
    proj = http_json(f"{API}/project/{v['project_id']}")
    # gỡ bản cũ của cùng project
    for fn, info in list(cfg.get("content", {}).items()):
        if info.get("project_id") == v["project_id"] and fn != f["filename"]:
            for p in (os.path.join(target, fn), os.path.join(target, fn + ".disabled")):
                if os.path.exists(p):
                    os.remove(p)
            cfg["content"].pop(fn, None)
    download(f["url"], safe_join(target, f["filename"]), None, f["filename"],
             {"sha512": f.get("hashes", {}).get("sha512")})
    _, meta, cfg = servers.load(sid)
    cfg.setdefault("content", {})[f["filename"]] = {
        "project_id": v["project_id"], "version_id": v["id"], "version": v.get("version_number"),
        "title": proj.get("title"), "slug": proj.get("slug"), "kind": kind,
    }
    servers.save_cfg(sid, cfg)
    done = [f["filename"]]
    for dep in v.get("dependencies", []):
        if dep.get("dependency_type") != "required":
            continue
        dpid = dep.get("project_id")
        if not dpid and dep.get("version_id"):
            dpid = http_json(f"{API}/version/{dep['version_id']}")["project_id"]
        if not dpid or any(i.get("project_id") == dpid for i in cfg.get("content", {}).values()):
            continue
        try:
            done += install(sid, dpid, None, _seen)
        except UserError:
            pass  # phụ thuộc không có bản phù hợp: bỏ qua, server sẽ báo khi bật
    return done


def installed(sid):
    _, meta, cfg = servers.load(sid)
    try:
        target, kind = content_dir(sid)
    except UserError:
        return {"kind": None, "items": []}
    items = []
    if os.path.isdir(target):
        for fn in sorted(os.listdir(target), key=str.lower):
            p = os.path.join(target, fn)
            enabled = not fn.endswith(".disabled")
            base = fn[:-9] if not enabled else fn
            if kind != "datapack" and not base.endswith(".jar"):
                continue
            if kind == "datapack" and (fn.startswith(".") or not (os.path.isdir(p) or base.endswith(".zip"))):
                continue  # bỏ file rác (.DS_Store...) không phải datapack
            info = cfg.get("content", {}).get(base, {})
            items.append({"file": fn, "base": base, "enabled": enabled, "dir": os.path.isdir(p),
                          "size": os.path.getsize(p) if os.path.isfile(p) else 0,
                          "title": info.get("title") or base, "version": info.get("version"),
                          "project_id": info.get("project_id"), "tracked": bool(info)})
    return {"kind": kind, "items": items}


def toggle(sid, fn):
    target, _ = content_dir(sid)
    p = safe_join(target, fn)
    if not os.path.exists(p):
        raise UserError("Không thấy file.")
    new = p[:-9] if p.endswith(".disabled") else p + ".disabled"
    os.rename(p, new)


def remove(sid, fn):
    target, _ = content_dir(sid)
    p = safe_join(target, fn)
    if os.path.isdir(p):
        shutil.rmtree(p)
    elif os.path.exists(p):
        os.remove(p)
    base = fn[:-9] if fn.endswith(".disabled") else fn
    _, meta, cfg = servers.load(sid)
    cfg.get("content", {}).pop(base, None)
    servers.save_cfg(sid, cfg)


def check_updates(sid):
    _, meta, cfg = servers.load(sid)
    out = []
    for fn, info in cfg.get("content", {}).items():
        try:
            v = _pick(_compatible_versions(info["project_id"], cfg))
        except Exception:
            continue
        if v and v["id"] != info.get("version_id"):
            out.append({"file": fn, "title": info.get("title"), "from": info.get("version"),
                        "to": v.get("version_number"), "project_id": info["project_id"], "version_id": v["id"]})
    return out


# ---------------------------------------------------------------- modpack
def search_modpacks(query="", offset=0):
    facets = [["project_type:modpack"]]
    url = f"{API}/search?" + _q(query=query, facets=facets, limit=20, offset=int(offset),
                                index="relevance" if query else "downloads")
    d = http_json(url)
    return {"total": d.get("total_hits", 0), "hits": [{
        "id": h["project_id"], "slug": h["slug"], "title": h["title"], "desc": h.get("description", ""),
        "downloads": h.get("downloads", 0), "icon": h.get("icon_url"), "author": h.get("author"),
        "versions": h.get("versions", [])[-3:], "loaders": [c for c in h.get("categories", []) if c in
                                                            ("fabric", "quilt", "forge", "neoforge")],
    } for h in d.get("hits", [])]}


def modpack_versions(pid):
    vs = http_json(f"{API}/project/{pid}/version")
    return [{"id": v["id"], "name": v.get("name") or v.get("version_number"), "number": v.get("version_number"),
             "game_versions": v.get("game_versions", []), "loaders": v.get("loaders", []),
             "type": v.get("version_type")} for v in vs[:50]]


def read_index(path):
    try:
        with zipfile.ZipFile(path) as z:
            return json.loads(z.read("modrinth.index.json"))
    except KeyError:
        raise UserError("File không có modrinth.index.json, không phải modpack Modrinth (.mrpack).")
    except zipfile.BadZipFile:
        raise UserError("File modpack bị hỏng.")


def _pack_target(idx):
    deps = idx.get("dependencies", {})
    mc = deps.get("minecraft")
    for key, t in (("neoforge", "neoforge"), ("forge", "forge"), ("quilt-loader", "quilt"), ("fabric-loader", "fabric")):
        if key in deps:
            return t, mc, deps[key]
    return "vanilla", mc, None


def create_from_mrpack(path, name=None, ram=4096, port=None, online=True, delete_after=False):
    idx = read_index(path)
    t, mc, build = _pack_target(idx)
    if not mc:
        raise UserError("Modpack không ghi bản Minecraft.")
    name = (name or "").strip() or idx.get("name") or "Modpack"
    sid = servers._new_server(name, t, mc, build, ram, port, online, source="modpack",
                              extra_meta={"modpack": {"name": idx.get("name"), "version": idx.get("versionId")}})
    servers.run_job(sid, "install", _mrpack_job, path, delete_after)
    return sid


def create_from_modrinth(version_id, name=None, ram=4096, port=None, online=True):
    v = http_json(f"{API}/version/{version_id}")
    f = next((x for x in v["files"] if x.get("primary")), v["files"][0])
    tmp = os.path.join(UPLOADS, f"{version_id}.mrpack")
    download(f["url"], tmp, None, f["filename"], {"sha512": f.get("hashes", {}).get("sha512")})
    return create_from_mrpack(tmp, name, ram, port, online, delete_after=True)


def _mrpack_job(sid, say, path, delete_after):
    ok = False
    try:
        idx = read_index(path)
        d = servers.sdir_of(sid)
        sdir = os.path.join(d, "server")
        say("Đang cài loader...")
        servers._do_install(sid, say)
        files = [f for f in idx.get("files", []) if (f.get("env") or {}).get("server") != "unsupported"]
        for i, f in enumerate(files, 1):
            dest = safe_join(sdir, f["path"])
            say(f"Đang tải file modpack {i}/{len(files)}: {os.path.basename(f['path'])}")
            hashes = {k: v for k, v in (f.get("hashes") or {}).items() if k in ("sha1", "sha512")}
            last = None
            for url in f.get("downloads", []):
                try:
                    download(url, dest, None, os.path.basename(dest), hashes)
                    last = None
                    break
                except Exception as e:
                    last = e
            if last:
                raise UserError(f"Không tải được {f['path']}: {last}")
        say("Đang chép cấu hình của modpack...")
        with zipfile.ZipFile(path) as z:
            for prefix in ("overrides/", "server-overrides/"):
                for m in z.infolist():
                    if not m.filename.startswith(prefix) or m.is_dir():
                        continue
                    rel = m.filename[len(prefix):]
                    if not rel:
                        continue
                    dest = safe_join(sdir, rel)
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    with z.open(m) as src, open(dest, "wb") as dst:
                        shutil.copyfileobj(src, dst)
        say("Cài modpack xong.")
        ok = True
    finally:
        is_temp = os.path.realpath(path).startswith(os.path.realpath(UPLOADS) + os.sep)
        if os.path.exists(path) and (is_temp or (ok and delete_after)):
            os.remove(path)
