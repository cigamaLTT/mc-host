#!/usr/bin/env python3
"""MCP server (stdio) for a helper model: run Python over a Minecraft server's files.

One tool, run_python. Questions come from players, so the code runs in its own bubblewrap sandbox: the server
folder is read-only, there is no network, and nothing else of this machine is visible.
"""
import argparse
import os
import shutil
import subprocess

import mcp_server
import world

TOOLS = [{
    "name": "run_python",
    "description": "Run a Python 3 script (standard library only) and get what it prints. Read-only: /mc/server is the "
                   "server folder (world/, logs/, mods/, usercache.json), /mc/journal.db an SQLite log of player "
                   "activity if present (open it with file:/mc/journal.db?immutable=1). 'import world' gives nbt(bytes), "
                   "entities(world_dir) yielding (dimension, entity) for every saved entity in all dimensions, "
                   "block_entities(world_dir), chunk(path, index), terrain(...), landmarks(world_dir). No network. "
                   "Limit 100 seconds, 8000 characters: print only what you need.",
    "inputSchema": mcp_server.schema(["code"], code=mcp_server.STR)}]


class Lab:
    def __init__(self, a):
        self.a = a

    def run_python(self, args):
        if not shutil.which("bwrap"):
            raise ValueError("bubblewrap is not installed; refusing to run code without a sandbox.")
        server, here = os.path.realpath(self.a.server), os.path.dirname(os.path.realpath(__file__))
        journal = os.path.join(os.path.dirname(server), "journal.db")
        box = ["bwrap", "--die-with-parent", "--new-session", "--unshare-all", "--clearenv", "--ro-bind", "/usr", "/usr",
               "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib", "/lib64",
               "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--ro-bind", server, "/mc/server",
               "--ro-bind", os.path.join(here, "world.py"), "/lib-rin/world.py"]
        if os.path.exists(journal):
            box += ["--ro-bind", journal, "/mc/journal.db"]
        for name in ("server.properties", "banned-ips.json"):
            if os.path.exists(os.path.join(server, name)):
                box += ["--ro-bind", "/dev/null", "/mc/server/" + name]
        box += ["--setenv", "PYTHONPATH", "/lib-rin", "--setenv", "PATH", "/usr/bin", "--setenv", "LANG", "C.UTF-8",
                "--setenv", "PYTHONDONTWRITEBYTECODE", "1", "--chdir", "/tmp",
                "nice", "-n", "15", "prlimit", "--as=3000000000", "--nproc=256", "python3", "-"]
        try:
            done = subprocess.run(box, input=str(args.get("code", "")), capture_output=True, text=True,
                                  errors="replace", timeout=100)
        except subprocess.TimeoutExpired:
            raise ValueError("Too slow: over 100 seconds. Narrow it down.")
        out = world.redact(done.stdout)
        if done.returncode:
            out += "\n[error]\n" + done.stderr[-1500:]
        return (out[:8000] + "\n[cut]" if len(out) > 8000 else out) or "(printed nothing)"


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--server", required=True)
    mcp_server.serve(Lab(p.parse_args()), TOOLS, "lab")
