"""Tháo server và dọn file thừa. Mọi thứ đều hỏi Có/Không từng mục."""
import os
import re
import shutil

from . import servers
from .util import BACKUPS, JARS, SCAN_DIRS, SERVERS, TOOLS, UPLOADS, dir_size, jload, read_properties


def used_versions(exclude=None):
    used = set()
    for sid in servers.all_ids():
        if sid == exclude:
            continue
        try:
            _, meta, cfg = servers.load(sid)
        except KeyError:
            continue
        if cfg.get("version"):
            used.add(cfg["version"])  # các loại mod (Fabric) cũng dùng jar gốc
        st, running, _ = servers.status(sid)
        if running and st.get("version"):
            used.add(st["version"])
    return used


def jar_files(ver):
    return [os.path.join(JARS, f) for f in (f"{ver}.jar", f"{ver}.json", f"{ver}.jar.part")
            if os.path.exists(os.path.join(JARS, f))]


def find_original_zip(meta):
    name, size = meta.get("zip_name"), meta.get("zip_size")
    if not name:
        return None
    for base in SCAN_DIRS:
        p = os.path.join(base, name)
        if os.path.isfile(p) and os.path.getsize(p) == size:
            return p
    return None


def delete_plan(sid):
    d, meta, cfg = servers.load(sid)
    _, running, _ = servers.status(sid)
    items = [{"id": "map", "required": True, "size": dir_size(d),
              "label": "Thư mục server trong app (world, cấu hình, plugin/mod, log, resource pack)"}]
    bd = os.path.join(BACKUPS, sid)
    if os.path.isdir(bd) and os.listdir(bd):
        items.append({"id": "backups", "size": dir_size(bd), "label": f"Các bản sao lưu ({len(os.listdir(bd))} bản)"})
    z = find_original_zip(meta)
    if z:
        items.append({"id": "zip", "size": os.path.getsize(z), "label": f"File zip gốc đã tải về: {z}"})
    ver = cfg.get("version")
    if ver and ver not in used_versions(exclude=sid):
        files = jar_files(ver)
        if files:
            items.append({"id": f"jar:{ver}", "size": sum(os.path.getsize(f) for f in files),
                          "label": f"Server jar gốc {ver} (không server nào khác dùng)"})
    return {"running": running, "name": meta.get("name"), "items": items}


def do_delete(sid, chosen):
    plan = delete_plan(sid)
    if plan["running"]:
        from .util import UserError
        raise UserError("Tắt server trước rồi mới tháo.")
    ids = {i["id"] for i in plan["items"]}
    d, meta, cfg = servers.load(sid)
    z = find_original_zip(meta) if "zip" in chosen and "zip" in ids else None
    jar_vers = [c.split(":", 1)[1] for c in chosen if c.startswith("jar:") and c in ids]
    shutil.rmtree(d)
    servers.JOBS.pop(sid, None)
    done = ["map"]
    bd = os.path.join(BACKUPS, sid)
    if "backups" in chosen and "backups" in ids:
        shutil.rmtree(bd, ignore_errors=True)
        done.append("backups")
    elif os.path.isdir(bd) and not os.listdir(bd):
        os.rmdir(bd)
    if z:
        os.remove(z)
        done.append("zip")
    for v in jar_vers:
        if v not in used_versions():
            for f in jar_files(v):
                os.remove(f)
            done.append(f"jar:{v}")
    return done


def cleanup_plan():
    items = []
    used = used_versions()
    vers = set()
    for f in os.listdir(JARS):
        m = re.match(r"(.+?)\.(jar\.part|jar|json)$", f)
        if m:
            vers.add(m.group(1))
    for v in sorted(vers - used):
        files = jar_files(v)
        items.append({"id": f"jar:{v}", "size": sum(os.path.getsize(f) for f in files),
                      "label": f"Server jar gốc {v} (không server nào dùng)"})
    ups = os.listdir(UPLOADS)
    if ups:
        items.append({"id": "uploads", "size": dir_size(UPLOADS), "label": f"File tải lên bị dở dang ({len(ups)} file)"})
    tmp_tools = [f for f in os.listdir(TOOLS) if f.startswith(("spigot-build-", "bedrock-")) or f.endswith(".part")]
    if tmp_tools:
        items.append({"id": "tools", "size": sum(dir_size(os.path.join(TOOLS, f)) if os.path.isdir(os.path.join(TOOLS, f))
                                                 else os.path.getsize(os.path.join(TOOLS, f)) for f in tmp_tools),
                      "label": f"File tạm của installer ({len(tmp_tools)} mục)"})
    live = set(servers.all_ids())
    for bd in sorted(os.listdir(BACKUPS)):
        if bd not in live and os.path.isdir(os.path.join(BACKUPS, bd)) and os.listdir(os.path.join(BACKUPS, bd)):
            items.append({"id": f"orphan_backups:{bd}", "size": dir_size(os.path.join(BACKUPS, bd)),
                          "label": f"Sao lưu của server đã tháo: {bd}"})
    for sid in sorted(os.listdir(SERVERS)):
        d = os.path.join(SERVERS, sid)
        if not os.path.isdir(d):
            continue
        if not os.path.isfile(os.path.join(d, "meta.json")):
            items.append({"id": f"broken:{sid}", "size": dir_size(d), "label": f"Thư mục server hỏng, không có thông tin: {sid}"})
            continue
        name = (jload(os.path.join(d, "meta.json"), {}) or {}).get("name", sid)
        tmp = os.path.join(d, "server", "world.tmp")
        if os.path.isdir(tmp):
            items.append({"id": f"tmp:{sid}", "size": dir_size(tmp), "label": f"World giải nén dở của {name}"})
        _, running, _ = servers.status(sid)
        log = os.path.join(d, "server", "console.log")
        if not running and os.path.isfile(log) and os.path.getsize(log) > 0:
            items.append({"id": f"log:{sid}", "size": os.path.getsize(log), "label": f"Log console cũ của {name}"})
        crash = os.path.join(d, "server", "crash-reports")
        if os.path.isdir(crash) and os.listdir(crash):
            items.append({"id": f"crash:{sid}", "size": dir_size(crash), "label": f"Báo cáo crash cũ của {name}"})
        logs = os.path.join(d, "server", "logs")
        if not running and os.path.isdir(logs):
            old = [f for f in os.listdir(logs) if f.endswith(".log.gz")]
            if old:
                items.append({"id": f"oldlogs:{sid}", "size": sum(os.path.getsize(os.path.join(logs, f)) for f in old),
                              "label": f"Log cũ đã nén của {name} ({len(old)} file)"})
    applog = os.path.join(os.path.dirname(SERVERS), "app.log")
    if os.path.isfile(applog) and os.path.getsize(applog) > 0:
        items.append({"id": "applog", "size": os.path.getsize(applog), "label": "Log của app MC Host"})
    return items


def do_cleanup(chosen):
    plan = {i["id"]: i for i in cleanup_plan()}
    done = []
    for cid in chosen:
        if cid not in plan:
            continue  # chỉ xoá đúng những mục có trong danh sách vừa tính
        kind, _, arg = cid.partition(":")
        if kind == "jar":
            for f in jar_files(arg):
                os.remove(f)
        elif kind == "uploads":
            for f in os.listdir(UPLOADS):
                p = os.path.join(UPLOADS, f)
                shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
        elif kind == "tools":
            for f in os.listdir(TOOLS):
                p = os.path.join(TOOLS, f)
                if f.startswith(("spigot-build-", "bedrock-")) or f.endswith(".part"):
                    shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
        elif kind == "orphan_backups":
            shutil.rmtree(os.path.join(BACKUPS, arg), ignore_errors=True)
        elif kind == "broken":
            shutil.rmtree(os.path.join(SERVERS, arg), ignore_errors=True)
        elif kind == "tmp":
            shutil.rmtree(os.path.join(SERVERS, arg, "server", "world.tmp"), ignore_errors=True)
        elif kind == "log":
            open(os.path.join(SERVERS, arg, "server", "console.log"), "w").close()
        elif kind == "crash":
            shutil.rmtree(os.path.join(SERVERS, arg, "server", "crash-reports"), ignore_errors=True)
        elif kind == "oldlogs":
            logs = os.path.join(SERVERS, arg, "server", "logs")
            for f in os.listdir(logs):
                if f.endswith(".log.gz"):
                    os.remove(os.path.join(logs, f))
        elif kind == "applog":
            open(os.path.join(os.path.dirname(SERVERS), "app.log"), "w").close()
        done.append(cid)
    return done
