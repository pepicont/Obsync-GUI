"""Talks to the obsync service: reads state/config, starts actions asynchronously.

Everything that may take time (systemctl, rclone, obsync) runs through
Gio.Subprocess with callbacks, so the window never freezes.
"""

import json
import os
import shutil
from pathlib import Path

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

from obsync import config, paths, state  # noqa: E402

ACTIONS = ("sync", "confirm-deletes", "check", "repair-preview", "repair")
STOPPABLE_UNITS = ["obsync@sync.service", "obsync@confirm-deletes.service", "obsync@check.service"]

REMOTE_TYPE_NAMES = {
    "drive": "Google Drive", "onedrive": "OneDrive", "dropbox": "Dropbox", "box": "Box",
    "pcloud": "pCloud", "mega": "MEGA", "s3": "S3", "b2": "Backblaze B2", "sftp": "SFTP",
    "webdav": "WebDAV", "protondrive": "Proton Drive",
}


def obsync_bin() -> str:
    repo_bin = Path(__file__).resolve().parent.parent.parent / "bin" / "obsync"
    if repo_bin.exists():
        return str(repo_bin)
    return shutil.which("obsync") or str(Path.home() / ".local" / "bin" / "obsync")


def run(argv: list[str], callback=None) -> Gio.Subprocess | None:
    """Run argv asynchronously; callback(ok, stdout, stderr) on the main loop."""
    try:
        proc = Gio.Subprocess.new(argv, Gio.SubprocessFlags.STDOUT_PIPE |
                                  Gio.SubprocessFlags.STDERR_PIPE)
    except GLib.Error as exc:
        if callback:
            GLib.idle_add(lambda: callback(False, "", exc.message) and False)
        return None

    def done(p, res):
        try:
            _, out, err = p.communicate_utf8_finish(res)
            ok = p.get_successful()
        except GLib.Error as exc:
            ok, out, err = False, "", exc.message
        if callback:
            callback(ok, out or "", err or "")

    proc.communicate_utf8_async(None, None, done)
    return proc


class Backend:
    def __init__(self, on_change):
        self.on_change = on_change
        self.state = state.read()
        self.config = None
        self.config_error = None
        self.remote_types: dict[str, str] = {}
        self.auto_on: bool | None = None
        self.watch_on = False
        self.next_run_us: int | None = None
        self.units_installed: bool | None = None
        self._direct_procs: list[Gio.Subprocess] = []
        self._reload_id = 0
        self.reload()
        self._watch()
        self.refresh_remote_types()
        self.refresh_timer()

    # ------------------------------------------------------------------ reading
    def reload(self) -> None:
        self.state = state.read()
        try:
            self.config = config.load()
            self.config_error = None
        except config.ConfigMissing:
            self.config, self.config_error = None, None
        except config.ConfigError as exc:
            self.config, self.config_error = None, str(exc)
        if self.state.get("auto_sync") is not None and self.auto_on is None:
            self.auto_on = self.state["auto_sync"]
        if self.state.get("sync_on_change") is not None:
            self.watch_on = self.state["sync_on_change"]

    def _watch(self) -> None:
        self._monitors = []
        for directory in (paths.state_dir(), paths.config_dir()):
            directory.mkdir(parents=True, exist_ok=True)
            mon = Gio.File.new_for_path(str(directory)).monitor_directory(
                Gio.FileMonitorFlags.WATCH_MOVES, None)
            mon.connect("changed", self._on_file_changed)
            self._monitors.append(mon)

    def _on_file_changed(self, _mon, file, other, _event):
        names = {f.get_basename() for f in (file, other) if f}
        if names & {"state.json", "config.json"} and not self._reload_id:
            self._reload_id = GLib.timeout_add(120, self._do_reload)

    def _do_reload(self):
        self._reload_id = 0
        self.reload()
        self.on_change()
        return GLib.SOURCE_REMOVE

    def vault(self) -> dict | None:
        if not self.config:
            return None
        try:
            return config.active_vault(self.config, self.state.get("vault"))
        except config.ConfigError:
            return self.config["vaults"][0]

    def remote_label(self, vault: dict | None) -> str:
        if not vault:
            return ""
        remote = vault["remote"]
        if remote.startswith("/"):
            return ""
        return REMOTE_TYPE_NAMES.get(self.remote_types.get(remote.split(":")[0], ""), "")

    # --------------------------------------------------------------- refreshes
    def refresh_remote_types(self, callback=None) -> None:
        if not shutil.which("rclone"):
            return

        def done(ok, out, _err):
            if ok:
                self.remote_types = {}
                for line in out.splitlines():
                    parts = line.split()
                    if len(parts) >= 2:
                        self.remote_types[parts[0].rstrip(":")] = parts[1]
            if callback:
                callback(ok)
            self.on_change()
        run(["rclone", "listremotes", "--long"], done)

    def refresh_timer(self) -> None:
        def enabled_done(ok, out, _err):
            answer = out.strip()
            if answer:
                self.auto_on = answer == "enabled"
                self.units_installed = answer not in ("not-found",)
            self.on_change()

        def watch_done(ok, out, _err):
            answer = out.strip()
            if answer:
                self.watch_on = answer == "enabled"
                self.on_change()

        def timers_done(ok, out, _err):
            try:
                data = json.loads(out)
                self.next_run_us = int(data[0]["next"]) if data and data[0].get("next") else None
            except (ValueError, KeyError, IndexError, TypeError):
                self.next_run_us = None
            self.on_change()

        run(["systemctl", "--user", "is-enabled", "obsync.timer"], enabled_done)
        run(["systemctl", "--user", "is-enabled", "obsync-watch.service"], watch_done)
        run(["systemctl", "--user", "list-timers", "obsync.timer", "--all", "--output=json"],
            timers_done)

    # ------------------------------------------------------------------ actions
    def start(self, action: str, on_error=None) -> None:
        """Start an action through systemd; without the units, run obsync directly."""
        assert action in ACTIONS

        def done(ok, _out, err):
            if not ok:
                self._start_direct(action, on_error)

        run(["systemctl", "--user", "start", "--no-block", f"obsync@{action}.service"], done)

    def _start_direct(self, action: str, on_error=None) -> None:
        argv = [obsync_bin(), action]
        try:
            proc = Gio.Subprocess.new(argv, Gio.SubprocessFlags.STDERR_PIPE)
        except GLib.Error as exc:
            if on_error:
                on_error(exc.message)
            return
        self._direct_procs.append(proc)

        def finished(p, res):
            try:
                p.wait_finish(res)
            except GLib.Error:
                pass
            if p in self._direct_procs:
                self._direct_procs.remove(p)
            # 75 = busy, 77 = refused: report refusals
            if p.get_if_exited() and p.get_exit_status() == 77 and on_error:
                on_error("refused")
        proc.wait_async(None, finished)

    def cancel(self) -> None:
        run(["systemctl", "--user", "stop", *STOPPABLE_UNITS])
        for proc in list(self._direct_procs):
            proc.send_signal(15)

    def obsync(self, args: list[str], callback=None) -> None:
        def done(ok, out, err):
            self.reload()
            self.on_change()
            if callback:
                callback(ok, out, err)
        run([obsync_bin(), *args], done)

    @staticmethod
    def extension_installed() -> bool:
        data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
        return (data / "gnome-shell" / "extensions" / "obsync-gui@pepicont.github.io").is_dir()

    @staticmethod
    def timer_installed() -> bool:
        return (paths.systemd_user_dir() / "obsync.timer").exists()

    def set_auto(self, on: bool, callback=None) -> None:
        def done(ok, out, err):
            self.refresh_timer()
            if callback:
                callback(ok, err)
        self.obsync(["auto", "on" if on else "off"], done)

    def set_on_change(self, on: bool, callback=None) -> None:
        def done(ok, out, err):
            self.refresh_timer()
            if callback:
                callback(ok, err)
        self.obsync(["on-change", "on" if on else "off"], done)

    def set_interval(self, minutes: int, callback=None) -> None:
        def done(ok, out, err):
            self.refresh_timer()
            if callback:
                callback(ok, err)
        self.obsync(["interval", str(minutes)], done)

    def save_config(self, cfg: dict) -> None:
        config.save(cfg)
        for vault in cfg["vaults"]:
            config.ensure_filters(vault)
        self.reload()
        self.on_change()


def last_periodic_backup_text(backend) -> str:
    from obsync import actions
    from . import fmt
    from .i18n import _
    vault = backend.vault()
    if not vault or not backend.config:
        return ""
    try:
        ts = actions.last_periodic_backup(vault, backend.config)
    except OSError:
        ts = None
    if ts is None:
        return _("No periodic backup yet")
    from datetime import datetime
    return _("Last one: %s") % fmt.relative(datetime.fromtimestamp(ts).astimezone())


def open_uri(uri: str) -> None:
    Gio.AppInfo.launch_default_for_uri_async(uri, None, None, None, None)


def open_path(path: str) -> None:
    open_uri(Gio.File.new_for_path(path).get_uri())


def open_in_obsidian(path: str) -> None:
    if Gio.AppInfo.get_default_for_uri_scheme("obsidian"):
        open_uri("obsidian://open?path=" + GLib.uri_escape_string(path, None, False))
    else:
        open_path(path)
