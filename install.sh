#!/usr/bin/env bash
# Installs Obsync-GUI for the current user. Run it again to update.
#
#   ./install.sh [--help]
#
# Everything goes to your home folder, without sudo. The only exception: if a
# dependency is missing, it shows the command for your distribution and asks
# before running it with sudo.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
UUID="obsync-gui@pepicont.github.io"
APP_ID="io.github.pepicont.ObsyncGUI"
BIN="$HOME/.local/bin"
SHARE="$HOME/.local/share"            # fixed: bin/obsync looks for ../share/obsync-gui/lib
DATA="${XDG_DATA_HOME:-$SHARE}"
UNITS="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
STATE="${XDG_STATE_HOME:-$HOME/.local/state}/obsync-gui"
OS_RELEASE="${OBSYNC_OS_RELEASE:-/etc/os-release}"   # overridable for the tests

lang="${LC_ALL:-${LC_MESSAGES:-${LANG:-}}}"
t() { if [[ "$lang" == es* ]]; then printf '%s' "$2"; else printf '%s' "$1"; fi; }
say() { printf '%s\n' "$(t "$1" "$2")"; }
step() { printf '  \033[32m✓\033[0m %s\n' "$(t "$1" "$2")"; }
warn() { printf '  \033[33m!\033[0m %s\n' "$(t "$1" "$2")"; }
die() { printf '\033[31m%s\033[0m\n' "$(t "$1" "$2")" >&2; exit 1; }

case "${1:-}" in
  "") ;;
  -h|--help) sed -n '2,8s/^# \{0,1\}//p' "${BASH_SOURCE[0]}"; exit 0 ;;
  *) die "Unknown option: $1 (try --help)" "Opción desconocida: $1 (probá --help)" ;;
esac
[[ $EUID -ne 0 ]] || die "Run it as your own user, without sudo." "Correlo con tu usuario, sin sudo."

# ------------------------------------------------------------- dependencies
has() { command -v "$1" >/dev/null 2>&1; }
has_gi() {  # namespace version
  python3 -c "import gi, sys; gi.require_version(sys.argv[1], sys.argv[2])" "$1" "$2" >/dev/null 2>&1
}

# Fills MISSING with generic names; package_for translates them per distribution.
find_missing() {
  MISSING=()
  has python3 || MISSING+=(python3)
  has rclone || MISSING+=(rclone)
  has msgfmt || MISSING+=(gettext)
  python3 -c "import gi" >/dev/null 2>&1 || MISSING+=(pygobject)
  has_gi Gtk 4.0 || MISSING+=(gtk4)
  has_gi Adw 1 || MISSING+=(libadwaita)
  # GJS only matters for the GNOME extension
  if has gnome-shell && ! has gjs; then MISSING+=(gjs); fi
}

# Prints dnf | apt | pacman, or nothing if the distribution is not known.
detect_manager() {
  [[ -r "$OS_RELEASE" ]] || return 0
  [[ ! -e /run/ostree-booted ]] || return 0    # Silverblue & co.: dnf install does not apply
  local ids id
  ids="$(. "$OS_RELEASE" && printf '%s %s' "${ID:-}" "${ID_LIKE:-}")"
  for id in $ids; do
    case "$id" in
      fedora|rhel|centos) echo dnf; return ;;
      debian|ubuntu) echo apt; return ;;
      arch|archlinux) echo pacman; return ;;
    esac
  done
}

package_for() {  # manager generic-name
  case "$1:$2" in
    dnf:pygobject) echo python3-gobject ;;
    apt:pygobject) echo python3-gi ;;
    apt:gtk4) echo gir1.2-gtk-4.0 ;;
    apt:libadwaita) echo gir1.2-adw-1 ;;
    pacman:python3) echo python ;;
    pacman:pygobject) echo python-gobject ;;
    *) echo "$2" ;;
  esac
}

say "Checking dependencies…" "Revisando dependencias…"
find_missing
if ((${#MISSING[@]})); then
  manager="$(detect_manager)"
  list="${MISSING[*]}"
  if [[ -z "$manager" ]] || ! has "$manager"; then
    die "Missing: $list. I don't know how to install them on this system: install them with your package manager and run this again." \
        "Faltan: $list. No sé cómo instalarlas en este sistema: instalalas con tu gestor de paquetes y volvé a correr esto."
  fi
  packages=()
  for name in "${MISSING[@]}"; do packages+=("$(package_for "$manager" "$name")"); done
  case "$manager" in
    dnf) cmd=(sudo dnf install "${packages[@]}") ;;
    apt) cmd=(sudo apt install "${packages[@]}") ;;
    pacman) cmd=(sudo pacman -S --needed "${packages[@]}") ;;
  esac
  say "Missing: $list" "Faltan: $list"
  say "To install them, this has to run:" "Para instalarlas hay que correr:"
  printf '\n  %s\n\n' "${cmd[*]}"
  answer=""
  if [[ -t 0 ]]; then
    read -r -p "$(t "Run it now? [y/N] " "¿Lo corro ahora? [s/N] ")" answer || true
  fi
  case "$answer" in
    [sSyY]|[sS][iIíÍ]|[yY][eE][sS]) ;;
    *) say "Nothing was installed. Run that command and then ./install.sh again." \
           "No se instaló nada. Corré ese comando y después ./install.sh de nuevo."
       exit 1 ;;
  esac
  "${cmd[@]}" || die "The packages could not be installed." "No se pudieron instalar los paquetes."
  hash -r
  find_missing
  ((${#MISSING[@]} == 0)) || die "Still missing: ${MISSING[*]}" "Todavía faltan: ${MISSING[*]}"
fi

# Old versions: having the package is not enough.
bisync_help="$(rclone bisync --help 2>&1 || true)"
for flag in --resync-mode --conflict-resolve --max-lock; do
  [[ "$bisync_help" == *"$flag"* ]] || die \
    "Your rclone is too old ($(rclone version 2>/dev/null | head -n1)): 1.66 or newer is needed. See https://rclone.org/downloads/" \
    "Tu rclone es muy viejo ($(rclone version 2>/dev/null | head -n1)): hace falta 1.66 o más nuevo. Mirá https://rclone.org/downloads/"
done
python3 - <<'PY' || die "libadwaita 1.5 and Python 3.10 or newer are needed." "Hacen falta libadwaita 1.5 y Python 3.10, o más nuevos."
import sys
import gi
gi.require_version("Adw", "1")
from gi.repository import Adw
sys.exit(not (sys.version_info >= (3, 10) and (Adw.MAJOR_VERSION, Adw.MINOR_VERSION) >= (1, 5)))
PY
step "Dependencies ready" "Dependencias listas"

# ------------------------------------------------------------------ install
# Same lock as obsync: never swap the program in the middle of a sync.
mkdir -p "$STATE"
if has flock; then
  exec 9>>"$STATE/obsync.lock"
  flock -n 9 || die "A sync is running. Wait until it finishes and try again." \
                    "Hay una sincronización en curso. Esperá a que termine y probá de nuevo."
fi

say "Installing…" "Instalando…"
BUILD="$(mktemp -d)"
trap 'rm -rf "$BUILD"' EXIT

mkdir -p "$BUILD/lib"
cp -r "$REPO/src/obsync" "$REPO/src/obsync_gui" "$BUILD/lib/"
find "$BUILD/lib" -name __pycache__ -type d -prune -exec rm -rf {} +
mkdir -p "$SHARE/obsync-gui"
rm -rf "$SHARE/obsync-gui/lib"
cp -r "$BUILD/lib" "$SHARE/obsync-gui/lib"
install -Dm755 "$REPO/bin/obsync" "$BIN/obsync"
install -Dm755 "$REPO/bin/obsync-gui" "$BIN/obsync-gui"
step "Command obsync and the app" "Comando obsync y la app"

mkdir -p "$BUILD/locale"
for po in "$REPO"/po/*.po; do
  code="$(basename "$po" .po)"
  mkdir -p "$BUILD/locale/$code/LC_MESSAGES"
  msgfmt -o "$BUILD/locale/$code/LC_MESSAGES/obsync-gui.mo" "$po"
  install -Dm644 "$BUILD/locale/$code/LC_MESSAGES/obsync-gui.mo" \
    "$SHARE/locale/$code/LC_MESSAGES/obsync-gui.mo"
done
step "Translations" "Traducciones"

mkdir -p "$DATA/applications"
desktop="$(<"$REPO/data/applications/$APP_ID.desktop.in")"
printf '%s\n' "${desktop//@BINDIR@/"$BIN"}" > "$DATA/applications/$APP_ID.desktop"
install -Dm644 "$REPO/data/icons/hicolor/scalable/apps/$APP_ID.svg" \
  "$DATA/icons/hicolor/scalable/apps/$APP_ID.svg"
touch "$DATA/icons/hicolor"
has update-desktop-database && update-desktop-database -q "$DATA/applications" || true
step "App launcher and icon" "Acceso de la app e ícono"

if has fc-list && [[ -n "$(fc-list "Inter" family 2>/dev/null)" ]]; then
  step "Inter font already installed" "La fuente Inter ya estaba"
else
  mkdir -p "$DATA/fonts/obsync-gui"
  cp "$REPO"/data/fonts/Inter/* "$DATA/fonts/obsync-gui/"
  has fc-cache && fc-cache -f "$DATA/fonts/obsync-gui" >/dev/null 2>&1 || true
  step "Inter font" "Fuente Inter"
fi

for unit in obsync@.service obsync.timer obsync-watch.service; do
  install -Dm644 "$REPO/data/systemd/$unit" "$UNITS/$unit"
done
if has flock; then exec 9>&-; fi   # program in place: let the timer sync again
timer_on=no
if systemctl --user daemon-reload >/dev/null 2>&1; then
  if [[ "$(systemctl --user is-enabled obsync.timer 2>/dev/null || true)" == enabled ]]; then
    timer_on=yes
    systemctl --user restart obsync.timer || true
  fi
  if [[ "$(systemctl --user is-enabled obsync-watch.service 2>/dev/null || true)" == enabled ]]; then
    timer_on=yes                       # "sync on change" counts as automatic
    systemctl --user restart obsync-watch.service || true
  fi
  step "Sync service and timer" "Servicio y timer de sincronización"
else
  warn "systemd --user is not available: automatic sync will not work, manual sync will." \
       "systemd --user no está disponible: la sincronización automática no va a andar, la manual sí."
fi

relogin=no
if has gnome-shell; then
  shell_major="$(gnome-shell --version 2>/dev/null | grep -oE '[0-9]+' | head -n1 || true)"
  ext="$DATA/gnome-shell/extensions/$UUID"
  # lists_version metadata.json: does it declare this GNOME version?
  lists_version() {
    python3 -c 'import json, sys; sys.exit(sys.argv[2] not in json.load(open(sys.argv[1]))["shell-version"])' \
      "$1" "$shell_major" 2>/dev/null
  }
  wanted=no forced=no
  if lists_version "$REPO/extension/$UUID/metadata.json"; then
    wanted=yes
  elif [[ -n "$shell_major" ]] && ((shell_major >= 45)); then   # older ones cannot load it at all
    if lists_version "$ext/metadata.json"; then
      wanted=yes forced=yes                       # already accepted in an earlier run
    elif [[ -t 0 ]]; then
      warn "The extension (the top bar icon) has not been tested on GNOME $shell_major. It may not work." \
           "La extensión (el ícono de la barra) no está probada en GNOME $shell_major. Puede que no funcione."
      answer=""
      read -r -p "$(t "Install it anyway, at your own risk? [y/N] " "¿Instalarla igual, bajo tu responsabilidad? [s/N] ")" answer || true
      case "$answer" in [sSyY]|[sS][iIíÍ]|[yY][eE][sS]) wanted=yes forced=yes ;; esac
    fi
  fi
  if [[ $wanted == yes ]]; then
    first_time=yes
    [[ ! -d "$ext" ]] || first_time=no
    rm -rf "$ext"
    mkdir -p "$ext"
    cp -r "$REPO/extension/$UUID/." "$ext/"
    cp -r "$BUILD/locale" "$ext/locale"
    # GNOME only loads it if its version is listed: add it to the installed copy
    [[ $forced == no ]] || python3 - "$ext/metadata.json" "$shell_major" <<'PY'
import json, sys
path, version = sys.argv[1:]
data = json.load(open(path))
data["shell-version"].append(version)
json.dump(data, open(path, "w"), indent=2)
PY
    # A running shell does not know a new extension yet, so `gnome-extensions
    # enable` would fail: add it to the enabled list for the next login.
    # Only the first time: an update respects that the user turned it off.
    [[ $first_time == no ]] || python3 - "$UUID" <<'PY' || true
import sys
from gi.repository import Gio
uuid = sys.argv[1]
src = Gio.SettingsSchemaSource.get_default()
if src and src.lookup("org.gnome.shell", True):
    s = Gio.Settings.new("org.gnome.shell")
    on = s.get_strv("enabled-extensions")
    if uuid not in on:
        s.set_strv("enabled-extensions", on + [uuid])
    off = s.get_strv("disabled-extensions")
    if uuid in off:
        s.set_strv("disabled-extensions", [u for u in off if u != uuid])
    Gio.Settings.sync()
PY
    relogin=yes
    step "GNOME extension" "Extensión de GNOME"
  else
    warn "The extension is not tested on GNOME ${shell_major:-?} and was not installed. The app works without it." \
         "La extensión no está probada en GNOME ${shell_major:-?} y no se instaló. La app funciona sin ella."
  fi
fi

# ------------------------------------------------------------------ summary
echo
say "Obsync-GUI is installed. Open it from the applications menu." \
    "Obsync-GUI quedó instalado. Abrilo desde el buscador de aplicaciones."
if [[ $relogin == yes ]]; then
  say "Log out and back in to see the icon in the top bar." \
      "Cerrá la sesión y volvé a entrar para ver el ícono en la barra superior."
fi
if [[ $timer_on == no ]]; then
  say "Automatic sync is off: turn it on with the switch in the app." \
      "La sincronización automática está apagada: prendela con el interruptor de la app."
fi
case ":$PATH:" in
  *":$BIN:"*) ;;
  *) warn "$BIN is not in your PATH: add it to use obsync from the terminal." \
          "$BIN no está en tu PATH: agregalo para usar obsync desde la terminal." ;;
esac
