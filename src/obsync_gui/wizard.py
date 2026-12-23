"""First-use wizard: rclone → vault folder → remote → first sync (backup + simulation + confirm)."""

import shutil
from pathlib import Path

from gi.repository import Gio, GLib, Gtk

from obsync import config

from . import backend as be
from .i18n import _
from .widgets import box, button, icon_image, label

STEPS = ("rclone", "vault", "remote", "done")


class Wizard(Gtk.Box):
    def __init__(self, window):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER,
                         halign=Gtk.Align.CENTER)
        self.win = window
        self.busy = False
        self.vault_path: str | None = None
        self.remotes: list[tuple[str, str]] = []

        card = box(vertical=True, spacing=18, css="o-card o-wizard-card")
        card.set_size_request(580, -1)
        head = box(spacing=16)
        head.append(icon_image(48))
        texts = box(vertical=True, valign=Gtk.Align.CENTER)
        texts.append(label(_("Welcome to Obsync-GUI"), "o-title"))
        texts.append(label(_("Let's set up your vault in three steps."), "o-subtitle"))
        head.append(texts)
        card.append(head)

        self.dots = box(spacing=6)
        self._dot_widgets = []
        for _s in STEPS[:3]:
            d = box(css="o-step-dot", valign=Gtk.Align.CENTER)
            self._dot_widgets.append(d)
            self.dots.append(d)
        card.append(self.dots)

        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT,
                               vhomogeneous=False)
        self.stack.add_named(self._page_rclone(), "rclone")
        self.stack.add_named(self._page_vault(), "vault")
        self.stack.add_named(self._page_remote(), "remote")
        card.append(self.stack)
        self.append(card)
        self._step = "rclone"
        self._go("rclone")

    # ---------------------------------------------------------------- pages
    def _page_rclone(self) -> Gtk.Widget:
        page = box(vertical=True, spacing=14)
        page.append(label(_("1. rclone"), "o-heading"))
        page.append(label(_("Obsync-GUI uses rclone to copy your notes to the cloud (Google Drive, "
                            "OneDrive, Dropbox, an SFTP server…)."), "o-step-text", wrap=True))
        self.rclone_status = label("", "o-alert o-alert-ok", wrap=True)
        page.append(self.rclone_status)
        self.rclone_help = label("", "o-step-text", wrap=True, selectable=True)
        page.append(self.rclone_help)
        actions = box(spacing=10)
        self.rclone_retry = button(_("Check again"), "secondary", self._check_rclone, hexpand=True)
        actions.append(self.rclone_retry)
        self.rclone_next = button(_("Next"), "primary", lambda: self._go("vault"), hexpand=True)
        actions.append(self.rclone_next)
        page.append(actions)
        return page

    def _page_vault(self) -> Gtk.Widget:
        page = box(vertical=True, spacing=14)
        page.append(label(_("2. Your vault"), "o-heading"))
        page.append(label(_("Choose the folder of your Obsidian vault on this computer."),
                          "o-step-text", wrap=True))
        pick = box(spacing=10)
        self.vault_label = label(_("No folder selected"), "o-value o-code", hexpand=True, ellipsize=True)
        pick.append(self.vault_label)
        pick.append(button(_("Choose…"), "secondary", self._choose_folder, small=True))
        page.append(pick)
        self.vault_warn = label("", "o-alert o-alert-warn", wrap=True)
        self.vault_warn.set_visible(False)
        page.append(self.vault_warn)
        actions = box(spacing=10)
        actions.append(button(_("Back"), "secondary", lambda: self._go("rclone"), hexpand=True))
        self.vault_next = button(_("Next"), "primary", lambda: self._go("remote"), hexpand=True)
        self.vault_next.set_sensitive(False)
        actions.append(self.vault_next)
        page.append(actions)
        return page

    def _page_remote(self) -> Gtk.Widget:
        page = box(vertical=True, spacing=14)
        page.append(label(_("3. Where to sync it"), "o-heading"))
        page.append(label(_("Choose one of your rclone remotes and the folder inside it."),
                          "o-step-text", wrap=True))
        self.remote_model = Gtk.StringList()
        self.remote_drop = Gtk.DropDown(model=self.remote_model)
        self.remote_drop.connect("notify::selected", lambda *_: self._validate_remote())
        page.append(self._field(_("Remote"), self.remote_drop))
        self.folder_entry = Gtk.Entry(placeholder_text=_("e.g. Obsidian/MyVault"))
        self.folder_entry.connect("changed", lambda *_: self._validate_remote())
        page.append(self._field(_("Folder"), self.folder_entry))
        self.remote_preview = label("", "o-mono o-code", ellipsize=True)
        page.append(self.remote_preview)
        self.no_remotes = label("", "o-alert o-alert-warn", wrap=True, selectable=True)
        self.no_remotes.set_visible(False)
        page.append(self.no_remotes)
        self.obsidian_switch = Gtk.Switch(active=True, valign=Gtk.Align.CENTER)
        sw_row = box(spacing=12)
        sw_texts = box(vertical=True, hexpand=True)
        sw_texts.append(label(_("Sync the .obsidian folder"), "o-strong"))
        sw_texts.append(label(_("Plugins, theme and settings"), "o-muted"))
        sw_row.append(sw_texts)
        sw_row.append(self.obsidian_switch)
        page.append(sw_row)
        self.remote_error = label("", "o-alert o-alert-error", wrap=True)
        self.remote_error.set_visible(False)
        page.append(self.remote_error)
        actions = box(spacing=10)
        actions.append(button(_("Back"), "secondary", lambda: self._go("vault"), hexpand=True))
        self.remote_reload = button(_("Reload remotes"), "secondary", self._load_remotes)
        actions.append(self.remote_reload)
        self.finish_btn = button(_("Save and continue"), "primary", self._finish, hexpand=True)
        actions.append(self.finish_btn)
        page.append(actions)
        return page

    @staticmethod
    def _field(title: str, widget: Gtk.Widget) -> Gtk.Widget:
        r = box(spacing=12)
        lab = label(title, "o-label", valign=Gtk.Align.CENTER)
        lab.set_size_request(80, -1)
        r.append(lab)
        widget.set_hexpand(True)
        r.append(widget)
        return r

    # ----------------------------------------------------------------- flow
    def refresh(self):
        if self._step == "rclone":
            self._check_rclone()

    def _go(self, step: str):
        self._step = step
        self.stack.set_visible_child_name(step)
        for i, d in enumerate(self._dot_widgets):
            (d.add_css_class if i == STEPS.index(step) else d.remove_css_class)("active")
        if step == "rclone":
            self._check_rclone()
        elif step == "remote":
            self._load_remotes()

    def _check_rclone(self):
        path = shutil.which("rclone")
        for c in ("o-alert-ok", "o-alert-error"):
            self.rclone_status.remove_css_class(c)
        if not path:
            self.rclone_status.add_css_class("o-alert-error")
            self.rclone_status.set_label(_("rclone is not installed."))
            self.rclone_help.set_markup(
                _("Install it with your distribution's package manager and press “Check again”:") +
                "\n\n<tt>Fedora:  sudo dnf install rclone\n"
                "Ubuntu/Debian:  sudo apt install rclone\n"
                "Arch:  sudo pacman -S rclone</tt>")
            self.rclone_help.set_visible(True)
            self.rclone_next.set_sensitive(False)
            return
        self.rclone_status.add_css_class("o-alert-ok")
        self.rclone_status.set_label(_("rclone found: %s") % path)
        self.rclone_help.set_visible(False)
        self.rclone_next.set_sensitive(True)

        def done(ok, out, _err):
            if ok and out:
                first = out.splitlines()[0]
                self.rclone_status.set_label(_("rclone found: %s") % first)
        be.run(["rclone", "version"], done)

    def _choose_folder(self):
        dialog = Gtk.FileDialog(title=_("Choose your vault folder"))
        start = Path.home() / "Documents"
        dialog.set_initial_folder(Gio.File.new_for_path(str(start if start.exists() else Path.home())))

        def picked(dlg, res):
            try:
                folder = dlg.select_folder_finish(res)
            except GLib.Error:
                return
            if folder:
                self._set_vault(folder.get_path())
        dialog.select_folder(self.win, None, picked)

    def _set_vault(self, path: str):
        self.vault_path = path
        home = str(Path.home())
        self.vault_label.set_label("~" + path[len(home):] if path.startswith(home) else path)
        self.vault_label.set_tooltip_text(path)
        warn = None
        if path in ("/", home):
            warn = _("That is not a vault folder. Choose the folder of the vault itself.")
            self.vault_next.set_sensitive(False)
        else:
            if not (Path(path) / ".obsidian").is_dir():
                warn = _("This folder has no .obsidian folder. Are you sure it is an Obsidian vault?")
            self.vault_next.set_sensitive(True)
            if not self.folder_entry.get_text():
                self.folder_entry.set_text("Obsidian/" + Path(path).name)
        self.vault_warn.set_visible(bool(warn))
        if warn:
            self.vault_warn.set_label(warn)

    def _load_remotes(self):
        if not shutil.which("rclone"):
            return

        def done(ok, out, err):
            self.remotes = []
            for line in out.splitlines():
                parts = line.split()
                if len(parts) >= 2:
                    self.remotes.append((parts[0].rstrip(":"), parts[1]))
            self.remote_model.splice(0, self.remote_model.get_n_items(),
                                     [f"{n}:  ({be.REMOTE_TYPE_NAMES.get(t, t)})" for n, t in self.remotes])
            has = bool(self.remotes)
            self.no_remotes.set_visible(not has)
            self.remote_drop.set_sensitive(has)
            if not has:
                self.no_remotes.set_markup(
                    _("You have no rclone remotes yet. Create one in a terminal with "
                      "<tt>rclone config</tt> (choose “n” for a new remote and follow the steps for "
                      "your cloud), then press “Reload remotes”."))
            self._validate_remote()
        be.run(["rclone", "listremotes", "--long"], done)

    def _remote_string(self) -> str | None:
        idx = self.remote_drop.get_selected()
        if not self.remotes or idx == Gtk.INVALID_LIST_POSITION or idx >= len(self.remotes):
            return None
        folder = self.folder_entry.get_text().strip().strip("/")
        return f"{self.remotes[idx][0]}:{folder}"

    def _validate_remote(self):
        remote = self._remote_string()
        folder = self.folder_entry.get_text().strip().strip("/")
        self.remote_preview.set_label(remote or "")
        self.remote_preview.set_visible(bool(remote))
        self.finish_btn.set_sensitive(bool(remote and folder and self.vault_path))

    def _finish(self):
        remote = self._remote_string()
        if not (remote and self.vault_path):
            return
        vault = config.new_vault(self.vault_path, remote, sync_obsidian=self.obsidian_switch.get_active())
        cfg = config.new_config(vault)
        try:
            config.validate(cfg)
        except config.ConfigError as exc:
            self.remote_error.set_label(str(exc))
            self.remote_error.set_visible(True)
            return
        self.remote_error.set_visible(False)
        self.busy = False
        self.win.backend.save_config(cfg)
        self.win.stack.set_visible_child_name("main")
        # First sync always goes through backup + simulation + confirmation.
        self.win.show_repair(first_time=True)
