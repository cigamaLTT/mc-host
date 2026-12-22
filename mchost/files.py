"""Trình quản lý file trong thư mục server (giới hạn trong thư mục đó)."""
import os
import shutil
import zipfile

from . import servers
from .util import UserError, safe_join

TEXT_EXT = {".txt", ".properties", ".json", ".json5", ".yml", ".yaml", ".toml", ".cfg", ".conf", ".ini", ".log",
            ".mcfunction", ".mcmeta", ".sh", ".md", ".csv", ".xml", ".js", ".lang", ".snbt", ".secret", ""}
MAX_EDIT = 2 * 1024 * 1024


def root(sid):
    return os.path.join(servers.sdir_of(sid), "server")


def listdir(sid, rel=""):
    base = root(sid)
    p = safe_join(base, rel)
    if not os.path.isdir(p):
        raise UserError("Không phải thư mục.")
    out = []
    for fn in os.listdir(p):
        fp = os.path.join(p, fn)
        try:
            st = os.lstat(fp)
        except OSError:
            continue
        is_dir = os.path.isdir(fp)
        out.append({"name": fn, "dir": is_dir, "size": 0 if is_dir else st.st_size, "mtime": st.st_mtime,
                    "editable": (not is_dir) and _is_text(fn) and st.st_size <= MAX_EDIT,
                    "zip": fn.lower().endswith(".zip")})
    out.sort(key=lambda e: (not e["dir"], e["name"].lower()))
    rel_norm = os.path.relpath(p, base)
    return {"path": "" if rel_norm == "." else rel_norm, "entries": out}


def _is_text(fn):
    ext = os.path.splitext(fn)[1].lower()
    return ext in TEXT_EXT and fn not in ("console.fifo",)


def read(sid, rel):
    p = safe_join(root(sid), rel)
    if not os.path.isfile(p):
        raise UserError("Không thấy file.")
    if os.path.getsize(p) > MAX_EDIT:
        raise UserError("File quá lớn để mở trong trình sửa (tối đa 2 MB). Hãy tải về.")
    with open(p, "rb") as f:
        data = f.read()
    if b"\0" in data[:4096]:
        raise UserError("Đây là file nhị phân, không sửa được bằng chữ. Hãy tải về.")
    return data.decode("utf-8", "replace")


def write(sid, rel, content):
    p = safe_join(root(sid), rel)
    if os.path.isdir(p):
        raise UserError("Đây là thư mục.")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".mchost-tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(content)
    os.replace(tmp, p)


def mkdir(sid, rel):
    os.makedirs(safe_join(root(sid), rel), exist_ok=True)


def rename(sid, rel, new_name):
    if not new_name or "/" in new_name or new_name in (".", ".."):
        raise UserError("Tên mới không hợp lệ.")
    p = safe_join(root(sid), rel)
    dst = safe_join(os.path.dirname(p), new_name)
    if os.path.exists(dst):
        raise UserError("Đã có file/thư mục trùng tên.")
    os.rename(p, dst)


def delete(sid, rels):
    base = root(sid)
    for rel in rels:
        p = safe_join(base, rel)
        if p == os.path.realpath(base):
            raise UserError("Không xoá được thư mục gốc.")
        if os.path.isdir(p) and not os.path.islink(p):
            shutil.rmtree(p)
        elif os.path.lexists(p):
            os.remove(p)


def save_upload(sid, rel_dir, filename, stream, length):
    if not filename or "/" in filename or filename in (".", ".."):
        raise UserError("Tên file không hợp lệ.")
    d = safe_join(root(sid), rel_dir)
    os.makedirs(d, exist_ok=True)
    dest = safe_join(d, filename)
    part = dest + ".part"
    with open(part, "wb") as f:
        left = length
        while left > 0:
            chunk = stream.read(min(left, 1 << 20))
            if not chunk:
                break
            f.write(chunk)
            left -= len(chunk)
    os.replace(part, dest)
    return dest


def file_path(sid, rel):
    p = safe_join(root(sid), rel)
    if not os.path.isfile(p):
        raise UserError("Không thấy file.")
    return p


def extract(sid, rel):
    p = file_path(sid, rel)
    d = os.path.dirname(p)
    real = os.path.realpath(d)
    with zipfile.ZipFile(p) as z:
        for m in z.infolist():
            target = os.path.realpath(os.path.join(d, m.filename))
            if not target.startswith(real + os.sep):
                continue
            if m.is_dir():
                os.makedirs(target, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with z.open(m) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)


def compress(sid, rels, name):
    base = root(sid)
    if not rels:
        raise UserError("Chưa chọn gì để nén.")
    first = safe_join(base, rels[0])
    out = safe_join(os.path.dirname(first), name if name.endswith(".zip") else name + ".zip")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for rel in rels:
            p = safe_join(base, rel)
            parent = os.path.dirname(p)
            if os.path.isdir(p):
                for r, _, fns in os.walk(p):
                    for fn in fns:
                        fp = os.path.join(r, fn)
                        if fp != out:
                            z.write(fp, os.path.relpath(fp, parent))
            elif p != out:
                z.write(p, os.path.relpath(p, parent))
    return os.path.relpath(out, base)
