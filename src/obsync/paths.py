"""XDG locations used by Obsync-GUI. Everything lives in the user's home."""

import os
from pathlib import Path

APP_DIR = "obsync-gui"


def _xdg(var: str, default: str) -> Path:
    value = os.environ.get(var)
    return Path(value) if value else Path.home() / default


def config_dir() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config") / APP_DIR


def state_dir() -> Path:
    return _xdg("XDG_STATE_HOME", ".local/state") / APP_DIR


def data_dir() -> Path:
    return _xdg("XDG_DATA_HOME", ".local/share") / APP_DIR


def config_file() -> Path:
    return config_dir() / "config.json"


def filters_file(vault_id: str) -> Path:
    return config_dir() / "filters" / f"{vault_id}.txt"


def state_file() -> Path:
    return state_dir() / "state.json"


def logs_dir() -> Path:
    return state_dir() / "logs"


def lock_file() -> Path:
    return state_dir() / "obsync.lock"


def repair_token_file() -> Path:
    return state_dir() / "repair-token.json"


def backups_dir() -> Path:
    return data_dir() / "backups"


def systemd_user_dir() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config") / "systemd" / "user"
