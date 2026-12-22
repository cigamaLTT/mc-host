"""Chạy nền: đo CPU/RAM, phát hiện crash, chạy lịch tự động, tự bật server khi mở app."""
import collections
import os
import shutil
import threading
import time
import uuid

from . import backups, cloud, servers
from .util import HOME, dir_size, jload, jsave

CLK = os.sysconf("SC_CLK_TCK")
NCPU = os.cpu_count() or 1
STATS = {}      # sid -> {"cpu", "mem", "hist": deque, "disk", "disk_t"}
_PREV = {}      # pid -> (ticks, wall)
_LAST_RUNNING = set()
_LOG = collections.deque(maxlen=200)  # nhật ký sự kiện của lịch / crash


def event(sid, msg):
    _LOG.appendleft({"t": time.time(), "sid": sid, "msg": msg})


def events(sid=None):
    return [e for e in _LOG if sid is None or e["sid"] == sid][:50]


def _proc_sample(pid):
    try:
        with open(f"/proc/{pid}/stat") as f:
            parts = f.read().rsplit(")", 1)[1].split()
        ticks = int(parts[11]) + int(parts[12])
        mem = 0
        with open(f"/proc/{pid}/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    mem = int(line.split()[1]) * 1024
                    break
        now = time.time()
        prev = _PREV.get(pid)
        _PREV[pid] = (ticks, now)
        cpu = 0.0
        if prev and now > prev[1]:
            cpu = (ticks - prev[0]) / CLK / (now - prev[1]) * 100
        return cpu, mem
    except Exception:
        return None


def host_stats():
    mem = {}
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                k, v = line.split(":", 1)
                mem[k] = int(v.split()[0]) * 1024
    except Exception:
        pass
    du = shutil.disk_usage(HOME)
    load1 = os.getloadavg()[0]
    return {"mem_total": mem.get("MemTotal", 0), "mem_avail": mem.get("MemAvailable", 0),
            "disk_total": du.total, "disk_free": du.free, "load": load1, "cpus": NCPU}


def stats(sid):
    s = STATS.get(sid) or {}
    return {"cpu": s.get("cpu", 0), "mem": s.get("mem", 0), "disk": s.get("disk"),
            "hist": list(s.get("hist", []))}


# ---------------------------------------------------------------- lịch tự động
def _sched_state_path(sid):
    return os.path.join(servers.sdir_of(sid), "schedule_state.json")


def _due(s, now, last):
    if not s.get("enabled", True):
        return False
    if s.get("kind") == "interval":
        mins = max(1, int(s.get("minutes") or 60))
        base = last or s.get("created") or now
        return now - base >= mins * 60
    try:
        hh, mm = (int(x) for x in str(s.get("time", "04:00")).split(":"))
    except ValueError:
        return False
    lt = time.localtime(now)
    days = s.get("days") or []
    if days and lt.tm_wday not in [int(d) for d in days]:
        return False
    target = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, hh, mm, 0, 0, 0, -1))
    return target <= now < target + 3600 and (not last or last < target)


def run_action(sid, s):
    action, payload = s.get("action"), (s.get("payload") or "").strip()
    _, running, _ = servers.status(sid)
    warn = int(s.get("warn") or 0)
    label = s.get("name") or action

    def announce_then(fn):
        def go():
            try:
                if running and warn > 0:
                    points = sorted({warn} | {p for p in (300, 120, 60, 30, 10, 5) if p < warn}, reverse=True)
                    verb = "khởi động lại" if action == "restart" else "tắt"
                    for i, left in enumerate(points):
                        servers.send_command(sid, f"say Server sẽ {verb} sau {left} giây")
                        time.sleep(left - (points[i + 1] if i + 1 < len(points) else 0))
                fn()
            except Exception as e:
                event(sid, f"Lịch '{label}' lỗi: {e}")
        threading.Thread(target=go, daemon=True).start()

    try:
        if action == "command":
            if running and payload:
                for line in payload.splitlines():
                    if line.strip():
                        servers.send_command(sid, line)
        elif action == "say":
            if running and payload:
                servers.send_command(sid, "say " + payload)
        elif action == "backup":
            servers.run_job(sid, "backup", lambda sid_, say: backups.create(sid_, s.get("name") or "Lịch tự động", say))
        elif action == "start":
            if not running:
                servers.start(sid, "schedule")
        elif action == "stop":
            if running:
                announce_then(lambda: servers.stop(sid))
        elif action == "restart":
            if running:
                announce_then(lambda: servers.restart(sid))
            else:
                servers.start(sid, "schedule")
        event(sid, f"Đã chạy lịch '{label}'")
    except Exception as e:
        event(sid, f"Lịch '{label}' lỗi: {e}")


def add_schedule(sid, body):
    _, meta, cfg = servers.load(sid)
    s = {
        "id": uuid.uuid4().hex[:8], "name": str(body.get("name") or "").strip()[:60],
        "enabled": bool(body.get("enabled", True)), "kind": "interval" if body.get("kind") == "interval" else "daily",
        "minutes": int(body.get("minutes") or 60), "time": str(body.get("time") or "04:00"),
        "days": [int(d) for d in body.get("days") or []], "action": body.get("action") or "backup",
        "payload": str(body.get("payload") or ""), "warn": int(body.get("warn") or 0), "created": time.time(),
    }
    if s["action"] not in ("command", "say", "backup", "start", "stop", "restart"):
        raise ValueError("Hành động không hợp lệ.")
    cfg.setdefault("schedules", []).append(s)
    servers.save_cfg(sid, cfg)
    return s


def update_schedule(sid, sched_id, body):
    _, meta, cfg = servers.load(sid)
    for s in cfg.get("schedules", []):
        if s["id"] == sched_id:
            for k in ("name", "enabled", "kind", "minutes", "time", "days", "action", "payload", "warn"):
                if k in body:
                    s[k] = body[k]
            servers.save_cfg(sid, cfg)
            return s
    raise KeyError(sched_id)


def delete_schedule(sid, sched_id):
    _, meta, cfg = servers.load(sid)
    cfg["schedules"] = [s for s in cfg.get("schedules", []) if s["id"] != sched_id]
    servers.save_cfg(sid, cfg)


def run_now(sid, sched_id):
    _, meta, cfg = servers.load(sid)
    s = next((x for x in cfg.get("schedules", []) if x["id"] == sched_id), None)
    if not s:
        raise KeyError(sched_id)
    run_action(sid, s)
    st = jload(_sched_state_path(sid), {}) or {}
    st[sched_id] = time.time()
    jsave(_sched_state_path(sid), st)


def schedule_state(sid):
    return jload(_sched_state_path(sid), {}) or {}


# ---------------------------------------------------------------- vòng lặp
# chỉ những dòng chỉ xuất hiện khi server tắt thật (không dùng "All dimensions are saved"
# vì lệnh save-all lúc sao lưu cũng in dòng đó)
CLEAN_MARKS = ("Stopping server", "Stopping the server", "Quit correctly", "Shutting down the proxy",
               "Closing listener", "Thank you and goodbye")


def _clean_exit(d):
    """Server tắt có ghi dòng dừng bình thường ở cuối log thì không phải crash."""
    log = os.path.join(d, "server", "console.log")
    try:
        with open(log, "rb") as f:
            f.seek(max(0, os.path.getsize(log) - 6000))
            tail = f.read().decode("utf-8", "replace")
        tail = tail.split("===== MC Host: bật server")[-1]
        return any(m in tail for m in CLEAN_MARKS)
    except Exception:
        return False


def _tick():
    now = time.time()
    running_now = set()
    for sid in servers.all_ids():
        try:
            d, meta, cfg = servers.load(sid)
            st, running, _ = servers.status(sid)
        except Exception:
            continue
        s = STATS.setdefault(sid, {"hist": collections.deque(maxlen=120)})
        if running:
            running_now.add(sid)
            smp = _proc_sample(st["pid"])
            if smp:
                s["cpu"], s["mem"] = smp
                s["hist"].append((now, round(smp[0], 1), smp[1]))
        else:
            s["cpu"], s["mem"] = 0, 0
        if now - s.get("disk_t", 0) > 90:
            s["disk_t"] = now
            s["disk"] = dir_size(os.path.join(d, "server"))
        # crash: vừa chạy, giờ chết, mà không ai bấm tắt
        if sid in _LAST_RUNNING and not running and sid not in servers.STOPPING and not servers.job_busy(sid) \
                and _clean_exit(d):
            st.update(last_exit="stopped", stopped=now)
            jsave(os.path.join(d, "state.json"), st)
            event(sid, "Server đã tắt (lệnh stop trong game hoặc console).")
            try:
                cloud.mark_stopped(sid)
            except Exception:
                pass
            if cfg.get("backup_on_stop"):
                servers.run_job(sid, "autosave", backups.after_stop)
        elif sid in _LAST_RUNNING and not running and sid not in servers.STOPPING and not servers.job_busy(sid):
            crashes = [c for c in st.get("crashes", []) if now - c < 3600] + [now]
            st.update(last_exit="crash", stopped=now, crashes=crashes)
            jsave(os.path.join(d, "state.json"), st)
            event(sid, "Server bị tắt đột ngột (crash). Xem Console để biết lý do.")
            try:
                cloud.mark_stopped(sid)
            except Exception:
                pass
            if cfg.get("restart_on_crash"):
                recent = [c for c in crashes if now - c < 600]
                if len(recent) <= 3:
                    event(sid, "Đang tự bật lại sau crash...")
                    try:
                        servers.start(sid, "crash")
                    except Exception as e:
                        event(sid, f"Tự bật lại lỗi: {e}")
                else:
                    event(sid, "Crash quá 3 lần trong 10 phút, ngừng tự bật lại.")
        # lịch
        scheds = cfg.get("schedules") or []
        if scheds:
            sst = schedule_state(sid)
            changed = False
            for sc in scheds:
                if _due(sc, now, sst.get(sc["id"])):
                    sst[sc["id"]] = now
                    changed = True
                    run_action(sid, sc)
            if changed:
                jsave(_sched_state_path(sid), sst)
    _LAST_RUNNING.clear()
    _LAST_RUNNING.update(running_now)
    servers.STOPPING.intersection_update(running_now)


def _loop():
    while True:
        try:
            _tick()
        except Exception as e:
            event(None, f"Lỗi vòng theo dõi: {e}")
        time.sleep(3)


def autostart():
    for sid in servers.all_ids():
        try:
            _, meta, cfg = servers.load(sid)
            _, running, _ = servers.status(sid)
            if cfg.get("autostart") and not running:
                servers.start(sid, "autostart")
                event(sid, "Tự bật khi mở app")
        except Exception as e:
            event(sid, f"Tự bật lỗi: {e}")


def begin():
    # đánh dấu các server đang chạy sẵn để không coi là crash lúc mở app
    for sid in servers.all_ids():
        try:
            if servers.status(sid)[1]:
                _LAST_RUNNING.add(sid)
        except Exception:
            pass
    autostart()
    threading.Thread(target=_loop, daemon=True).start()
