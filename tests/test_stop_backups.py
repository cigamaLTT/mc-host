"""Exercise real backup archives and stop handling using an isolated tiny server."""
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from mchost import backups, monitor, servers


class StopBackupTests(unittest.TestCase):
    sid = "test-stop-backup"

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.maps = self.root / "maps"
        self.saved = self.root / "backups"
        self.server = self.maps / self.sid / "server"
        (self.server / "world").mkdir(parents=True)
        self.level = self.server / "world/level.dat"
        self.level.write_bytes(b"world before stop")
        self.config = {"type": "vanilla", "version": "26.2", "backup_on_stop": True, "backup_keep": 1}
        self.config_path = self.server.parent / "config.json"
        self.state_path = self.server.parent / "state.json"
        self.config_path.write_text(json.dumps(self.config))
        (self.server.parent / "meta.json").write_text(json.dumps({"name": "Stop backup test"}))
        self.new_run(1)
        self.clean_log()
        for name, value in [("SERVERS", str(self.maps))]:
            p = patch.object(servers, name, value); p.start(); self.addCleanup(p.stop)
        p = patch.object(backups, "BACKUPS", str(self.saved)); p.start(); self.addCleanup(p.stop)
        self.addCleanup(monitor._LAST_RUNNING.clear)
        self.addCleanup(servers.STOPPING.clear)
        self.addCleanup(monitor.STATS.clear)
        monitor._LAST_RUNNING.clear()
        monitor.STATS.clear()
        servers.STOPPING.clear()

    def new_run(self, number):
        self.state_path.write_text(json.dumps({"pid": 999999999, "started": number}))

    def clean_log(self):
        (self.server / "console.log").write_text("===== MC Host: bật server test =====\nStopping server\nAll dimensions are saved\n")

    @property
    def auto(self):
        return self.saved / self.sid / backups.AUTOSAVE_NAME

    def archive(self, name, data=b"manual backup"):
        directory = Path(backups.bdir(self.sid))
        with zipfile.ZipFile(directory / name, "w") as z:
            z.writestr("world/level.dat", data)

    def test_repeated_stops_replace_one_archive_and_preserve_manual_history(self):
        for name in ["20260101-manual.zip", "20260102-manual.zip"]:
            self.archive(name)
        before = {p.name: p.read_bytes() for p in self.auto.parent.glob("*.zip")}
        self.assertEqual(backups.after_stop(self.sid), "autosave.zip")
        self.level.write_bytes(b"updated world")
        self.new_run(2)
        self.assertEqual(backups.after_stop(self.sid), "autosave.zip")
        self.assertEqual(len(list(self.auto.parent.glob("autosave*.zip"))), 1)
        with zipfile.ZipFile(self.auto) as z:
            self.assertIsNone(z.testzip())
            self.assertEqual(z.read("world/level.dat"), b"updated world")
            self.assertNotIn("console.log", z.namelist())
        for name, data in before.items():
            self.assertEqual((self.auto.parent / name).read_bytes(), data)
        self.assertFalse(list(self.auto.parent.glob("*.part")))

    def test_duplicate_notification_does_not_resave_same_run(self):
        backups.after_stop(self.sid)
        saved = self.auto.read_bytes()
        self.level.write_bytes(b"must not replace on duplicate event")
        self.assertIsNone(backups.after_stop(self.sid))
        self.assertEqual(self.auto.read_bytes(), saved)

    def test_failure_keeps_previous_autosave_and_removes_partial_file(self):
        backups.after_stop(self.sid)
        saved = self.auto.read_bytes()
        self.new_run(2)
        with patch.object(zipfile.ZipFile, "write", side_effect=PermissionError("cannot read world")):
            with self.assertRaises(PermissionError):
                backups.after_stop(self.sid)
        self.assertEqual(self.auto.read_bytes(), saved)
        self.assertFalse(list(self.auto.parent.glob("*.part")))
        self.assertNotIn("autosaved_run", json.loads(self.state_path.read_text()))

    def test_manual_retention_keeps_autosave_separate(self):
        backups.after_stop(self.sid)
        self.archive("20260101-manual.zip")
        self.archive("20260102-manual.zip")
        backups.prune(self.sid, 1)
        self.assertEqual({p.name for p in self.auto.parent.glob("*.zip")}, {"autosave.zip", "20260102-manual.zip"})

    def test_disabled_and_crashed_stops_do_not_write_autosave(self):
        self.config["backup_on_stop"] = False
        self.config_path.write_text(json.dumps(self.config))
        self.assertIsNone(backups.after_stop(self.sid))
        self.config["backup_on_stop"] = True
        self.config_path.write_text(json.dumps(self.config))
        (self.server / "console.log").write_text("===== MC Host: bật server test =====\nOut of memory\n")
        self.assertIsNone(backups.after_stop(self.sid))
        self.assertFalse(self.auto.exists())

    def test_live_server_cannot_replace_stop_autosave(self):
        state = json.loads(self.state_path.read_text())
        with patch.object(servers, "status", return_value=(state, True, False)):
            with self.assertRaises(ValueError):
                backups.create(self.sid, automatic=True)
        self.assertFalse(self.auto.exists())

    def test_app_stop_saves_after_clean_exit(self):
        state = json.loads(self.state_path.read_text())
        real_status = servers.status
        calls = []

        def status(sid):
            calls.append(sid)
            return (state, True, False) if len(calls) == 1 else real_status(sid)

        with patch.object(servers, "status", side_effect=status), patch.object(servers, "send_command"):
            servers._stop_job(self.sid, lambda msg: None)
        self.assertTrue(self.auto.exists())

    def test_forced_app_stop_keeps_previous_autosave(self):
        backups.after_stop(self.sid)
        saved = self.auto.read_bytes()
        self.new_run(2)
        state = json.loads(self.state_path.read_text())
        with patch.object(servers, "status", return_value=(state, True, False)), patch.object(servers, "kill"):
            servers._stop_job(self.sid, lambda msg: None, kill_now=True)
        self.assertEqual(self.auto.read_bytes(), saved)

    def test_in_game_stop_uses_existing_monitor_and_saves_once(self):
        monitor._LAST_RUNNING.add(self.sid)

        def run_job(sid, kind, fn, *args):
            return fn(sid, lambda message: None, *args)

        with patch.object(servers, "run_job", side_effect=run_job):
            monitor._tick()
            saved = self.auto.read_bytes()
            self.level.write_bytes(b"duplicate monitor poll")
            monitor._tick()
        self.assertEqual(self.auto.read_bytes(), saved)
        self.assertEqual(json.loads(self.state_path.read_text())["last_exit"], "stopped")

    def test_monitor_crash_does_not_replace_autosave(self):
        backups.after_stop(self.sid)
        saved = self.auto.read_bytes()
        self.new_run(2)
        (self.server / "console.log").write_text("===== MC Host: bật server test =====\nCrash\n")
        monitor._LAST_RUNNING.add(self.sid)
        monitor._tick()
        self.assertEqual(self.auto.read_bytes(), saved)
        self.assertEqual(json.loads(self.state_path.read_text())["last_exit"], "crash")


if __name__ == "__main__":
    unittest.main()
