<p align="center"><img src="design/obsync-icon.svg" width="96" alt=""></p>

# Obsync-GUI

**English** · [Español](README.es.md)

Keep your Obsidian vaults in sync with Google Drive, or any other cloud
[rclone](https://rclone.org) supports, from the GNOME desktop.

- **Desktop app**: status, progress, activity, conflicts and settings.
- **GNOME extension**: an icon in the top bar with a quick menu.
- **`obsync` command**: the same actions from the terminal.

Syncing goes both ways and runs in the background, even with the app closed.

> Obsync-GUI is a community project. It is not affiliated with Obsidian or rclone.

https://github.com/user-attachments/assets/d62e5884-25e4-4fa9-9058-6bc94d529ffb

## Screenshots

<p align="center">
  <img src="docs/screenshots/en/main.png" width="600" alt="Main window">
  <img src="docs/screenshots/en/menu.png" width="220" alt="Top bar menu">
</p>

## Requirements

| | Minimum |
|---|---|
| rclone | 1.66, with at least one remote set up (`rclone config`) |
| Python | 3.10, with PyGObject |
| GTK / libadwaita | GTK 4, libadwaita 1.5 |
| systemd | user services, for automatic sync |
| GNOME Shell | 51 tested; 45 or newer at your own risk. Only for the extension |

It is used daily on Fedora 45 with GNOME 51. The install, the command and the app
were also tested from scratch in clean Fedora 43 and Arch containers. On other GNOME
versions (45 or newer) the extension, the top bar icon, is **not tested**: the
installer says so and asks whether you want to install it anyway, at your own risk
(the default is no). The app and the sync do not depend on it, and on KDE, XFCE
and others only the app is used.

**Ubuntu 24.04 and Debian 13** ship rclone 1.60, which is too old: install a current
one from [rclone.org/downloads](https://rclone.org/downloads/) first.

`install.sh` detects your distribution and offers to install whatever is missing.
To do it yourself:

**Fedora**

```bash
sudo dnf install rclone python3-gobject gtk4 libadwaita gjs gettext
```

**Ubuntu / Debian**

```bash
sudo apt install rclone python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 gjs gettext
```

**Arch**

```bash
sudo pacman -S --needed rclone python-gobject gtk4 libadwaita gjs gettext
```

Some distributions package an rclone older than 1.66. The installer tells you if
that is your case; get a newer one from [rclone.org/downloads](https://rclone.org/downloads/).

## Install

```bash
git clone https://github.com/pepicont/Obsync-GUI.git
cd Obsync-GUI
./install.sh
```

Everything goes to your home folder. The installer only uses `sudo` for missing
packages, and it shows you the command and asks first.

Then **log out and back in** to see the icon in the top bar, and open **Obsync-GUI**
from the applications menu. The first time, an assistant asks for your vault folder
and your rclone remote, makes a backup, shows what would change and waits for your
confirmation. After that first sync, automatic sync is turned on.

<p align="center">
  <img src="docs/screenshots/en/wizard.png" width="420" alt="First run assistant">
  <img src="docs/screenshots/en/first-sync.png" width="340" alt="Summary before the first sync">
</p>

To update, run `git pull` and `./install.sh` again. Your settings are kept.

## Uninstall

```bash
./uninstall.sh
```

Your notes, your cloud files and your backups are never removed. Add `--purge` to
also delete the settings and the activity log.

## What each button does

- **Sync now** copies the changes in both directions. If a note was edited in two
  places, the newest version keeps its name and the other one is saved next to it as
  `Note.conflict1.md`. If more than 25 % of the files would be deleted, it stops and
  asks you first.
- **Check** compares your computer with the cloud and tells you whether they match.
  It changes nothing.
- **Repair** only appears when rclone loses track of the last sync. It makes a backup,
  simulates the repair, shows you the result and only goes ahead if you confirm. Notes
  you had deleted may reappear.

**When it syncs** is your choice: every 5, 15 or 30 minutes, or **only when something
changes**, which syncs about 30 seconds after you stop editing, plus once when you log
in. In that second mode changes made on another device arrive with your next sync, so
it suits people who write on one device at a time.

<p align="center">
  <img src="docs/screenshots/en/conflicts.png" width="340" alt="Notes in conflict">
  <img src="docs/screenshots/en/mass-delete.png" width="340" alt="Mass delete confirmation">
</p>
<p align="center">
  <img src="docs/screenshots/en/repair-needed.png" width="500" alt="A repair is needed">
  <img src="docs/screenshots/en/repair.png" width="340" alt="What Repair does">
</p>

`.obsidian/workspace*` (which tabs you have open) and `.trash/` are not synced. The
rest of `.obsidian`, with your plugins and theme, is synced unless you turn it off in
Preferences. Preferences also has the language and periodic backups of the vault.

<p align="center">
  <img src="docs/screenshots/en/preferences.png" width="360" alt="Preferences">
  <img src="docs/screenshots/en/commands.png" width="360" alt="Terminal commands">
</p>

## How it works

```
 GNOME extension        App              Terminal
        │                │                  │
        └── systemctl --user start ──┐      │
                                     ▼      ▼
   obsync.timer ───────────────▶  obsync (Python)  ──▶  rclone  ◀──▶  your cloud
   (every 5, 15 or 30 min)           │
                                     ▼
                                state.json  ──▶  read by the app and the extension
```

- **`obsync`** (Python, standard library only) builds the `rclone bisync` command, runs
  it and writes the result to `state.json`. A lock prevents two syncs at once.
- **systemd** user units run `obsync` on a timer and when you press a button. Nothing
  stays running between syncs, except in "only when something changes" mode, where a
  small process watches the vault folder.
- **The app** (Python, GTK 4, libadwaita) and **the extension** (JavaScript, GJS) only
  show that state and request actions.

| What | Where |
|---|---|
| Settings and filters | `~/.config/obsync-gui/` |
| Status and logs | `~/.local/state/obsync-gui/` |
| Backups | `~/.local/share/obsync-gui/backups/` |

Obsync-GUI never reads your cloud credentials: rclone handles them.

## From the terminal

```bash
obsync sync        # sync now
obsync check       # compare, change nothing
obsync status      # current state
obsync auto off    # turn automatic sync off (or on)
obsync on-change on  # sync only when something changes
obsync --help      # everything else
```

## Development

The app and the command run straight from the repository with `bin/obsync-gui` and
`bin/obsync`. They use your real settings.

```bash
python3 -m unittest tests/test_local.py   # sync logic, with local folders
tests/install/run.sh                      # installer, in a throwaway home folder
tests/app/run-headless.sh                 # app, in a headless GNOME Shell
tests/extension/run-headless.sh           # extension, in a headless GNOME Shell
tools/media/make.sh                       # screenshots and demo for this page (Pillow, ffmpeg)
```

Translations live in `po/`.

## License

[MIT](LICENSE). The bundled [Inter](https://rsms.me/inter/) font is under the
[SIL Open Font License](data/fonts/Inter/OFL.txt).
