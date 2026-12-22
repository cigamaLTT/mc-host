"""Tiện ích dùng chung: đường dẫn, JSON, tải file, cổng mạng, tiến trình, properties."""
import hashlib
import json
import os
import re
import shutil
import socket
import threading
import time
import urllib.request

HOME = os.path.expanduser("~")
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(BASE, "data")
SERVERS = os.path.join(DATA, "maps")  # giữ tên thư mục cũ để không phải di chuyển server đang chạy
JARS = os.path.join(DATA, "jars")
UPLOADS = os.path.join(DATA, "uploads")
TOOLS = os.path.join(DATA, "tools")
BACKUPS = os.path.join(DATA, "backups")
CACHE = os.path.join(DATA, "cache")
STATIC = os.path.join(BASE, "static")
PRISM_JAVA = os.path.join(HOME, ".var/app/org.prismlauncher.PrismLauncher/data/PrismLauncher/java")
SCAN_DIRS = [os.path.join(HOME, "Bản tải về"), os.path.join(HOME, "Downloads")]
UA = {"User-Agent": "mc-host/2.0 (local server panel)"}

for _d in (SERVERS, JARS, UPLOADS, TOOLS, BACKUPS, CACHE):
    os.makedirs(_d, exist_ok=True)


class UserError(ValueError):
    """Lỗi có thông báo tiếng Việt để hiện thẳng cho người dùng."""


# ---------------------------------------------------------------- JSON & file
def jload(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


_JLOCK = threading.Lock()


def jsave(path, obj):
    with _JLOCK:
        tmp = f"{path}.{threading.get_ident()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)


def file_hash(path, algo):
    h = hashlib.new(algo)
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha1_file(path):
    return file_hash(path, "sha1")


def dir_size(path):
    total = 0
    for root, _, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def strip_codes(s):
    # §k = chữ nhiễu (obfuscated): bỏ luôn phần chữ đó tới mã màu kế tiếp, không để sót "k", "s" lạ
    s = re.sub(r"§k[^§]*", "", s or "")
    return re.sub(r"\s{2,}", " ", re.sub(r"§.", "", s)).strip()


def slugify(s):
    s = re.sub(r"[^a-z0-9]+", "-", strip_codes(s).lower()).strip("-")
    return (s or "server")[:40]


def safe_join(base, rel):
    """Ghép đường dẫn và chặn thoát ra ngoài thư mục gốc (../, symlink)."""
    base_real = os.path.realpath(base)
    target = os.path.realpath(os.path.join(base_real, (rel or "").lstrip("/")))
    if target != base_real and not target.startswith(base_real + os.sep):
        raise UserError("Đường dẫn không hợp lệ.")
    return target


def vtuple(v):
    """Khoá sắp xếp phiên bản: '1.21.10' > '1.21.9', '26.2' > '1.21'."""
    parts = re.split(r"[.\-+]", str(v))
    out = []
    for p in parts:
        out.append((0, int(p)) if p.isdigit() else (-1, p))
    return out


# ---------------------------------------------------------------- mạng
def http_json(url, timeout=30):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return json.load(r)


def http_text(url, timeout=30):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def cached_json(name, url, max_age=3600, timeout=30):
    """Tải JSON có cache trên đĩa; mất mạng thì dùng bản cache cũ."""
    path = os.path.join(CACHE, re.sub(r"[^A-Za-z0-9_.-]", "_", name) + ".json")
    if os.path.exists(path) and time.time() - os.path.getmtime(path) < max_age:
        data = jload(path)
        if data is not None:
            return data
    try:
        data = http_json(url, timeout)
        jsave(path, data)
        return data
    except Exception:
        data = jload(path)
        if data is None:
            raise UserError(f"Không tải được dữ liệu từ {url.split('/')[2]} (mất mạng?).")
        return data


def download(url, dest, say=None, label=None, hashes=None, timeout=120):
    """Tải file về dest (ghi tạm .part rồi đổi tên), kiểm tra hash nếu có."""
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    part = dest + ".part"
    label = label or os.path.basename(dest)
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r, open(part, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        got, last = 0, 0.0
        while True:
            chunk = r.read(1 << 18)
            if not chunk:
                break
            f.write(chunk)
            got += len(chunk)
            if say and time.time() - last > 0.5:
                last = time.time()
                pct = f" {got * 100 // total}%" if total else ""
                say(f"Đang tải {label}{pct} ({got / 1e6:.0f} MB)")
    for algo, want in (hashes or {}).items():
        if want and file_hash(part, algo) != want.lower():
            os.remove(part)
            raise UserError(f"File {label} tải về bị lỗi (sai {algo}). Thử lại.")
    os.replace(part, dest)
    return dest


def lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def tcp_in_use(port):
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=0.5):
            return True
    except Exception:
        return False


def udp_in_use(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.bind(("0.0.0.0", int(port)))
        return False
    except OSError:
        return True
    finally:
        s.close()


# ---------------------------------------------------------------- tiến trình
def pid_alive(pid, needle=None):
    if not pid:
        return False
    try:
        os.waitpid(pid, os.WNOHANG)  # dọn zombie nếu nó là con của app
    except (ChildProcessError, OSError):
        pass
    try:
        with open(f"/proc/{pid}/stat") as f:
            if f.read().rsplit(")", 1)[1].split()[0] == "Z":
                return False
        if needle:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                return needle in f.read().replace(b"\0", b" ").decode("utf-8", "replace")
        return True
    except Exception:
        return False


def kill(pid, sig=15):
    try:
        os.kill(pid, sig)
    except Exception:
        pass


# ---------------------------------------------------------------- server.properties
def read_properties(path):
    props = {}
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.rstrip("\n")
                if not line.strip() or line.lstrip().startswith(("#", "!")):
                    continue
                m = re.match(r"\s*([^=:\s]+)\s*[=:]\s?(.*)$", line)
                if m:
                    props[m.group(1)] = m.group(2).replace("\\:", ":").replace("\\=", "=")
    except FileNotFoundError:
        pass
    return props


def merge_properties(path, overrides, remove=()):
    """Ghi đè vài khoá vào server.properties nhưng giữ nguyên các khoá khác."""
    lines, seen = [], set()
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except FileNotFoundError:
        lines = ["# server.properties (MC Host)"]
    out = []
    for line in lines:
        m = re.match(r"\s*([^=:\s#!]+)\s*[=:]", line)
        if m and not line.lstrip().startswith(("#", "!")):
            k = m.group(1)
            if k in remove:
                continue
            if k in overrides:
                out.append(f"{k}={overrides[k]}")
                seen.add(k)
                continue
        out.append(line)
    for k, v in overrides.items():
        if k not in seen:
            out.append(f"{k}={v}")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")


def human(n):
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024


def copy_tree(src, dst):
    shutil.copytree(src, dst, symlinks=True, dirs_exist_ok=True)
