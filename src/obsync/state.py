"""Shared state file (~/.local/state/obsync-gui/state.json).

The GNOME extension and the app only read this file. It is always written
atomically (temporary file + rename) under a small lock, so readers never
see half a file and two writers never lose each other's changes.
"""

import contextlib
import fcntl
import json
from datetime import datetime, timezone

from . import paths
from .config import write_atomic

ESTADOS = (
    "ok", "sincronizando", "conflicto", "sin_conexion", "error",
    "necesita_reparar", "confirmar_borrado",
)
HISTORY_SIZE = 20


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def default_state() -> dict:
    return {
        "version": 1,
        "vault": None,
        "estado": "ok",
        "accion": None,
        "fase": None,
        "porcentaje": None,
        "archivos_hechos": 0,
        "archivos_total": 0,
        "velocidad": 0,
        "archivo_actual": None,
        "inicio": None,
        "ultimo_exito": None,
        "duracion": None,
        "ultimo_error": None,
        "conflictos": [],
        "borrado_pendiente": None,
        "chequeo": None,
        "ultimo_backup": None,
        "reparacion": None,
        "sync_on_change": None,
        "auto_sync": None,
        "intervalo_min": None,
        "actualizado": None,
        "historial": [],
    }


def read() -> dict:
    state = default_state()
    try:
        data = json.loads(paths.state_file().read_text(encoding="utf-8"))
        if isinstance(data, dict):
            state.update(data)
    except (OSError, json.JSONDecodeError):
        pass
    return state


@contextlib.contextmanager
def _locked():
    lock_path = paths.state_dir() / "state.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def update(**changes) -> dict:
    """Read-modify-write the state atomically. Returns the new state."""
    with _locked():
        state = read()
        state.update(changes)
        state["actualizado"] = now_iso()
        write_atomic(paths.state_file(), json.dumps(state, indent=2, ensure_ascii=False) + "\n")
        return state


def add_history(entry: dict, **changes) -> dict:
    with _locked():
        state = read()
        state.update(changes)
        state["historial"] = ([entry] + list(state.get("historial") or []))[:HISTORY_SIZE]
        state["actualizado"] = now_iso()
        write_atomic(paths.state_file(), json.dumps(state, indent=2, ensure_ascii=False) + "\n")
        return state
