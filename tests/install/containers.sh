#!/usr/bin/env bash
# Clean install in throwaway containers (podman, no sudo on your machine):
# a new user runs ./install.sh, accepts the dependencies, and then the command
# and the app do a first sync between local folders.
#
#   tests/install/containers.sh [image...]
#
# RCLONE_BIN: a static rclone to use where the distribution's one is too old.
set -uo pipefail
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
IMAGES=("$@")
((${#IMAGES[@]})) || IMAGES=(fedora:latest ubuntu:24.04 debian:13 archlinux:latest)
T="$(mktemp -d -t obsync-containers-XXXX)"
trap 'rm -rf "$T"' EXIT
git -C "$REPO" archive HEAD | { mkdir "$T/repo" && tar -x -C "$T/repo"; }
chmod -R a+rX "$T"
[[ -z "${RCLONE_BIN:-}" ]] || install -m755 "$RCLONE_BIN" "$T/rclone-new"

cat > "$T/root.sh" <<'IN'
# what a fresh desktop already has, plus what the test itself needs
if command -v apt-get >/dev/null; then
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq && apt-get install -y -qq sudo xvfb xauth dbus dbus-user-session >/dev/null
elif command -v dnf >/dev/null; then
  dnf install -y -q sudo util-linux-script xorg-x11-server-Xvfb xorg-x11-xauth dbus-daemon >/dev/null
else
  pacman -Syu --noconfirm --needed sudo xorg-server-xvfb xorg-xauth dbus >/dev/null
fi
useradd -m tester && echo 'tester ALL=(ALL) NOPASSWD: ALL' > /etc/sudoers.d/tester
cp -r /src/repo /home/tester/Obsync-GUI && chown -R tester: /home/tester/Obsync-GUI
export DEBIAN_FRONTEND=noninteractive
su tester -c "DEBIAN_FRONTEND=noninteractive bash /src/user.sh"
IN

cat > "$T/user.sh" <<'IN'
export HOME=/home/tester LANG=C.UTF-8 DEBIAN_FRONTEND=noninteractive
cd ~/Obsync-GUI
# answer "y" in a real terminal; apt/dnf/pacman then ask their own question
install() { (sleep 3; echo y; sleep 2; while sleep 2; do echo y; done) 2>/dev/null |
  timeout 900 script -qec "./install.sh" /dev/null 2>&1 | grep -aE "✓|!|Missing|sudo |installed|old|needed|rror|Nothing" | head -30; }
command -v script >/dev/null || echo "RESULT no 'script' command"
install
if ! command -v rclone >/dev/null; then echo "RESULT FAIL rclone not installed"; exit 1; fi
echo "RESULT distro rclone: $(rclone version | head -1)"
if [[ ! -x ~/.local/bin/obsync && -x /src/rclone-new ]]; then
  echo "RESULT distro rclone too old: retrying with a newer one"
  sudo install -m755 /src/rclone-new /usr/local/bin/rclone; hash -r; install
fi
[[ -x ~/.local/bin/obsync ]] || { echo "RESULT FAIL not installed"; exit 1; }
echo "RESULT installed"
O=~/.local/bin/obsync
mkdir -p /tmp/v /tmp/c && echo hi > /tmp/v/a.md
$O init --local /tmp/v --remote /tmp/c >/dev/null && $O repair-preview >/dev/null && $O repair >/dev/null &&
  echo two > /tmp/v/b.md && $O sync >/dev/null && [[ -f /tmp/c/b.md ]] && echo "RESULT command syncs" || echo "RESULT FAIL command"
# the app: wizard, first sync and a normal sync, under a virtual X server
rm -rf ~/.config/obsync-gui ~/.local/state/obsync-gui
mkdir -p /tmp/t/vault/.obsidian /tmp/t/cloud/Vault /tmp/shots /tmp/run && chmod 700 /tmp/run
printf 'a\n' > /tmp/t/vault/a.md; printf 'b\n' > /tmp/t/vault/b.md; printf '{}' > /tmp/t/vault/.obsidian/app.json
mkdir -p ~/.config/rclone; printf '[testremote]\ntype = alias\nremote = /tmp/t/cloud\n' > ~/.config/rclone/rclone.conf
XDG_RUNTIME_DIR=/tmp/run OBSYNC_REPO=$PWD OBSYNC_T=/tmp/t OBSYNC_SHOTS=/tmp/shots GDK_BACKEND=x11 GSK_RENDERER=cairo \
  timeout 240 xvfb-run -a dbus-run-session -- python3 tests/app/flow.py > /tmp/flow.txt 2>/tmp/app.log
grep -E "FAIL|FLOW" /tmp/flow.txt | sed 's/^/RESULT app /'
grep -E "Traceback|CRITICAL|Error" /tmp/app.log | sort | uniq -c | head -8 | sed 's/^/RESULT log /'
./uninstall.sh >/dev/null && [[ ! -e $O ]] && echo "RESULT uninstalls" || echo "RESULT FAIL uninstall"
IN

for image in "${IMAGES[@]}"; do
  echo "=== $image"
  timeout 1500 podman run --rm -v "$T:/src:ro,Z" "docker.io/library/$image" bash /src/root.sh 2>&1 |
    tee "$T/log" | grep -aE "^RESULT|✓|Missing|sudo |old|needed"
  grep -q "^RESULT" "$T/log" || tail -15 "$T/log"
done
