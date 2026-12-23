"""`obsync watch`: sync only after the vault changes (obsync-watch.service).

Uses inotify through ctypes, so no extra dependency. It syncs once when it
starts (login, or when the mode is turned on) to bring what changed in the
cloud, and then only after local changes have been quiet for a while. There is
no periodic check of the cloud: that is what the timer mode is for.
"""

import ctypes
import ctypes.util
import fcntl
import os
import select
import struct
import subprocess
import time

from . import config, paths, state

QUIET = float(os.environ.get("OBSYNC_WATCH_QUIET", "30"))      # seconds without changes
MAX_WAIT = float(os.environ.get("OBSYNC_WATCH_MAX", "600"))    # sync anyway while editing
RETRY = float(os.environ.get("OBSYNC_WATCH_RETRY", "300"))     # offline or busy

IN_MODIFY, IN_CLOSE_WRITE, IN_MOVED_FROM, IN_MOVED_TO = 0x2, 0x8, 0x40, 0x80
IN_CREATE, IN_DELETE, IN_Q_OVERFLOW, IN_IGNORED, IN_ISDIR = 0x100, 0x200, 0x4000, 0x8000, 0x40000000
MASK = IN_MODIFY | IN_CLOSE_WRITE | IN_MOVED_FROM | IN_MOVED_TO | IN_CREATE | IN_DELETE
EVENT = struct.Struct("iIII")


class Inotify:
    def __init__(self):
        self.libc = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6", use_errno=True)
        self.fd = self.libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
        if self.fd < 0:
            raise OSError(ctypes.get_errno(), "inotify_init1 failed")
        self.dirs: dict[int, str] = {}

    def add(self, path: str) -> None:
        wd = self.libc.inotify_add_watch(self.fd, os.fsencode(path), MASK)
        if wd >= 0:
            self.dirs[wd] = path
        else:  # limit reached or the folder just vanished
            print(f"cannot watch {path}: {os.strerror(ctypes.get_errno())}", flush=True)

    def read(self, timeout: float | None):
        """Yield (folder, name, mask) for the pending events, waiting up to timeout."""
        if not select.select([self.fd], [], [], timeout)[0]:
            return
        data = os.read(self.fd, 65536)
        offset = 0
        while offset < len(data):
            wd, mask, _cookie, length = EVENT.unpack_from(data, offset)
            offset += EVENT.size
            name = os.fsdecode(data[offset:offset + length].rstrip(b"\0"))
            offset += length
            folder = self.dirs.get(wd, "")
            if mask & IN_IGNORED:
                self.dirs.pop(wd, None)
                continue
            yield folder, name, mask

    def close(self):
        os.close(self.fd)


def ignored(rel: str, vault: dict) -> bool:
    """Same exclusions as the rclone filters: changes there never need a sync."""
    if rel == ".trash" or rel.startswith(".trash/"):
        return True
    if rel.startswith(".obsidian/workspace"):
        return True
    return not vault.get("sync_obsidian", True) and (rel == ".obsidian" or rel.startswith(".obsidian/"))


def add_tree(inotify: Inotify, top: str, vault: dict) -> None:
    root = vault["local"]
    for folder, subdirs, _files in os.walk(top):
        subdirs[:] = [d for d in subdirs
                      if not ignored(os.path.relpath(os.path.join(folder, d), root), vault)]
        inotify.add(folder)


def _busy() -> bool:
    """True if some other obsync run holds the lock."""
    paths.lock_file().parent.mkdir(parents=True, exist_ok=True)
    with open(paths.lock_file(), "a") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(fh, fcntl.LOCK_UN)
    return False


def run_sync() -> str:
    """Sync through systemd (so the app can see and cancel it); returns 'busy' or the state."""
    if _busy():
        return "busy"
    command = os.environ.get("OBSYNC_WATCH_COMMAND")  # tests: run obsync directly
    argv = [command, "sync"] if command else ["systemctl", "--user", "start", "obsync@sync.service"]
    subprocess.run(argv, capture_output=True)
    return state.read().get("estado") or "ok"


def _vault() -> dict:
    cfg = config.load()
    return config.active_vault(cfg)


def watch() -> int:
    vault = _vault()
    if not os.path.isdir(vault["local"]):
        raise config.ConfigError(f"the vault folder does not exist: {vault['local']}")
    inotify = Inotify()
    add_tree(inotify, vault["local"], vault)
    # changes to config.json (vault, .obsidian option) rebuild the watches
    conf = str(paths.config_dir())
    inotify.add(conf)
    print(f"watching {vault['local']}", flush=True)

    now = time.monotonic()
    due = now + min(QUIET, 10)        # first sync shortly after starting
    first_change = None
    while True:
        timeout = None if due is None else max(0.0, due - time.monotonic())
        reload = False
        for folder, name, mask in inotify.read(timeout):
            now = time.monotonic()
            if folder == conf:
                reload = reload or name == "config.json"
                continue
            if not mask & IN_Q_OVERFLOW:
                path = os.path.join(folder, name)
                if ignored(os.path.relpath(path, vault["local"]), vault):
                    continue
                if mask & IN_ISDIR and mask & (IN_CREATE | IN_MOVED_TO):
                    add_tree(inotify, path, vault)
            first_change = first_change or now
            due = min(now + QUIET, first_change + MAX_WAIT)

        if reload:
            try:
                new = _vault()
            except config.ConfigError:
                new = vault  # half written: the next event brings the final one
            if (new["local"], new.get("sync_obsidian", True)) != \
                    (vault["local"], vault.get("sync_obsidian", True)):
                return watch_again(inotify)

        if due is not None and time.monotonic() >= due:
            due, first_change = None, None
            result = run_sync()
            print(f"sync: {result}", flush=True)
            if result in ("busy", "sin_conexion"):
                due = time.monotonic() + RETRY
            # Changes made during the sync (yours or downloads) are still queued
            # and schedule one more run; with nothing new it stops there.


def watch_again(inotify: Inotify) -> int:
    inotify.close()
    return watch()
