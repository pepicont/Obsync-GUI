#!/usr/bin/env bash
# Takes the screenshots in a headless GNOME Shell, with made-up data and a
# temporary home folder, and builds docs/screenshots and the demo videos.
#
#   tools/media/make.sh
set -euo pipefail
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
T="$(mktemp -d -t obsync-media-XXXX)"
trap 'rm -rf "$T"' EXIT
for po in "$REPO"/po/*.po; do
  dir="$REPO/build/locale/$(basename "$po" .po)/LC_MESSAGES"
  mkdir -p "$dir" && msgfmt -o "$dir/obsync-gui.mo" "$po"
done
for lang in es en; do
  home="$T/home-$lang"; mkdir -p "$home"
  HOME="$home" OBSYNC_DEMO=1 OBSYNC_VAULT="$home/Documents/Vault" OBSYNC_LANG=$lang \
    "$REPO/tests/app/run-headless.sh" "$T/shots/$lang/app" $lang >/dev/null
  OBSYNC_LANG=$lang OBSYNC_REMOTE=gdrive:Obsidian/Vault \
    "$REPO/tests/extension/run-headless.sh" "$T/shots/$lang/ext" >/dev/null
done
"$REPO/tools/media/make.py" "$T/shots" "$@"
