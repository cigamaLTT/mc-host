"""Quản lý server: tạo, nhập, cài đặt, bật/tắt, console, người chơi."""
import glob
import hashlib
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
import zipfile

from . import installers, maps, runtime
from .installers import TYPES, tinfo
from .util import JARS as JARS_DIR
from .util import (SCAN_DIRS, SERVERS, UA, UserError, jload, jsave, kill, lan_ip, merge_properties, pid_alive,
                   read_properties, sha1_file, slugify, strip_codes, tcp_in_use, udp_in_use)

LOCK = threading.RLock()
JOBS = {}        # sid -> {"msg", "error", "busy", "kind", "t"}
STOPPING = set()  # server đang được tắt chủ động (để không tính là crash)
PROCS = {}       # pid -> Popen

JAVA_PROPS = {
    "server-port": "25565", "online-mode": "true", "max-players": "8", "pvp": "true", "gamemode": "survival",
    "difficulty": "normal", "enable-command-block": "true", "allow-flight": "true", "spawn-protection": "0",
    "view-distance": "10", "simulation-distance": "8", "white-list": "false", "motd": "",
}
BEDROCK_PROPS = {
    "server-port": "19132", "server-portv6": "19133", "server-name": "", "gamemode": "survival",
    "difficulty": "easy", "max-players": "10", "online-mode": "true", "allow-cheats": "false",
    "allow-list": "false", "view-distance": "16",
}
RP_KEYS = ("resource-pack", "resource-pack-sha1", "resource-pack-hash", "require-resource-pack")


# ---------------------------------------------------------------- lưu trữ
def sdir_of(sid):
    if not re.fullmatch(r"[a-z0-9-]{1,80}", sid or ""):
        raise KeyError(sid)
    d = os.path.join(SERVERS, sid)
    if not os.path.isdir(d):
        raise KeyError(sid)
    return d


def load(sid):
    d = sdir_of(sid)
    meta = jload(os.path.join(d, "meta.json"), {}) or {}
    cfg = jload(os.path.join(d, "config.json"), {}) or {}
    cfg.setdefault("type", "vanilla")
    cfg.setdefault("version", meta.get("detected_version") or "")
    cfg.setdefault("build", None)
    cfg.setdefault("ram_mb", 3072)
    cfg.setdefault("java", "auto")
    cfg.setdefault("aikar", False)
    cfg.setdefault("jvm_args", "")
    cfg.setdefault("autostart", False)
    cfg.setdefault("restart_on_crash", False)
    cfg.setdefault("rp_enabled", False)
    cfg.setdefault("rp_force", True)
    cfg.setdefault("rp_port", 8088)
    cfg.setdefault("props", {})
    cfg.setdefault("schedules", [])
    cfg.setdefault("backup_keep", 5)
    cfg.setdefault("backup_on_stop", False)
    cfg.setdefault("cloud_enabled", False)
    cfg.setdefault("cloud_keep", 3)
    cfg.setdefault("content", {})
    if TYPES.get(cfg["type"], {}).get("proxy"):
        cfg.setdefault("port", TYPES[cfg["type"]]["port"])
    meta.setdefault("source", "map" if meta.get("root") is not None else "blank")
    return d, meta, cfg


def save_meta(sid, meta):
    jsave(os.path.join(sdir_of(sid), "meta.json"), meta)


def save_cfg(sid, cfg):
    jsave(os.path.join(sdir_of(sid), "config.json"), cfg)


def server_path(sid):
    return os.path.join(sdir_of(sid), "server")


def get_port(cfg):
    t = cfg.get("type", "vanilla")
    if TYPES.get(t, {}).get("proxy"):
        return int(cfg.get("port") or TYPES[t]["port"])
    return int(cfg.get("props", {}).get("server-port") or TYPES.get(t, {}).get("port", 25565))


def new_id(name):
    return f"{slugify(name)}-{uuid.uuid4().hex[:6]}"


def _default_props(t, name, online=True):
    if t == "bedrock":
        return dict(BEDROCK_PROPS, **{"server-name": name[:40], "online-mode": "true" if online else "false"})
    if TYPES[t].get("proxy"):
        return {}
    return dict(JAVA_PROPS, motd=name[:59], **{"online-mode": "true" if online else "false"})


def _new_server(name, t, version, build=None, ram=3072, port=None, online=True, source="blank", extra_meta=None):
    tinfo(t)
    sid = new_id(name)
    d = os.path.join(SERVERS, sid)
    os.makedirs(os.path.join(d, "server"))
    os.makedirs(os.path.join(d, "rp"))
    meta = {"id": sid, "name": name, "source": source, "created": time.time(), "imported": time.time()}
    meta.update(extra_meta or {})
    props = _default_props(t, name, online)
    cfg = {"type": t, "version": version, "build": build or None, "ram_mb": int(ram), "props": props}
    if TYPES[t].get("proxy"):
        cfg["port"] = int(port or TYPES[t]["port"])
    elif port:
        props["server-port"] = str(port)
    jsave(os.path.join(d, "meta.json"), meta)
    jsave(os.path.join(d, "config.json"), cfg)
    return sid


# ---------------------------------------------------------------- công việc nền
def job_busy(sid):
    return (JOBS.get(sid) or {}).get("busy")


def run_job(sid, kind, fn, *args):
    with LOCK:
        if job_busy(sid):
            raise UserError("Server đang bận việc khác, đợi chút.")
        JOBS[sid] = {"msg": "Đang chuẩn bị...", "error": None, "busy": True, "kind": kind, "t": time.time()}

    def say(msg):
        JOBS[sid] = {"msg": msg, "error": None, "busy": True, "kind": kind, "t": time.time()}

    def worker():
        try:
            fn(sid, say, *args)
            JOBS.pop(sid, None)
        except KeyError:
            JOBS.pop(sid, None)
        except Exception as e:
            msg = str(e) if isinstance(e, UserError) else f"Lỗi: {e}"
            JOBS[sid] = {"msg": "", "error": msg, "busy": False, "kind": kind, "t": time.time()}

    threading.Thread(target=worker, daemon=True).start()


# ---------------------------------------------------------------- tạo / nhập
def create_blank(name, t, version, build=None, ram=3072, port=None, online=True, install_now=True):
    name = (name or "").strip() or f"{TYPES[t]['label']} {version}"
    sid = _new_server(name[:80], t, version, build, ram, port, online)
    if install_now and t != "custom":
        run_job(sid, "install", _install_job)
    return sid


def import_map(path, orig_name=None, delete_original=False, online=True):
    info = maps.analyze_zip(path)
    orig_name = orig_name or os.path.basename(path)
    name = strip_codes(info["name"]) or os.path.splitext(orig_name)[0]
    extra = {
        "raw_name": info["name"], "detected_version": info["version"], "data_version": info["data_version"],
        "root": info["root"], "zip_name": orig_name, "zip_size": os.path.getsize(path),
        "has_rp": bool(info["rp_member"]), "datapacks": info["datapacks"], "warnings": info["warnings"],
        "world_size": info["world_size"],
    }
    sid = _new_server(name, "vanilla", info["version"] or "", online=online, source="map", extra_meta=extra)
    d = sdir_of(sid)
    shutil.copyfile(path, os.path.join(d, "source.zip"))
    if info["rp_member"]:
        with zipfile.ZipFile(path) as z, z.open(info["rp_member"]) as src, \
                open(os.path.join(d, "rp", "resources.zip"), "wb") as dst:
            shutil.copyfileobj(src, dst)
    _, meta, cfg = load(sid)
    if info["gamemode"]:
        cfg["props"]["gamemode"] = info["gamemode"]
    if info["hardcore"]:
        cfg["props"]["hardcore"] = "true"
    cfg["rp_enabled"] = bool(info["rp_member"])
    save_cfg(sid, cfg)
    if delete_original and _in_scan_dirs(path):
        os.remove(path)
    return sid


def _in_scan_dirs(path):
    rp = os.path.realpath(path)
    return any(rp.startswith(os.path.realpath(d) + os.sep) for d in SCAN_DIRS)


def detect_folder(path):
    """Đoán loại server, bản và cách chạy từ một thư mục server có sẵn."""
    if not os.path.isdir(path):
        raise UserError("Không thấy thư mục.")
    files = os.listdir(path)
    jars = [f for f in files if f.endswith(".jar")]
    props = read_properties(os.path.join(path, "server.properties"))
    t, launch, version = "custom", None, ""

    def jar_like(prefix):
        return sorted(j for j in jars if j.lower().startswith(prefix))

    if "bedrock_server" in files:
        t, launch = "bedrock", {"kind": "bedrock"}
    elif "run.sh" in files and installers._parse_run_sh(path):
        txt = open(os.path.join(path, "run.sh"), encoding="utf-8", errors="replace").read()
        t = "neoforge" if "neoforged" in txt else "forge"
        launch = {"kind": "args", "args": installers._parse_run_sh(path)}
    else:
        for prefix, typ in (("quilt-server-launch", "quilt"), ("fabric-server-launch", "fabric"), ("purpur-", "purpur"),
                            ("folia-", "folia"), ("paper-", "paper"), ("velocity-", "velocity"),
                            ("waterfall-", "waterfall"), ("bungeecord", "bungeecord"), ("spigot-", "spigot")):
            if jar_like(prefix):
                t, launch = typ, {"kind": "jar", "jar": jar_like(prefix)[-1]}
                break
        else:
            for j in jars:
                try:
                    with zipfile.ZipFile(os.path.join(path, j)) as z:
                        if "version.json" in z.namelist():
                            version = json.loads(z.read("version.json")).get("id", "")
                            t, launch = "vanilla", {"kind": "jar", "jar": j}
                            break
                except Exception:
                    pass
            if not launch and jars:
                launch = {"kind": "jar", "jar": sorted(jars)[0]}
    m = re.search(r"-(\d+\.\d+(?:\.\d+)?)", (launch or {}).get("jar", ""))
    if not version and m and t not in ("velocity", "waterfall", "bungeecord"):
        version = m.group(1)
    level = os.path.join(path, props.get("level-name", "world"), "level.dat")
    if not version and os.path.exists(level):
        try:
            with open(level, "rb") as f:
                version = maps.parse_level_dat(f.read()).get("version") or ""
        except Exception:
            pass
    if t in ("bungeecord",):
        version = "latest"
    if launch and launch.get("kind") != "bedrock":
        launch["java"] = runtime.java_major_for(version) if version else None
        launch["java_min"] = TYPES[t].get("java_min")
    return {"type": t, "version": version, "launch": launch, "props": props}


def import_folder(path, name=None, move=False):
    path = os.path.realpath(os.path.expanduser(path))
    if path.startswith(os.path.realpath(SERVERS)):
        raise UserError("Thư mục này đã nằm trong thư viện của app.")
    det = detect_folder(path)
    name = (name or "").strip() or os.path.basename(path.rstrip("/"))
    sid = _new_server(name, det["type"], det["version"], source="folder", extra_meta={"folder": path})
    d = sdir_of(sid)
    dst = os.path.join(d, "server")
    os.rmdir(dst)
    if move:
        shutil.move(path, dst)
    else:
        shutil.copytree(path, dst, symlinks=True)
    _, meta, cfg = load(sid)
    if det["launch"]:
        meta["installed"] = {"type": det["type"], "version": det["version"], "build_req": None, "build": None,
                             "launch": det["launch"], "time": time.time()}
    if det["props"]:
        cfg["props"] = {k: v for k, v in det["props"].items() if k in JAVA_PROPS or k in BEDROCK_PROPS}
    # resource pack mà server cũ đang phát
    sha = det["props"].get("resource-pack-sha1")
    if sha:
        for rpf in glob.glob(os.path.join(dst, "**", "*.zip"), recursive=True):
            if os.path.getsize(rpf) < 300 * 1024 * 1024 and sha1_file(rpf) == sha:
                shutil.copyfile(rpf, os.path.join(d, "rp", "resources.zip"))
                cfg["rp_enabled"] = True
                cfg["rp_force"] = det["props"].get("require-resource-pack") == "true"
                break
    save_meta(sid, meta)
    save_cfg(sid, cfg)
    return sid


# ---------------------------------------------------------------- cài đặt
def needs_install(meta, cfg):
    inst = meta.get("installed") or {}
    if cfg["type"] == "vanilla":
        return False  # vanilla dùng jar chung, kiểm tra lúc bật
    return (inst.get("type"), inst.get("version"), inst.get("build_req")) != (cfg["type"], cfg["version"], cfg.get("build"))


def _install_job(sid, say, force=False):
    _, running, _ = status(sid)
    if running:
        raise UserError("Tắt server trước rồi mới cài lại.")
    _do_install(sid, say)
    say("Cài xong.")


def _do_install(sid, say):
    d, meta, cfg = load(sid)
    t, ver = cfg["type"], (cfg.get("version") or "").strip()
    if not ver and t not in ("bungeecord", "bedrock", "custom"):
        raise UserError("Chưa chọn phiên bản Minecraft.")
    launch, real_build = installers.install(sid, os.path.join(d, "server"), t, ver, cfg.get("build"), say)
    meta["installed"] = {"type": t, "version": ver, "build_req": cfg.get("build"), "build": real_build,
                         "launch": launch, "time": time.time()}
    save_meta(sid, meta)
    return meta


# ---------------------------------------------------------------- trạng thái
def status(sid):
    d = sdir_of(sid)
    st = jload(os.path.join(d, "state.json"), {}) or {}
    running = pid_alive(st.get("pid"), st.get("needle"))
    rp_running = pid_alive(st.get("rp_pid"), "http.server")
    if not running and rp_running:
        kill(st.get("rp_pid"))
        rp_running = False
    return st, running, rp_running


def _patch_proxy_port(sdir, t, port):
    if t == "velocity":
        p = os.path.join(sdir, "velocity.toml")
        if os.path.exists(p):
            txt = open(p, encoding="utf-8").read()
            txt = re.sub(r'(?m)^(\s*bind\s*=\s*")([^"]*?):\d+(")', rf"\g<1>\g<2>:{port}\g<3>", txt)
            open(p, "w", encoding="utf-8").write(txt)
    elif t in ("bungeecord", "waterfall"):
        p = os.path.join(sdir, "config.yml")
        if not os.path.exists(p):
            # lần bật đầu: tạo config tối thiểu, BungeeCord tự điền phần còn lại
            with open(p, "w", encoding="utf-8") as f:
                f.write(f"listeners:\n- host: 0.0.0.0:{port}\n  query_port: {port}\n")
        else:
            txt = open(p, encoding="utf-8").read()
            txt = re.sub(r"(?m)^(\s*host:\s*)([0-9.]+):\d+", rf"\g<1>\g<2>:{port}", txt)
            open(p, "w", encoding="utf-8").write(txt)


def start(sid, reason="user"):
    run_job(sid, "start", _start_job, reason)


def _start_job(sid, say, reason="user"):
    d, meta, cfg = load(sid)
    t = cfg["type"]
    ti = tinfo(t)
    _, running, _ = status(sid)
    if running:
        raise UserError("Server đang chạy rồi.")
    if t not in ("bungeecord", "bedrock", "custom") and not (cfg.get("version") or "").strip():
        raise UserError("Chưa chọn phiên bản Minecraft. Chọn trong tab Cấu hình rồi bật lại.")
    port = get_port(cfg)
    if tcp_in_use(port) or (ti.get("udp") and udp_in_use(port)):
        raise UserError(f"Cổng {port} đang bị chương trình khác dùng (server khác đang chạy?). Đổi cổng trong Cấu hình.")
    sdir = os.path.join(d, "server")
    os.makedirs(sdir, exist_ok=True)
    java_family = t != "bedrock"
    rp_file = os.path.join(d, "rp", "resources.zip")
    use_rp = java_family and not ti.get("proxy") and cfg.get("rp_enabled") and os.path.exists(rp_file)
    if use_rp and tcp_in_use(cfg.get("rp_port", 8088)):
        raise UserError(f"Cổng resource pack {cfg.get('rp_port')} đang bị dùng. Đổi cổng resource pack trong Cấu hình.")

    if t == "vanilla" or needs_install(meta, cfg) or not (meta.get("installed") or {}).get("launch"):
        say("Đang chuẩn bị file server...")
        meta = _do_install(sid, say)

    if meta.get("source") == "map" and not os.path.isdir(os.path.join(sdir, "world")):
        say("Đang giải nén world...")
        maps.extract_world(os.path.join(d, "source.zip"), meta["root"], os.path.join(sdir, "world"))

    ip = lan_ip()
    if java_family and not ti.get("proxy"):
        with open(os.path.join(sdir, "eula.txt"), "w") as f:
            f.write("# Đồng ý EULA của Minecraft: https://aka.ms/MinecraftEULA\neula=true\n")
        over = {k: str(v) for k, v in cfg.get("props", {}).items() if k not in RP_KEYS}
        if meta.get("source") == "map":
            over["level-name"] = "world"
        remove = ()
        if use_rp:
            sha = sha1_file(rp_file)
            over.update({"resource-pack": f"http\\://{ip}\\:{cfg.get('rp_port', 8088)}/resources.zip",
                         "resource-pack-sha1": sha, "resource-pack-hash": sha,
                         "require-resource-pack": "true" if cfg.get("rp_force") else "false"})
        elif meta.get("source") in ("map", "folder"):
            remove = RP_KEYS
        merge_properties(os.path.join(sdir, "server.properties"), over, remove)
    elif t == "bedrock":
        over = {k: str(v) for k, v in cfg.get("props", {}).items()}
        merge_properties(os.path.join(sdir, "server.properties"), over)
    else:
        _patch_proxy_port(sdir, t, port)

    rp_pid = None
    if use_rp:
        say("Đang bật web phát resource pack...")
        rp = subprocess.Popen([sys.executable, "-I", "-m", "http.server", str(cfg.get("rp_port", 8088)), "--bind", "0.0.0.0",
                               "--directory", os.path.join(d, "rp")], cwd=os.path.join(d, "rp"),
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              start_new_session=True)
        PROCS[rp.pid] = rp
        rp_pid = rp.pid

    say("Đang khởi động server...")
    cmd, env, needle, java_label = installers.command(sid, sdir, t, meta["installed"]["launch"], cfg)
    if t == "velocity":
        cmd += ["--port", str(port)]
    fifo = os.path.join(sdir, "console.fifo")
    if not os.path.exists(fifo):
        os.mkfifo(fifo)
    start_off = os.path.getsize(os.path.join(sdir, "console.log")) if os.path.exists(os.path.join(sdir, "console.log")) else 0
    fd = os.open(fifo, os.O_RDWR)  # server tự giữ đầu ghi nên không bao giờ nhận EOF
    log = open(os.path.join(sdir, "console.log"), "ab")
    log.write(f"\n===== MC Host: bật server {TYPES[t]['label']} {cfg.get('version')} lúc {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n".encode())
    log.flush()
    p = subprocess.Popen(cmd, cwd=sdir, stdin=fd, stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
                         env=dict(os.environ, **env))
    os.close(fd)
    log.close()
    PROCS[p.pid] = p
    STOPPING.discard(sid)
    old_st = jload(os.path.join(d, "state.json"), {}) or {}
    jsave(os.path.join(d, "state.json"), {
        "pid": p.pid, "needle": needle, "rp_pid": rp_pid, "started": time.time(), "version": cfg.get("version"),
        "type": t, "java": java_label, "port": port, "reason": reason, "ip": ip if use_rp else None,
        "cloud_last": old_st.get("cloud_last"),  # bật lại = bỏ qua lời hỏi đồng bộ lần tắt trước
    })
    if not TYPES[t].get("proxy") and t != "bedrock":
        from . import gamerules
        gamerules.apply_after_start(sid, start_off)
    time.sleep(1.5)
    if not pid_alive(p.pid, needle):
        raise UserError("Server tắt ngay sau khi bật. Xem tab Console để biết lỗi.")


def stop(sid, kill_now=False, cloud=None):
    run_job(sid, "stop", _stop_job, kill_now, cloud)


def _stop_job(sid, say, kill_now=False, cloud=None):
    """cloud: True = đồng bộ Drive sau khi tắt, False = không, None = chưa chọn (hỏi sau)."""
    d, meta, cfg = load(sid)
    st, running, _ = status(sid)
    clean_stop = running and not kill_now
    STOPPING.add(sid)
    if running:
        if kill_now:
            say("Đang buộc tắt server...")
            kill(st["pid"], 9)
        else:
            say("Đang tắt server (lưu world)...")
            try:
                send_command(sid, tinfo(cfg["type"]).get("stop", "stop"))
            except Exception:
                pass
            for _ in range(120):
                if not pid_alive(st["pid"], st.get("needle")):
                    break
                time.sleep(1)
            if pid_alive(st["pid"], st.get("needle")):
                clean_stop = False
                say("Server không tự tắt, đang buộc tắt...")
                kill(st["pid"])
                time.sleep(10)
                if pid_alive(st["pid"], st.get("needle")):
                    kill(st["pid"], 9)
    if st.get("rp_pid") and pid_alive(st["rp_pid"], "http.server"):
        kill(st["rp_pid"])
    st["stopped"] = time.time()
    st["last_exit"] = "user"
    jsave(os.path.join(d, "state.json"), st)
    if clean_stop:
        from . import backups
        backups.after_stop(sid, say)
    if cfg.get("cloud_enabled") and running:
        from . import cloud as cloud_mod
        if cloud is True:
            cloud_mod.sync(sid, say)
        elif cloud is None:
            cloud_mod.mark_stopped(sid)
        else:
            cloud_mod.set_pending(sid, False)


def restart(sid):
    def job(sid, say):
        _stop_job(sid, say)
        time.sleep(1)
        _start_job(sid, say, "restart")
    run_job(sid, "restart", job)


def send_command(sid, cmd):
    d = sdir_of(sid)
    _, running, _ = status(sid)
    if not running:
        raise UserError("Server đang tắt.")
    cmd = cmd.strip()
    if cmd.startswith("/"):
        cmd = cmd[1:]
    if not cmd:
        return
    fd = os.open(os.path.join(d, "server", "console.fifo"), os.O_WRONLY | os.O_NONBLOCK)
    try:
        os.write(fd, (cmd + "\n").encode("utf-8"))
    finally:
        os.close(fd)


def read_log(sid, offset):
    path = os.path.join(sdir_of(sid), "server", "console.log")
    if not os.path.exists(path):
        return {"text": "", "offset": 0}
    size = os.path.getsize(path)
    if offset < 0 or offset > size:
        offset = max(0, size - 65536)
    with open(path, "rb") as f:
        f.seek(offset)
        data = f.read(min(size - offset, 1 << 20))
    return {"text": data.decode("utf-8", "replace"), "offset": offset + len(data)}


def log_offset(sid):
    path = os.path.join(sdir_of(sid), "server", "console.log")
    return os.path.getsize(path) if os.path.exists(path) else 0


def wait_log(sid, offset, pattern, timeout=30):
    """Đợi một dòng log khớp pattern xuất hiện sau offset."""
    end = time.time() + timeout
    while time.time() < end:
        txt = read_log(sid, offset)["text"]
        if re.search(pattern, txt):
            return True
        time.sleep(0.5)
    return False


# ---------------------------------------------------------------- ping
def _vi(n):
    out = b""
    while True:
        b = n & 0x7F
        n >>= 7
        out += bytes([b | (0x80 if n else 0)])
        if not n:
            return out


def ping_java(port):
    def rvi(s):
        n = sh = 0
        while True:
            b = s.recv(1)
            if not b:
                raise ValueError
            n |= (b[0] & 0x7F) << sh
            sh += 7
            if not b[0] & 0x80:
                return n
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=1.5) as s:
            s.settimeout(1.5)
            host = b"127.0.0.1"
            h = b"\x00" + _vi(47) + _vi(len(host)) + host + struct.pack(">H", int(port)) + _vi(1)
            s.sendall(_vi(len(h)) + h + b"\x01\x00")
            length = rvi(s)
            data = b""
            while len(data) < length:
                chunk = s.recv(length - len(data))
                if not chunk:
                    break
                data += chunk
            i = 1
            ln = sh = 0
            while True:
                b = data[i]
                i += 1
                ln |= (b & 0x7F) << sh
                sh += 7
                if not b & 0x80:
                    break
            j = json.loads(data[i:i + ln])
            pl = j.get("players", {})
            return {"online": pl.get("online", 0), "max": pl.get("max", 0),
                    "names": [p.get("name") for p in pl.get("sample", []) or []],
                    "version": (j.get("version") or {}).get("name")}
    except Exception:
        return None


def ping_bedrock(port):
    magic = bytes.fromhex("00ffff00fefefefefdfdfdfd12345678")
    pkt = b"\x01" + struct.pack(">q", int(time.time() * 1000)) + magic + struct.pack(">q", 2)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(1.5)
    try:
        s.sendto(pkt, ("127.0.0.1", int(port)))
        data, _ = s.recvfrom(2048)
        if not data or data[0] != 0x1C:
            return None
        txt = data[35:].decode("utf-8", "replace")
        f = txt.split(";")
        return {"online": int(f[4]), "max": int(f[5]), "names": [], "version": f[3]}
    except Exception:
        return None
    finally:
        s.close()


def bedrock_online(sid):
    """Bedrock mới không còn ping RakNet: đếm người theo log connected/disconnected."""
    path = os.path.join(sdir_of(sid), "server", "console.log")
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - 400_000))
            txt = f.read().decode("utf-8", "replace")
    except OSError:
        return []
    txt = txt.split("===== MC Host: bật server")[-1]
    online = []
    for m in re.finditer(r"Player (connected|disconnected|Spawned): ([^,\n]+)", txt):
        kind, name = m.group(1), m.group(2).strip()
        if kind == "disconnected":
            online = [n for n in online if n != name]
        elif name not in online:
            online.append(name)
    return online


def ping(cfg, sid=None):
    port = get_port(cfg)
    if cfg.get("type") != "bedrock":
        return ping_java(port)
    r = ping_bedrock(port)
    if r:
        return r
    if sid and tcp_in_use(port):
        names = bedrock_online(sid)
        mx = int(cfg.get("props", {}).get("max-players") or 10)
        return {"online": len(names), "max": mx, "names": names, "version": None}
    return None


# ---------------------------------------------------------------- người chơi
def _offline_uuid(name):
    h = bytearray(hashlib.md5(("OfflinePlayer:" + name).encode()).digest())
    h[6] = (h[6] & 0x0F) | 0x30
    h[8] = (h[8] & 0x3F) | 0x80
    return str(uuid.UUID(bytes=bytes(h)))


def _online_uuid(name):
    try:
        req = urllib.request.Request(f"https://api.mojang.com/users/profiles/minecraft/{name}", headers=UA)
        with urllib.request.urlopen(req, timeout=10) as r:
            raw = json.load(r)["id"]
        return str(uuid.UUID(raw))
    except Exception:
        raise UserError(f"Không tìm thấy tài khoản chính hãng tên '{name}'.")


def players(sid):
    d, meta, cfg = load(sid)
    sdir = os.path.join(d, "server")
    _, running, _ = status(sid)
    live = ping(cfg, sid) if running else None
    t = cfg["type"]
    out = {"running": running, "online": (live or {}).get("names", []), "count": (live or {}).get("online", 0),
           "max": (live or {}).get("max", 0), "bedrock": t == "bedrock", "proxy": bool(TYPES[t].get("proxy"))}
    if t == "bedrock":
        out["allowlist"] = jload(os.path.join(sdir, "allowlist.json"), []) or []
        out["ops"] = [p for p in (jload(os.path.join(sdir, "permissions.json"), []) or []) if p.get("permission") == "operator"]
        out["banned"] = []
    else:
        out["ops"] = jload(os.path.join(sdir, "ops.json"), []) or []
        out["whitelist"] = jload(os.path.join(sdir, "whitelist.json"), []) or []
        out["banned"] = jload(os.path.join(sdir, "banned-players.json"), []) or []
        out["banned_ips"] = jload(os.path.join(sdir, "banned-ips.json"), []) or []
        props = read_properties(os.path.join(sdir, "server.properties"))
        out["whitelist_on"] = props.get("white-list") == "true"
    return out


PLAYER_ACTIONS = {
    "op": "op {n}", "deop": "deop {n}", "kick": "kick {n}", "ban": "ban {n}", "pardon": "pardon {n}",
    "whitelist_add": "whitelist add {n}", "whitelist_remove": "whitelist remove {n}",
    "ban_ip": "ban-ip {n}", "pardon_ip": "pardon-ip {n}",
}
BEDROCK_ACTIONS = {"op": "op {n}", "deop": "deop {n}", "kick": "kick {n}",
                   "whitelist_add": "allowlist add {n}", "whitelist_remove": "allowlist remove {n}"}


def player_action(sid, action, name):
    name = (name or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_ .:\-]{1,40}", name):
        raise UserError("Tên người chơi không hợp lệ.")
    d, meta, cfg = load(sid)
    table = BEDROCK_ACTIONS if cfg["type"] == "bedrock" else PLAYER_ACTIONS
    if action not in table:
        raise UserError("Thao tác không hỗ trợ cho loại server này.")
    _, running, _ = status(sid)
    if running:
        send_command(sid, table[action].format(n=name))
        return "sent"
    if cfg["type"] == "bedrock" or TYPES[cfg["type"]].get("proxy"):
        raise UserError("Server đang tắt. Bật server rồi thao tác.")
    # server tắt: sửa thẳng file json như các panel thuê
    sdir = os.path.join(d, "server")
    online = (cfg.get("props", {}).get("online-mode", "true") == "true")
    files = {"op": "ops.json", "deop": "ops.json", "whitelist_add": "whitelist.json", "whitelist_remove": "whitelist.json",
             "ban": "banned-players.json", "pardon": "banned-players.json"}
    if action not in files:
        raise UserError("Server đang tắt. Bật server rồi thao tác.")
    path = os.path.join(sdir, files[action])
    lst = jload(path, []) or []
    if action in ("deop", "whitelist_remove", "pardon"):
        lst = [p for p in lst if p.get("name", "").lower() != name.lower()]
    else:
        lst = [p for p in lst if p.get("name", "").lower() != name.lower()]
        u = _online_uuid(name) if online else _offline_uuid(name)
        entry = {"uuid": u, "name": name}
        if action == "op":
            entry.update(level=4, bypassesPlayerLimit=False)
        if action == "ban":
            entry.update(created=time.strftime("%Y-%m-%d %H:%M:%S +0000", time.gmtime()), source="MC Host",
                         expires="forever", reason="Bị cấm bởi admin")
        lst.append(entry)
    jsave(path, lst)
    return "saved"


# ---------------------------------------------------------------- tóm tắt cho giao diện
def summary(sid, light=False):
    d, meta, cfg = load(sid)
    st, running, rp_running = status(sid)
    job = JOBS.get(sid)
    state = "running" if running else "stopped"
    if job and job.get("busy"):
        state = "busy"
    t = cfg["type"]
    return {
        "id": sid, "name": meta.get("name"), "meta": meta, "config": cfg, "status": state, "job": job,
        "type": t, "type_label": TYPES.get(t, {}).get("label", t), "version": cfg.get("version"),
        "port": get_port(cfg), "udp": bool(TYPES.get(t, {}).get("udp")), "proxy": bool(TYPES.get(t, {}).get("proxy")),
        "rp_running": rp_running, "rp_file": os.path.exists(os.path.join(d, "rp", "resources.zip")),
        "players": ping(cfg, sid) if running and not light else None,
        "started": st.get("started") if running else None, "java": st.get("java") if running else None,
        "last_exit": None if running else st.get("last_exit"), "crashes": st.get("crashes", []),
        "needs_install": needs_install(meta, cfg) and not running,
        "installed": meta.get("installed"),
        "world_exists": os.path.isdir(os.path.join(d, "server", "world")),
        "ip_changed": _rp_ip_changed(d, st, running),
        "has_icon": os.path.exists(os.path.join(d, "server", "server-icon.png")),
        "meta_source": meta.get("source"),
        "cloud": {"enabled": bool(cfg.get("cloud_enabled")), "pending": bool(st.get("cloud_pending")) and not running,
                  "last": st.get("cloud_last")},
    }


def _rp_ip_changed(d, st, running):
    """IP máy đổi sau khi bật server thì link resource pack trong server.properties đã cũ."""
    if not running:
        return None
    old = st.get("ip")
    if not old and st.get("rp_pid"):  # server bật bằng bản app cũ: đọc link pack từ server.properties
        m = re.search(r"//([0-9.]+)(?:\\)?:", read_properties(os.path.join(d, "server", "server.properties")).get("resource-pack", ""))
        old = m.group(1) if m else None
    now = lan_ip()
    return {"old": old, "now": now} if old and old != now else None


def all_ids():
    out = []
    for sid in os.listdir(SERVERS):
        if os.path.isfile(os.path.join(SERVERS, sid, "meta.json")):
            out.append(sid)
    return out


def update_config(sid, body):
    d, meta, cfg = load(sid)
    _, running, _ = status(sid)
    if "name" in body and str(body["name"]).strip():
        meta["name"] = str(body["name"]).strip()[:80]
        save_meta(sid, meta)
    for k in ("type", "version", "build"):
        if k in body:
            v = body[k]
            v = str(v).strip() if v not in (None, "") else None
            if k == "type":
                tinfo(v)
            if v != cfg.get(k) and running:
                raise UserError("Tắt server trước khi đổi loại/phiên bản.")
            cfg[k] = v if k != "version" else (v or "")
    if "ram_mb" in body:
        cfg["ram_mb"] = max(512, min(int(body["ram_mb"]), 65536))
    for k in ("aikar", "autostart", "restart_on_crash", "backup_on_stop", "rp_enabled", "rp_force", "cloud_enabled"):
        if k in body:
            cfg[k] = bool(body[k])
    if "cloud_enabled" in body and not cfg["cloud_enabled"]:
        from . import cloud
        cloud.set_pending(sid, False)
    for k in ("java", "jvm_args"):
        if k in body:
            cfg[k] = str(body[k] or "").strip() or ("auto" if k == "java" else "")
    for k in ("rp_port", "port", "backup_keep", "cloud_keep"):
        if k in body and body[k] not in (None, ""):
            cfg[k] = int(body[k])
    if "props" in body and isinstance(body["props"], dict):
        cfg["props"] = {str(k).strip(): str(v) for k, v in body["props"].items()
                        if str(k).strip() and str(k).strip() not in RP_KEYS}
    if TYPES[cfg["type"]].get("proxy"):
        cfg.setdefault("port", TYPES[cfg["type"]]["port"])
    save_cfg(sid, cfg)
    return cfg


def reset_world(sid):
    d, meta, cfg = load(sid)
    _, running, _ = status(sid)
    if running:
        raise UserError("Tắt server trước rồi mới reset world.")
    sdir = os.path.join(d, "server")
    level = read_properties(os.path.join(sdir, "server.properties")).get("level-name", "world")
    for w in (level, f"{level}_nether", f"{level}_the_end"):
        p = os.path.join(sdir, w)
        if os.path.isdir(p) and os.path.realpath(p).startswith(os.path.realpath(sdir) + os.sep):
            shutil.rmtree(p)
    if cfg["type"] == "bedrock":
        shutil.rmtree(os.path.join(sdir, "worlds"), ignore_errors=True)


def candidates():
    """Map .zip và modpack .mrpack trong thư mục tải về."""
    imported = set()
    for sid in all_ids():
        meta = jload(os.path.join(SERVERS, sid, "meta.json"), {}) or {}
        imported.add((meta.get("zip_name"), meta.get("zip_size")))
    out = []
    for base in SCAN_DIRS:
        if not os.path.isdir(base):
            continue
        for fn in os.listdir(base):
            p = os.path.join(base, fn)
            low = fn.lower()
            if not os.path.isfile(p) or not (low.endswith(".zip") or low.endswith(".mrpack")):
                continue
            kind = None
            try:
                with zipfile.ZipFile(p) as z:
                    names = z.namelist()
                    if "modrinth.index.json" in names:
                        kind = "modpack"
                    elif any(n.rsplit("/", 1)[-1] == "level.dat" for n in names):
                        kind = "map"
            except Exception:
                continue
            if not kind:
                continue
            size = os.path.getsize(p)
            out.append({"path": p, "name": fn, "size": size, "mtime": os.path.getmtime(p), "kind": kind,
                        "imported": (fn, size) in imported})
    out.sort(key=lambda c: c["mtime"], reverse=True)
    return out


# ---------------------------------------------------------------- tinh chỉnh thêm
def duplicate(sid, name=None):
    """Nhân bản server (world, cấu hình, plugin/mod), không kèm sao lưu và lịch sử chạy."""
    d, meta, cfg = load(sid)
    _, running, _ = status(sid)
    if running:
        send_command(sid, "save-all flush")
        time.sleep(3)
    name = (name or "").strip() or f"{meta.get('name')} (bản sao)"
    nid = new_id(name)
    nd = os.path.join(SERVERS, nid)
    shutil.copytree(d, nd, symlinks=True,
                    ignore=shutil.ignore_patterns("state.json", "schedule_state.json", "console.fifo", "console.log", "session.lock"))
    meta2 = dict(meta, id=nid, name=name[:80], created=time.time(), imported=time.time(), copied_from=sid)
    cfg2 = dict(cfg)
    # đổi sang cổng còn trống để chạy song song được
    used = set()
    for other in all_ids():
        try:
            used.add(get_port(load(other)[2]))
        except Exception:
            pass
    port = get_port(cfg)
    while port in used:
        port += 1
    if TYPES[cfg["type"]].get("proxy"):
        cfg2["port"] = port
    else:
        cfg2["props"] = dict(cfg.get("props", {}), **{"server-port": str(port)})
    cfg2["autostart"] = False
    jsave(os.path.join(nd, "meta.json"), meta2)
    jsave(os.path.join(nd, "config.json"), cfg2)
    return nid


def properties(sid):
    from .schema import props_schema
    d, meta, cfg = load(sid)
    path = os.path.join(d, "server", "server.properties")
    file_vals = read_properties(path)
    vals = dict(file_vals)
    vals.update({k: str(v) for k, v in cfg.get("props", {}).items()})
    schema = props_schema(cfg["type"])
    known = {s["key"] for s in schema}
    managed = set(RP_KEYS)
    if meta.get("source") == "map":
        managed.add("level-name")
    extra = sorted(k for k in vals if k not in known and k not in managed and not k.startswith(("management-server", "resource-pack")))
    return {"schema": schema, "values": vals, "extra": extra, "file_exists": os.path.exists(path),
            "managed": sorted(managed), "proxy": bool(TYPES[cfg["type"]].get("proxy"))}


def save_properties(sid, values):
    d, meta, cfg = load(sid)
    if TYPES[cfg["type"]].get("proxy"):
        raise UserError("Proxy không dùng server.properties.")
    clean = {str(k).strip(): str(v) for k, v in values.items() if str(k).strip() and str(k).strip() not in RP_KEYS
             and "\n" not in str(v) and "=" not in str(k)}
    cfg["props"] = clean
    save_cfg(sid, cfg)
    sdir = os.path.join(d, "server")
    if os.path.exists(os.path.join(sdir, "server.properties")):
        merge_properties(os.path.join(sdir, "server.properties"), {k: v.replace(":", "\\:") if k == "resource-pack" else v
                                                                    for k, v in clean.items()})
    _, running, _ = status(sid)
    return {"running": running}


def save_icon(sid, data):
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise UserError("Icon phải là ảnh PNG.")
    w, h = struct.unpack(">II", data[16:24])
    if (w, h) != (64, 64):
        raise UserError(f"Icon phải đúng 64×64 (ảnh này {w}×{h}).")
    sdir = os.path.join(sdir_of(sid), "server")
    os.makedirs(sdir, exist_ok=True)
    with open(os.path.join(sdir, "server-icon.png"), "wb") as f:
        f.write(data)


def icon_path(sid):
    p = os.path.join(sdir_of(sid), "server", "server-icon.png")
    return p if os.path.exists(p) else None


def startup_preview(sid):
    d, meta, cfg = load(sid)
    inst = meta.get("installed") or {}
    launch = inst.get("launch")
    if not launch:
        if cfg["type"] == "vanilla" and cfg.get("version"):
            launch = {"kind": "jar", "jar": os.path.join(JARS_DIR, f"{cfg['version']}.jar"),
                      "java": runtime.java_major_for(cfg["version"])}
        else:
            return {"cmd": None, "note": "Server chưa cài. Bật lần đầu hoặc bấm Cài lại để xem lệnh."}
    try:
        cmd, env, _, java_label = installers.command(sid, os.path.join(d, "server"), cfg["type"], launch, cfg)
    except UserError as e:
        return {"cmd": None, "note": str(e)}
    if cfg["type"] == "velocity":
        cmd += ["--port", str(get_port(cfg))]
    return {"cmd": cmd, "java": java_label, "env": env}


def update_check(sid):
    """Có build mới hơn bản đã cài không (chỉ khi để 'mới nhất')."""
    d, meta, cfg = load(sid)
    t = cfg["type"]
    inst = meta.get("installed") or {}
    if not TYPES[t].get("builds") or cfg.get("build") or not inst.get("build"):
        return {"available": False}
    try:
        bl = installers.builds(t, cfg.get("version"))
    except Exception:
        return {"available": False}
    if not bl:
        return {"available": False}
    latest = bl[0]["id"]
    return {"available": str(latest) != str(inst.get("build")), "current": inst.get("build"), "latest": latest}
