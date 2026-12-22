"""Đồng bộ thư mục server lên Google Drive (hoặc remote rclone khác), tăng dần.

Trên Drive mỗi server có:
  <remote>/<sid>/current/          bản mới nhất (chỉ tải lên file đã đổi)
  <remote>/<sid>/old/<thời gian>/  file cũ bị thay/xoá ở mỗi lần đồng bộ, giữ vài lần gần nhất
"""
import os
import re
import shutil
import subprocess
import time

from . import servers
from .util import DATA, HOME, UserError, jload, jsave

DEFAULT_REMOTE = "gdrive:MC Host"
# không đẩy lên những thứ tải lại được, file tạm, FIFO console (rclone đọc FIFO sẽ treo)
EXCLUDES = ["/libraries/**", "/versions/**", "/cache/**", "/logs/**", "/crash-reports/**", "/.fabric/**",
            "/.quilt/**", "/bundler/**", "/debug/**", "console.fifo", "console.log", "session.lock", "*.part", "*.tmp"]
_PROCS = {}       # sid -> tiến trình rclone đang chạy
_CANCELLED = set()
_STAT = re.compile(r"([\d.]+ \S*B) / ([\d.]+ \S*B), (\d+)%, ([\d.]+ \S*B/s)(?:, ETA (\S+))?")


def rclone_bin():
    p = shutil.which("rclone") or os.path.join(HOME, ".local/bin/rclone")
    if not os.path.exists(p):
        raise UserError("Chưa cài rclone nên không đồng bộ lên Drive được.")
    return p


def remote_base():
    s = jload(os.path.join(DATA, "settings.json"), {}) or {}
    return (s.get("cloud_remote") or DEFAULT_REMOTE).rstrip("/")


def dest_of(sid):
    return f"{remote_base()}/{sid}"


def _state(sid):
    d = servers.sdir_of(sid)
    return os.path.join(d, "state.json")


def set_pending(sid, value):
    p = _state(sid)
    st = jload(p, {}) or {}
    if bool(st.get("cloud_pending")) != bool(value):
        st["cloud_pending"] = bool(value)
        jsave(p, st)


def mark_stopped(sid):
    """Server vừa tắt mà chưa ai chọn: chờ người dùng quyết định có đồng bộ không."""
    _, _, cfg = servers.load(sid)
    if cfg.get("cloud_enabled"):
        set_pending(sid, True)


def info(sid):
    st = jload(_state(sid), {}) or {}
    _, _, cfg = servers.load(sid)
    return {"enabled": bool(cfg.get("cloud_enabled")), "pending": bool(st.get("cloud_pending")),
            "last": st.get("cloud_last"), "dest": dest_of(sid), "keep": int(cfg.get("cloud_keep", 3))}


def cancel(sid):
    p = _PROCS.get(sid)
    if not p or p.poll() is not None:
        raise UserError("Không có lần đồng bộ nào đang chạy.")
    _CANCELLED.add(sid)
    p.terminate()


def _run(args, say, label, sid=None):
    cmd = [rclone_bin()] + args + ["--stats", "3s", "--stats-one-line", "--stats-log-level", "NOTICE",
                                   "--transfers", "4", "--drive-chunk-size", "64M", "--retries", "5"]
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, errors="replace")
    if sid:
        _PROCS[sid] = proc
        _CANCELLED.discard(sid)
    tail = []
    for line in proc.stderr:
        line = line.strip()
        m = _STAT.search(line)
        if m:
            done, total, pct, speed, eta = m.groups()
            say(f"{label}: {done} / {total} ({pct}%), {speed}" + (f", còn {eta}" if eta and eta != "-" else ""))
        elif line:
            tail = (tail + [line])[-5:]
    code = proc.wait()
    if sid:
        _PROCS.pop(sid, None)
        if sid in _CANCELLED:
            _CANCELLED.discard(sid)
            raise UserError("Đã dừng đồng bộ giữa chừng. Lần sau sẽ tải tiếp phần còn thiếu.")
    if code != 0:
        msg = next((t for t in reversed(tail) if "ERROR" in t or "CRITICAL" in t), tail[-1] if tail else "")
        if any(k in " ".join(tail) for k in ("invalid_grant", "token expired", "empty token", "Token has been expired")):
            remote = remote_base().split(":")[0]
            raise UserError(f"Cần đăng nhập lại Google Drive (phiên đăng nhập hết hạn). Chạy: rclone config reconnect {remote}:")
        raise UserError(f"{label} lỗi: {msg[-300:]}")


def _prune(dest, keep):
    if keep <= 0:
        return
    r = subprocess.run([rclone_bin(), "lsf", "--dirs-only", f"{dest}/old"], capture_output=True, text=True)
    if r.returncode != 0:
        return
    olds = sorted(x.rstrip("/") for x in r.stdout.split() if x.strip())
    for x in olds[:-keep]:
        subprocess.run([rclone_bin(), "purge", f"{dest}/old/{x}"], capture_output=True)


def sync(sid, say=None):
    say = say or (lambda m: None)
    d, _, cfg = servers.load(sid)
    _, running, _ = servers.status(sid)
    if running:
        raise UserError("Tắt server trước rồi mới đồng bộ lên Drive.")
    dest = dest_of(sid)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    excl = [a for e in EXCLUDES for a in ("--exclude", e)]
    p = _state(sid)
    say("Đang so sánh với bản trên Drive...")
    try:
        _run(["sync", os.path.join(d, "server"), f"{dest}/current", "--backup-dir", f"{dest}/old/{stamp}",
              "--create-empty-src-dirs"] + excl, say, "Đang đồng bộ lên Drive", sid)
        say("Đang dọn bản cũ trên Drive...")
        _prune(dest, int(cfg.get("cloud_keep", 3)))
    except Exception as e:
        st = jload(p, {}) or {}
        st["cloud_last"] = {"t": time.time(), "ok": False, "msg": str(e)[:300]}
        st["cloud_pending"] = True  # chưa lưu xong thì lần sau vẫn hỏi
        jsave(p, st)
        raise
    st = jload(p, {}) or {}
    st["cloud_pending"] = False
    st["cloud_last"] = {"t": time.time(), "ok": True, "msg": f"Đã đồng bộ lên {dest}/current"}
    jsave(p, st)
    from . import monitor
    monitor.event(sid, "Đã đồng bộ server lên Drive.")


def restore(sid, say=None):
    """Kéo bản trên Drive về, ghi đè dữ liệu server trên máy (giữ nguyên thư viện tải lại được)."""
    say = say or (lambda m: None)
    d, _, _ = servers.load(sid)
    _, running, _ = servers.status(sid)
    if running:
        raise UserError("Tắt server trước rồi mới khôi phục.")
    excl = [a for e in EXCLUDES for a in ("--exclude", e)]
    _run(["sync", f"{dest_of(sid)}/current", os.path.join(d, "server"), "--create-empty-src-dirs"] + excl,
         say, "Đang tải bản trên Drive về", sid)
    from . import monitor
    monitor.event(sid, "Đã khôi phục server từ bản trên Drive.")
