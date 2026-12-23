"""The actions: sync, sync --confirm-deletes, check, repair-preview, repair.

Safety rules:
- --resync only runs from `repair`, which needs a fresh `repair-preview`
  (backup + dry run) that the user confirmed in the app.
- --force is never used.
- Never two runs at the same time (exclusive lock).
"""

import contextlib
import fcntl
import json
import re
import subprocess
import tarfile
import time
from datetime import datetime
from pathlib import Path

from . import config, paths, rclone, state

REPAIR_TOKEN_MAX_AGE = 30 * 60      # seconds between preview and confirmation
DELETE_CONFIRM_MAX_AGE = 60 * 60    # seconds the mass-delete dialog stays valid
BACKUPS_TO_KEEP = 3
MAX_LISTED_FILES = 200

# Exit codes of the `obsync` command
EXIT_OK = 0
EXIT_FAILED = 1
EXIT_BUSY = 75          # another run holds the lock
EXIT_REFUSED = 77       # safety precondition not met
EXIT_NO_CONFIG = 78

DIRECTION = re.compile(r"Resync is copying files to\s+- (Path1|Path2)")
DELETED = re.compile(r"- (Path1|Path2)\s+File was deleted\s+- (.+)$")
QUEUED_COPY = re.compile(r"Queue copy to (Path1|Path2)\s+- (.+)$")
RENAMED_CONFLICT = re.compile(r"Renaming Path[12] copy\s+- (.+)$")
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".heic", ".heif", ".svg", ".bmp", ".tif",
             ".tiff", ".avif"}


def _kinds(names: list[str]) -> dict:
    """Count file names as notes (.md), photos or other files."""
    out = {"notas": 0, "fotos": 0, "otros": 0}
    for name in names:
        ext = Path(name).suffix.lower()
        out["notas" if ext == ".md" else "fotos" if ext in IMAGE_EXT else "otros"] += 1
    return out


class Busy(Exception):
    pass


class Refused(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@contextlib.contextmanager
def run_lock():
    path = paths.lock_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(path, "a")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fh.close()
        raise Busy()
    try:
        yield
    finally:
        fcntl.flock(fh, fcntl.LOCK_UN)
        fh.close()


def _log_path(action: str) -> Path:
    return paths.logs_dir() / f"{action}.log.json"


class Progress:
    """Turns rclone log records into state updates (at most ~2 per second)."""

    def __init__(self, transfer_markers=("Applying changes", "Resync is copying files",
                                         "Do queued copies")):
        self.markers = transfer_markers
        self.fase = "comparando"
        self.last_write = 0.0
        self.deleted: list[dict] = []
        self.direction: str | None = None
        self.copies: dict[str, list[str]] = {"Path1": [], "Path2": []}
        self.queued: dict[str, list[str]] = {"Path1": [], "Path2": []}
        self.conflicts: list[str] = []

    def __call__(self, rec: dict) -> None:
        msg = rec.get("msg", "")
        changes = {}
        if self.fase == "comparando" and any(m in msg for m in self.markers):
            self.fase = "transfiriendo"
            changes.update(fase="transfiriendo", porcentaje=0)
        match = DIRECTION.search(msg)
        if match:
            self.direction = match.group(1)
        match = DELETED.search(msg)
        if match:
            self.deleted.append({"lado": "local" if match.group(1) == "Path1" else "remoto",
                                 "archivo": match.group(2).strip()})
        match = QUEUED_COPY.search(msg)
        if match:
            self.queued[match.group(1)].append(match.group(2).strip())
        match = RENAMED_CONFLICT.search(msg)
        if match:
            self.conflicts.append(match.group(1).strip())
        if rec.get("skipped") == "copy" and rec.get("object") and self.direction:
            self.copies[self.direction].append(rec["object"])
        if rec.get("msg", "").startswith("Copied") and rec.get("object"):
            changes["archivo_actual"] = rec["object"]
        stats = rec.get("stats")
        if stats and self.fase == "transfiriendo":
            total_bytes = stats.get("totalBytes") or 0
            total_tr = stats.get("totalTransfers") or 0
            if total_bytes:
                pct = int(100 * (stats.get("bytes") or 0) / total_bytes)
            elif total_tr:
                pct = int(100 * (stats.get("transfers") or 0) / total_tr)
            else:
                pct = 0
            changes.update(porcentaje=max(0, min(100, pct)),
                           archivos_hechos=stats.get("transfers") or 0,
                           archivos_total=total_tr,
                           velocidad=int(stats.get("speed") or 0))
            transferring = stats.get("transferring") or []
            if transferring and transferring[0].get("name"):
                changes["archivo_actual"] = transferring[0]["name"]
        now = time.monotonic()
        if changes and (now - self.last_write >= 0.5 or "fase" in changes):
            self.last_write = now
            state.update(**changes)


def _running_state(vault: dict, action: str, fase: str = "comparando") -> dict:
    return dict(vault=vault["id"], estado="sincronizando", accion=action, fase=fase,
                porcentaje=None, archivos_hechos=0, archivos_total=0, velocidad=0,
                archivo_actual=None, inicio=state.now_iso())


def _idle_fields() -> dict:
    return dict(accion=None, fase=None, porcentaje=None, archivo_actual=None, velocidad=0)


def _history(action: str, started: float, result: str, error: str | None = None,
             transferred: int = 0, detail: dict | None = None) -> dict:
    return {
        "fin": state.now_iso(),
        "accion": action,
        "resultado": result,
        "duracion": round(time.time() - started, 1),
        "transferidos": transferred,
        "error": error,
        "detalle": detail or {},
    }


def _transferred(records: list[dict]) -> int:
    for rec in reversed(records):
        if rec.get("stats"):
            return rec["stats"].get("transfers") or 0
    return 0


def _load(vault_id: str | None):
    cfg = config.load()
    vault = config.active_vault(cfg, vault_id)
    filters = config.ensure_filters(vault)
    return cfg, vault, filters


def _previous_resting_estado(prev: dict) -> str:
    estado = prev.get("estado") or "ok"
    return "ok" if estado == "sincronizando" else estado


# --------------------------------------------------------------------- sync

def sync(vault_id: str | None = None, confirm_deletes: bool = False) -> int:
    cfg, vault, filters = _load(vault_id)
    action = "sync-confirm-deletes" if confirm_deletes else "sync"
    with run_lock():
        prev = state.read()
        max_delete = cfg.get("max_delete", config.DEFAULT_MAX_DELETE)
        if confirm_deletes:
            pending = prev.get("borrado_pendiente")
            if not pending or pending.get("vault") != vault["id"]:
                raise Refused("sin_borrado_pendiente", "no pending mass delete to confirm")
            if time.time() - pending.get("ts", 0) > DELETE_CONFIRM_MAX_AGE:
                raise Refused("borrado_vencido", "mass delete confirmation expired, sync again")
            max_delete = 100  # only this run
        state.update(**_running_state(vault, action))
        _periodic_backup_if_due(cfg, vault)
        started = time.time()
        progress = Progress()
        run = rclone.Run(rclone.bisync_cmd(vault, filters, max_delete, _log_path(action)),
                         _log_path(action), progress)
        try:
            code = run.start()
        except KeyboardInterrupt:
            state.add_history(_history(action, started, "cancelado"),
                              estado=_previous_resting_estado(prev), **_idle_fields())
            return EXIT_FAILED
        duration = round(time.time() - started, 1)
        transferred = _transferred(run.records)
        if code == 0:
            conflicts = rclone.find_conflicts(vault["local"])
            detail = {
                "subidos": _kinds(progress.queued["Path2"]),
                "bajados": _kinds(progress.queued["Path1"]),
                "conflictos": [Path(c).name for c in progress.conflicts][:10],
            }
            state.add_history(
                _history(action, started, "conflicto" if progress.conflicts else "ok",
                         transferred=transferred, detail=detail),
                estado="conflicto" if conflicts else "ok", conflictos=conflicts,
                ultimo_exito=state.now_iso(), duracion=duration, ultimo_error=None,
                borrado_pendiente=None, porcentaje=100 if transferred else None,
                **{k: v for k, v in _idle_fields().items() if k != "porcentaje"})
            return EXIT_OK

        estado, detail = rclone.classify_failure(run.records, code, run.stderr)
        changes = dict(estado=estado, duracion=duration,
                       ultimo_error={"codigo": estado, "mensaje": detail,
                                     "fecha": state.now_iso()},
                       **_idle_fields())
        if estado == "confirmar_borrado":
            match = rclone.TOO_MANY_DELETES.search(
                "\n".join(r.get("msg", "") for r in run.records))
            changes["borrado_pendiente"] = {
                "vault": vault["id"],
                "cantidad": int(match.group(1)) if match else len(progress.deleted),
                "total": int(match.group(2)) if match else 0,
                "archivos": progress.deleted[:MAX_LISTED_FILES],
                "ts": time.time(),
                "fecha": state.now_iso(),
            }
        state.add_history(_history(action, started, estado, detail, transferred), **changes)
        return EXIT_FAILED


def clear_log() -> int:
    """Empty the activity history and the rclone log files of past runs.

    Refused (Busy) while a run is in progress, so its log is never cut.
    Does not touch the vault, the backups or the current state.
    """
    with run_lock():
        state.update(historial=[])
        for log in paths.logs_dir().glob("*.log.json"):
            log.unlink(missing_ok=True)
    return EXIT_OK


def cancel_deletes() -> int:
    prev = state.read()
    if not prev.get("borrado_pendiente"):
        raise Refused("sin_borrado_pendiente", "no pending mass delete")
    state.update(estado="error", borrado_pendiente=None,
                 ultimo_error={"codigo": "borrado_cancelado",
                               "mensaje": "mass delete cancelled by the user",
                               "fecha": state.now_iso()})
    return EXIT_OK


# -------------------------------------------------------------------- check

def check(vault_id: str | None = None) -> int:
    cfg, vault, filters = _load(vault_id)
    with run_lock():
        prev = state.read()
        started = time.time()
        state.update(**_running_state(vault, "check"))
        log = _log_path("check")
        run = rclone.Run(rclone.check_cmd(vault, filters, log), log)
        try:
            code = run.start()
        except KeyboardInterrupt:
            state.update(estado=_previous_resting_estado(prev), **_idle_fields())
            return EXIT_FAILED
        only_local, only_remote, different = [], [], []
        local_root = vault["local"].rstrip("/")
        for rec in run.records:
            msg, obj = rec.get("msg", ""), rec.get("object")
            if not obj or rec.get("level") != "error":
                continue
            if msg.startswith("file not in"):
                # "file not in Local file system at <local path>" -> only on the remote
                (only_remote if msg.rstrip().rstrip("/").endswith(local_root)
                 else only_local).append(obj)
            elif "differ" in msg:
                different.append(obj)
        diff_total = len(only_local) + len(only_remote) + len(different)
        if code != 0 and diff_total == 0:
            estado, detail = rclone.classify_failure(run.records, code, run.stderr)
            if estado == "necesita_reparar":  # check never needs a resync
                estado = "error"
            state.add_history(_history("check", started, estado, detail),
                              estado=estado if estado == "sin_conexion"
                              else _previous_resting_estado(prev),
                              ultimo_error={"codigo": estado, "mensaje": detail,
                                            "fecha": state.now_iso()},
                              **_idle_fields())
            return EXIT_FAILED
        result = {
            "fecha": state.now_iso(),
            "iguales": diff_total == 0,
            "diferencias": diff_total,
            "solo_local": only_local[:MAX_LISTED_FILES],
            "solo_remoto": only_remote[:MAX_LISTED_FILES],
            "distintos": different[:MAX_LISTED_FILES],
        }
        resting = _previous_resting_estado(prev)
        if resting == "sin_conexion":
            resting = "ok"
        state.add_history(_history("check", started, "iguales" if diff_total == 0
                                   else "diferencias", detail={"diferencias": diff_total}),
                          estado=resting, chequeo=result, **_idle_fields())
        return EXIT_OK


# ------------------------------------------------------------------- repair

def _backup_pattern(vault: dict, periodic: bool) -> str:
    # repair backups: <id>-2026-..., periodic ones: <id>-auto-2026-...
    return f"{vault['id']}-auto-*.tar.gz" if periodic else f"{vault['id']}-[0-9]*.tar.gz"


def backup(vault: dict, cfg: dict | None = None, periodic: bool = False) -> Path:
    """tar.gz of the whole local vault, keeping the newest BACKUPS_TO_KEEP of its kind."""
    dest_dir = config.backup_settings(cfg or {})["dir"]
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    dest = dest_dir / f"{vault['id']}-{'auto-' if periodic else ''}{stamp}.tar.gz"
    tmp = dest.with_name(dest.name + ".part")
    src = Path(vault["local"])
    try:
        with tarfile.open(tmp, "w:gz", compresslevel=1) as tar:
            tar.add(src, arcname=src.name)
        tmp.rename(dest)
    finally:
        tmp.unlink(missing_ok=True)
    old = sorted(dest_dir.glob(_backup_pattern(vault, periodic)))
    for path in old[:-BACKUPS_TO_KEEP]:
        path.unlink(missing_ok=True)
    return dest


def last_periodic_backup(vault: dict, cfg: dict) -> float | None:
    """mtime of the newest periodic backup of this vault, or None."""
    dest_dir = config.backup_settings(cfg)["dir"]
    times = [p.stat().st_mtime for p in dest_dir.glob(_backup_pattern(vault, True))]
    return max(times) if times else None


def _periodic_backup_if_due(cfg: dict, vault: dict) -> None:
    """Called inside the run lock before a sync. Never blocks the sync on failure."""
    settings = config.backup_settings(cfg)
    if not settings["enabled"]:
        return
    last = last_periodic_backup(vault, cfg)
    if last is not None and time.time() - last < settings["days"] * 86400:
        return
    started = time.time()
    state.update(fase="respaldando")
    try:
        dest = backup(vault, cfg, periodic=True)
    except OSError as exc:
        state.add_history(_history("backup", started, "error", str(exc)), fase="comparando")
        return
    state.add_history(_history("backup", started, "ok", detail={"archivo": str(dest)}),
                      ultimo_backup=state.now_iso(), fase="comparando")


def _remote_files(vault: dict, filters: Path) -> set[str] | None:
    try:
        out = subprocess.run(rclone.lsf_cmd(vault["remote"], filters), capture_output=True,
                             text=True, timeout=600)
    except subprocess.TimeoutExpired:
        return None
    if out.returncode != 0:
        return None
    return {line for line in out.stdout.splitlines() if line}


def _filters_md5(filters: Path) -> str:
    import hashlib
    return hashlib.md5(filters.read_bytes()).hexdigest()


def repair_preview(vault_id: str | None = None) -> int:
    cfg, vault, filters = _load(vault_id)
    with run_lock():
        prev = state.read()
        started = time.time()
        state.update(**_running_state(vault, "repair-preview", fase="respaldando"))
        paths.repair_token_file().unlink(missing_ok=True)
        try:
            backup_path = backup(vault, cfg)
        except OSError as exc:
            state.add_history(_history("repair-preview", started, "error", str(exc)),
                              estado=_previous_resting_estado(prev),
                              ultimo_error={"codigo": "backup", "mensaje": str(exc),
                                            "fecha": state.now_iso()}, **_idle_fields())
            return EXIT_FAILED

        state.update(fase="comparando")
        log = _log_path("repair-preview")
        progress = Progress(transfer_markers=())  # dry run: stays indeterminate
        run = rclone.Run(rclone.bisync_cmd(
            vault, filters, cfg.get("max_delete", config.DEFAULT_MAX_DELETE), log,
            ["--resync", "--resync-mode", "newer", "--dry-run"]), log, progress)
        try:
            code = run.start()
        except KeyboardInterrupt:
            state.update(estado=_previous_resting_estado(prev), **_idle_fields())
            return EXIT_FAILED
        if code != 0:
            estado, detail = rclone.classify_failure(run.records, code, run.stderr)
            if estado == "necesita_reparar":
                estado = "error"
            state.add_history(_history("repair-preview", started, estado, detail),
                              estado="sin_conexion" if estado == "sin_conexion"
                              else _previous_resting_estado(prev),
                              ultimo_error={"codigo": estado, "mensaje": detail,
                                            "fecha": state.now_iso()}, **_idle_fields())
            return EXIT_FAILED

        to_local = sorted(set(progress.copies["Path1"]))
        to_remote = sorted(set(progress.copies["Path2"]))
        local_root = Path(vault["local"])
        overwrite_local = [f for f in to_local if (local_root / f).is_file()]
        remote_files = _remote_files(vault, filters)
        overwrite_remote = ([f for f in to_remote if f in remote_files]
                            if remote_files is not None else None)
        summary = {
            "vault": vault["id"],
            "fecha": state.now_iso(),
            "backup": str(backup_path),
            "a_local": len(to_local),
            "a_remoto": len(to_remote),
            "pisa_local": overwrite_local[:MAX_LISTED_FILES],
            "pisa_remoto": (overwrite_remote or [])[:MAX_LISTED_FILES],
            "pisa_remoto_desconocido": overwrite_remote is None,
            "nuevos_local": [f for f in to_local if f not in overwrite_local][:MAX_LISTED_FILES],
            "nuevos_remoto": [f for f in to_remote
                              if f not in (overwrite_remote or [])][:MAX_LISTED_FILES],
            "lista": True,
        }
        config.write_atomic(paths.repair_token_file(), json.dumps({
            "vault": vault["id"], "local": vault["local"], "remote": vault["remote"],
            "filters_md5": _filters_md5(filters), "ts": time.time(),
        }))
        state.add_history(_history("repair-preview", started, "ok"),
                          estado=_previous_resting_estado(prev), reparacion=summary,
                          **_idle_fields())
        return EXIT_OK


def repair(vault_id: str | None = None) -> int:
    cfg, vault, filters = _load(vault_id)
    with run_lock():
        token_path = paths.repair_token_file()
        try:
            token = json.loads(token_path.read_text())
        except (OSError, json.JSONDecodeError):
            raise Refused("sin_simulacion", "run repair-preview and confirm it first")
        if (token.get("vault") != vault["id"] or token.get("local") != vault["local"]
                or token.get("remote") != vault["remote"]
                or token.get("filters_md5") != _filters_md5(filters)):
            raise Refused("simulacion_distinta", "the preview was made for other settings")
        if time.time() - token.get("ts", 0) > REPAIR_TOKEN_MAX_AGE:
            raise Refused("simulacion_vencida", "the preview is too old, run it again")
        token_path.unlink(missing_ok=True)  # one confirmation, one run

        prev = state.read()
        started = time.time()
        state.update(**_running_state(vault, "repair"))
        log = _log_path("repair")
        run = rclone.Run(rclone.bisync_cmd(
            vault, filters, cfg.get("max_delete", config.DEFAULT_MAX_DELETE), log,
            ["--resync", "--resync-mode", "newer"]), log, Progress())
        try:
            code = run.start()
        except KeyboardInterrupt:
            state.update(estado=_previous_resting_estado(prev), **_idle_fields())
            return EXIT_FAILED
        duration = round(time.time() - started, 1)
        if code == 0:
            conflicts = rclone.find_conflicts(vault["local"])
            state.add_history(_history("repair", started, "ok",
                                       transferred=_transferred(run.records)),
                              estado="conflicto" if conflicts else "ok",
                              conflictos=conflicts, ultimo_exito=state.now_iso(),
                              duracion=duration, ultimo_error=None, reparacion=None,
                              borrado_pendiente=None, **_idle_fields())
            return EXIT_OK
        estado, detail = rclone.classify_failure(run.records, code, run.stderr)
        state.add_history(_history("repair", started, estado, detail),
                          estado=estado if estado == "sin_conexion" else "necesita_reparar",
                          reparacion=None,
                          ultimo_error={"codigo": estado, "mensaje": detail,
                                        "fecha": state.now_iso()}, **_idle_fields())
        return EXIT_FAILED
