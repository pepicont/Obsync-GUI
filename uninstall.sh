#!/usr/bin/env bash
# Removes Obsync-GUI from the current user. Never uses sudo.
#
#   ./uninstall.sh            keeps your configuration and activity log
#   ./uninstall.sh --purge    also removes them
#
# Your notes, your cloud files, your rclone setup and the backups of the vault
# are never removed.
set -euo pipefail

UUID="obsync-gui@pepicont.github.io"
APP_ID="io.github.pepicont.ObsyncGUI"
BIN="$HOME/.local/bin"
SHARE="$HOME/.local/share"
DATA="${XDG_DATA_HOME:-$SHARE}"
CONFIG="${XDG_CONFIG_HOME:-$HOME/.config}"
UNITS="$CONFIG/systemd/user"
STATE="${XDG_STATE_HOME:-$HOME/.local/state}/obsync-gui"

lang="${LC_ALL:-${LC_MESSAGES:-${LANG:-}}}"
t() { if [[ "$lang" == es* ]]; then printf '%s' "$2"; else printf '%s' "$1"; fi; }
say() { printf '%s\n' "$(t "$1" "$2")"; }
die() { printf '\033[31m%s\033[0m\n' "$(t "$1" "$2")" >&2; exit 1; }
has() { command -v "$1" >/dev/null 2>&1; }

purge=no
case "${1:-}" in
  "") ;;
  --purge) purge=yes ;;
  -h|--help) sed -n '2,8s/^# \{0,1\}//p' "${BASH_SOURCE[0]}"; exit 0 ;;
  *) die "Unknown option: $1 (try --help)" "Opción desconocida: $1 (probá --help)" ;;
esac
[[ $EUID -ne 0 ]] || die "Run it as your own user, without sudo." "Correlo con tu usuario, sin sudo."

# Same lock as obsync: never remove the program in the middle of a sync.
if has flock && [[ -d "$STATE" ]]; then
  exec 9>>"$STATE/obsync.lock"
  flock -n 9 || die "A sync is running. Wait until it finishes and try again." \
                    "Hay una sincronización en curso. Esperá a que termine y probá de nuevo."
fi

systemctl --user disable --now obsync.timer >/dev/null 2>&1 || true
systemctl --user disable --now obsync-watch.service >/dev/null 2>&1 || true
rm -f "$UNITS/obsync@.service" "$UNITS/obsync.timer" "$UNITS/obsync-watch.service"
rm -rf "$UNITS/obsync.timer.d"
systemctl --user daemon-reload >/dev/null 2>&1 || true

if has gnome-extensions; then gnome-extensions disable "$UUID" >/dev/null 2>&1 || true; fi
rm -rf "$DATA/gnome-shell/extensions/$UUID"
if has python3; then
  python3 - "$UUID" 2>/dev/null <<'PY' || true
import sys
from gi.repository import Gio
src = Gio.SettingsSchemaSource.get_default()
if src and src.lookup("org.gnome.shell", True):
    s = Gio.Settings.new("org.gnome.shell")
    for key in ("enabled-extensions", "disabled-extensions"):
        old = s.get_strv(key)
        if sys.argv[1] in old:
            s.set_strv(key, [u for u in old if u != sys.argv[1]])
    Gio.Settings.sync()
PY
fi

rm -f "$BIN/obsync" "$BIN/obsync-gui"
rm -rf "$SHARE/obsync-gui/lib"
rm -f "$SHARE"/locale/*/LC_MESSAGES/obsync-gui.mo
rm -f "$DATA/applications/$APP_ID.desktop" "$DATA/icons/hicolor/scalable/apps/$APP_ID.svg"
has update-desktop-database && update-desktop-database -q "$DATA/applications" 2>/dev/null || true
if [[ -d "$DATA/fonts/obsync-gui" ]]; then
  rm -rf "$DATA/fonts/obsync-gui"
  has fc-cache && fc-cache -f "$DATA/fonts" >/dev/null 2>&1 || true
fi

say "Obsync-GUI was removed. Your notes were not touched." \
    "Obsync-GUI se desinstaló. Tus notas no se tocaron."
if [[ $purge == yes ]]; then
  rm -rf "$CONFIG/obsync-gui" "$STATE"
  say "The configuration and the activity log were removed too." \
      "También se borraron la configuración y el registro de actividad."
elif [[ -d "$CONFIG/obsync-gui" ]]; then
  say "The configuration stays in $CONFIG/obsync-gui (use --purge to remove it)." \
      "La configuración queda en $CONFIG/obsync-gui (con --purge se borra)."
fi
if [[ -d "$DATA/obsync-gui/backups" ]]; then
  say "Your backups stay in $DATA/obsync-gui/backups" \
      "Tus copias de seguridad quedan en $DATA/obsync-gui/backups"
else
  rmdir "$SHARE/obsync-gui" 2>/dev/null || true
fi
