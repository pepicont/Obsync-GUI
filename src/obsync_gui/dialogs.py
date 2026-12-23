"""Dialogs: Repair (info + flow), mass delete, conflicts, log, internal commands, preferences."""

import time
from pathlib import Path

from gi.repository import Adw, Gio, GLib, Gtk

from obsync import config as obs_config

from . import backend as be
from . import fmt
from .i18n import _, ngettext
from .widgets import box, button, copy_to_clipboard, label


class BaseDialog(Adw.Dialog):
    """Dark card dialog with the design's look: icon + title, close button."""

    def __init__(self, title: str, icon_text: str | None = "i", width: int = 460):
        super().__init__()
        self.add_css_class("o-dialog")
        self.set_content_width(width)
        self.set_title(title)
        outer = box(vertical=True, spacing=14)
        for side in ("top", "bottom", "start", "end"):
            getattr(outer, f"set_margin_{side}")(24)
        head = box(spacing=12)
        if icon_text is not None:
            ic = box(css="o-dialog-icon", valign=Gtk.Align.CENTER, halign=Gtk.Align.START)
            ic.set_size_request(40, 40)
            ic.append(label(icon_text, xalign=0.5, hexpand=True))
            head.append(ic)
        head.append(label(title, "o-dialog-title", hexpand=True, wrap=True, valign=Gtk.Align.CENTER))
        close = Gtk.Button(icon_name="window-close-symbolic", valign=Gtk.Align.START)
        close.add_css_class("o-close")
        close.set_tooltip_text(_("Close"))
        close.connect("clicked", lambda *_: self.close())
        head.append(close)
        outer.append(head)
        self.body = box(vertical=True, spacing=14)
        outer.append(self.body)
        scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_height=True)
        scroller.set_max_content_height(640)
        scroller.set_child(outer)
        self.set_child(scroller)


def steps(items: list[str]) -> Gtk.Widget:
    b = box(vertical=True, spacing=10)
    for i, text in enumerate(items, 1):
        r = box(spacing=10)
        r.append(label(str(i), "o-step-number", valign=Gtk.Align.START))
        r.append(label(text, "o-step-text", wrap=True, hexpand=True))
        b.append(r)
    return b


def file_list(names: list[str], limit: int = 50) -> Gtk.Widget:
    lb = box(vertical=True, css="o-list-box")
    shown = names[:limit]
    for i, name in enumerate(shown):
        it = box(css="o-list-item" + (" o-sep" if i < len(shown) - 1 or len(names) > limit else ""))
        it.append(label(name, "o-value", ellipsize=True, hexpand=True))
        lb.append(it)
    if len(names) > limit:
        lb.append(label(_("… and %d more") % (len(names) - limit), "o-muted"))
    return lb


def expander(title: str, names: list[str]) -> Gtk.Widget:
    exp = Gtk.Expander(label=title)
    exp.add_css_class("o-value")
    inner = file_list(names)
    inner.set_margin_top(8)
    exp.set_child(inner)
    return exp


def repair_steps() -> Gtk.Widget:
    return steps([
        _("Makes a backup copy of your vault."),
        _("Simulates and shows you what would change, without touching anything."),
        _("If you confirm, it merges your computer and the cloud: whatever is only on one side "
          "is copied to the other and, if a note differs, the newest one wins."),
    ])


class RepairInfoDialog(BaseDialog):
    """design/Estados-modal-reparar.png"""

    def __init__(self):
        super().__init__(_("What Repair does"), width=420)
        self.body.append(repair_steps())
        self.body.append(label(_("Warning: notes you had deleted may reappear."), "o-alert o-alert-warn",
                               wrap=True))
        self.body.append(button(_("Got it"), "primary", self.close))


class RepairDialog(BaseDialog):
    """Backup + dry run, summary, confirmation and the real resync."""

    def __init__(self, window, first_time: bool = False):
        title = _("First sync") if first_time else _("Repair sync")
        super().__init__(title, icon_text="i", width=520)
        self.win = window
        self.first_time = first_time
        self.phase = "intro"
        self.started = 0.0
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, vhomogeneous=False)
        self.body.append(self.stack)
        self._build_intro()
        self._build_running()
        self._build_summary()
        self._build_result()
        self.set_can_close(True)

    # -- pages
    def _build_intro(self):
        page = box(vertical=True, spacing=14)
        if self.first_time:
            page.append(label(_("Before the first sync, Obsync-GUI joins your computer and the cloud "
                                "once. Nothing changes until you confirm."), "o-step-text", wrap=True))
        page.append(repair_steps())
        page.append(label(_("Warning: notes you had deleted may reappear."), "o-alert o-alert-warn", wrap=True))
        actions = box(spacing=10)
        actions.append(button(_("Cancel"), "secondary", self.close, hexpand=True))
        actions.append(button(_("Back up and simulate"), "primary", self._start_preview, hexpand=True))
        page.append(actions)
        self.stack.add_named(page, "intro")

    def _build_running(self):
        page = box(vertical=True, spacing=14)
        self.run_title = label("", "o-strong", wrap=True)
        page.append(self.run_title)
        self.run_bar = Gtk.ProgressBar()
        self.run_bar.add_css_class("o-bar")
        page.append(self.run_bar)
        self.run_text = label("", "o-muted", wrap=True)
        page.append(self.run_text)
        self.stack.add_named(page, "running")

    def _build_summary(self):
        self.summary = box(vertical=True, spacing=14)
        self.stack.add_named(self.summary, "summary")

    def _build_result(self):
        page = box(vertical=True, spacing=14)
        self.result_label = label("", "o-alert o-alert-ok", wrap=True)
        page.append(self.result_label)
        self.result_btn = button(_("Close"), "primary", self.close)
        page.append(self.result_btn)
        self.stack.add_named(page, "result")

    # -- flow
    def _start_preview(self):
        self.phase = "preview"
        self.started = time.time()
        self.win.backend.start("repair-preview", on_error=self._refused)
        self._show_running(_("Backing up the vault…"))

    def _start_repair(self):
        self.phase = "repair"
        self.started = time.time()
        self.win.backend.start("repair", on_error=self._refused)
        self._show_running(_("Joining your computer and the cloud…"))

    def _refused(self, msg):
        self._show_result(False, _("It could not start (%s). Run the simulation again.") % msg)

    def _show_running(self, title):
        self.run_title.set_label(title)
        self.run_text.set_label(_("You can close this window: it keeps going in the background."))
        self.run_bar.pulse()
        self.stack.set_visible_child_name("running")

    def _show_result(self, ok: bool, text: str):
        self.phase = "done"
        self.result_label.set_label(text)
        for c in ("o-alert-ok", "o-alert-error"):
            self.result_label.remove_css_class(c)
        self.result_label.add_css_class("o-alert-ok" if ok else "o-alert-error")
        self.stack.set_visible_child_name("result")

    def _finished_entry(self, st, action):
        for entry in st.get("historial") or []:
            when = fmt.parse(entry.get("fin"))
            if entry.get("accion") == action and when and when.timestamp() >= self.started - 1:
                return entry
        return None

    def update(self, st):
        if self.phase in ("intro", "done", "summary"):
            return
        action = "repair-preview" if self.phase == "preview" else "repair"
        running = st.get("estado") == "sincronizando" and st.get("accion") == action
        if running:
            if st.get("fase") == "respaldando":
                self.run_title.set_label(_("Backing up the vault…"))
            elif self.phase == "preview":
                self.run_title.set_label(_("Simulating, without touching anything…"))
            if st.get("porcentaje") is not None and st.get("fase") == "transfiriendo":
                self.run_bar.set_fraction(st["porcentaje"] / 100)
            else:
                self.run_bar.pulse()
            return
        entry = self._finished_entry(st, action)
        if not entry:
            self.run_bar.pulse()
            return
        if self.phase == "preview":
            if entry.get("resultado") == "ok" and st.get("reparacion"):
                self._fill_summary(st["reparacion"])
            else:
                self._show_result(False, _("The simulation failed: %s") % (entry.get("error") or "?"))
        else:
            if entry.get("resultado") == "ok":
                if self.first_time and self.win.backend.timer_installed():
                    self.win.backend.set_auto(True)  # the switch in the main window turns it off
                text = (_("Done. From now on it syncs normally.") if self.first_time
                        else _("Repaired. From now on it syncs normally."))
                self._show_result(True, text)
            else:
                self._show_result(False, _("The repair failed: %s") % (entry.get("error") or "?"))

    def _fill_summary(self, rep):
        self.phase = "summary"
        child = self.summary.get_first_child()
        while child:
            nxt = child.get_next_sibling()
            self.summary.remove(child)
            child = nxt
        to_local, to_remote = rep.get("a_local", 0), rep.get("a_remoto", 0)
        over_local, over_remote = rep.get("pisa_local") or [], rep.get("pisa_remoto") or []
        if to_local == 0 and to_remote == 0:
            self.summary.append(label(_("Nothing is copied or overwritten: both sides are already "
                                        "identical. It only saves the starting point."),
                                      "o-alert o-alert-ok", wrap=True))
        else:
            self.summary.append(label(
                ngettext("%d file from the cloud to your computer", "%d files from the cloud to your computer",
                         to_local) % to_local + " · " +
                ngettext("%d overwrites a version", "%d overwrite a version", len(over_local)) % len(over_local),
                "o-value", wrap=True))
            self.summary.append(label(
                ngettext("%d file from your computer to the cloud", "%d files from your computer to the cloud",
                         to_remote) % to_remote + " · " +
                ngettext("%d overwrites a version", "%d overwrite a version", len(over_remote)) % len(over_remote),
                "o-value", wrap=True))
            if over_local:
                self.summary.append(expander(_("Overwritten on your computer (the cloud one is newer)"),
                                             over_local))
            if over_remote:
                self.summary.append(expander(_("Overwritten in the cloud (yours is newer)"), over_remote))
            if rep.get("nuevos_local"):
                self.summary.append(expander(_("Will be created on your computer"), rep["nuevos_local"]))
            if rep.get("nuevos_remoto"):
                self.summary.append(expander(_("Will be created in the cloud"), rep["nuevos_remoto"]))
            if rep.get("pisa_remoto_desconocido"):
                self.summary.append(label(_("The cloud list could not be read, so overwrites in the "
                                            "cloud are not listed."), "o-alert o-alert-warn", wrap=True))
        bk = box(spacing=10)
        bk.append(label(_("Backup: %s") % Path(rep.get("backup", "")).name, "o-muted", hexpand=True,
                        ellipsize=True))
        bk.append(button(_("Open folder"), "secondary",
                         lambda: be.open_path(str(Path(rep.get("backup", "")).parent)), small=True))
        self.summary.append(bk)
        actions = box(spacing=10)
        actions.append(button(_("Cancel"), "secondary", self.close, hexpand=True))
        confirm = _("Start syncing") if self.first_time else _("Repair now")
        actions.append(button(confirm, "primary" if self.first_time else "danger", self._start_repair,
                              hexpand=True))
        self.summary.append(actions)
        self.stack.set_visible_child_name("summary")


class DeleteDialog(BaseDialog):
    """¿Borrar X de Y notas? (design/Estados.png)"""

    def __init__(self, window):
        super().__init__(_("Mass delete"), icon_text="!", width=440)
        self.win = window
        st = window.backend.state
        p = st.get("borrado_pendiente") or {}
        pct = (window.backend.config or {}).get("max_delete", 25)
        warn = Gtk.Image.new_from_icon_name("dialog-warning-symbolic")
        warn.set_pixel_size(32)
        warn.add_css_class("o-dot-busy")
        self.body.append(label(_("Delete %d of %d notes?") % (p.get("cantidad", 0), p.get("total", 0)),
                               "o-confirm-title", xalign=0.5, wrap=True))
        self.body.append(label(_("It's more than %d %% of the vault. If you didn't do it, cancel: nothing "
                                 "will be touched.") % pct, "o-muted", xalign=0.5, wrap=True, justify=Gtk.Justification.CENTER))
        files = p.get("archivos") or []
        local = [f["archivo"] for f in files if f.get("lado") == "local"]
        remote = [f["archivo"] for f in files if f.get("lado") == "remoto"]
        if local:
            self.body.append(expander(_("Deleted on your computer → will be deleted in the cloud"), local))
        if remote:
            self.body.append(expander(_("Deleted in the cloud → will be deleted on your computer"), remote))
        self.body.append(label(_("Deleted files go to the cloud's trash."), "o-small", wrap=True))
        actions = box(spacing=8)
        actions.append(button(_("Cancel"), "secondary", self._cancel, hexpand=True))
        actions.append(button(_("Yes, delete"), "primary", self._confirm, hexpand=True))
        self.body.append(actions)

    def _cancel(self):
        self.win.backend.obsync(["cancel-deletes"])
        self.close()

    def _confirm(self):
        self.win.start("confirm-deletes")
        self.close()

    def update(self, st):
        if st.get("estado") not in ("confirmar_borrado",) and not st.get("borrado_pendiente"):
            self.close()


class ConflictsDialog(BaseDialog):
    def __init__(self, window):
        super().__init__(_("Notes in conflict"), icon_text="!", width=520)
        self.win = window
        self.body.append(label(_("These notes were edited on two devices. The newest version kept the "
                                 "original name; the other one was saved as “.conflict”. Compare them, "
                                 "copy what you want to keep into the original and delete the copy."),
                               "o-step-text", wrap=True))
        self.list = box(vertical=True, css="o-list-box")
        self.body.append(self.list)
        self.body.append(button(_("Open vault folder"), "secondary", self._open_folder))
        self._shown = None

    def _open_folder(self):
        v = self.win.backend.vault()
        if v:
            be.open_path(v["local"])

    def update(self, st):
        conflicts = st.get("conflictos") or []
        if conflicts == self._shown:
            return
        self._shown = list(conflicts)
        child = self.list.get_first_child()
        while child:
            nxt = child.get_next_sibling()
            self.list.remove(child)
            child = nxt
        v = self.win.backend.vault()
        if not conflicts:
            self.list.append(label(_("No conflicts left."), "o-muted"))
            return
        for i, rel in enumerate(conflicts):
            it = box(spacing=8, css="o-list-item" + (" o-sep" if i < len(conflicts) - 1 else ""))
            texts = box(vertical=True, hexpand=True)
            texts.append(label(Path(rel).name, "o-value", ellipsize=True))
            texts.append(label(_("original: %s") % fmt.original_name(rel), "o-small", ellipsize=True))
            it.append(texts)
            if v:
                full = Path(v["local"]) / rel
                original = full.with_name(fmt.original_name(rel))
                it.append(button(_("Original"), "secondary",
                                 lambda o=original: be.open_in_obsidian(str(o)), small=True))
                it.append(button(_("Other version"), "secondary",
                                 lambda f=full: be.open_in_obsidian(str(f)), small=True))
            self.list.append(it)


class LogDialog(BaseDialog):
    def __init__(self, window):
        super().__init__(_("Log"), icon_text="≡", width=560)
        self.win = window
        self.list = box(vertical=True, css="o-list-box")
        self.body.append(self.list)
        self.error = label("", "o-alert o-alert-error", wrap=True)
        self.body.append(self.error)
        self.body.append(button(_("Open log files folder"), "secondary",
                                lambda: be.open_path(str(be.paths.logs_dir()))))
        self._key = None

    def update(self, st):
        history = st.get("historial") or []
        key = (len(history), history[0].get("fin") if history else None)
        if key == self._key:
            return
        self._key = key
        child = self.list.get_first_child()
        while child:
            nxt = child.get_next_sibling()
            self.list.remove(child)
            child = nxt
        if not history:
            self.list.append(label(_("No activity yet"), "o-muted"))
        for i, entry in enumerate(history):
            kind, text = fmt.history_entry(entry)
            it = box(spacing=12, css="o-list-item" + (" o-sep" if i < len(history) - 1 else ""))
            it.append(box(css=f"o-activity-dot {kind}", valign=Gtk.Align.CENTER))
            when = fmt.parse(entry.get("fin"))
            t = label(when.strftime("%d/%m %H:%M") if when else "", "o-muted")
            t.set_size_request(90, -1)
            it.append(t)
            texts = box(vertical=True, hexpand=True)
            texts.append(label(text, "o-value", wrap=True))
            if entry.get("error") and kind == "error":
                texts.append(label(entry["error"], "o-small", wrap=True))
            it.append(texts)
            it.append(label(fmt.duration(entry.get("duracion")), "o-muted"))
            self.list.append(it)
        err = st.get("ultimo_error")
        self.error.set_visible(bool(err))
        if err:
            self.error.set_label(_("Last error: %s") % err.get("mensaje", ""))


COMMANDS = [
    ("obsync sync", lambda: _("Sync now and wait until it finishes")),
    ("obsync check", lambda: _("Compare computer and cloud without changing anything")),
    ("obsync status", lambda: _("Show the current state (last sync, conflicts, errors)")),
    ("obsync clear-log", lambda: _("Empty the activity list and the log files")),
    ("obsync repair-preview", lambda: _("Back up and simulate a repair")),
    ("obsync repair", lambda: _("Repair for real (only after the simulation)")),
    ("obsync confirm-deletes", lambda: _("Confirm a pending mass delete")),
    ("obsync cancel-deletes", lambda: _("Cancel a pending mass delete")),
    ("obsync auto on", lambda: _("Turn automatic sync on (off: obsync auto off)")),
    ("obsync on-change on", lambda: _("Sync only when something changes (off: obsync on-change off)")),
    ("obsync icon off", lambda: _("Hide the top bar icon (show it again: obsync icon on)")),
    ("obsync interval 15", lambda: _("Sync every 5, 15 or 30 minutes")),
    ("obsync start sync", lambda: _("Ask systemd to run an action in the background, like the buttons do")),
    ("obsync --help", lambda: _("Show the help")),
]


class CommandsDialog(BaseDialog):
    def __init__(self):
        super().__init__(_("Internal commands"), icon_text=">", width=560)
        self.body.append(label(_("They work from any terminal, even with the app closed. The same "
                                 "safety rules apply: never two syncs at once, and Repair needs its "
                                 "simulation first."), "o-step-text", wrap=True))
        lb = box(vertical=True, css="o-list-box")
        for i, (cmd, desc) in enumerate(COMMANDS):
            it = box(spacing=10, css="o-list-item" + (" o-sep" if i < len(COMMANDS) - 1 else ""))
            texts = box(vertical=True, hexpand=True)
            texts.append(label(cmd, "o-mono"))
            texts.append(label(desc(), "o-small", wrap=True))
            it.append(texts)
            copy = Gtk.Button(icon_name="edit-copy-symbolic", valign=Gtk.Align.CENTER)
            copy.add_css_class("o-close")
            copy.set_tooltip_text(_("Copy"))
            copy.connect("clicked", lambda b, c=cmd: (copy_to_clipboard(b, c), b.set_icon_name("object-select-symbolic")))
            it.append(copy)
            lb.append(it)
        self.body.append(lb)


class NumberRow(Adw.ActionRow):
    """Row with a compact centered field (up to 4 digits) and round -/+ buttons outside it."""

    def __init__(self, title, subtitle, value, low, high, step, unit="%"):
        super().__init__(title=title, subtitle=subtitle)
        self.low, self.high, self.step = low, high, step
        self._value = int(value)
        controls = box(spacing=8, valign=Gtk.Align.CENTER)
        minus = Gtk.Button(label="−", valign=Gtk.Align.CENTER)
        minus.add_css_class("o-round")
        minus.connect("clicked", lambda *_: self.set_value(self._value - self.step))
        self.entry = Gtk.Entry(width_chars=4, max_width_chars=4, max_length=4, xalign=0.5,
                               input_purpose=Gtk.InputPurpose.DIGITS, valign=Gtk.Align.CENTER)
        self.entry.add_css_class("o-number")
        self.entry.connect("activate", lambda *_: self._commit())
        focus = Gtk.EventControllerFocus()
        focus.connect("leave", lambda *_: self._commit())
        self.entry.add_controller(focus)
        plus = Gtk.Button(label="+", valign=Gtk.Align.CENTER)
        plus.add_css_class("o-round")
        plus.connect("clicked", lambda *_: self.set_value(self._value + self.step))
        controls.append(minus)
        controls.append(self.entry)
        controls.append(label(unit, "o-pct", valign=Gtk.Align.CENTER))
        controls.append(plus)
        self.add_suffix(controls)
        self.set_value(self._value)

    def _commit(self):
        text = "".join(ch for ch in self.entry.get_text() if ch.isdigit())
        self.set_value(int(text) if text else self._value)

    def set_value(self, value):
        self._value = max(self.low, min(self.high, int(value)))
        self.entry.set_text(str(self._value))

    def get_value(self):
        self._commit()
        return self._value


def preferences(window) -> Adw.PreferencesDialog:
    backend = window.backend
    cfg = backend.config
    vault = backend.vault()
    dlg = Adw.PreferencesDialog()
    dlg.add_css_class("o-prefs")
    dlg.set_title(_("Preferences"))
    page = Adw.PreferencesPage()

    from . import i18n
    group0 = Adw.PreferencesGroup(title=_("Language"))
    lang_codes = ["auto", "es", "en"]
    # language names are shown in their own language, like GNOME does
    lang_names = [_("Same as the system"), "Español", "English"]
    lang_row = Adw.ComboRow(title=_("Language"), subtitle=_("Applies when the app is reopened"),
                            model=Gtk.StringList.new(lang_names))
    current_lang = cfg.get("language", "auto")
    lang_row.set_selected(lang_codes.index(current_lang) if current_lang in lang_codes else 0)
    group0.add(lang_row)
    page.add(group0)
    group_when = Adw.PreferencesGroup(title=_("When to sync"))
    watch_row = Adw.SwitchRow(
        title=_("Only when something changes"),
        subtitle=_("Shortly after you edit and when you log in, instead of every few minutes. "
                   "Turns automatic sync off."))
    watch_row.set_active(backend.watch_on)
    watch_row.set_sensitive(backend.timer_installed())

    def on_watch(row, _pspec):
        def done(ok, err):
            if not ok:
                window.toast(_("Could not change automatic sync: %s") % (err.strip() or "?"))
        backend.set_on_change(row.get_active(), done)

    watch_row.connect("notify::active", on_watch)
    group_when.add(watch_row)
    page.add(group_when)

    group = Adw.PreferencesGroup(title=_("Safety"))
    spin = NumberRow(_("Ask before deleting more than"), _("Percentage of the vault (--max-delete)"),
                     cfg.get("max_delete", 25), 5, 100, 5)
    group.add(spin)
    page.add(group)

    group_icon = Adw.PreferencesGroup(title=_("Top bar"))
    icon_installed = backend.extension_installed()
    icon_row = Adw.SwitchRow(
        title=_("Show the icon in the top bar"),
        subtitle=_("Syncing and notifications go on without it") if icon_installed
        else _("The GNOME extension is not installed"))
    icon_was = cfg.get("show_icon", True)
    icon_row.set_active(icon_was)
    icon_row.set_sensitive(icon_installed)
    group_icon.add(icon_row)
    page.add(group_icon)

    group2 = Adw.PreferencesGroup(title=_("What to sync"))
    obs = Adw.SwitchRow(title=_("Sync the .obsidian folder"),
                        subtitle=_("Plugins, theme and settings. Changing it requires a Repair."))
    obs.set_active(bool(vault and vault.get("sync_obsidian", True)))
    group2.add(obs)
    page.add(group2)

    # ---- periodic backups
    bk = obs_config.backup_settings(cfg)
    chosen = {"dir": (cfg.get("backup") or {}).get("dir")}
    group3 = Adw.PreferencesGroup(
        title=_("Periodic backups"),
        description=_("A copy of the vault (.tar.gz) before a sync, every few days. "
                      "The last 3 are kept."))
    bk_switch = Adw.SwitchRow(title=_("Make periodic backups"))
    bk_switch.set_active(bk["enabled"])
    last = be.last_periodic_backup_text(backend)
    bk_switch.set_subtitle(last)
    group3.add(bk_switch)
    days = NumberRow(_("Every"), _("Days between backups"), bk["days"], 1, 365, 1, unit=_("days"))
    group3.add(days)
    home = str(Path.home())

    def short(p):
        p = str(p)
        return "~" + p[len(home):] if p.startswith(home) else p

    folder = Adw.ActionRow(title=_("Backups folder"), subtitle=short(bk["dir"]))
    folder.set_subtitle_selectable(True)
    pick = Gtk.Button(label=_("Choose…"), valign=Gtk.Align.CENTER)
    pick.add_css_class("o-round")
    pick.add_css_class("o-pick")
    open_btn = Gtk.Button(icon_name="folder-open-symbolic", valign=Gtk.Align.CENTER)
    open_btn.add_css_class("o-round")
    open_btn.set_tooltip_text(_("Open folder"))

    def current_dir():
        return Path(chosen["dir"]) if chosen["dir"] else be.paths.backups_dir()

    def do_open(*_a):
        d = current_dir()
        d.mkdir(parents=True, exist_ok=True)
        be.open_path(str(d))

    def do_pick(*_a):
        fd = Gtk.FileDialog(title=_("Choose the backups folder"))
        start = current_dir()
        fd.set_initial_folder(Gio.File.new_for_path(str(start if start.exists() else Path.home())))

        def picked(d, res):
            try:
                f = d.select_folder_finish(res)
            except GLib.Error:
                return
            if not f:
                return
            test = dict(cfg, backup={"dir": f.get_path()})
            try:
                obs_config.validate(test)
            except obs_config.ConfigError:
                window.toast(_("The backups folder can't be inside the vault: it would be uploaded to the cloud."))
                return
            chosen["dir"] = f.get_path()
            folder.set_subtitle(short(f.get_path()))
        fd.select_folder(window, None, picked)

    pick.connect("clicked", do_pick)
    open_btn.connect("clicked", do_open)
    folder.add_suffix(pick)
    folder.add_suffix(open_btn)
    group3.add(folder)

    def sync_sensitive(*_a):
        on = bk_switch.get_active()
        days.set_sensitive(on)
    bk_switch.connect("notify::active", sync_sensitive)
    sync_sensitive()
    page.add(group3)

    dlg.add(page)

    def save(*_a):
        new = dict(backend.config)
        new["max_delete"] = int(spin.get_value())
        new["backup"] = {"enabled": bk_switch.get_active(), "days": int(days.get_value())}
        if chosen["dir"]:
            new["backup"]["dir"] = chosen["dir"]
        changed_filters = False
        vaults = []
        for v in new["vaults"]:
            v = dict(v)
            if vault and v["id"] == vault["id"] and v.get("sync_obsidian", True) != obs.get_active():
                v["sync_obsidian"] = obs.get_active()
                changed_filters = True
            vaults.append(v)
        new["vaults"] = vaults
        new_lang = lang_codes[lang_row.get_selected()]
        lang_changed = new_lang != cfg.get("language", "auto")
        new["language"] = new_lang
        # only if changed here: it can also be hidden from the top bar menu
        if icon_row.get_active() != icon_was:
            new["show_icon"] = icon_row.get_active()
        backend.save_config(new)
        if changed_filters:
            window.toast(_("The filters changed: the next sync will ask for a Repair."))
        if lang_changed and new_lang != i18n.LANGUAGE:
            toast = Adw.Toast(title=_("The language changes when the app is reopened."),
                              button_label=_("Reopen now"), timeout=0)
            toast.connect("button-clicked", lambda *_: window.get_application().restart())
            window.toasts.add_toast(toast)

    dlg.connect("closed", save)
    return dlg
