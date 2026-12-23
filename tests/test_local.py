"""End-to-end tests of `obsync` with two local test folders (no real vault, no cloud).

Run:  python3 -m unittest -v tests/test_local.py

Each test class gets throw-away XDG dirs and an empty rclone config, so
nothing touches the user's real configuration, vault or rclone.conf.
"""

import fcntl
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
OBSYNC = REPO / "bin" / "obsync"


class Env:
    def __init__(self):
        self.root = Path(tempfile.mkdtemp(prefix="obsync-test-"))
        self.local = self.root / "vault"
        self.remote = self.root / "remote"
        self.local.mkdir()
        self.remote.mkdir()
        rclone_conf = self.root / "rclone.conf"
        rclone_conf.write_text("")
        self.env = {
            **os.environ,
            "XDG_CONFIG_HOME": str(self.root / "config"),
            "XDG_STATE_HOME": str(self.root / "state"),
            "XDG_DATA_HOME": str(self.root / "data"),
            "XDG_CACHE_HOME": str(self.root / "cache"),
            "RCLONE_CONFIG": str(rclone_conf),
        }

    def run(self, *args, check=None):
        proc = subprocess.run([str(OBSYNC), *args], env=self.env, capture_output=True,
                              text=True, timeout=120)
        if check is not None and proc.returncode != check:
            raise AssertionError(f"obsync {' '.join(args)} -> {proc.returncode}, "
                                 f"expected {check}\n{proc.stderr}")
        return proc

    def state(self):
        return json.loads((self.root / "state" / "obsync-gui" / "state.json").read_text())

    def write(self, side: Path, rel: str, text: str):
        path = side / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def cleanup(self):
        shutil.rmtree(self.root, ignore_errors=True)


class FullFlow(unittest.TestCase):
    """Ordered scenario: first run -> repair -> sync -> conflict -> mass delete."""

    @classmethod
    def setUpClass(cls):
        cls.e = Env()
        e = cls.e
        for i in range(1, 13):
            e.write(e.local, f"notas/n{i:02}.md", f"nota {i}\n")
        e.write(e.local, "04 - Assets/foto.png", "PNG" * 100)
        e.write(e.local, ".obsidian/app.json", "{}")
        e.write(e.local, ".obsidian/workspace.json", "{\"local\": 1}")
        e.write(e.local, ".obsidian/workspace.json..path1", "{}")
        e.write(e.local, ".trash/borrada.md", "x")
        e.write(e.remote, "solo-en-remoto.md", "remoto\n")
        e.write(e.local, "compartida.md", "vieja en la compu\n")
        os.utime(e.local / "compartida.md", (time.time() - 3600, time.time() - 3600))
        e.write(e.remote, "compartida.md", "nueva en drive\n")
        e.run("init", "--local", str(e.local), "--remote", str(e.remote), "--name", "Test Vault",
              check=0)

    @classmethod
    def tearDownClass(cls):
        cls.e.cleanup()

    def test_01_first_sync_needs_repair(self):
        self.e.run("sync", check=1)
        st = self.e.state()
        self.assertEqual(st["estado"], "necesita_reparar")
        self.assertEqual(st["historial"][0]["resultado"], "necesita_reparar")

    def test_02_repair_without_preview_is_refused(self):
        proc = self.e.run("repair", check=77)
        self.assertIn("sin_simulacion", proc.stderr)
        self.assertFalse((self.e.remote / "notas").exists())

    def test_03_repair_preview(self):
        self.e.run("repair-preview", check=0)
        st = self.e.state()
        rep = st["reparacion"]
        self.assertEqual(st["estado"], "necesita_reparar")
        # to local: solo-en-remoto.md + compartida.md (newer on the remote, overwrites)
        self.assertEqual(rep["a_local"], 2)
        self.assertEqual(rep["pisa_local"], ["compartida.md"])
        self.assertEqual(rep["nuevos_local"], ["solo-en-remoto.md"])
        # to remote: 12 notes + png + .obsidian/app.json (workspace and .trash filtered)
        self.assertEqual(rep["a_remoto"], 14)
        self.assertEqual(rep["pisa_remoto"], [])
        self.assertTrue(Path(rep["backup"]).is_file())
        self.assertFalse((self.e.remote / "notas").exists(), "dry run must not copy")

    def test_04_repair(self):
        self.e.run("repair", check=0)
        st = self.e.state()
        self.assertEqual(st["estado"], "ok")
        self.assertIsNone(st["reparacion"])
        self.assertTrue((self.e.remote / "notas/n01.md").exists())
        self.assertTrue((self.e.local / "solo-en-remoto.md").exists())
        self.assertEqual((self.e.local / "compartida.md").read_text(), "nueva en drive\n")
        # filters: workspace files and .trash never travel
        self.assertFalse((self.e.remote / ".obsidian/workspace.json").exists())
        self.assertFalse((self.e.remote / ".obsidian/workspace.json..path1").exists())
        self.assertFalse((self.e.remote / ".trash").exists())
        self.assertTrue((self.e.remote / ".obsidian/app.json").exists())
        # the token is single use
        self.e.run("repair", check=77)

    def test_05_normal_sync(self):
        self.e.write(self.e.local, "notas/nueva.md", "hola\n")
        self.e.run("sync", check=0)
        st = self.e.state()
        self.assertEqual(st["estado"], "ok")
        self.assertTrue((self.e.remote / "notas/nueva.md").exists())
        self.assertIsNotNone(st["ultimo_exito"])
        self.assertEqual(st["historial"][0]["detalle"]["subidos"], {"notas": 1, "fotos": 0, "otros": 0})

    def test_06_conflict_keeps_both(self):
        self.e.write(self.e.local, "notas/n01.md", "editada en la compu\n")
        time.sleep(1.1)
        self.e.write(self.e.remote, "notas/n01.md", "editada en drive (más nueva)\n")
        self.e.run("sync", check=0)
        st = self.e.state()
        self.assertEqual(st["estado"], "conflicto")
        self.assertIn("notas/n01.conflict1.md", st["conflictos"])
        self.assertEqual(st["historial"][0]["resultado"], "conflicto")
        self.assertEqual(st["historial"][0]["detalle"]["conflictos"], ["n01.conflict1.md"])
        for side in (self.e.local, self.e.remote):
            self.assertEqual((side / "notas/n01.md").read_text(), "editada en drive (más nueva)\n")
            self.assertEqual((side / "notas/n01.conflict1.md").read_text(),
                             "editada en la compu\n")

    def test_07_conflict_clears_when_resolved(self):
        (self.e.local / "notas/n01.conflict1.md").unlink()
        self.e.run("sync", check=0)
        st = self.e.state()
        self.assertEqual(st["estado"], "ok")
        self.assertEqual(st["conflictos"], [])
        self.assertFalse((self.e.remote / "notas/n01.conflict1.md").exists())

    def test_08_mass_delete_aborts(self):
        for i in range(2, 9):
            (self.e.local / f"notas/n{i:02}.md").unlink()
        self.e.run("sync", check=1)
        st = self.e.state()
        self.assertEqual(st["estado"], "confirmar_borrado")
        pend = st["borrado_pendiente"]
        self.assertEqual(pend["cantidad"], 7)
        self.assertGreater(pend["total"], 7)
        self.assertEqual(len(pend["archivos"]), 7)
        self.assertTrue((self.e.remote / "notas/n02.md").exists(), "nothing deleted yet")

    def test_09_cancel_deletes(self):
        self.e.run("cancel-deletes", check=0)
        st = self.e.state()
        self.assertEqual(st["estado"], "error")
        self.assertEqual(st["ultimo_error"]["codigo"], "borrado_cancelado")
        self.e.run("confirm-deletes", check=77)
        self.assertTrue((self.e.remote / "notas/n02.md").exists())

    def test_10_confirm_deletes_runs_once(self):
        self.e.run("sync", check=1)
        self.assertEqual(self.e.state()["estado"], "confirmar_borrado")
        self.e.run("confirm-deletes", check=0)
        st = self.e.state()
        self.assertEqual(st["estado"], "ok")
        self.assertIsNone(st["borrado_pendiente"])
        self.assertFalse((self.e.remote / "notas/n02.md").exists())
        # the next mass delete is blocked again (the 100 % was only for that run)
        for i in range(9, 13):
            (self.e.local / f"notas/n{i:02}.md").unlink()
        self.e.run("sync", check=1)
        self.assertEqual(self.e.state()["estado"], "confirmar_borrado")
        self.e.run("confirm-deletes", check=0)

    def test_11_check(self):
        self.e.run("check", check=0)
        st = self.e.state()
        self.assertTrue(st["chequeo"]["iguales"])
        self.e.write(self.e.remote, "solo-drive.md", "x")
        self.e.write(self.e.local, "solo-compu.md", "y")
        self.e.run("check", check=0)
        chk = self.e.state()["chequeo"]
        self.assertFalse(chk["iguales"])
        self.assertEqual(chk["solo_remoto"], ["solo-drive.md"])
        self.assertEqual(chk["solo_local"], ["solo-compu.md"])
        self.assertFalse((self.e.local / "solo-drive.md").exists(), "check changes nothing")
        self.e.run("sync", check=0)

    def test_12_lock(self):
        lock = self.e.root / "state" / "obsync-gui" / "obsync.lock"
        with open(lock, "a") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            proc = self.e.run("sync")
        self.assertEqual(proc.returncode, 75)
        self.e.run("sync", check=0)

    def test_13_backups_keep_three(self):
        for _ in range(3):
            self.e.run("repair-preview", check=0)
            time.sleep(1.1)
        backups = list((self.e.root / "data" / "obsync-gui" / "backups").glob("*.tar.gz"))
        self.assertEqual(len(backups), 3)

    def test_14_filters_change_needs_repair(self):
        cfg_path = self.e.root / "config" / "obsync-gui" / "config.json"
        cfg = json.loads(cfg_path.read_text())
        cfg["vaults"][0]["sync_obsidian"] = False
        cfg_path.write_text(json.dumps(cfg))
        self.e.run("sync", check=1)
        self.assertEqual(self.e.state()["estado"], "necesita_reparar")
        # a preview made before the change is not valid any more
        cfg["vaults"][0]["sync_obsidian"] = True
        cfg_path.write_text(json.dumps(cfg))

    def test_15_history_is_bounded(self):
        st = self.e.state()
        self.assertLessEqual(len(st["historial"]), 20)
        self.assertTrue(all("accion" in h for h in st["historial"]))


class ClearLog(unittest.TestCase):
    def test_clear_log(self):
        e = Env()
        try:
            e.write(e.local, "a.md", "a")
            e.run("init", "--local", str(e.local), "--remote", str(e.remote), check=0)
            e.run("repair-preview", check=0)
            e.run("repair", check=0)
            e.run("sync", check=0)
            logs = e.root / "state" / "obsync-gui" / "logs"
            self.assertTrue(e.state()["historial"])
            self.assertTrue(list(logs.glob("*.log.json")))
            e.run("clear-log", check=0)
            st = e.state()
            self.assertEqual(st["historial"], [])
            self.assertEqual(st["estado"], "ok")
            self.assertEqual(list(logs.glob("*.log.json")), [])
            self.assertTrue((e.local / "a.md").exists())
            e.run("sync", check=0)  # still works and logs again
            self.assertEqual(len(e.state()["historial"]), 1)
        finally:
            e.cleanup()


class PeriodicBackup(unittest.TestCase):
    def setUp(self):
        self.e = Env()
        e = self.e
        e.write(e.local, "a.md", "a")
        e.run("init", "--local", str(e.local), "--remote", str(e.remote), check=0)
        e.run("repair-preview", check=0)
        e.run("repair", check=0)
        self.cfg_path = e.root / "config" / "obsync-gui" / "config.json"
        self.dest = e.root / "mis-copias"

    def tearDown(self):
        self.e.cleanup()

    def set_backup(self, **bk):
        cfg = json.loads(self.cfg_path.read_text())
        cfg["backup"] = bk
        self.cfg_path.write_text(json.dumps(cfg))

    def autos(self):
        return sorted(self.dest.glob("*-auto-*.tar.gz")) if self.dest.exists() else []

    def test_off_by_default(self):
        self.e.run("sync", check=0)
        self.assertEqual(self.autos(), [])

    def test_backup_when_due_then_waits(self):
        self.set_backup(enabled=True, days=7, dir=str(self.dest))
        self.e.run("sync", check=0)
        self.assertEqual(len(self.autos()), 1)
        st = self.e.state()
        self.assertIsNotNone(st["ultimo_backup"])
        self.assertEqual([h["accion"] for h in st["historial"][:2]], ["sync", "backup"])
        self.e.run("sync", check=0)  # not due yet
        self.assertEqual(len(self.autos()), 1)
        # pretend the last one is 8 days old
        old = time.time() - 8 * 86400
        os.utime(self.autos()[0], (old, old))
        time.sleep(1.1)
        self.e.run("sync", check=0)
        self.assertEqual(len(self.autos()), 2)

    def test_keeps_three_and_not_mixed_with_repair(self):
        self.set_backup(enabled=True, days=1, dir=str(self.dest))
        for _ in range(4):
            for p in self.autos():
                os.utime(p, (time.time() - 2 * 86400,) * 2)
            time.sleep(1.1)
            self.e.run("sync", check=0)
        self.assertEqual(len(self.autos()), 3)
        repair_backups = list((self.e.root / "data" / "obsync-gui" / "backups").glob("*.tar.gz"))
        self.assertEqual(len(repair_backups), 1)

    def test_dir_inside_vault_rejected(self):
        self.set_backup(enabled=True, days=7, dir=str(self.e.local / "copias"))
        self.assertEqual(self.e.run("sync").returncode, 78)

    def test_failing_backup_does_not_block_sync(self):
        blocker = self.e.root / "archivo"
        blocker.write_text("x")
        self.set_backup(enabled=True, days=7, dir=str(blocker / "sub"))
        self.e.write(self.e.local, "b.md", "b")
        self.e.run("sync", check=0)
        self.assertTrue((self.e.remote / "b.md").exists())
        hist = self.e.state()["historial"]
        self.assertEqual(hist[1]["accion"], "backup")
        self.assertEqual(hist[1]["resultado"], "error")


class TimerInterval(unittest.TestCase):
    def test_dropin_keeps_the_run_after_login(self):
        e = Env()
        try:
            # a stub systemctl: the real user manager must not be touched
            stub = e.root / "stub"
            stub.mkdir()
            (stub / "systemctl").write_text("#!/bin/sh\nexit 0\n")
            (stub / "systemctl").chmod(0o755)
            e.env["PATH"] = f"{stub}:{e.env['PATH']}"
            e.run("init", "--local", str(e.local), "--remote", str(e.remote), check=0)
            e.run("interval", "15", check=0)
            text = (e.root / "config/systemd/user/obsync.timer.d/interval.conf").read_text()
            reset = text.index("OnUnitActiveSec=\n")
            self.assertGreater(text.index("OnStartupSec=1min"), reset)
            self.assertGreater(text.index("OnUnitActiveSec=15min"), reset)
        finally:
            e.cleanup()


class TopBarIcon(unittest.TestCase):
    def test_on_off(self):
        e = Env()
        try:
            e.run("init", "--local", str(e.local), "--remote", str(e.remote), check=0)
            self.assertEqual(e.run("icon", "status", check=0).stdout.strip(), "on")
            e.run("icon", "off", check=0)
            self.assertEqual(e.run("icon", "status", check=0).stdout.strip(), "off")
            cfg = json.loads((e.root / "config" / "obsync-gui" / "config.json").read_text())
            self.assertIs(cfg["show_icon"], False)
            e.run("icon", "on", check=0)
            self.assertEqual(e.run("icon", "status", check=0).stdout.strip(), "on")
        finally:
            e.cleanup()


class SyncOnChange(unittest.TestCase):
    def test_modes_exclude_each_other(self):
        e = Env()
        try:
            # a stub systemctl that remembers which units are enabled
            stub = e.root / "stub"
            stub.mkdir()
            units = e.root / "enabled"
            units.mkdir()
            (stub / "systemctl").write_text(
                "#!/bin/sh\nshift\n"
                f'case "$1" in enable) touch "{units}/$3" ;; disable) rm -f "{units}/$3" ;;\n'
                f'is-enabled) [ -e "{units}/$2" ] && echo enabled || echo disabled ;; esac\n')
            (stub / "systemctl").chmod(0o755)
            e.env["PATH"] = f"{stub}:{e.env['PATH']}"
            e.run("init", "--local", str(e.local), "--remote", str(e.remote), check=0)
            e.run("auto", "on", check=0)
            e.run("on-change", "on", check=0)
            self.assertEqual(sorted(p.name for p in units.iterdir()), ["obsync-watch.service"])
            self.assertFalse(e.state()["auto_sync"])
            self.assertTrue(e.state()["sync_on_change"])
            e.run("auto", "on", check=0)
            self.assertEqual(sorted(p.name for p in units.iterdir()), ["obsync.timer"])
            e.run("auto", "off", check=0)
            self.assertEqual(list(units.iterdir()), [])
        finally:
            e.cleanup()

    def test_watcher_syncs_after_changes_only(self):
        e = Env()
        proc = None
        try:
            e.run("init", "--local", str(e.local), "--remote", str(e.remote), check=0)
            e.write(e.local, "first.md", "hello")
            e.run("repair-preview", check=0)
            e.run("repair", check=0)
            e.env.update(OBSYNC_WATCH_QUIET="2", OBSYNC_WATCH_COMMAND=str(REPO / "bin" / "obsync"))
            log = e.root / "watch.log"
            with open(log, "w") as out:
                proc = subprocess.Popen([str(REPO / "bin" / "obsync"), "watch"], env=e.env,
                                        stdout=out, stderr=subprocess.STDOUT)

            def runs():
                return log.read_text().count("sync: ")

            def wait_for(cond, seconds=40):
                end = time.monotonic() + seconds
                while time.monotonic() < end:
                    if cond():
                        return True
                    time.sleep(0.3)
                return False

            self.assertTrue(wait_for(lambda: runs() >= 1), log.read_text())  # on start
            time.sleep(5)
            quiet = runs()
            (e.local / "new-folder").mkdir()
            (e.local / "new-folder" / "new.md").write_text("inside a folder made just now")
            self.assertTrue(wait_for(lambda: (e.remote / "new-folder" / "new.md").exists()),
                            log.read_text())
            time.sleep(8)
            settled = runs()
            self.assertGreater(settled, quiet)
            (e.local / ".obsidian").mkdir(exist_ok=True)
            time.sleep(8)
            before = runs()
            (e.local / ".obsidian" / "workspace.json").write_text("{}")  # filtered: ignored
            time.sleep(8)
            self.assertEqual(runs(), before, log.read_text())
        finally:
            if proc:
                proc.terminate()
                proc.wait(10)
            e.cleanup()


class WatchOffline(unittest.TestCase):
    """The watcher keeps retrying while the remote is unreachable, then catches up."""

    def test_retries_until_the_connection_is_back(self):
        import socket
        e = Env()
        proc = server = None
        try:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            password = subprocess.run(["rclone", "obscure", "x"], capture_output=True,
                                      text=True, env=e.env, check=True).stdout.strip()
            remote = f":sftp,host=127.0.0.1,port={port},user=t,pass={password}:"

            def serve():
                return subprocess.Popen(
                    ["rclone", "serve", "sftp", str(e.remote), "--addr", f"127.0.0.1:{port}",
                     "--no-auth"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    env=e.env)

            def wait_for(cond, seconds=60):
                end = time.monotonic() + seconds
                while time.monotonic() < end:
                    if cond():
                        return True
                    time.sleep(0.3)
                return False

            server = serve()
            time.sleep(2)
            e.write(e.local, "first.md", "hello")
            e.run("init", "--local", str(e.local), "--remote", remote, check=0)
            e.run("repair-preview", check=0)
            e.run("repair", check=0)

            e.env.update(OBSYNC_WATCH_QUIET="2", OBSYNC_WATCH_RETRY="4",
                         OBSYNC_WATCH_COMMAND=str(OBSYNC))
            log = e.root / "watch.log"
            with open(log, "w") as out:
                proc = subprocess.Popen([str(OBSYNC), "watch"], env=e.env, stdout=out,
                                        stderr=subprocess.STDOUT)
            text = lambda: log.read_text()
            self.assertTrue(wait_for(lambda: "sync: " in text()), text())  # sync at start
            time.sleep(3)

            server.terminate()                  # connection lost
            server.wait(10)
            time.sleep(1)
            e.write(e.local, "while-offline.md", "written without internet")
            self.assertTrue(wait_for(lambda: text().count("sync: sin_conexion") >= 3), text())
            self.assertFalse((e.remote / "while-offline.md").exists())
            self.assertEqual(e.state()["estado"], "sin_conexion")
            tries = text().count("sync: sin_conexion")

            server = serve()                    # connection back
            self.assertTrue(wait_for(lambda: (e.remote / "while-offline.md").exists()), text())
            self.assertTrue(wait_for(lambda: e.state()["estado"] == "ok"), text())
            time.sleep(10)                      # and it stops retrying
            oks = text().count("sync: ok")
            time.sleep(10)
            self.assertEqual(text().count("sync: ok"), oks, text())
            self.assertGreater(tries, 2)
        finally:
            for p in (proc, server):
                if p:
                    p.terminate()
                    try:
                        p.wait(10)
                    except subprocess.TimeoutExpired:
                        p.kill()
            e.cleanup()


class Offline(unittest.TestCase):
    def test_unreachable_remote(self):
        e = Env()
        try:
            e.write(e.local, "a.md", "a")
            e.run("init", "--local", str(e.local),
                  "--remote", ":sftp,host=127.0.0.1,port=1:vault", check=0)
            e.run("sync", check=1)
            self.assertEqual(e.state()["estado"], "sin_conexion")
        finally:
            e.cleanup()


class NoConfig(unittest.TestCase):
    def test_missing_config(self):
        e = Env()
        try:
            e.run("sync", check=78)
        finally:
            e.cleanup()


if __name__ == "__main__":
    unittest.main()
