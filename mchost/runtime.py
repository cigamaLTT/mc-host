"""Tìm Java trên máy và đọc thông tin phiên bản Minecraft từ Mojang."""
import os
import re
import shutil
import subprocess

from .util import JARS, PRISM_JAVA, UserError, cached_json, download, file_hash, jload, jsave, http_json

MANIFEST_URL = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"


def _parse_major(v):
    parts = v.split(".")
    if parts[0] == "1" and len(parts) > 1:
        return int(parts[1])
    m = re.match(r"\d+", parts[0])
    return int(m.group()) if m else None


def _major_exec(exe):
    try:
        out = subprocess.run([exe, "-version"], capture_output=True, text=True, timeout=15).stderr
        m = re.search(r'version "([^"]+)"', out)
        return _parse_major(m.group(1)) if m else None
    except Exception:
        return None


_JAVA = None


def java_runtimes(refresh=False):
    """Các bản Java có trên máy: Java của Prism + Java hệ thống."""
    global _JAVA
    if _JAVA is not None and not refresh:
        return _JAVA
    rts = []
    if os.path.isdir(PRISM_JAVA):
        for d in sorted(os.listdir(PRISM_JAVA)):
            home = os.path.join(PRISM_JAVA, d)
            exe = os.path.join(home, "bin", "java")
            if not os.path.exists(exe):
                continue
            major = None
            try:
                with open(os.path.join(home, "release")) as f:
                    m = re.search(r'JAVA_VERSION="([^"]+)"', f.read())
                    major = _parse_major(m.group(1)) if m else None
            except Exception:
                pass
            major = major or _major_exec(exe)
            if major:
                rts.append({"path": exe, "major": major, "label": f"Java {major} (Prism {d})"})
    for jvm_root in ("/usr/lib/jvm",):
        if os.path.isdir(jvm_root):
            for d in sorted(os.listdir(jvm_root)):
                exe = os.path.join(jvm_root, d, "bin", "java")
                if os.path.exists(exe) and not os.path.islink(os.path.join(jvm_root, d)):
                    major = _major_exec(exe)
                    if major and all(r["path"] != exe for r in rts):
                        rts.append({"path": exe, "major": major, "label": f"Java {major} ({d})"})
    sysj = shutil.which("java")
    if sysj and not any(os.path.realpath(r["path"]) == os.path.realpath(sysj) for r in rts):
        major = _major_exec(sysj)
        if major:
            rts.append({"path": sysj, "major": major, "label": f"Java {major} (hệ thống)"})
    _JAVA = sorted(rts, key=lambda r: r["major"])
    return _JAVA


def pick_java(required=None, minimum=None, prefer_path=None):
    """Chọn Java: đúng bản yêu cầu, không có thì bản gần nhất mới hơn."""
    rts = java_runtimes()
    if prefer_path and prefer_path != "auto":
        for r in rts:
            if r["path"] == prefer_path:
                return r
        if os.path.exists(prefer_path):
            return {"path": prefer_path, "major": _major_exec(prefer_path) or 0, "label": prefer_path}
    if not rts:
        raise UserError("Máy chưa có Java. Mở Prism chạy một bản Minecraft bất kỳ để nó tải Java về.")
    if required:
        exact = [r for r in rts if r["major"] == required]
        if exact:
            return exact[0]
        newer = [r for r in rts if r["major"] > required]
        if newer:
            return newer[0]
        raise UserError(f"Server này cần Java {required} nhưng máy chưa có. Mở Prism chạy một bản Minecraft dùng Java {required} để nó tải về.")
    ok = [r for r in rts if r["major"] >= (minimum or 0)]
    if not ok:
        raise UserError(f"Cần Java {minimum} trở lên nhưng máy chưa có.")
    return ok[-1]


# ---------------------------------------------------------------- Mojang
def manifest():
    return cached_json("mojang_manifest", MANIFEST_URL, max_age=3600)


def mc_versions(snapshots=False):
    out = []
    for v in manifest()["versions"]:
        if v["type"] == "release" or (snapshots and v["type"] == "snapshot"):
            out.append(v["id"])
    return out


def version_json(ver):
    path = os.path.join(JARS, f"{ver}.json")
    vj = jload(path)
    if vj:
        return vj
    entry = next((v for v in manifest()["versions"] if v["id"] == ver), None)
    if not entry:
        raise UserError(f"Không có bản Minecraft '{ver}' trong danh sách của Mojang.")
    vj = http_json(entry["url"])
    jsave(path, vj)
    return vj


def java_major_for(ver):
    """Bản Java mà Mojang yêu cầu cho một bản Minecraft."""
    try:
        return version_json(ver).get("javaVersion", {}).get("majorVersion", 8)
    except UserError:
        # bản không có trong danh sách Mojang: đoán theo số
        m = re.match(r"(\d+)\.(\d+)(?:\.(\d+))?", ver or "")
        if not m:
            return None
        major, minor, patch = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
        if major >= 26:
            return 25
        if major != 1:
            return None
        if minor >= 21 or (minor == 20 and patch >= 5):
            return 21
        if minor >= 18:
            return 17
        return 16 if minor == 17 else 8


def ensure_vanilla_jar(ver, say=None):
    """Server jar gốc của Mojang, dùng chung giữa các server cùng bản."""
    vj = version_json(ver)
    srv = vj.get("downloads", {}).get("server")
    if not srv:
        raise UserError(f"Bản {ver} không có server jar chính thức.")
    path = os.path.join(JARS, f"{ver}.jar")
    if os.path.exists(path) and (not srv.get("sha1") or file_hash(path, "sha1") == srv["sha1"]):
        return path
    download(srv["url"], path, say, f"server jar {ver}", {"sha1": srv.get("sha1")})
    return path
