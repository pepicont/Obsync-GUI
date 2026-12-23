"""Main window (design/App.png)."""

from pathlib import Path

from gi.repository import Adw, Gio, GLib, Gtk

from . import backend as be
from . import dialogs, fmt
from .i18n import _, ngettext
from .widgets import StatusIcon, box, button, icon_image, label, row
from .wizard import Wizard

INTERVALS = (5, 15, 30)
GITHUB_URL = "https://github.com/pepicont"


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Obsync-GUI")
        self.add_css_class("obsync")
        self.set_default_size(992, 680)
        self.set_size_request(860, 600)
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)

        self.listeners = []          # open dialogs that follow the state
        self._delete_prompted = None
        self.backend = be.Backend(self._on_backend_change)

        toolbar = Adw.ToolbarView()
        toolbar.add_css_class("main-bg")
        header = Adw.HeaderBar()
        header.set_show_title(False)
        header.set_decoration_layout(":minimize,close")  # as in design/App.png
        title = box(spacing=10)
        title.append(icon_image(20))
        title.append(label("Obsync-GUI", "app-title"))
        header.pack_start(title)
        header.pack_end(self._build_menu_button())
        toolbar.add_top_bar(header)

        self.toasts = Adw.ToastOverlay()
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.stack.add_named(self._build_main(), "main")
        self.wizard = Wizard(self)
        self.stack.add_named(self.wizard, "wizard")
        self.toasts.set_child(self.stack)
        toolbar.set_content(self.toasts)
        self.set_content(toolbar)

        self._pulse_id = 0
        self._tick_id = GLib.timeout_add_seconds(1, self._tick)
        self.connect("close-request", self._on_close)
        self._on_backend_change()

    # ------------------------------------------------------------------ menu
    def _build_menu_button(self) -> Gtk.MenuButton:
        menu = Gio.Menu()
        menu.append(_("Preferences"), "win.preferences")
        menu.append(_("Internal commands"), "win.commands")
        menu.append(_("About Obsync-GUI"), "win.about")
        for name, cb in (("preferences", self.show_preferences), ("commands", self.show_commands),
                         ("about", self._show_about)):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda *_a, f=cb: f())
            self.add_action(action)
        mb = Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu)
        mb.set_tooltip_text(_("Menu"))
        return mb

    # ------------------------------------------------------------- main view
    def _build_main(self) -> Gtk.Widget:
        outer = box(vertical=True)
        cols = box(spacing=20, homogeneous=True, vexpand=True)
        cols.set_margin_top(24)
        cols.set_margin_start(24)
        cols.set_margin_end(24)
        cols.set_margin_bottom(12)
        outer.append(cols)

        left = box(vertical=True, spacing=20)
        right = box(vertical=True, spacing=20)
        cols.append(left)
        cols.append(right)

        left.append(self._build_status_card())
        self.banner = self._build_banner()
        left.append(self.banner)
        left.append(self._build_paths_card())
        left.append(self._build_commands_area())

        right.append(self._build_auto_card())
        right.append(self._build_activity_card())

        footer = Gtk.Button(label="© 2026 github/pepicont", halign=Gtk.Align.END)
        footer.add_css_class("o-footer-link")
        footer.set_margin_end(24)
        footer.set_margin_bottom(12)
        footer.connect("clicked", lambda *_: be.open_uri(GITHUB_URL))
        outer.append(footer)
        return outer

    def _build_status_card(self) -> Gtk.Widget:
        card = box(vertical=True, spacing=18, css="o-card")
        head = box(spacing=16)
        self.status_icon = StatusIcon()
        head.append(self.status_icon)
        texts = box(vertical=True, valign=Gtk.Align.CENTER, spacing=2, hexpand=True)
        self.status_title = label("", "o-title", wrap=True)
        self.status_sub = label("", "o-subtitle", wrap=True)
        texts.append(self.status_title)
        texts.append(self.status_sub)
        head.append(texts)
        card.append(head)

        self.status_alert = label("", "o-alert o-alert-error", wrap=True)
        card.append(self.status_alert)

        prog = box(vertical=True, spacing=8)
        self.bar = Gtk.ProgressBar()
        self.bar.add_css_class("o-bar")
        prog.append(self.bar)
        foot = box()
        self.bar_left = label("", "o-muted", hexpand=True, ellipsize=True)
        self.bar_right = label("", "o-muted", xalign=1)
        foot.append(self.bar_left)
        foot.append(self.bar_right)
        prog.append(foot)
        self.bar_file = label("", "o-small", ellipsize=True)
        prog.append(self.bar_file)
        card.append(prog)

        buttons = box(spacing=10)
        self.btn_primary = button(_("Sync now"), "primary", self._on_primary, hexpand=True)
        buttons.append(self.btn_primary)

        self.repair_overlay = Gtk.Overlay(hexpand=True)
        self.btn_repair = button(_("Repair…"), "danger", self.show_repair)
        self.repair_overlay.set_child(self.btn_repair)
        info = Gtk.Button(label="i", halign=Gtk.Align.END, valign=Gtk.Align.START)
        info.add_css_class("o-info")
        info.set_margin_top(0)
        info.set_tooltip_text(_("What Repair does"))
        info.connect("clicked", lambda *_: dialogs.RepairInfoDialog().present(self))
        self.repair_overlay.add_overlay(info)
        # the "i" badge sits on the corner of the button (design/Estados.png)
        self.btn_repair.set_margin_top(9)
        self.btn_repair.set_margin_end(9)
        self.btn_repair.set_valign(Gtk.Align.END)
        buttons.append(self.repair_overlay)

        self.btn_secondary = button(_("Check"), "secondary", self._on_secondary, valign=Gtk.Align.END)
        buttons.append(self.btn_secondary)
        card.append(buttons)
        self.status_hint = label("", "o-small", wrap=True)
        card.append(self.status_hint)
        return card

    def _build_banner(self) -> Gtk.Widget:
        b = box(spacing=14, css="o-banner o-banner-warn")
        self.banner_icon = Gtk.Image.new_from_icon_name("dialog-warning-symbolic")
        self.banner_icon.set_pixel_size(24)
        b.append(self.banner_icon)
        texts = box(vertical=True, hexpand=True, valign=Gtk.Align.CENTER)
        self.banner_title = label("", "o-banner-title", wrap=True)
        self.banner_text = label("", "o-banner-text", wrap=True)
        texts.append(self.banner_title)
        texts.append(self.banner_text)
        b.append(texts)
        self.banner_btn = Gtk.Button(label=_("Open"), valign=Gtk.Align.CENTER)
        self.banner_btn.add_css_class("o-banner-btn")
        self.banner_btn.connect("clicked", lambda *_: self._banner_action())
        b.append(self.banner_btn)
        self._banner_action = lambda: None
        return b

    def _build_paths_card(self) -> Gtk.Widget:
        card = box(vertical=True, css="o-card o-list")
        self.vault_value = label("", "o-value", xalign=1, ellipsize=True)
        self.remote_value = label("", "o-value", xalign=1, ellipsize=True)
        self.vault_row = row(_("Vault"), self.vault_value, True)
        self.remote_row = row(_("Remote"), self.remote_value, False)
        self.remote_row_label = self.remote_row.get_first_child()
        card.append(self.vault_row)
        card.append(self.remote_row)
        return card

    def _build_commands_area(self) -> Gtk.Widget:
        area = box(vertical=True, spacing=2)
        area.set_margin_start(4)
        b = Gtk.Button(label=_("Internal commands"), halign=Gtk.Align.START)
        b.add_css_class("o-commands")
        b.connect("clicked", lambda *_: self.show_commands())
        area.append(b)
        hint = label("", "o-small", wrap=True)
        hint.set_markup(_("or use <tt>obsync --help</tt> to see the commands in the terminal"))
        area.append(hint)
        return area

    def _build_auto_card(self) -> Gtk.Widget:
        card = box(vertical=True, css="o-card o-list")
        r1 = box(spacing=12, css="o-row o-sep")
        texts = box(vertical=True, hexpand=True)
        texts.append(label(_("Automatic sync"), "o-strong"))
        self.auto_sub = label(_("Also when you log in"), "o-muted", wrap=True)
        texts.append(self.auto_sub)
        r1.append(texts)
        self.auto_switch = Gtk.Switch(valign=Gtk.Align.CENTER)
        self.auto_switch.connect("state-set", self._on_auto_set)
        r1.append(self.auto_switch)
        card.append(r1)

        self.interval_drop = Gtk.DropDown.new_from_strings(
            [ngettext("%d minute", "%d minutes", m) % m for m in INTERVALS])
        self.interval_drop.connect("notify::selected", self._on_interval)
        card.append(row(_("Every"), self.interval_drop, False, left_css="o-strong"))
        self._updating_controls = False
        return card

    def _build_activity_card(self) -> Gtk.Widget:
        card = box(vertical=True, spacing=4, css="o-card o-activity", vexpand=True)
        head = box()
        head.set_margin_bottom(8)
        head.append(label(_("Activity"), "o-heading", hexpand=True))
        self.clear_btn = Gtk.Button(label=_("Clear log"))
        self.clear_btn.add_css_class("o-link-muted")
        self.clear_btn.set_margin_end(14)
        self.clear_btn.connect("clicked", lambda *_: self.confirm_clear_log())
        head.append(self.clear_btn)
        more = Gtk.Button(label=_("View full log"))
        more.add_css_class("o-link")
        more.connect("clicked", lambda *_: self.show_log())
        head.append(more)
        card.append(head)
        self.activity_list = box(vertical=True)
        card.append(self.activity_list)
        return card

    # ---------------------------------------------------------------- update
    def _on_backend_change(self):
        b = self.backend
        if b.config is None:
            self.stack.set_visible_child_name("wizard")
            self.wizard.refresh()
        elif self.stack.get_visible_child_name() != "main" and not self.wizard.busy:
            self.stack.set_visible_child_name("main")
        if b.config is not None:
            self._update_main()
        for listener in list(self.listeners):
            listener.update(b.state)
        st = b.state
        if (st.get("estado") == "confirmar_borrado" and st.get("borrado_pendiente")
                and self._delete_prompted != st["borrado_pendiente"].get("fecha")
                and b.config is not None):
            self._delete_prompted = st["borrado_pendiente"].get("fecha")
            self.show_delete()

    def _tick(self):
        if self.backend.config is not None:
            self._update_status()
        return GLib.SOURCE_CONTINUE

    def _update_main(self):
        self._update_status()
        self._update_banner()
        self._update_paths()
        self._update_auto()
        self._update_activity()

    def _update_status(self):
        st = self.backend.state
        estado = st.get("estado") or "ok"
        accion = st.get("accion") or ""
        busy = estado == "sincronizando"
        last = fmt.parse(st.get("ultimo_exito"))
        last_txt = (_("Last time %s · took %s") % (fmt.day_and_time(last), fmt.duration(st.get("duracion")))
                    if last else _("Not synced yet"))

        kind = {"ok": "ok", "sincronizando": "busy", "conflicto": "warn", "sin_conexion": "warn",
                "confirmar_borrado": "warn", "error": "error", "necesita_reparar": "error"}.get(estado, "warn")
        self.status_icon.set_kind(kind)

        self.status_alert.set_visible(False)
        self.status_hint.set_visible(False)
        self.bar_file.set_visible(False)
        self.repair_overlay.set_visible(False)
        self.btn_primary.set_visible(True)
        self.btn_primary.set_sensitive(True)
        self.btn_primary.set_label(_("Sync now"))
        self.btn_secondary.set_visible(True)
        self.btn_secondary.set_sensitive(True)
        self._secondary = "check"
        self.btn_secondary.set_label(_("Check"))

        if busy:
            self._set_busy_status(st, accion)
            return
        self._stop_pulse()
        self.bar.set_fraction(1.0)

        titles = {
            "ok": _("All synced"),
            "conflicto": _("All synced"),
            "sin_conexion": _("No connection"),
            "error": _("Sync failed"),
            "necesita_reparar": _("Needs a repair"),
            "confirmar_borrado": _("Sync paused"),
        }
        self.status_title.set_label(titles.get(estado, _("All synced")))
        self.status_sub.set_label(last_txt)
        self.bar_left.set_label(self._summary_text(st))
        self.bar_right.set_label(self._next_text())

        if estado == "necesita_reparar":
            self.status_alert.set_label(_("The record of the last sync was lost, so it cannot know "
                                          "what you deleted. Nothing was touched."))
            self.status_alert.set_visible(True)
            self.bar.set_fraction(0.0)
            self.btn_primary.set_visible(False)
            self.repair_overlay.set_visible(True)
            self._secondary = "log"
            self.btn_secondary.set_label(_("View log"))
            self.status_hint.set_label(_("First it backs up the vault and shows you what would change."))
            self.status_hint.set_visible(True)
            self.status_sub.set_label(_("Last good sync: %s") % fmt.day_and_time(last) if last
                                      else _("Never synced"))
        elif estado == "error":
            err = st.get("ultimo_error") or {}
            if err.get("codigo") == "borrado_cancelado":
                self.status_title.set_label(_("Sync paused"))
            self.bar.set_fraction(0.0)
        elif estado == "sin_conexion":
            self.status_sub.set_label(_("It will retry on the next sync. Nothing was touched."))

    def _set_busy_status(self, st, accion):
        self.btn_primary.set_sensitive(False)
        if accion == "check":
            self.btn_primary.set_label(_("Checking…"))
            self.status_title.set_label(_("Checking…"))
        elif accion.startswith("repair"):
            self.btn_primary.set_label(_("Repairing…"))
            self.status_title.set_label(_("Repairing…"))
        else:
            self.btn_primary.set_label(_("Syncing…"))
            self.status_title.set_label(_("Syncing…"))
        self._secondary = "cancel"
        self.btn_secondary.set_label(_("Cancel"))
        self.btn_secondary.set_visible(not accion.startswith("repair"))

        started = fmt.parse(st.get("inicio"))
        elapsed = (fmt.now() - started).total_seconds() if started else 0
        transferring = st.get("fase") == "transfiriendo" and st.get("porcentaje") is not None \
            and accion != "check"
        if transferring:
            self._stop_pulse()
            self.bar.set_fraction((st.get("porcentaje") or 0) / 100)
            total = st.get("archivos_total") or 0
            done = min((st.get("archivos_hechos") or 0) + 1, total) if total else 0
            self.status_sub.set_label(_("%d %% · %s") % (st.get("porcentaje") or 0, fmt.duration(elapsed)))
            self.bar_left.set_label(_("Transferring %d of %d") % (done, total) if total else _("Transferring"))
            self.bar_right.set_label(fmt.speed(st.get("velocidad") or 0) if st.get("velocidad") else "")
            if st.get("archivo_actual"):
                self.bar_file.set_label(st["archivo_actual"])
                self.bar_file.set_visible(True)
        else:
            self._start_pulse()
            phase = (_("Backing up the vault") if st.get("fase") == "respaldando"
                     else _("Comparing contents") if accion == "check" else _("Comparing folders"))
            self.status_sub.set_label(fmt.duration(elapsed))
            self.bar_left.set_label(phase)
            self.bar_right.set_label("")
            self.status_hint.set_label(_("While comparing folders, the bar moves without a percentage."))
            self.status_hint.set_visible(True)

    def _start_pulse(self):
        if not self._pulse_id:
            self._pulse_id = GLib.timeout_add(120, lambda: (self.bar.pulse(), GLib.SOURCE_CONTINUE)[1])

    def _stop_pulse(self):
        if self._pulse_id:
            GLib.source_remove(self._pulse_id)
            self._pulse_id = 0

    def _summary_text(self, st) -> str:
        check = st.get("chequeo")
        when = fmt.parse(check.get("fecha")) if check else None
        if check and when and (fmt.now() - when).total_seconds() < 15 * 60:
            if check.get("iguales"):
                return _("Check: computer and cloud are identical")
            n = check.get("diferencias", 0)
            return ngettext("Check: %d difference", "Check: %d differences", n) % n
        return _("No pending changes")

    def _next_text(self) -> str:
        b = self.backend
        if b.auto_on is False:
            return _("Syncs when you make changes") if b.watch_on else _("Automatic sync off")
        if b.next_run_us:
            mins = max(0, int((b.next_run_us - GLib.get_real_time()) / 60e6 + 0.999))
            return _("Next one now") if mins <= 0 else ngettext("Next in %d min", "Next in %d min", mins) % mins
        return ""

    def _update_banner(self):
        st = self.backend.state
        conflicts = st.get("conflictos") or []
        estado = st.get("estado")
        self.banner.remove_css_class("o-banner-error")
        self.banner.add_css_class("o-banner-warn")
        if estado == "confirmar_borrado" and st.get("borrado_pendiente"):
            p = st["borrado_pendiente"]
            self.banner_title.set_label(_("Delete %d of %d notes?") % (p.get("cantidad", 0), p.get("total", 0)))
            self.banner_text.set_label(_("Sync is paused until you confirm or cancel."))
            self.banner_btn.set_label(_("Review"))
            self._banner_action = self.show_delete
            self.banner.set_visible(True)
        elif conflicts:
            n = len(conflicts)
            self.banner_title.set_label(ngettext("%d note in conflict", "%d notes in conflict", n) % n)
            if n == 1:
                self.banner_text.set_label(_("%s — you edited it on two devices") % Path(conflicts[0]).name)
            else:
                self.banner_text.set_label(_("The other versions were saved with “conflict” in their name."))
            self.banner_btn.set_label(_("Open"))
            self._banner_action = self._open_conflicts
            self.banner.set_visible(True)
        elif estado == "error":
            err = st.get("ultimo_error") or {}
            self.banner.remove_css_class("o-banner-warn")
            self.banner.add_css_class("o-banner-error")
            if err.get("codigo") == "borrado_cancelado":
                self.banner_title.set_label(_("You cancelled the mass delete"))
                self.banner_text.set_label(_("Restore the notes, or sync again to be asked once more."))
            else:
                self.banner_title.set_label(_("The last sync failed"))
                self.banner_text.set_label(err.get("mensaje") or _("unknown error"))
            self.banner_btn.set_label(_("View log"))
            self._banner_action = self.show_log
            self.banner.set_visible(True)
        else:
            self.banner.set_visible(False)

    def _update_paths(self):
        v = self.backend.vault()
        if not v:
            return
        home = str(Path.home())
        local = v["local"]
        self.vault_value.set_label("~" + local[len(home):] if local.startswith(home) else local)
        self.vault_value.set_tooltip_text(local)
        self.remote_value.set_label(v["remote"])
        self.remote_row_label.set_label(self.backend.remote_label(v) or _("Remote"))

    def _update_auto(self):
        b = self.backend
        self._updating_controls = True
        installed = b.timer_installed()
        self.auto_switch.set_sensitive(installed)
        if installed:
            self.auto_switch.set_active(bool(b.auto_on))
            self.auto_switch.set_state(bool(b.auto_on))
            self.auto_sub.set_label(_("Off: syncing when you make changes") if b.watch_on
                                    else _("Also when you log in"))
        else:
            self.auto_switch.set_active(False)
            self.auto_sub.set_label(_("Available after installing with install.sh"))
        minutes = (b.config or {}).get("interval_min", 5)
        self.interval_drop.set_selected(INTERVALS.index(minutes) if minutes in INTERVALS else 0)
        self.interval_drop.set_sensitive(not b.watch_on)
        self._updating_controls = False

    def _update_activity(self):
        child = self.activity_list.get_first_child()
        while child:
            nxt = child.get_next_sibling()
            self.activity_list.remove(child)
            child = nxt
        history = self.backend.state.get("historial") or []
        self.clear_btn.set_visible(bool(history))
        if not history:
            self.activity_list.append(label(_("No activity yet"), "o-muted"))
            return
        shown = history[:7]
        for i, entry in enumerate(shown):
            kind, text = fmt.history_entry(entry)
            r = box(spacing=12, css="o-activity-row" + (" o-sep" if i < len(shown) - 1 else ""))
            dot = box(css=f"o-activity-dot {kind}", valign=Gtk.Align.CENTER)
            r.append(dot)
            when = fmt.parse(entry.get("fin"))
            t = label(fmt.clock(when) if when else "", "o-muted")
            t.set_size_request(44, -1)
            r.append(t)
            r.append(label(text, "o-value", hexpand=True, ellipsize=True))
            dur = entry.get("duracion")
            r.append(label(fmt.duration(dur) if entry.get("resultado") != "sin_conexion" else "—", "o-muted"))
            self.activity_list.append(r)

    # --------------------------------------------------------------- actions
    def toast(self, text: str):
        self.toasts.add_toast(Adw.Toast(title=text, timeout=4))

    def _report_error(self, message):
        if message == "refused":
            self.toast(_("Not allowed right now: check the state and try again."))
        else:
            self.toast(_("Could not start: %s") % message)

    def start(self, action: str):
        self.backend.start(action, on_error=self._report_error)

    def _on_primary(self):
        self.start("sync")

    def _on_secondary(self):
        if self._secondary == "cancel":
            self.backend.cancel()
        elif self._secondary == "log":
            self.show_log()
        else:
            self.start("check")

    def _on_auto_set(self, _sw, state):
        if self._updating_controls:
            return False

        def done(ok, err):
            if not ok:
                self.toast(_("Could not change automatic sync: %s") % (err.strip() or "?"))
        self.backend.set_auto(state, done)
        return False

    def _on_interval(self, drop, _pspec):
        if self._updating_controls:
            return
        minutes = INTERVALS[drop.get_selected()]

        def done(ok, err):
            if not ok:
                self.toast(_("Could not change the interval: %s") % (err.strip() or "?"))
        self.backend.set_interval(minutes, done)

    def confirm_clear_log(self):
        dlg = Adw.AlertDialog(
            heading=_("Clear the log?"),
            body=_("It deletes the activity list and the log files of past syncs. "
                   "Your notes, the backups and the current state are not touched."))
        dlg.add_css_class("o-dialog")
        dlg.add_response("cancel", _("Cancel"))
        dlg.add_response("clear", _("Clear"))
        dlg.set_response_appearance("clear", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")

        def chosen(d, res):
            if d.choose_finish(res) != "clear":
                return

            def done(ok, _out, err):
                if ok:
                    self.toast(_("Log cleared"))
                else:
                    self.toast(_("It can't be cleared while a sync is running.") if "progress" in err
                               else _("Could not clear the log: %s") % (err.strip() or "?"))
            self.backend.obsync(["clear-log"], done)
        dlg.choose(self, None, chosen)

    def _open_conflicts(self):
        conflicts = self.backend.state.get("conflictos") or []
        v = self.backend.vault()
        if len(conflicts) == 1 and v:
            be.open_in_obsidian(str(Path(v["local"]) / conflicts[0]))
        else:
            self.show_conflicts()

    def _open_backups(self):
        d = be.paths.backups_dir()
        d.mkdir(parents=True, exist_ok=True)
        be.open_path(str(d))

    # -------------------------------------------------------------- dialogs
    def _present(self, dialog):
        if hasattr(dialog, "update"):
            self.listeners.append(dialog)
            dialog.connect("closed", lambda d: self.listeners.remove(d) if d in self.listeners else None)
            dialog.update(self.backend.state)
        dialog.present(self)

    def show_repair(self, first_time: bool = False):
        self._present(dialogs.RepairDialog(self, first_time=first_time))

    def show_delete(self):
        if self.backend.state.get("borrado_pendiente"):
            self._present(dialogs.DeleteDialog(self))

    def show_conflicts(self):
        self._present(dialogs.ConflictsDialog(self))

    def show_log(self):
        self._present(dialogs.LogDialog(self))

    def show_commands(self):
        dialogs.CommandsDialog().present(self)

    def show_preferences(self):
        if self.backend.config:
            dialogs.preferences(self).present(self)

    def _show_about(self):
        about = Adw.AboutDialog(
            application_name="Obsync-GUI",
            application_icon="io.github.pepicont.ObsyncGUI",
            developer_name="pepicont",
            version=be.config.__dict__.get("VERSION", "0.1.0"),
            website="https://github.com/pepicont/Obsync-GUI",
            issue_url="https://github.com/pepicont/Obsync-GUI/issues",
            license_type=Gtk.License.MIT_X11,
            copyright="© 2026 pepicont",
            comments=_("Sync your Obsidian vaults with rclone bisync."),
        )
        about.present(self)

    def open_page(self, page: str | None):
        if not page or self.backend.config is None:
            return
        {"repair": self.show_repair, "log": self.show_log, "conflicts": self.show_conflicts,
         "commands": self.show_commands, "delete": self.show_delete,
         "preferences": self.show_preferences}.get(page, lambda: None)()

    def _on_close(self, *_):
        GLib.source_remove(self._tick_id)
        self._stop_pulse()
        return False
