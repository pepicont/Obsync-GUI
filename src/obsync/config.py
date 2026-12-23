"""User configuration (~/.config/obsync-gui/config.json) and filters files.

The configuration keeps a list of vaults even if the UI starts with one.
Nothing user specific is ever hard coded: paths and remotes come from here.
"""

import json
import os
import re
import tempfile
from pathlib import Path

from . import paths

INTERVALS = (5, 15, 30)
DEFAULT_INTERVAL = 5
DEFAULT_MAX_DELETE = 25
DEFAULT_BACKUP_DAYS = 7
LANGUAGES = ("auto", "es", "en")  # auto = follow the system

# Always excluded. Changing these requires a resync (Repair flow).
BASE_FILTERS = [
    "- .obsidian/workspace*",
    "- .trash/**",
]


class ConfigError(Exception):
    pass


class ConfigMissing(ConfigError):
    pass


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug or "vault"


def new_vault(local: str, remote: str, name: str | None = None,
              sync_obsidian: bool = True) -> dict:
    local = str(Path(local).expanduser())
    name = name or Path(local).name
    return {
        "id": slugify(name),
        "name": name,
        "local": local,
        "remote": remote,
        "sync_obsidian": sync_obsidian,
    }


def new_config(vault: dict) -> dict:
    return {
        "version": 1,
        "active_vault": vault["id"],
        "interval_min": DEFAULT_INTERVAL,
        "max_delete": DEFAULT_MAX_DELETE,
        "vaults": [vault],
    }


def load() -> dict:
    path = paths.config_file()
    if not path.exists():
        raise ConfigMissing(str(path))
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError(f"{path}: {exc}") from exc
    validate(cfg)
    return cfg


def validate(cfg: dict) -> None:
    if not isinstance(cfg.get("vaults"), list) or not cfg["vaults"]:
        raise ConfigError("config has no vaults")
    for vault in cfg["vaults"]:
        for key in ("id", "local", "remote"):
            if not vault.get(key):
                raise ConfigError(f"vault without '{key}'")
    md = cfg.get("max_delete", DEFAULT_MAX_DELETE)
    if not isinstance(md, int) or not 1 <= md <= 100:
        raise ConfigError("max_delete must be an integer between 1 and 100")
    if cfg.get("interval_min", DEFAULT_INTERVAL) not in INTERVALS:
        raise ConfigError(f"interval_min must be one of {INTERVALS}")
    if cfg.get("language", "auto") not in LANGUAGES:
        raise ConfigError(f"language must be one of {LANGUAGES}")
    if not isinstance(cfg.get("show_icon", True), bool):
        raise ConfigError("show_icon must be true or false")
    bk = cfg.get("backup") or {}
    if not isinstance(bk, dict):
        raise ConfigError("backup must be an object")
    days = bk.get("days", DEFAULT_BACKUP_DAYS)
    if not isinstance(days, int) or not 1 <= days <= 365:
        raise ConfigError("backup.days must be an integer between 1 and 365")
    if bk.get("dir"):
        dest = Path(bk["dir"]).expanduser()
        if not dest.is_absolute():
            raise ConfigError("backup.dir must be an absolute path")
        for vault in cfg["vaults"]:
            local = Path(vault["local"]).expanduser().resolve()
            target = dest.resolve()
            if target == local or local in target.parents:
                # it would be synced to the cloud and back up itself
                raise ConfigError("backup.dir cannot be inside a vault")


def backup_settings(cfg: dict) -> dict:
    """{'enabled': bool, 'days': int, 'dir': Path} with defaults filled in."""
    bk = cfg.get("backup") or {}
    return {
        "enabled": bool(bk.get("enabled", False)),
        "days": bk.get("days", DEFAULT_BACKUP_DAYS),
        "dir": Path(bk["dir"]).expanduser() if bk.get("dir") else paths.backups_dir(),
    }


def save(cfg: dict) -> None:
    validate(cfg)
    write_atomic(paths.config_file(), json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")


def active_vault(cfg: dict, vault_id: str | None = None) -> dict:
    wanted = vault_id or cfg.get("active_vault") or cfg["vaults"][0]["id"]
    for vault in cfg["vaults"]:
        if vault["id"] == wanted:
            return vault
    raise ConfigError(f"unknown vault '{wanted}'")


def filter_lines(vault: dict) -> list[str]:
    lines = list(BASE_FILTERS)
    if not vault.get("sync_obsidian", True):
        lines.append("- .obsidian/**")
    return lines


def ensure_filters(vault: dict) -> Path:
    """Write the vault's filters file, only touching it if the content changed."""
    path = paths.filters_file(vault["id"])
    content = "\n".join(filter_lines(vault)) + "\n"
    if not path.exists() or path.read_text(encoding="utf-8") != content:
        write_atomic(path, content)
    return path


def write_atomic(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise
