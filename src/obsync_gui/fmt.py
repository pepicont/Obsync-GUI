"""Human texts for dates, durations and history entries."""

import re
from datetime import datetime, timedelta
from pathlib import Path

from gi.repository import GLib

from .i18n import _, ngettext


def parse(iso: str | None) -> datetime | None:
    if not iso:
        return None
    try:
        return datetime.fromisoformat(iso).astimezone()
    except ValueError:
        return None


def now() -> datetime:
    return datetime.now().astimezone()


def clock(dt: datetime) -> str:
    return dt.strftime("%H:%M")


def day_and_time(dt: datetime) -> str:
    today = now().date()
    if dt.date() == today:
        return _("today at %s") % clock(dt)
    if dt.date() == today - timedelta(days=1):
        return _("yesterday at %s") % clock(dt)
    return dt.strftime("%d/%m %H:%M")


def relative(dt: datetime) -> str:
    minutes = int((now() - dt).total_seconds() // 60)
    if minutes < 1:
        return _("just now")
    if minutes < 60:
        return ngettext("%d min ago", "%d min ago", minutes) % minutes
    hours = minutes // 60
    if hours < 24:
        return ngettext("%d hour ago", "%d hours ago", hours) % hours
    days = hours // 24
    return ngettext("%d day ago", "%d days ago", days) % days


def duration(seconds: float | None) -> str:
    if seconds is None:
        return "—"
    seconds = int(round(seconds))
    if seconds < 60:
        return _("%d s") % seconds
    return _("%d min %d s") % (seconds // 60, seconds % 60)


def speed(bytes_per_s: int) -> str:
    return GLib.format_size(bytes_per_s) + "/s"


def original_name(conflict_path: str) -> str:
    return re.sub(r"\.conflict\d+(?=\.[^./]+$|$)", "", Path(conflict_path).name)


def _kinds_text(kinds: dict, direction: str) -> str:
    """'3 notes uploaded', '1 note and 12 photos downloaded'."""
    parts = []
    n, f, o = kinds.get("notas", 0), kinds.get("fotos", 0), kinds.get("otros", 0)
    if n:
        parts.append(ngettext("%d note", "%d notes", n) % n)
    if f:
        parts.append(ngettext("%d photo", "%d photos", f) % f)
    if o:
        parts.append(ngettext("%d file", "%d files", o) % o)
    if not parts:
        return ""
    joined = parts[0] if len(parts) == 1 else _("%s and %s") % (", ".join(parts[:-1]), parts[-1])
    total = n + f + o
    if direction == "up":
        # TRANSLATORS: %s is a list like "3 notes and 2 photos"
        return "↑ " + (ngettext("%s uploaded", "%s uploaded", total) % joined)
    return "↓ " + (ngettext("%s downloaded", "%s downloaded", total) % joined)


def history_entry(entry: dict) -> tuple[str, str]:
    """(kind, text) for an activity row. kind: ok | warn | error | info."""
    action = entry.get("accion")
    result = entry.get("resultado")
    detail = entry.get("detalle") or {}
    if action == "check":
        if result == "iguales":
            return "ok", _("Check: identical")
        if result == "diferencias":
            n = detail.get("diferencias", 0)
            return "warn", ngettext("Check: %d difference", "Check: %d differences", n) % n
        return "error", _("Check failed")
    if action == "backup":
        return ("info", _("Periodic backup")) if result == "ok" else ("error", _("Periodic backup failed"))
    if action == "repair-preview":
        return ("info", _("Repair simulation")) if result == "ok" else ("error", _("Repair simulation failed"))
    if action == "repair":
        return ("ok", _("Repair finished")) if result in ("ok",) else ("error", _("Repair failed"))
    if result == "cancelado":
        return "warn", _("Cancelled")
    if result in ("ok", "conflicto"):
        conflicts = detail.get("conflictos") or []
        if conflicts:
            if len(conflicts) == 1:
                return "warn", _("Conflict in %s") % original_name(conflicts[0])
            return "warn", ngettext("%d conflict", "%d conflicts", len(conflicts)) % len(conflicts)
        texts = [t for t in (_kinds_text(detail.get("subidos") or {}, "up"),
                             _kinds_text(detail.get("bajados") or {}, "down")) if t]
        if texts:
            return "ok", " · ".join(texts)
        if action == "sync-confirm-deletes":
            return "ok", _("Mass delete applied")
        return "ok", _("No changes")
    if result == "sin_conexion":
        return "error", _("No connection, will retry")
    if result == "necesita_reparar":
        return "error", _("Stopped: needs a repair")
    if result == "confirmar_borrado":
        return "warn", _("Mass delete held back")
    return "error", _("Error: %s") % (entry.get("error") or _("unknown"))
