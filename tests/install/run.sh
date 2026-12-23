#!/usr/bin/env bash
# Tests install.sh / uninstall.sh in a throwaway home folder, with its own
# D-Bus and dconf and with fake sudo, package managers and systemctl. Nothing
# touches the real home, session or system.
#
#   tests/install/run.sh
set -uo pipefail
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
if [[ -z "${OBSYNC_TEST_T:-}" ]]; then
  T="$(mktemp -d -t obsync-install-XXXX)"
  trap 'rm -rf "$T"' EXIT
  mkdir -p "$T/my home" "$T/run" && chmod 700 "$T/run"
  env -i HOME="$T/my home" PATH="/usr/bin:/bin" LANG=C.UTF-8 XDG_RUNTIME_DIR="$T/run" \
    OBSYNC_TEST_T="$T" dbus-run-session -- bash "$0"
  exit $?
fi
T="$OBSYNC_TEST_T"
fails=0
check() {  # description, command...
  local what="$1"; shift
  if "$@" >/dev/null 2>&1; then echo "PASS $what"; else echo "FAIL $what"; fails=$((fails + 1)); fi
}
has_text() { [[ "$OUTPUT" == *"$1"* ]]; }
lacks_text() { [[ "$OUTPUT" != *"$1"* ]]; }
missing() { [[ ! -e "$1" ]]; }

# --- fakes: a PATH with every real tool except rclone, which can be "installed"
F="$T/fake"; mkdir -p "$F"
ln -s /usr/bin/* "$F/" 2>/dev/null
rm -f "$F"/{rclone,sudo,dnf,apt,pacman,systemctl}
for m in dnf apt pacman; do printf '#!/bin/sh\nexit 0\n' > "$F/$m"; done
cat > "$F/sudo" <<SH
#!/bin/sh
echo "\$*" >> "$T/sudo.log"
ln -sf /usr/bin/rclone "$F/rclone"
SH
cat > "$F/systemctl" <<SH
#!/bin/sh
echo "\$*" >> "$T/systemctl.log"
case "\$*" in *is-enabled*) cat "$T/timer-state" 2>/dev/null || echo disabled ;; esac
exit 0
SH
chmod +x "$F"/{dnf,apt,pacman,sudo,systemctl}
export PATH="$F"

os() { printf '%s\n' "$@" > "$T/os-release"; export OBSYNC_OS_RELEASE="$T/os-release"; }
with_tty() {  # answer; runs install.sh in a pseudo terminal
  OUTPUT="$(python3 - "$1" "$REPO/install.sh" <<'PY'
import os, pty, sys
pid, fd = pty.fork()
if pid == 0:
    os.execvp("bash", ["bash", sys.argv[2]])
os.write(fd, (sys.argv[1] + "\n").encode())
out = b""
while True:
    try:
        chunk = os.read(fd, 4096)
    except OSError:
        break
    if not chunk:
        break
    out += chunk
sys.stdout.write(out.decode(errors="replace"))
sys.stdout.flush()
sys.exit(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]))
PY
)"; CODE=$?
}

# --- dependencies
os 'ID=fedora'
with_tty ""
check "fedora: shows the dnf command" has_text "sudo dnf install rclone"
check "fedora: only its own command" lacks_text "apt install"
check "enter means no: sudo not used" missing "$T/sudo.log"
check "no: nothing installed" missing "$HOME/.local/bin/obsync"
os 'ID=linuxmint' 'ID_LIKE="ubuntu debian"'
with_tty "n"; check "mint (ID_LIKE): apt" has_text "sudo apt install rclone"
os 'ID=manjaro' 'ID_LIKE=arch'
with_tty "n"; check "manjaro (ID_LIKE): pacman" has_text "sudo pacman -S --needed rclone"
os 'ID=somethingelse'
with_tty "y"; check "unknown distribution: lists what is missing" has_text "Missing: rclone"
check "unknown distribution: sudo not used" missing "$T/sudo.log"
os 'ID=fedora'
OUTPUT="$(echo y | bash "$REPO/install.sh" 2>&1)"
check "without a terminal: sudo not used" missing "$T/sudo.log"

printf '#!/bin/sh\necho "rclone v1.60.1"\n' > "$F/rclone"; chmod +x "$F/rclone"
OUTPUT="$(bash "$REPO/install.sh" 2>&1)"
check "old rclone is refused" has_text "rclone is too old"
rm -f "$F/rclone"

with_tty "y"
check "yes: runs exactly the command shown" test "$(cat "$T/sudo.log")" = "dnf install rclone"
check "yes: goes on and installs" test -x "$HOME/.local/bin/obsync"
[[ $CODE == 0 ]] || { echo "FAIL install exit code $CODE"; echo "$OUTPUT"; fails=$((fails + 1)); }

# --- what was installed
S="$HOME/.local/share"; E="$S/gnome-shell/extensions/obsync-gui@pepicont.github.io"
D="$S/applications/io.github.pepicont.ObsyncGUI.desktop"
check "desktop file is valid" desktop-file-validate "$D"
check "desktop file points to the app" grep -qF "Exec=\"$HOME/.local/bin/obsync-gui\"" "$D"
check "icon" test -f "$S/icons/hicolor/scalable/apps/io.github.pepicont.ObsyncGUI.svg"
check "units" test -f "$HOME/.config/systemd/user/obsync.timer"
check "watcher unit" test -f "$HOME/.config/systemd/user/obsync-watch.service"
check "timer is not enabled behind the user's back" bash -c "! grep -q 'enable --now' '$T/systemctl.log'"
if command -v gnome-shell >/dev/null && [[ -d "$E" ]]; then
  check "extension with its translation" test -f "$E/locale/es/LC_MESSAGES/obsync-gui.mo"
  check "extension enabled for the next login" bash -c "gsettings get org.gnome.shell enabled-extensions | grep -q obsync-gui@"
fi
tr_test='import sys; sys.path.insert(0, sys.argv[1]); from obsync_gui.i18n import _; print(_("All synced"))'
check "installed app finds the Spanish texts" \
  test "$(LANGUAGE=es LC_ALL=C.UTF-8 python3 -c "$tr_test" "$S/obsync-gui/lib")" = "Todo sincronizado"

# --- the installed command really syncs (two local folders)
mkdir -p "$T/vault" "$T/cloud"; echo hola > "$T/vault/a.md"; : > "$T/rclone.conf"
export RCLONE_CONFIG="$T/rclone.conf"
O="$HOME/.local/bin/obsync"
check "installed obsync: init" "$O" init --local "$T/vault" --remote "$T/cloud"
check "installed obsync: repair-preview" "$O" repair-preview
check "installed obsync: repair" "$O" repair
check "installed obsync: sync" "$O" sync
check "the note reached the other side" test -f "$T/cloud/a.md"

# --- update
echo enabled > "$T/timer-state"; : > "$T/systemctl.log"
touch "$S/obsync-gui/lib/old-file.py"
gsettings set org.gnome.shell enabled-extensions "[]" 2>/dev/null
OUTPUT="$(bash "$REPO/install.sh" 2>&1)"
check "update: works again on top" has_text "is installed"
check "update: old files are gone" missing "$S/obsync-gui/lib/old-file.py"
check "update: keeps the configuration" grep -q "$T/vault" "$HOME/.config/obsync-gui/config.json"
check "update: keeps the backups" bash -c "ls '$S/obsync-gui/backups/'*.tar.gz"
check "update: restarts an enabled timer" grep -q "restart obsync.timer" "$T/systemctl.log"
check "update: respects a disabled extension" bash -c "! gsettings get org.gnome.shell enabled-extensions | grep -q obsync-gui@"

# --- a GNOME version the extension was not tested on
rm -f "$F/gnome-shell"; printf '#!/bin/sh\necho "GNOME Shell 50.6"\n' > "$F/gnome-shell"; chmod +x "$F/gnome-shell"
rm -rf "$E"
OUTPUT="$(echo y | bash "$REPO/install.sh" 2>&1)"
check "other GNOME, no terminal: extension not installed" missing "$E"
with_tty "n"; check "other GNOME: asks first" has_text "at your own risk"
check "other GNOME, no: extension not installed" missing "$E"
with_tty "y"
check "other GNOME, yes: installed and declared for that version" grep -q '"50"' "$E/metadata.json"
OUTPUT="$(bash "$REPO/install.sh" 2>&1)"
check "other GNOME, update: keeps it without asking" grep -q '"50"' "$E/metadata.json"
check "the repository copy is not touched" bash -c "! grep -q '\"50\"' '$REPO'/extension/*/metadata.json"
printf '#!/bin/sh\necho "GNOME Shell 44.9"\n' > "$F/gnome-shell"; rm -rf "$E"
with_tty "y"; check "GNOME older than 45: not offered" missing "$E"

# --- never in the middle of a sync
exec 8>>"$HOME/.local/state/obsync-gui/obsync.lock"; flock -n 8
OUTPUT="$(bash "$REPO/install.sh" 2>&1 8>&-)"; check "install waits for a running sync" has_text "A sync is running"
OUTPUT="$(bash "$REPO/uninstall.sh" 2>&1 8>&-)"; check "uninstall waits for a running sync" has_text "A sync is running"
check "uninstall refused: still installed" test -x "$O"
exec 8>&-

# --- uninstall
mkdir -p "$HOME/.config/systemd/user/obsync.timer.d"
OUTPUT="$(LANG=es_AR.UTF-8 bash "$REPO/uninstall.sh" 2>&1)"
check "uninstall: speaks Spanish" has_text "se desinstaló"
check "uninstall: timer turned off" grep -q "disable --now obsync.timer" "$T/systemctl.log"
left="$(cd "$HOME" && find . -path '*obsync*' -type f | grep -v -e '/.config/obsync-gui/' -e '/.local/state/obsync-gui/' -e '/obsync-gui/backups/' -e '/.cache/')"
check "uninstall: no program files left ($left)" test -z "$left"
check "uninstall: keeps the configuration" test -f "$HOME/.config/obsync-gui/config.json"
check "uninstall: keeps the backups" bash -c "ls '$S/obsync-gui/backups/'*.tar.gz"
check "uninstall: keeps the notes" test -f "$T/vault/a.md"
OUTPUT="$(bash "$REPO/uninstall.sh" --purge 2>&1)"
check "purge: removes the configuration" missing "$HOME/.config/obsync-gui"
check "purge: still keeps the backups" bash -c "ls '$S/obsync-gui/backups/'*.tar.gz"

echo; [[ $fails == 0 ]] && echo "INSTALL OK" || echo "INSTALL: $fails FAILED"
exit $((fails > 0))
