"""Cài đặt mọi loại server: tải đúng file từ nguồn chính thức rồi trả về cách khởi chạy.

Tham khảo cách làm của itzg/docker-minecraft-server: mỗi loại server có nguồn tải riêng
(Mojang, PaperMC fill API, Purpur API, Fabric/Quilt meta, Maven của Forge/NeoForge,
Jenkins của BungeeCord, API tải Bedrock), dùng installer chính chủ khi loại đó cần.
"""
import glob
import os
import re
import shlex
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
import zipfile

from . import runtime
from .util import TOOLS, UserError, cached_json, download, http_json, http_text, vtuple

FILL = "https://fill.papermc.io/v3/projects"
PURPUR = "https://api.purpurmc.org/v2/purpur"
FABRIC = "https://meta.fabricmc.net/v2"
QUILT = "https://meta.quiltmc.org/v3"
FORGE_MAVEN = "https://maven.minecraftforge.net/net/minecraftforge/forge"
NEO_MAVEN = "https://maven.neoforged.net/releases/net/neoforged/neoforge"
BEDROCK_LINKS = "https://net-secondary.web.minecraft-services.net/api/v1.0/download/links"

AIKAR_FLAGS = (
    "-XX:+UseG1GC -XX:+ParallelRefProcEnabled -XX:MaxGCPauseMillis=200 -XX:+UnlockExperimentalVMOptions "
    "-XX:+DisableExplicitGC -XX:+AlwaysPreTouch -XX:G1NewSizePercent=30 -XX:G1MaxNewSizePercent=40 "
    "-XX:G1HeapRegionSize=8M -XX:G1ReservePercent=20 -XX:G1HeapWastePercent=5 -XX:G1MixedGCCountTarget=4 "
    "-XX:InitiatingHeapOccupancyPercent=15 -XX:G1MixedGCLiveThresholdPercent=90 "
    "-XX:G1RSetUpdatingPauseTimePercent=5 -XX:SurvivorRatio=32 -XX:+PerfDisableSharedMem "
    "-XX:MaxTenuringThreshold=1 -Dusing.aikars.flags=https://mcflags.emc.gs -Daikars.new.flags=true"
).split()

# content: thứ có thể cài thêm từ Modrinth; loaders: loader tương ứng trên Modrinth
TYPES = {
    "vanilla": {"label": "Vanilla", "group": "Gốc", "desc": "Server gốc của Mojang. Hợp với map và datapack.",
                "content": "datapack", "loaders": ["datapack"], "port": 25565},
    "paper": {"label": "Paper", "group": "Plugin", "desc": "Nhanh, phổ biến nhất, chạy plugin Bukkit/Spigot/Paper.",
              "content": "plugin", "loaders": ["paper", "spigot", "bukkit"], "port": 25565, "builds": True},
    "purpur": {"label": "Purpur", "group": "Plugin", "desc": "Bản mở rộng của Paper, nhiều tuỳ chỉnh gameplay.",
               "content": "plugin", "loaders": ["purpur", "paper", "spigot", "bukkit"], "port": 25565, "builds": True},
    "folia": {"label": "Folia", "group": "Plugin", "desc": "Paper đa luồng cho server rất đông. Nhiều plugin không chạy.",
              "content": "plugin", "loaders": ["folia"], "port": 25565, "builds": True},
    "spigot": {"label": "Spigot", "group": "Plugin", "desc": "Build bằng BuildTools ngay trên máy (mất vài phút, cần git).",
               "content": "plugin", "loaders": ["spigot", "bukkit"], "port": 25565},
    "fabric": {"label": "Fabric", "group": "Mod", "desc": "Loader mod nhẹ, cập nhật nhanh theo bản mới.",
               "content": "mod", "loaders": ["fabric"], "port": 25565, "builds": True},
    "quilt": {"label": "Quilt", "group": "Mod", "desc": "Nhánh của Fabric, chạy được đa số mod Fabric.",
              "content": "mod", "loaders": ["quilt", "fabric"], "port": 25565, "builds": True},
    "forge": {"label": "Forge", "group": "Mod", "desc": "Loader mod lâu đời, nhiều modpack lớn dùng.",
              "content": "mod", "loaders": ["forge"], "port": 25565, "builds": True},
    "neoforge": {"label": "NeoForge", "group": "Mod", "desc": "Nhánh mới của Forge cho các bản 1.20.2 trở lên.",
                 "content": "mod", "loaders": ["neoforge"], "port": 25565, "builds": True},
    "velocity": {"label": "Velocity", "group": "Proxy", "desc": "Proxy nối nhiều server thành một mạng (kiểu Hypixel).",
                 "content": "plugin", "loaders": ["velocity"], "port": 25577, "proxy": True, "builds": True,
                 "java_min": 21, "stop": "shutdown"},
    "waterfall": {"label": "Waterfall", "group": "Proxy", "desc": "Proxy nhánh BungeeCord của PaperMC (đã ngừng phát triển).",
                  "content": "plugin", "loaders": ["waterfall", "bungeecord"], "port": 25577, "proxy": True,
                  "builds": True, "java_min": 17, "stop": "end"},
    "bungeecord": {"label": "BungeeCord", "group": "Proxy", "desc": "Proxy gốc của SpigotMC.",
                   "content": "plugin", "loaders": ["bungeecord"], "port": 25577, "proxy": True,
                   "java_min": 17, "stop": "end"},
    "bedrock": {"label": "Bedrock", "group": "Bedrock", "desc": "Server chính thức cho Minecraft Bedrock (điện thoại, console, Win10).",
                "content": None, "loaders": [], "port": 19132, "udp": True},
    "custom": {"label": "Jar tuỳ ý", "group": "Khác", "desc": "Tự tải lên file jar server (Mohist, Arclight, bản cũ...).",
               "content": None, "loaders": [], "port": 25565},
}


def tinfo(t):
    if t not in TYPES:
        raise UserError(f"Không hỗ trợ loại server '{t}'.")
    return TYPES[t]


def _stable(v):
    return not re.search(r"(pre|rc|snapshot|beta|alpha|-w|w\d\d)", str(v), re.I)


# ---------------------------------------------------------------- danh sách phiên bản
def versions(t, snapshots=False):
    t_ = tinfo(t)
    if t in ("vanilla", "spigot", "custom"):
        return runtime.mc_versions(snapshots)
    if t in ("paper", "folia", "velocity", "waterfall"):
        d = cached_json(f"fill_{t}", f"{FILL}/{t}", 1800)
        out = [v for group in d["versions"].values() for v in group]
        return [v for v in out if snapshots or _stable(v)]
    if t == "purpur":
        d = cached_json("purpur", PURPUR, 1800)
        return list(reversed(d["versions"]))
    if t == "fabric":
        d = cached_json("fabric_game", f"{FABRIC}/versions/game", 1800)
        return [v["version"] for v in d if snapshots or v.get("stable")]
    if t == "quilt":
        d = cached_json("quilt_game", f"{QUILT}/versions/game", 1800)
        return [v["version"] for v in d if snapshots or v.get("stable")]
    if t == "forge":
        promos = cached_json("forge_promos", "https://files.minecraftforge.net/net/minecraftforge/forge/promotions_slim.json", 1800)["promos"]
        mcs = {k.rsplit("-", 1)[0] for k in promos}
        return sorted(mcs, key=vtuple, reverse=True)
    if t == "neoforge":
        mcs = {_neo_mc(v) for v in _neo_all()}
        return sorted((m for m in mcs if m), key=vtuple, reverse=True)
    if t == "bungeecord":
        return ["latest"]
    if t == "bedrock":
        return ["latest", "preview"]
    return []


def _maven_versions(url, name):
    xml = cached_json_text(name, url)
    root = ET.fromstring(xml)
    return [v.text for v in root.iter("version")]


def cached_json_text(name, url):
    from .util import CACHE
    path = os.path.join(CACHE, name + ".xml")
    if os.path.exists(path) and time.time() - os.path.getmtime(path) < 1800:
        with open(path, encoding="utf-8") as f:
            return f.read()
    try:
        txt = http_text(url)
        with open(path, "w", encoding="utf-8") as f:
            f.write(txt)
        return txt
    except Exception:
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                return f.read()
        raise UserError("Không tải được danh sách phiên bản (mất mạng?).")


def _neo_all():
    return _maven_versions(f"{NEO_MAVEN}/maven-metadata.xml", "neoforge_meta")


def _neo_mc(v):
    """Đổi số bản NeoForge ra bản Minecraft: 21.1.268 -> 1.21.1, 26.2.0.95 -> 26.2."""
    p = v.split("-")[0].split(".")
    if len(p) < 3 or not p[0].isdigit():
        return None
    if int(p[0]) >= 26:
        return f"{p[0]}.{p[1]}" + (f".{p[2]}" if p[2] != "0" else "")
    return f"1.{p[0]}" + (f".{p[1]}" if p[1] != "0" else "")


def builds(t, version):
    """Danh sách build/loader cho một bản. Phần tử đầu là bản khuyên dùng."""
    if t in ("paper", "folia", "velocity", "waterfall"):
        bs = http_json(f"{FILL}/{t}/versions/{version}/builds")
        bs = sorted(bs, key=lambda b: b["id"], reverse=True)
        stable = [b for b in bs if b.get("channel") == "STABLE"]
        order = stable + [b for b in bs if b not in stable]
        return [{"id": str(b["id"]), "label": f"#{b['id']}" + ("" if b.get("channel") == "STABLE" else f" ({b.get('channel', '').lower()})")}
                for b in order[:40]]
    if t == "purpur":
        d = http_json(f"{PURPUR}/{version}")
        allb = list(reversed(d["builds"]["all"]))[:40]
        return [{"id": b, "label": f"#{b}"} for b in allb]
    if t == "fabric":
        d = cached_json("fabric_loader", f"{FABRIC}/versions/loader", 1800)
        st = [v for v in d if v.get("stable")]
        rest = [v for v in d if not v.get("stable")]
        return [{"id": v["version"], "label": v["version"] + ("" if v.get("stable") else " (beta)")} for v in (st + rest)[:40]]
    if t == "quilt":
        d = cached_json("quilt_loader", f"{QUILT}/versions/loader", 1800)
        vs = [v["version"] for v in d]
        st = [v for v in vs if _stable(v)]
        return [{"id": v, "label": v + ("" if _stable(v) else " (beta)")} for v in (st + [v for v in vs if v not in st])[:40]]
    if t == "forge":
        promos = cached_json("forge_promos", "https://files.minecraftforge.net/net/minecraftforge/forge/promotions_slim.json", 1800)["promos"]
        allv = [v[len(version) + 1:] for v in _maven_versions(f"{FORGE_MAVEN}/maven-metadata.xml", "forge_meta")
                if v.startswith(version + "-")]
        allv = sorted(set(allv), key=vtuple, reverse=True)
        rec = promos.get(f"{version}-recommended") or promos.get(f"{version}-latest")
        order = ([rec] if rec in allv else []) + [v for v in allv if v != rec]
        return [{"id": v, "label": v + (" (khuyên dùng)" if v == rec else "")} for v in order[:60]]
    if t == "neoforge":
        vs = sorted((v for v in _neo_all() if _neo_mc(v) == version), key=vtuple, reverse=True)
        st = [v for v in vs if "beta" not in v]
        return [{"id": v, "label": v + (" (beta)" if "beta" in v else "")} for v in (st + [v for v in vs if v not in st])[:60]]
    return []


# ---------------------------------------------------------------- cài đặt
def _run_logged(cmd, cwd, say, logpath, timeout=1800, env=None):
    """Chạy installer, ghi log và báo dòng mới nhất lên giao diện."""
    os.makedirs(os.path.dirname(logpath), exist_ok=True)
    with open(logpath, "a", encoding="utf-8") as log:
        log.write(f"\n$ {' '.join(cmd)}\n")
        p = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             stdin=subprocess.DEVNULL, errors="replace", env=dict(os.environ, **(env or {})))
        start = time.time()
        last = ""
        for line in p.stdout:
            log.write(line)
            log.flush()
            line = line.strip()
            if line:
                last = line
                say(line[:160])
            if time.time() - start > timeout:
                p.kill()
                raise UserError("Cài đặt quá lâu nên đã dừng. Xem logs/mchost-install.log.")
        code = p.wait()
    if code != 0:
        raise UserError(f"Installer lỗi (mã {code}): {last[:200]}. Xem logs/mchost-install.log.")


def _clean_jars(sdir, pattern):
    for f in glob.glob(os.path.join(sdir, pattern)):
        os.remove(f)


def _link_or_copy(src, dst):
    if os.path.exists(dst):
        os.remove(dst)
    try:
        os.link(src, dst)
    except OSError:
        shutil.copyfile(src, dst)


def _parse_run_sh(sdir):
    """Lấy tham số khởi chạy từ run.sh mà installer Forge/NeoForge tạo ra."""
    path = os.path.join(sdir, "run.sh")
    if not os.path.exists(path):
        return None
    cands = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            s = line.strip()
            if s.startswith("#") or not s or "--onlyCheckJava" in s:
                continue  # bỏ dòng chỉ kiểm tra phiên bản Java
            s = re.sub(r"^exec\s+", "", s)
            if re.match(r'^("?\$\{?JAVA[^ ]*|java)\s', s):
                s = re.split(r"\s(?:\|\||&&|;)\s", s)[0]  # bỏ phần '|| exit 1' ...
                toks = shlex.split(s)[1:]
                toks = [x for x in toks if x not in ("@user_jvm_args.txt", "$@", "nogui")]
                if toks:
                    cands.append(toks)
    # ưu tiên dòng chạy bằng @libraries/.../unix_args.txt (Forge/NeoForge mới)
    for toks in reversed(cands):
        if any("unix_args" in t or t.startswith("@libraries") for t in toks):
            return toks
    return cands[-1] if cands else None


def install(sid, sdir, t, version, build, say):
    """Cài server vào sdir. Trả về (launch, build_thực_tế)."""
    t_ = tinfo(t)
    os.makedirs(sdir, exist_ok=True)
    logpath = os.path.join(sdir, "logs", "mchost-install.log")
    java_req = runtime.java_major_for(version) if t not in ("velocity", "waterfall", "bungeecord", "bedrock") else None

    if t == "vanilla":
        jar = runtime.ensure_vanilla_jar(version, say)
        return {"kind": "jar", "jar": jar, "java": java_req}, None

    if t in ("paper", "folia", "velocity", "waterfall"):
        bs = http_json(f"{FILL}/{t}/versions/{version}/builds")
        if not bs:
            raise UserError(f"{t_['label']} chưa có build cho bản {version}.")
        bs = sorted(bs, key=lambda b: b["id"], reverse=True)
        if build:
            b = next((x for x in bs if str(x["id"]) == str(build)), None)
            if not b:
                raise UserError(f"Không có build #{build} của {t_['label']} {version}.")
        else:
            b = next((x for x in bs if x.get("channel") == "STABLE"), bs[0])
        dl = b["downloads"]["server:default"]
        _clean_jars(sdir, f"{t}-*.jar")
        download(dl["url"], os.path.join(sdir, dl["name"]), say, dl["name"], {"sha256": dl["checksums"].get("sha256")})
        return {"kind": "jar", "jar": dl["name"], "java": java_req, "java_min": t_.get("java_min")}, str(b["id"])

    if t == "purpur":
        b = build or "latest"
        info = http_json(f"{PURPUR}/{version}/{b}")
        real = info.get("build", b)
        name = f"purpur-{version}-{real}.jar"
        _clean_jars(sdir, "purpur-*.jar")
        download(f"{PURPUR}/{version}/{real}/download", os.path.join(sdir, name), say, name, {"md5": info.get("md5")})
        return {"kind": "jar", "jar": name, "java": java_req}, str(real)

    if t == "spigot":
        if not shutil.which("git"):
            raise UserError("Spigot cần git để build. Cài git trước.")
        bt = os.path.join(TOOLS, "BuildTools.jar")
        if not os.path.exists(bt) or time.time() - os.path.getmtime(bt) > 7 * 86400:
            download("https://hub.spigotmc.org/jenkins/job/BuildTools/lastSuccessfulBuild/artifact/target/BuildTools.jar",
                     bt, say, "BuildTools")
        work = os.path.join(TOOLS, f"spigot-build-{sid}")
        os.makedirs(work, exist_ok=True)
        # JGit bên trong BuildTools clone cực chậm (hàng chục phút); git thường chỉ mất vài giây.
        # Clone sẵn đủ lịch sử để BuildTools chỉ việc cập nhật.
        for repo, folder in (("bukkit", "Bukkit"), ("craftbukkit", "CraftBukkit"), ("spigot", "Spigot"),
                             ("builddata", "BuildData")):
            if not os.path.isdir(os.path.join(work, folder, ".git")):
                shutil.rmtree(os.path.join(work, folder), ignore_errors=True)
                say(f"Đang tải mã nguồn {folder} bằng git...")
                _run_logged(["git", "clone", "-q", f"https://hub.spigotmc.org/stash/scm/spigot/{repo}.git", folder],
                            work, say, logpath, 1800)
        java = runtime.pick_java(java_req)
        say("Đang build Spigot bằng BuildTools, mất vài phút...")
        try:
            for attempt in range(3):
                size_before = os.path.getsize(logpath) if os.path.exists(logpath) else 0
                try:
                    # kho Maven riêng trong thư mục build để không làm đầy ~/.m2 của người dùng
                    _run_logged([java["path"], "-jar", bt, "--rev", version, "--output-dir", sdir], work, say, logpath,
                                3600, env={"MAVEN_OPTS": f"-Dmaven.repo.local={os.path.join(work, 'm2')}"})
                    break
                except UserError:
                    with open(logpath, encoding="utf-8", errors="replace") as f:
                        f.seek(size_before)
                        out = f.read()
                    mv = re.search(r"apache-maven-(\d+\.\d+\.\d+)-bin\.zip", out)
                    net = re.search(r"ConnectException|SocketTimeout|timed out|quá hạn|UnknownHost|Connection reset", out)
                    if attempt == 2 or not (mv or net):
                        raise
                    if mv and not os.path.isdir(os.path.join(work, f"apache-maven-{mv.group(1)}")):
                        ver = mv.group(1)
                        say(f"Không tải được Maven {ver} từ Apache, lấy từ Maven Central...")
                        mz = os.path.join(work, f"apache-maven-{ver}-bin.zip")
                        download(f"https://repo.maven.apache.org/maven2/org/apache/maven/apache-maven/{ver}/apache-maven-{ver}-bin.zip",
                                 mz, say, f"Maven {ver}")
                        with zipfile.ZipFile(mz) as z:
                            for m in z.infolist():
                                target = os.path.realpath(os.path.join(work, m.filename))
                                if not target.startswith(os.path.realpath(work) + os.sep):
                                    continue
                                if m.is_dir():
                                    os.makedirs(target, exist_ok=True)
                                    continue
                                os.makedirs(os.path.dirname(target), exist_ok=True)
                                with z.open(m) as src, open(target, "wb") as dst:
                                    shutil.copyfileobj(src, dst)
                                if (m.external_attr >> 16) & 0o111:
                                    os.chmod(target, 0o755)
                        os.remove(mz)
                    say("Lỗi mạng khi build Spigot, đang thử lại...")
                    time.sleep(3)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        jars = sorted(glob.glob(os.path.join(sdir, f"spigot-{version}*.jar")))
        if not jars:
            raise UserError("BuildTools chạy xong nhưng không thấy file spigot jar.")
        return {"kind": "jar", "jar": os.path.basename(jars[-1]), "java": java_req}, None

    if t == "fabric":
        loader = build or builds("fabric", version)[0]["id"]
        if not http_json(f"{FABRIC}/versions/loader/{version}"):
            raise UserError(f"Fabric chưa hỗ trợ bản {version}.")
        inst = next(v["version"] for v in cached_json("fabric_installer", f"{FABRIC}/versions/installer", 1800) if v.get("stable"))
        download(f"{FABRIC}/versions/loader/{version}/{loader}/{inst}/server/jar",
                 os.path.join(sdir, "fabric-server-launch.jar"), say, "Fabric launcher")
        try:  # đặt sẵn server.jar gốc để lần bật đầu không phải tải lại
            _link_or_copy(runtime.ensure_vanilla_jar(version, say), os.path.join(sdir, "server.jar"))
        except UserError:
            pass
        return {"kind": "jar", "jar": "fabric-server-launch.jar", "java": java_req}, loader

    if t == "quilt":
        loader = build or builds("quilt", version)[0]["id"]
        inst = os.path.join(TOOLS, "quilt-installer.jar")
        if not os.path.exists(inst) or time.time() - os.path.getmtime(inst) > 7 * 86400:
            download("https://quiltmc.org/api/v1/download-latest-installer/java-universal", inst, say, "Quilt installer")
        java = runtime.pick_java(java_req)
        _run_logged([java["path"], "-jar", inst, "install", "server", version, loader, "--download-server",
                     f"--install-dir={sdir}"], sdir, say, logpath)
        if not os.path.exists(os.path.join(sdir, "quilt-server-launch.jar")):
            raise UserError("Quilt installer chạy xong nhưng không thấy quilt-server-launch.jar.")
        return {"kind": "jar", "jar": "quilt-server-launch.jar", "java": java_req}, loader

    if t in ("forge", "neoforge"):
        bl = builds(t, version)
        if not bl:
            raise UserError(f"{t_['label']} chưa có bản cho Minecraft {version}.")
        b = build or bl[0]["id"]
        if t == "forge":
            full = f"{version}-{b}"
            url = f"{FORGE_MAVEN}/{full}/forge-{full}-installer.jar"
        else:
            full = b
            url = f"{NEO_MAVEN}/{full}/neoforge-{full}-installer.jar"
        installer = os.path.join(sdir, f"{t}-installer.jar")
        download(url, installer, say, f"{t_['label']} installer {b}")
        # Installer kiểm tra mã các file nó tự nén lại. Java đời mới nén khác Java cũ nên với các
        # bản 1.x (cần đổi tên class theo mappings) phải chạy installer bằng Java 8 thì mới khớp mã.
        javas = []
        if version.startswith("1."):
            javas += [r for r in runtime.java_runtimes() if r["major"] == 8][:1]
        javas.append(runtime.pick_java(java_req))
        done, last_err = False, None
        for java in javas:
            for _ in range(2):  # lỗi mạng thì thử lại cùng bản Java một lần nữa
                say(f"Đang chạy installer {t_['label']} bằng Java {java['major']} (tải thư viện, mất vài phút)...")
                size_before = os.path.getsize(logpath) if os.path.exists(logpath) else 0
                try:
                    _run_logged([java["path"], "-jar", installer, "--installServer"], sdir, say, logpath)
                    done = True
                    break
                except UserError as e:
                    last_err = e
                    with open(logpath, encoding="utf-8", errors="replace") as f:
                        f.seek(size_before)
                        net_err = re.search(r"failed to download|timed out|Connection reset|UnknownHost", f.read(), re.I)
                    if not net_err:
                        break  # lỗi không do mạng: chuyển sang bản Java tiếp theo
                    say("Lỗi mạng khi tải thư viện, đang thử lại...")
                    time.sleep(3)
            if done:
                break
        if not done:
            raise last_err
        for f in (installer, installer + ".log", os.path.join(sdir, "run.bat")):
            if os.path.exists(f):
                os.remove(f)
        args = _parse_run_sh(sdir)
        if args:
            return {"kind": "args", "args": args, "java": java_req}, b
        jars = [j for j in glob.glob(os.path.join(sdir, f"{t}-*.jar")) if "installer" not in j]
        if not jars:
            raise UserError(f"Cài {t_['label']} xong nhưng không tìm thấy cách khởi chạy (run.sh hoặc jar).")
        return {"kind": "jar", "jar": os.path.basename(sorted(jars)[-1]), "java": java_req}, b

    if t == "bungeecord":
        _clean_jars(sdir, "BungeeCord*.jar")
        download("https://ci.md-5.net/job/BungeeCord/lastSuccessfulBuild/artifact/bootstrap/target/BungeeCord.jar",
                 os.path.join(sdir, "BungeeCord.jar"), say, "BungeeCord")
        return {"kind": "jar", "jar": "BungeeCord.jar", "java_min": t_.get("java_min")}, None

    if t == "bedrock":
        links = http_json(BEDROCK_LINKS)["result"]["links"]
        want = "serverBedrockPreviewLinux" if version == "preview" else "serverBedrockLinux"
        url = next((l["downloadUrl"] for l in links if l["downloadType"] == want), None)
        if not url:
            raise UserError("Không lấy được link tải Bedrock server.")
        real = re.search(r"bedrock-server-([\d.]+)\.zip", url)
        tmp = os.path.join(TOOLS, f"bedrock-{sid}.zip")
        download(url, tmp, say, "Bedrock server")
        keep = {"server.properties", "allowlist.json", "permissions.json", "whitelist.json"}
        say("Đang giải nén Bedrock server...")
        try:
            with zipfile.ZipFile(tmp) as z:
                for m in z.infolist():
                    name = m.filename
                    if name in keep and os.path.exists(os.path.join(sdir, name)):
                        continue  # cập nhật bản mới mà không ghi đè cấu hình cũ
                    target = os.path.realpath(os.path.join(sdir, name))
                    if not target.startswith(os.path.realpath(sdir) + os.sep):
                        continue
                    if m.is_dir():
                        os.makedirs(target, exist_ok=True)
                        continue
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    with z.open(m) as src, open(target, "wb") as dst:
                        shutil.copyfileobj(src, dst)
        finally:
            os.remove(tmp)
        os.chmod(os.path.join(sdir, "bedrock_server"), 0o755)
        return {"kind": "bedrock"}, real.group(1) if real else None

    if t == "custom":
        jars = [os.path.basename(j) for j in glob.glob(os.path.join(sdir, "*.jar"))]
        if not jars:
            raise UserError("Chưa có file jar. Vào tab Tệp tải file jar server lên rồi bật lại.")
        return {"kind": "jar", "jar": build if build in jars else sorted(jars)[0], "java": java_req}, None

    raise UserError(f"Chưa hỗ trợ cài {t}.")


def command(sid, sdir, t, launch, cfg):
    """Lệnh khởi chạy server. Trả về (cmd, env, needle, java_label)."""
    if t == "bedrock":
        exe = os.path.join(sdir, "bedrock_server")
        return [exe], {"LD_LIBRARY_PATH": sdir}, exe, None
    java = runtime.pick_java(launch.get("java"), launch.get("java_min"), cfg.get("java"))
    ram = int(cfg.get("ram_mb", 2048))
    tag = f"-Dmchost.server={sid}"
    cmd = [java["path"], f"-Xms{min(1024, ram)}M", f"-Xmx{ram}M", tag]
    if cfg.get("aikar"):
        cmd += AIKAR_FLAGS
    cmd += shlex.split(cfg.get("jvm_args") or "")
    if launch["kind"] == "jar":
        jar = launch["jar"] if os.path.isabs(launch["jar"]) else os.path.join(sdir, launch["jar"])
        if not os.path.exists(jar):
            raise UserError(f"Thiếu file {os.path.basename(jar)}. Bấm 'Cài lại' trong tab Cấu hình.")
        cmd += ["-jar", jar]
    else:
        cmd += launch["args"]
    if not TYPES[t].get("proxy"):
        cmd.append("nogui")
    return cmd, {}, tag, java["label"]
