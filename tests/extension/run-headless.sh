#!/usr/bin/env bash
# Runs the extension in an isolated, headless GNOME Shell and takes screenshots
# of the menu in every state. Nothing touches the real session: own D-Bus,
# own dconf, own XDG dirs and a fake state.json.
#
#   tests/extension/run-headless.sh [output-dir]
set -euo pipefail
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
UUID="obsync-gui@pepicont.github.io"
OUT="${1:-$(mktemp -d -t obsync-shot-XXXX)}"
T="$(mktemp -d -t obsync-shell-XXXX)"
mkdir -p "$OUT"
export XDG_CONFIG_HOME="$T/config" XDG_DATA_HOME="$T/data" XDG_STATE_HOME="$T/state" \
       XDG_CACHE_HOME="$T/cache" XDG_RUNTIME_DIR="$T/run" OBSYNC_SHOTS="$OUT" OBSYNC_T="$T"
mkdir -p "$XDG_RUNTIME_DIR" && chmod 700 "$XDG_RUNTIME_DIR"
EXT="$XDG_DATA_HOME/gnome-shell/extensions"
mkdir -p "$EXT"
cp -r "$REPO/extension/$UUID" "$EXT/"
cp -r "$REPO/tests/extension/helper@obsync-test" "$EXT/"
if [ -d "$REPO/build/locale" ]; then cp -r "$REPO/build/locale" "$EXT/$UUID/"; fi
export OBSYNC_REPO="$REPO" PATH="$REPO/bin:$PATH"
echo "temp: $T  shots: $OUT"
dbus-run-session -- bash "$REPO/tests/extension/inner.sh"
