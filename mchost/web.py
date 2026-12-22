"""HTTP server: giao diện web + API. Có đăng nhập bằng mật khẩu khi mở cho LAN."""
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import threading
import time
import uuid
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlparse

from . import backups, cleanup, cloud, files, gamerules, installers, modrinth, monitor, runtime, servers, world
from .util import DATA, STATIC, UPLOADS, UserError, jload, jsave, lan_ip

SETTINGS = os.path.join(DATA, "settings.json")
LOCAL_TOKEN_FILE = os.path.join(DATA, "local.token")


def local_token():
    """Token cho script mc-host.sh trên chính máy này (file chỉ chủ máy đọc được)."""
    if not os.path.exists(LOCAL_TOKEN_FILE):
        fd = os.open(LOCAL_TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_urlsafe(32))
    with open(LOCAL_TOKEN_FILE) as f:
        return f.read().strip()
SESSIONS = {}  # token -> hết hạn
COOKIE = "mchost_session"


def settings():
    s = jload(SETTINGS, {}) or {}
    s.setdefault("bind", "127.0.0.1")
    s.setdefault("port", 8765)
    return s


def _hash(pw, salt):
    return hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 200_000).hex()


def password_set():
    return bool(settings().get("password"))


def check_password(pw):
    p = settings().get("password")
    return bool(p) and hmac.compare_digest(_hash(pw or "", p["salt"]), p["hash"])


def set_password(pw):
    s = settings()
    if pw:
        salt = secrets.token_hex(16)
        s["password"] = {"salt": salt, "hash": _hash(pw, salt)}
    else:
        s.pop("password", None)
    jsave(SETTINGS, s)


class Handler(BaseHTTPRequestHandler):
    server_version = "MCHost/2.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    # ------------------------------------------------ trả lời
    def _send(self, code, body, ctype, extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200, extra=None):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8", extra)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def _raw_to_file(self, suffix):
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0:
            raise UserError("File rỗng.")
        path = os.path.join(UPLOADS, uuid.uuid4().hex + suffix)
        with open(path, "wb") as f:
            left = n
            while left > 0:
                chunk = self.rfile.read(min(left, 1 << 20))
                if not chunk:
                    break
                f.write(chunk)
                left -= len(chunk)
        return path

    def _stream_file(self, path, name):
        size = os.path.getsize(path)
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(size))
        self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(name)}")
        self.end_headers()
        with open(path, "rb") as f:
            while True:
                chunk = f.read(1 << 20)
                if not chunk:
                    break
                self.wfile.write(chunk)

    # ------------------------------------------------ đăng nhập
    def _token(self):
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == COOKIE:
                return v
        return None

    def _authed(self):
        if not password_set():
            return True
        lt = self.headers.get("X-MCHost-Token")
        if lt and hmac.compare_digest(lt, local_token()):
            return True
        tok = self._token()
        exp = SESSIONS.get(tok or "")
        return bool(exp and exp > time.time())

    # ------------------------------------------------ định tuyến
    def _route(self, method):
        u = urlparse(self.path)
        p, q = u.path, parse_qs(u.query)
        qs = lambda k, d="": q.get(k, [d])[0]

        if method == "GET" and p in ("/", "/index.html"):
            with open(os.path.join(STATIC, "index.html"), "rb") as f:
                return self._send(200, f.read(), "text/html; charset=utf-8")
        if method == "GET" and p.startswith("/static/"):
            name = os.path.basename(p)
            fp = os.path.join(STATIC, name)
            if os.path.isfile(fp):
                ctype = {"js": "text/javascript", "css": "text/css", "svg": "image/svg+xml"}.get(name.rsplit(".", 1)[-1], "application/octet-stream")
                with open(fp, "rb") as f:
                    return self._send(200, f.read(), ctype + "; charset=utf-8")
            return self._json({"error": "Không tìm thấy"}, 404)
        if not p.startswith("/api/"):
            return self._json({"error": "Không tìm thấy"}, 404)

        if method == "POST" and self.headers.get("X-MCHost") != "1":
            return self._json({"error": "Thiếu header bảo vệ."}, 403)
        if p == "/api/auth":
            return self._json({"required": password_set(), "ok": self._authed()})
        if p == "/api/auth/login" and method == "POST":
            if check_password(self._body().get("password")):
                tok = secrets.token_urlsafe(32)
                SESSIONS[tok] = time.time() + 7 * 86400
                return self._json({"ok": True}, extra={"Set-Cookie": f"{COOKIE}={tok}; HttpOnly; SameSite=Strict; Path=/; Max-Age=604800"})
            time.sleep(1)
            return self._json({"error": "Sai mật khẩu."}, 401)
        if p == "/api/auth/logout" and method == "POST":
            SESSIONS.pop(self._token() or "", None)
            return self._json({"ok": True}, extra={"Set-Cookie": f"{COOKIE}=; Max-Age=0; Path=/"})
        if not self._authed():
            return self._json({"error": "Cần đăng nhập."}, 401)

        if method == "GET":
            return self._get(p, qs)
        return self._post(p, qs)

    def _get(self, p, qs):
        if p == "/api/state":
            out = []
            for sid in servers.all_ids():
                try:
                    s = servers.summary(sid)
                    s["stats"] = {"cpu": monitor.stats(sid)["cpu"], "mem": monitor.stats(sid)["mem"]}
                    s.pop("meta", None)
                    out.append(s)
                except Exception:
                    continue
            out.sort(key=lambda s: (s["status"] != "running", -(servers.load(s["id"])[1].get("imported") or 0)))
            return self._json({"lan_ip": lan_ip(), "host": monitor.host_stats(), "servers": out,
                               "auth": password_set()})
        if p == "/api/types":
            return self._json(installers.TYPES)
        if p == "/api/versions":
            return self._json(installers.versions(qs("type", "vanilla"), qs("snapshots") == "1"))
        if p == "/api/builds":
            return self._json(installers.builds(qs("type"), qs("version")))
        if p == "/api/java":
            return self._json(runtime.java_runtimes(refresh=qs("refresh") == "1"))
        if p == "/api/candidates":
            return self._json(servers.candidates())
        if p == "/api/cleanup":
            return self._json(cleanup.cleanup_plan())
        if p == "/api/events":
            return self._json(monitor.events())
        if p == "/api/settings":
            s = settings()
            return self._json({"lan": s["bind"] != "127.0.0.1", "port": s["port"], "password": password_set(),
                               "lan_ip": lan_ip(), "cloud_remote": cloud.remote_base()})
        if p == "/api/modpacks/search":
            return self._json(modrinth.search_modpacks(qs("q"), qs("offset", "0")))
        m = re.fullmatch(r"/api/modpacks/([A-Za-z0-9]+)/versions", p)
        if m:
            return self._json(modrinth.modpack_versions(m.group(1)))
        if p == "/api/detect/folder":
            return self._json(servers.detect_folder(os.path.expanduser(qs("path"))))

        m = re.fullmatch(r"/api/servers/([a-z0-9-]+)(?:/(.*))?", p)
        if not m:
            return self._json({"error": "Không tìm thấy"}, 404)
        sid, sub = m.group(1), m.group(2) or ""
        servers.sdir_of(sid)
        if sub == "":
            s = servers.summary(sid)
            s["stats"] = monitor.stats(sid)
            s["schedule_state"] = monitor.schedule_state(sid)
            s["events"] = monitor.events(sid)
            s["backups_count"] = len(backups.list_backups(sid))
            s["cloud_info"] = cloud.info(sid)
            return self._json(s)
        if sub == "log":
            return self._json(servers.read_log(sid, int(qs("offset", "-1"))))
        if sub == "stats":
            return self._json(monitor.stats(sid))
        if sub == "players":
            return self._json(servers.players(sid))
        if sub == "files":
            return self._json(files.listdir(sid, qs("path")))
        if sub == "file":
            return self._json({"path": qs("path"), "content": files.read(sid, qs("path"))})
        if sub == "download":
            fp = files.file_path(sid, qs("path"))
            return self._stream_file(fp, os.path.basename(fp))
        if sub == "content":
            return self._json(modrinth.installed(sid))
        if sub == "content/search":
            return self._json(modrinth.search(sid, qs("q"), qs("offset", "0")))
        if sub == "content/updates":
            return self._json(modrinth.check_updates(sid))
        if sub == "backups":
            return self._json(backups.list_backups(sid))
        if sub == "backups/download":
            fp = backups.path_of(sid, qs("name"))
            return self._stream_file(fp, f"{sid}-{qs('name')}")
        if sub == "delete_plan":
            return self._json(cleanup.delete_plan(sid))
        if sub == "properties":
            return self._json(servers.properties(sid))
        if sub == "gamerules":
            return self._json(gamerules.get(sid))
        if sub == "world":
            return self._json(world.info(sid))
        if sub == "world/download":
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(sid + '-world.zip')}")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            world.stream_zip(sid, self.wfile)
            return
        if sub == "icon":
            ip = servers.icon_path(sid)
            if not ip:
                return self._json({"error": "Chưa có icon"}, 404)
            with open(ip, "rb") as f:
                return self._send(200, f.read(), "image/png")
        if sub == "startup":
            return self._json(servers.startup_preview(sid))
        if sub == "update":
            return self._json(servers.update_check(sid))
        return self._json({"error": "Không tìm thấy"}, 404)

    def _post(self, p, qs):
        if p == "/api/servers":
            b = self._body()
            sid = servers.create_blank(b.get("name"), b.get("type", "vanilla"), str(b.get("version") or ""),
                                       b.get("build") or None, b.get("ram", 3072), b.get("port") or None,
                                       b.get("online", True))
            return self._json({"id": sid})
        if p == "/api/import/map":
            b = self._body()
            path = os.path.expanduser(b.get("path", ""))
            sid = servers.import_map(path, None, bool(b.get("delete_original", True)), bool(b.get("online", True)))
            return self._json({"id": sid})
        if p == "/api/upload/map":
            tmp = self._raw_to_file(".zip")
            try:
                sid = servers.import_map(tmp, os.path.basename(unquote(self.headers.get("X-Filename") or "map.zip")),
                                         False, qs("online", "1") == "1")
            finally:
                if os.path.exists(tmp):
                    os.remove(tmp)
            return self._json({"id": sid})
        if p == "/api/import/folder":
            b = self._body()
            return self._json({"id": servers.import_folder(b.get("path", ""), b.get("name"), bool(b.get("move")))})
        if p == "/api/import/mrpack":
            b = self._body()
            path = os.path.expanduser(b.get("path", ""))
            sid = modrinth.create_from_mrpack(path, b.get("name"), b.get("ram", 4096), b.get("port"), b.get("online", True),
                                              delete_after=bool(b.get("delete_original", True)) and servers._in_scan_dirs(path))
            return self._json({"id": sid})
        if p == "/api/upload/mrpack":
            tmp = self._raw_to_file(".mrpack")
            return self._json({"id": modrinth.create_from_mrpack(tmp, None, 4096, None, qs("online", "1") == "1", True)})
        if p == "/api/modpacks/install":
            b = self._body()
            return self._json({"id": modrinth.create_from_modrinth(b["version_id"], b.get("name"), b.get("ram", 4096),
                                                                   b.get("port"), b.get("online", True))})
        if p == "/api/cleanup":
            return self._json({"done": cleanup.do_cleanup(self._body().get("items", []))})
        if p == "/api/settings":
            b = self._body()
            s = settings()
            if "password_new" in b:
                if password_set() and not check_password(b.get("password_current")):
                    raise UserError("Mật khẩu hiện tại không đúng.")
                set_password(b.get("password_new") or "")
                s = settings()
            if "lan" in b:
                if b["lan"] and not password_set():
                    raise UserError("Đặt mật khẩu trước khi mở app cho máy khác trong LAN.")
                s["bind"] = "0.0.0.0" if b["lan"] else "127.0.0.1"
            if b.get("port"):
                s["port"] = int(b["port"])
            if "cloud_remote" in b:
                r = str(b["cloud_remote"] or "").strip()
                if r and ":" not in r:
                    raise UserError("Remote rclone phải có dạng tên:thư-mục, ví dụ gdrive:MC Host")
                s["cloud_remote"] = r or cloud.DEFAULT_REMOTE
            jsave(SETTINGS, s)
            return self._json({"ok": True})
        if p == "/api/settings/restart_app":
            self._json({"ok": True})
            threading.Thread(target=_restart_app, daemon=True).start()
            return

        m = re.fullmatch(r"/api/servers/([a-z0-9-]+)/(.+)", p)
        if not m:
            return self._json({"error": "Không tìm thấy"}, 404)
        sid, sub = m.groups()
        servers.sdir_of(sid)
        if sub == "config":
            return self._json(servers.update_config(sid, self._body()))
        if sub == "properties":
            return self._json(servers.save_properties(sid, self._body().get("values", {})))
        if sub == "gamerules/set":
            b = self._body()
            return self._json({"result": gamerules.set_rule(sid, b.get("name"), b.get("value"))})
        if sub == "gamerules/reset":
            gamerules.reset_rule(sid, self._body().get("name"))
            return self._json({"ok": True})
        if sub == "world/delete_dim":
            world.delete_dim(sid, self._body().get("id"))
            return self._json({"ok": True})
        if sub == "world/upload":
            tmp = self._raw_to_file(".zip")
            try:
                return self._json({"info": world.replace_from_zip(sid, tmp)})
            finally:
                if os.path.exists(tmp):
                    os.remove(tmp)
        if sub == "icon":
            n = int(self.headers.get("Content-Length") or 0)
            if n > 2 * 1024 * 1024:
                raise UserError("Ảnh quá lớn.")
            servers.save_icon(sid, self.rfile.read(n))
            return self._json({"ok": True})
        if sub == "duplicate":
            return self._json({"id": servers.duplicate(sid, self._body().get("name"))})
        if sub == "start":
            servers.start(sid)
            return self._json({"ok": True})
        if sub == "stop":
            c = self._body().get("cloud")
            servers.stop(sid, cloud=None if c is None else bool(c))
            return self._json({"ok": True})
        if sub == "kill":
            servers.stop(sid, kill_now=True)
            return self._json({"ok": True})
        if sub == "restart":
            servers.restart(sid)
            return self._json({"ok": True})
        if sub == "install":
            servers.run_job(sid, "install", servers._install_job)
            return self._json({"ok": True})
        if sub == "command":
            servers.send_command(sid, self._body().get("cmd", ""))
            return self._json({"ok": True})
        if sub == "reset":
            servers.reset_world(sid)
            return self._json({"ok": True})
        if sub == "delete":
            return self._json({"done": cleanup.do_delete(sid, self._body().get("items", []))})
        if sub == "rp":
            tmp = self._raw_to_file(".zip")
            try:
                with zipfile.ZipFile(tmp) as z:
                    if not any(n.endswith("pack.mcmeta") for n in z.namelist()):
                        raise UserError("File không có pack.mcmeta, không phải resource pack.")
                os.replace(tmp, os.path.join(servers.sdir_of(sid), "rp", "resources.zip"))
            except zipfile.BadZipFile:
                raise UserError("Resource pack phải là file .zip.")
            finally:
                if os.path.exists(tmp):
                    os.remove(tmp)
            servers.update_config(sid, {"rp_enabled": True})
            return self._json({"ok": True})
        if sub == "players/action":
            b = self._body()
            return self._json({"result": servers.player_action(sid, b.get("action"), b.get("name"))})
        if sub == "files/write":
            b = self._body()
            files.write(sid, b["path"], b.get("content", ""))
            return self._json({"ok": True})
        if sub == "files/mkdir":
            files.mkdir(sid, self._body()["path"])
            return self._json({"ok": True})
        if sub == "files/rename":
            b = self._body()
            files.rename(sid, b["path"], b["name"])
            return self._json({"ok": True})
        if sub == "files/delete":
            files.delete(sid, self._body().get("paths", []))
            return self._json({"ok": True})
        if sub == "files/upload":
            n = int(self.headers.get("Content-Length") or 0)
            files.save_upload(sid, qs("dir"), unquote(qs("name")), self.rfile, n)
            return self._json({"ok": True})
        if sub == "files/extract":
            files.extract(sid, self._body()["path"])
            return self._json({"ok": True})
        if sub == "files/compress":
            b = self._body()
            return self._json({"path": files.compress(sid, b.get("paths", []), b.get("name") or "archive.zip")})
        if sub == "content/install":
            b = self._body()
            return self._json({"installed": modrinth.install(sid, b["project_id"], b.get("version_id"))})
        if sub == "content/toggle":
            modrinth.toggle(sid, self._body()["file"])
            return self._json({"ok": True})
        if sub == "content/remove":
            modrinth.remove(sid, self._body()["file"])
            return self._json({"ok": True})
        if sub == "content/upload":
            target, _ = modrinth.content_dir(sid)
            n = int(self.headers.get("Content-Length") or 0)
            name = unquote(qs("name"))
            if not re.search(r"\.(jar|zip)$", name, re.I):
                raise UserError("Chỉ nhận file .jar (plugin/mod) hoặc .zip (datapack).")
            files.save_upload(sid, os.path.relpath(target, files.root(sid)), name, self.rfile, n)
            return self._json({"ok": True})
        if sub == "backups/create":
            note = self._body().get("note", "")
            servers.run_job(sid, "backup", lambda s, say: backups.create(s, note, say))
            return self._json({"ok": True})
        if sub == "backups/restore":
            name = self._body()["name"]
            servers.run_job(sid, "restore", lambda s, say: backups.restore(s, name, say))
            return self._json({"ok": True})
        if sub == "backups/delete":
            backups.delete(sid, self._body()["name"])
            return self._json({"ok": True})
        if sub == "cloud/sync":
            servers.run_job(sid, "cloud", cloud.sync)
            return self._json({"ok": True})
        if sub == "cloud/cancel":
            cloud.cancel(sid)
            return self._json({"ok": True})
        if sub == "cloud/skip":
            cloud.set_pending(sid, False)
            return self._json({"ok": True})
        if sub == "cloud/restore":
            servers.run_job(sid, "cloud", cloud.restore)
            return self._json({"ok": True})
        if sub == "schedules":
            return self._json(monitor.add_schedule(sid, self._body()))
        m2 = re.fullmatch(r"schedules/([a-f0-9]+)/(update|delete|run)", sub)
        if m2:
            sc, act = m2.groups()
            if act == "update":
                return self._json(monitor.update_schedule(sid, sc, self._body()))
            if act == "delete":
                monitor.delete_schedule(sid, sc)
            else:
                monitor.run_now(sid, sc)
            return self._json({"ok": True})
        return self._json({"error": "Không tìm thấy"}, 404)

    def _safe(self, method):
        try:
            self._route(method)
        except KeyError:
            self._json({"error": "Không tìm thấy server"}, 404)
        except UserError as e:
            self._json({"error": str(e)}, 400)
        except (ValueError, TypeError) as e:
            self._json({"error": f"Dữ liệu không hợp lệ: {e}"}, 400)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            self._json({"error": f"Lỗi: {e}"}, 500)

    def do_GET(self):
        self._safe("GET")

    def do_POST(self):
        self._safe("POST")


def _restart_app():
    time.sleep(0.5)
    os.execv(sys.executable, [sys.executable] + sys.argv)


def main():
    s = settings()
    bind = os.environ.get("MCHOST_BIND") or s["bind"]
    port = int(os.environ.get("MCHOST_PORT") or s["port"])
    if bind not in ("127.0.0.1", "localhost") and not password_set():
        print("Chưa đặt mật khẩu nên chỉ mở cho máy này (127.0.0.1).", flush=True)
        bind = "127.0.0.1"
    local_token()
    httpd = ThreadingHTTPServer((bind, port), Handler)
    httpd.daemon_threads = True
    monitor.begin()
    where = f"http://localhost:{port}" + (f"  và  http://{lan_ip()}:{port}" if bind == "0.0.0.0" else "")
    print(f"MC Host đang chạy: {where}  (tắt app bằng Ctrl+C, server game vẫn chạy tiếp)", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
