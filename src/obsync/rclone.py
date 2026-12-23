"""Builds the rclone commands, runs them and follows their JSON log."""

import json
import os
import re
import shutil
import signal
import subprocess
import time
from pathlib import Path

# Flags decided for every bisync run. Do not change lightly.
BISYNC_FLAGS = [
    "--conflict-resolve", "newer",
    "--conflict-loser", "num",
    "--suffix-keep-extension",
    "--resilient", "--recover",
    "--max-lock", "2m",
    "--create-empty-src-dirs",
]
# Logging flags: JSON log with stats every second; -v so that the progress
# stats and per-file lines reach the log file (they are INFO level).
LOG_FLAGS = ["--use-json-log", "--stats", "1s", "-v"]

NETWORK_PATTERNS = re.compile(
    r"dial tcp|no such host|connection refused|network is unreachable|"
    r"i/o timeout|temporary failure in name resolution|tls handshake timeout|"
    r"connection reset|couldn't connect|no route to host|context deadline exceeded",
    re.IGNORECASE,
)
TOO_MANY_DELETES = re.compile(r"too many deletes \(>\d+%, (\d+) of (\d+)\)")
CONFLICT_FILE = re.compile(r"\.conflict\d+(\.[^./]+)?$")
# Messages that rclone logs as errors but that are part of a normal run.
BENIGN_ERRORS = ("md5 differ", "sizes differ", "differences found", "errors while checking")


class RcloneMissing(Exception):
    pass


def rclone_bin() -> str:
    path = shutil.which("rclone")
    if not path:
        raise RcloneMissing("rclone")
    return path


def remote_name(remote: str) -> str | None:
    """'myremote:Obsidian' -> 'myremote'. Local paths -> None."""
    if remote.startswith((":", "/", "./", "~")) or ":" not in remote:
        return None
    return remote.split(":", 1)[0]


def remote_type(remote: str) -> str | None:
    """Backend type of a remote ('drive', 'onedrive', ...) or None for local paths."""
    if remote.startswith(":"):  # on-the-fly backend, e.g. ':sftp,host=x:path'
        return re.split(r"[,:]", remote[1:], maxsplit=1)[0] or None
    name = remote_name(remote)
    if not name:
        return None
    try:
        out = subprocess.run([rclone_bin(), "listremotes", "--long"], capture_output=True,
                             text=True, timeout=30).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].rstrip(":") == name:
            return parts[1]
    return None


def list_remotes() -> list[str]:
    out = subprocess.run([rclone_bin(), "listremotes"], capture_output=True, text=True,
                         timeout=30).stdout
    return [line.strip() for line in out.splitlines() if line.strip()]


def extra_backend_flags(remote: str) -> list[str]:
    return ["--drive-skip-gdocs"] if remote_type(remote) == "drive" else []


def bisync_cmd(vault: dict, filters: Path, max_delete: int, log: Path,
               extra: list[str] | None = None) -> list[str]:
    return [
        rclone_bin(), "bisync", vault["local"], vault["remote"],
        *BISYNC_FLAGS,
        "--max-delete", str(max_delete),
        "--filters-file", str(filters),
        *extra_backend_flags(vault["remote"]),
        *LOG_FLAGS,
        "--log-file", str(log),
        *(extra or []),
    ]


def check_cmd(vault: dict, filters: Path, log: Path) -> list[str]:
    return [
        rclone_bin(), "check", vault["local"], vault["remote"],
        "--filter-from", str(filters),
        *extra_backend_flags(vault["remote"]),
        "--use-json-log", "--log-file", str(log),
    ]


def lsf_cmd(remote: str, filters: Path) -> list[str]:
    return [rclone_bin(), "lsf", "-R", "--files-only", "--filter-from", str(filters),
            *extra_backend_flags(remote), remote]


class Run:
    """Runs rclone, tails its JSON log and feeds each record to a callback."""

    def __init__(self, cmd: list[str], log: Path, on_record=None, poll: float = 0.25):
        self.cmd = cmd
        self.log = log
        self.on_record = on_record
        self.poll = poll
        self.records: list[dict] = []
        self.stderr = ""
        self.returncode: int | None = None
        self._proc: subprocess.Popen | None = None

    def _handle_line(self, line: str) -> None:
        line = line.strip()
        if not line:
            return
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            record = {"level": "notice", "msg": line}
        if record.get("level") == "debug":
            return
        self.records.append(record)
        if self.on_record:
            self.on_record(record)

    def start(self) -> int:
        self.log.parent.mkdir(parents=True, exist_ok=True)
        self.log.write_text("")  # one log per run
        err_path = self.log.with_suffix(".stderr")
        old_term = signal.getsignal(signal.SIGTERM)

        def _terminate(signum, frame):
            if self._proc and self._proc.poll() is None:
                self._proc.terminate()
            raise KeyboardInterrupt

        signal.signal(signal.SIGTERM, _terminate)
        try:
            with open(err_path, "w") as err, open(self.log, "r", encoding="utf-8",
                                                     errors="replace") as logfh:
                self._proc = subprocess.Popen(self.cmd, stdout=subprocess.DEVNULL, stderr=err)
                buf = ""
                while True:
                    finished = self._proc.poll() is not None
                    chunk = logfh.read()
                    if chunk:
                        buf += chunk
                        *lines, buf = buf.split("\n")
                        for line in lines:
                            self._handle_line(line)
                    if finished:
                        break
                    time.sleep(self.poll)
                self._handle_line(buf)
        except KeyboardInterrupt:
            if self._proc:
                try:
                    self._proc.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    self._proc.kill()
            raise
        finally:
            signal.signal(signal.SIGTERM, old_term)
        self.returncode = self._proc.returncode
        try:
            self.stderr = err_path.read_text(errors="replace")[-4000:]
        except OSError:
            pass
        return self.returncode


def error_messages(records: list[dict]) -> list[str]:
    msgs = []
    for rec in records:
        if rec.get("level") in ("error", "critical"):
            msg = rec.get("msg", "")
            if not any(b in msg for b in BENIGN_ERRORS):
                msgs.append(msg)
    return msgs


def classify_failure(records: list[dict], returncode: int, stderr: str = "") -> tuple[str, str]:
    """Return (estado, message) for a failed run."""
    text = "\n".join(r.get("msg", "") for r in records) + "\n" + stderr
    errors = error_messages(records)
    key = [m for m in errors if "must run --resync" in m or "too many deletes" in m
           or "critical" in m.lower()]
    if key:
        detail = key[0]
    elif errors:
        detail = errors[-1]
    else:
        lines = text.strip().splitlines()
        detail = lines[-1] if lines else f"rclone exit code {returncode}"
    if TOO_MANY_DELETES.search(text):
        return "confirmar_borrado", detail
    if "must run --resync" in text or "--resync" in " ".join(errors):
        return "necesita_reparar", detail
    if NETWORK_PATTERNS.search(text):
        return "sin_conexion", detail
    if returncode == 7 and "retryable" not in text:
        return "necesita_reparar", detail
    return "error", detail


def find_conflicts(local: str, limit: int = 500) -> list[str]:
    """Conflict copies left by bisync (Note.conflict1.md) inside the local vault."""
    root = Path(local)
    found = []
    if not root.is_dir():
        return found
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d != ".trash"]
        for name in filenames:
            if CONFLICT_FILE.search(name):
                found.append(str(Path(dirpath, name).relative_to(root)))
                if len(found) >= limit:
                    return sorted(found)
    return sorted(found)
