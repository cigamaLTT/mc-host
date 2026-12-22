"""Đọc và kiểm tra file map (.zip): level.dat, datapack, resource pack, dấu hiệu 'server dump'."""
import gzip
import os
import shutil
import struct
import zipfile
import zlib

from .util import UserError


def _nbt_parse(buf):
    pos = 0

    def rd(n):
        nonlocal pos
        b = buf[pos:pos + n]
        if len(b) < n:
            raise ValueError("NBT bị cụt")
        pos += n
        return b

    def rstr():
        return rd(struct.unpack(">H", rd(2))[0]).decode("utf-8", "replace")

    def payload(t):
        if t == 1: return struct.unpack(">b", rd(1))[0]
        if t == 2: return struct.unpack(">h", rd(2))[0]
        if t == 3: return struct.unpack(">i", rd(4))[0]
        if t == 4: return struct.unpack(">q", rd(8))[0]
        if t == 5: return struct.unpack(">f", rd(4))[0]
        if t == 6: return struct.unpack(">d", rd(8))[0]
        if t == 7: rd(struct.unpack(">i", rd(4))[0]); return None
        if t == 8: return rstr()
        if t == 9:
            et = rd(1)[0]
            n = struct.unpack(">i", rd(4))[0]
            return [payload(et) for _ in range(max(n, 0))]
        if t == 10:
            d = {}
            while True:
                tt = rd(1)[0]
                if tt == 0:
                    return d
                name = rstr()
                d[name] = payload(tt)
        if t == 11: rd(4 * struct.unpack(">i", rd(4))[0]); return None
        if t == 12: rd(8 * struct.unpack(">i", rd(4))[0]); return None
        raise ValueError(f"tag NBT lạ {t}")

    if rd(1)[0] != 10:
        raise ValueError("level.dat không phải NBT compound")
    rstr()
    return payload(10)


def parse_level_dat(raw):
    for fn in (gzip.decompress, zlib.decompress):
        try:
            raw = fn(raw)
            break
        except Exception:
            pass
    root = _nbt_parse(raw)
    data = root.get("Data", root)
    ver = data.get("Version") if isinstance(data.get("Version"), dict) else {}
    return {"name": data.get("LevelName"), "version": ver.get("Name"), "data_version": data.get("DataVersion"),
            "game_type": data.get("GameType"), "hardcore": bool(data.get("hardcore"))}


GAMEMODES = {0: "survival", 1: "creative", 2: "adventure", 3: "spectator"}


def analyze_zip(path):
    """Soi kỹ một file map trước khi thêm: bản, datapack, resource pack, file lạ."""
    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        raise UserError("File không phải zip hợp lệ.")
    with z:
        names = z.namelist()
        lds = [n for n in names if n.rsplit("/", 1)[-1] == "level.dat" and "__MACOSX" not in n]
        if not lds:
            if any(n.endswith("levelname.txt") for n in names) and any("db/" in n for n in names):
                raise UserError("Đây là world Bedrock (.mcworld). Hãy tạo server loại Bedrock rồi đưa world vào thư mục worlds/.")
            raise UserError("Không thấy level.dat trong file zip, có vẻ không phải map Minecraft Java.")
        ld = min(lds, key=lambda n: n.count("/"))
        root = ld[: -len("level.dat")]
        info = parse_level_dat(z.read(ld))
        rp = None
        for cand in (root + "resources.zip", root + "resourcepacks/resources.zip"):
            if cand in names:
                rp = cand
                break
        datapacks = sorted({n[len(root + "datapacks/"):].split("/")[0] for n in names
                            if n.startswith(root + "datapacks/") and len(n) > len(root + "datapacks/")} - {""})
        top = {n[len(root):].split("/")[0] for n in names if n.startswith(root)}
        outer = {n.split("/")[0] for n in names if not n.startswith(root)} if root else set()
        warnings = []
        dump_markers = {"plugins", "mods", "server.properties", "server.jar", "libraries", "eula.txt"}
        found = sorted((top | outer) & dump_markers)
        if found:
            warnings.append("File zip có dấu hiệu là cả thư mục server chứ không chỉ map: " + ", ".join(found)
                            + ". App chỉ lấy phần world.")
        if any(n.startswith(root + "plugins/") for n in names):
            warnings.append("Map đi kèm plugin. Có thể cần server Paper và plugin tương ứng mới chạy đúng.")
        if "__MACOSX" in outer or any("/.DS_Store" in n for n in names):
            warnings.append("Có file rác của macOS (__MACOSX, .DS_Store), không ảnh hưởng.")
        if not info["version"]:
            warnings.append("level.dat không ghi phiên bản (thường là map rất cũ). Cần chọn bản tay.")
        size = sum(i.file_size for i in z.infolist() if i.filename.startswith(root))
        return {
            "root": root, "name": info["name"], "version": info["version"], "data_version": info["data_version"],
            "gamemode": GAMEMODES.get(info["game_type"]), "hardcore": info["hardcore"],
            "rp_member": rp, "datapacks": datapacks, "warnings": warnings, "world_size": size,
        }


def extract_world(zip_path, root, dest):
    tmp = dest + ".tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    real_tmp = os.path.realpath(tmp)
    with zipfile.ZipFile(zip_path) as z:
        for m in z.infolist():
            if not m.filename.startswith(root) or "__MACOSX" in m.filename:
                continue
            rel = m.filename[len(root):]
            if not rel:
                continue
            target = os.path.realpath(os.path.join(tmp, rel))
            if not target.startswith(real_tmp + os.sep):
                continue
            if m.is_dir():
                os.makedirs(target, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with z.open(m) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
    lock = os.path.join(tmp, "session.lock")
    if os.path.exists(lock):
        os.remove(lock)
    shutil.rmtree(dest, ignore_errors=True)
    os.rename(tmp, dest)
