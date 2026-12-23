"""User systemd units: obsync@.service (one run per action) and obsync.timer."""

import subprocess

from . import paths
from .config import INTERVALS, write_atomic

TIMER = "obsync.timer"
WATCH = "obsync-watch.service"
SERVICE_TEMPLATE = "obsync@{}.service"
ACTIONS = ("sync", "confirm-deletes", "check", "repair-preview", "repair")


def _systemctl(*args: str, timeout: int = 30) -> subprocess.CompletedProcess:
    return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True,
                          timeout=timeout)


def available() -> bool:
    try:
        return _systemctl("is-system-running").returncode in (0, 1)
    except (OSError, subprocess.TimeoutExpired):
        return False


def start(action: str) -> bool:
    if action not in ACTIONS:
        raise ValueError(action)
    return _systemctl("start", "--no-block", SERVICE_TEMPLATE.format(action)).returncode == 0


def auto_sync_enabled() -> bool:
    return _systemctl("is-enabled", TIMER).stdout.strip() == "enabled"


def _set_unit(unit: str, enabled: bool) -> bool:
    args = ("enable", "--now", unit) if enabled else ("disable", "--now", unit)
    return _systemctl(*args).returncode == 0


def set_auto_sync(enabled: bool) -> bool:
    """The timer. It excludes "sync on change": turning one on turns the other off."""
    if enabled:
        _set_unit(WATCH, False)
    return _set_unit(TIMER, enabled)


def watch_enabled() -> bool:
    return _systemctl("is-enabled", WATCH).stdout.strip() == "enabled"


def set_watch(enabled: bool) -> bool:
    if enabled:
        _set_unit(TIMER, False)
    return _set_unit(WATCH, enabled)


def write_interval(minutes: int) -> None:
    """Drop-in that overrides the timer interval, then reload systemd.

    An empty assignment clears *every* trigger of the timer, not only
    OnUnitActiveSec, so the run after login has to be set again here.
    """
    if minutes not in INTERVALS:
        raise ValueError(minutes)
    dropin = paths.systemd_user_dir() / f"{TIMER}.d" / "interval.conf"
    write_atomic(dropin, f"[Timer]\nOnUnitActiveSec=\nOnStartupSec=1min\nOnUnitActiveSec={minutes}min\n")
    _systemctl("daemon-reload")
    if auto_sync_enabled():
        _systemctl("restart", TIMER)
