"""Application entry point: `obsync-gui [--page repair|log|conflicts|commands|delete|preferences]`."""

import os
import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

import obsync  # noqa: E402

from .i18n import _  # noqa: E402
from .widgets import ICON_FILE, load_css  # noqa: E402

PAGES = ("repair", "log", "conflicts", "commands", "delete", "preferences")


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=obsync.APP_ID,
                         flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        GLib.set_application_name("Obsync-GUI")
        self.add_main_option("page", 0, GLib.OptionFlags.NONE, GLib.OptionArg.STRING,
                             _("Open a page: %s") % ", ".join(PAGES), "PAGE")
        self.window = None

    def do_startup(self):
        Adw.Application.do_startup(self)
        load_css()
        theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
        theme.add_search_path(str(ICON_FILE.parent))
        Gtk.Window.set_default_icon_name(obsync.APP_ID)
        quit_action = Gio.SimpleAction.new("quit", None)
        quit_action.connect("activate", lambda *_: self.quit())
        self.add_action(quit_action)
        self.set_accels_for_action("app.quit", ["<Control>q"])
        self.set_accels_for_action("window.close", ["<Control>w"])

    def do_command_line(self, command_line):
        opts = command_line.get_options_dict().end().unpack()
        self.activate()
        page = opts.get("page")
        if page:
            GLib.idle_add(lambda: (self.window.open_page(page), False)[1])
        return 0

    def do_activate(self):
        from .window import MainWindow
        if not self.window:
            self.window = MainWindow(self)
        self.window.present()


    def restart(self):
        """Quit and start again (used to apply a new language)."""
        self._restart = True
        self.quit()


def main() -> int:
    try:
        app = App()
        code = app.run(sys.argv)
        if getattr(app, "_restart", False):
            os.execv(sys.executable, [sys.executable, *sys.argv])
        return code
    except KeyboardInterrupt:  # Ctrl+C in a terminal: quit quietly
        return 130
