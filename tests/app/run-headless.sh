#!/usr/bin/env bash
# Runs the Obsync-GUI app in an isolated, headless GNOME Shell and takes
# screenshots of the window in several states. Own D-Bus, dconf and XDG dirs,
# fake config/state: nothing touches the real session or the real vault.
#
#   tests/app/run-headless.sh [output-dir] [lang]
set -euo pipefail
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
OUT="${1:-$(mktemp -d -t obsync-app-shot-XXXX)}"
T="$(mktemp -d -t obsync-app-XXXX)"
mkdir -p "$OUT"
export XDG_CONFIG_HOME="$T/config" XDG_DATA_HOME="$T/data" XDG_STATE_HOME="$T/state" \
       XDG_CACHE_HOME="$T/cache" XDG_RUNTIME_DIR="$T/run" OBSYNC_SHOTS="$OUT" OBSYNC_T="$T" \
       OBSYNC_REPO="$REPO" RCLONE_CONFIG="$T/rclone.conf"
[ -n "${2:-}" ] && export LANGUAGE="$2"
: > "$RCLONE_CONFIG"
mkdir -p "$XDG_RUNTIME_DIR" && chmod 700 "$XDG_RUNTIME_DIR"
EXT="$XDG_DATA_HOME/gnome-shell/extensions"
mkdir -p "$EXT" "$T/vault/.obsidian"
cp -r "$REPO/tests/extension/helper@obsync-test" "$EXT/"
echo "temp: $T  shots: $OUT"
dbus-run-session -- bash "$REPO/tests/app/inner.sh"
