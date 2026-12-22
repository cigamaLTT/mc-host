"""Sao lưu và khôi phục server."""
import os
import re
import shutil
import time
import zipfile

from . import servers
from .util import BACKUPS, UserError, jsave, safe_join

# không sao lưu những thứ tải lại được hoặc file tạm
SKIP_DIRS = {"libraries", "versions", "cache", "logs", "crash-reports", ".fabric", ".quilt", "bundler", "debug"}
SKIP_FILES = {"console.fifo", "console.log", "session.lock"}
AUTOSAVE_NAME = "autosave.zip"


def bdir(sid):
    servers.sdir_of(sid)
    d = os.path.join(BACKUPS, sid)
    os.makedirs(d, exist_ok=True)
    return d


def list_backups(sid):
    servers.sdir_of(sid)
    d = os.path.join(BACKUPS, sid)
    if not os.path.isdir(d):
        return []
    out = []
    for fn in sorted(os.listdir(d), reverse=True):
        if not fn.endswith(".zip"):
            continue
        p = os.path.join(d, fn)
        note = ""
        try:
            with zipfile.ZipFile(p) as z:
                note = (z.comment or b"").decode("utf-8", "replace")
        except Exception:
            note = "(file hỏng)"
        out.append({"name": fn, "size": os.path.getsize(p), "time": os.path.getmtime(p), "note": note})
    return out


def create(sid, note="", say=None, *, automatic=False):
    say = say or (lambda m: None)
    d, meta, cfg = servers.load(sid)
    sdir = os.path.join(d, "server")
    _, running, _ = servers.status(sid)
    if automatic and running:
        raise UserError("Bản tự lưu khi tắt chỉ được cập nhật sau khi server đã dừng.")
    t = cfg["type"]
    paused = False
    if running and t == "bedrock":
        servers.send_command(sid, "save hold")
        time.sleep(3)
        paused = True
    elif running and not servers.TYPES[t].get("proxy"):
        off = servers.log_offset(sid)
        servers.send_command(sid, "save-off")
        servers.send_command(sid, "save-all flush")
        say("Đang chờ server lưu world...")
        servers.wait_log(sid, off, r"(Saved the game|saved|Saving is already turned on)", 60)
        paused = True
    name = AUTOSAVE_NAME if automatic else time.strftime("%Y%m%d-%H%M%S") + (("-" + re.sub(r"[^A-Za-z0-9_-]+", "-", note)[:30]) if note else "") + ".zip"
    dest = os.path.join(bdir(sid), name)
    part = dest + ".part"
    try:
        files = []
        for root, dirs, fns in os.walk(sdir):
            rel_root = os.path.relpath(root, sdir)
            if rel_root == ".":
                dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
            for fn in fns:
                if fn in SKIP_FILES or fn.endswith((".part", ".tmp")):
                    continue
                files.append(os.path.join(root, fn))
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, compresslevel=5) as z:
            z.comment = (note or "Sao lưu thủ công").encode("utf-8")[:500]
            for i, p in enumerate(files, 1):
                if i % 200 == 0:
                    say(f"Đang nén {i}/{len(files)} file...")
                try:
                    z.write(p, os.path.relpath(p, sdir))
                except (FileNotFoundError, PermissionError):
                    if automatic:
                        raise  # không thay bản tự lưu tốt bằng một bản thiếu file
                    pass
        if automatic:
            say("Đang kiểm tra bản tự lưu...")
            with zipfile.ZipFile(part) as z:
                if z.testzip() is not None:
                    raise UserError("Bản tự lưu kiểm tra bị lỗi; bản cũ được giữ nguyên.")
        os.replace(part, dest)
    finally:
        if os.path.exists(part):
            os.remove(part)
        if paused:
            try:
                servers.send_command(sid, "save resume" if t == "bedrock" else "save-on")
            except Exception:
                pass
    if not automatic:
        prune(sid, cfg.get("backup_keep", 5))
    return name


def after_stop(sid, say=None):
    """Mỗi phiên dừng bình thường chỉ cập nhật một file tự lưu cố định."""
    from . import monitor

    say = say or (lambda m: None)
    d, _, cfg = servers.load(sid)
    if not cfg.get("backup_on_stop"):
        return
    st, running, _ = servers.status(sid)
    if running or not monitor._clean_exit(d):
        return
    run = [st.get("pid"), st.get("started")]
    if st.get("autosaved_run") == run:
        return
    say("Đang tự lưu sau khi tắt server...")
    name = create(sid, "Tự lưu khi tắt server (cập nhật một bản)", say, automatic=True)
    st.update(autosaved_run=run, autosaved_at=time.time())
    jsave(os.path.join(d, "state.json"), st)
    monitor.event(sid, "Đã cập nhật bản tự lưu khi tắt server: " + name)
    return name


def prune(sid, keep):
    keep = int(keep or 0)
    if keep <= 0:
        return
    history = [b for b in list_backups(sid) if b["name"] != AUTOSAVE_NAME]
    for b in history[keep:]:
        os.remove(os.path.join(BACKUPS, sid, b["name"]))


def path_of(sid, name):
    servers.sdir_of(sid)
    p = safe_join(os.path.join(BACKUPS, sid), name)
    if not os.path.isfile(p) or not name.endswith(".zip"):
        raise UserError("Không thấy bản sao lưu.")
    return p


def delete(sid, name):
    os.remove(path_of(sid, name))


def restore(sid, name, say=None):
    say = say or (lambda m: None)
    p = path_of(sid, name)
    _, running, _ = servers.status(sid)
    if running:
        raise UserError("Tắt server trước rồi mới khôi phục.")
    sdir = os.path.join(servers.sdir_of(sid), "server")
    real = os.path.realpath(sdir)
    with zipfile.ZipFile(p) as z:
        tops = {n.split("/")[0] for n in z.namelist() if n.split("/")[0]}
        say("Đang xoá dữ liệu hiện tại sẽ bị thay...")
        for top in tops:
            target = os.path.join(sdir, top)
            if os.path.isdir(target) and not os.path.islink(target):
                shutil.rmtree(target)
            elif os.path.lexists(target):
                os.remove(target)
        say("Đang giải nén bản sao lưu...")
        for m in z.infolist():
            target = os.path.realpath(os.path.join(sdir, m.filename))
            if not target.startswith(real + os.sep):
                continue
            if m.is_dir():
                os.makedirs(target, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with z.open(m) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
            mode = (m.external_attr >> 16) & 0o777
            if mode & 0o111:
                os.chmod(target, mode)
