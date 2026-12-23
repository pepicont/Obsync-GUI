"""Small widget helpers shared by the window, the dialogs and the wizard."""

from pathlib import Path

from gi.repository import Adw, Gdk, Gtk, Pango

ICON_FILE = Path(__file__).resolve().parent / "icons" / "obsync-icon.svg"


def label(text: str = "", css: str | None = None, xalign: float = 0.0, wrap: bool = False,
          ellipsize: bool = False, **kw) -> Gtk.Label:
    lab = Gtk.Label(label=text, xalign=xalign, **kw)
    if css:
        for c in css.split():
            lab.add_css_class(c)
    if wrap:
        lab.set_wrap(True)
        lab.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    if ellipsize:
        lab.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
    return lab


def box(vertical: bool = False, spacing: int = 0, css: str | None = None, **kw) -> Gtk.Box:
    b = Gtk.Box(orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL,
                spacing=spacing, **kw)
    if css:
        for c in css.split():
            b.add_css_class(c)
    return b


def button(text: str, kind: str = "secondary", on_click=None, small: bool = False, **kw) -> Gtk.Button:
    b = Gtk.Button(label=text, **kw)
    b.add_css_class("o-btn")
    b.add_css_class(f"o-{kind}")
    if small:
        b.add_css_class("o-small-btn")
    if on_click:
        b.connect("clicked", lambda *_: on_click())
    return b


def icon_image(size: int) -> Gtk.Image:
    img = Gtk.Image.new_from_file(str(ICON_FILE))
    img.set_pixel_size(size)
    return img


def copy_to_clipboard(widget: Gtk.Widget, text: str) -> None:
    widget.get_clipboard().set(text)


def row(left: str, right_widget: Gtk.Widget, separator: bool, left_css: str = "o-label") -> Gtk.Box:
    r = box(spacing=12, css="o-row" + (" o-sep" if separator else ""))
    r.append(label(left, left_css, hexpand=True, valign=Gtk.Align.CENTER))
    right_widget.set_valign(Gtk.Align.CENTER)
    r.append(right_widget)
    return r


class StatusIcon(Gtk.Overlay):
    """The app icon in a rounded square, with the status dot of the design."""

    def __init__(self, size: int = 64, icon_size: int = 40):
        super().__init__(halign=Gtk.Align.START, valign=Gtk.Align.CENTER, hexpand=False)
        holder = box(css="o-status-icon", halign=Gtk.Align.START, valign=Gtk.Align.START)
        holder.set_size_request(size, size)
        img = icon_image(icon_size)
        img.set_hexpand(True)
        img.set_halign(Gtk.Align.CENTER)
        holder.append(img)
        self.set_child(holder)
        self._mark = None
        self._kind = None

    def set_kind(self, kind: str) -> None:
        if kind == self._kind:
            return
        self._kind = kind
        if self._mark:
            self.remove_overlay(self._mark)
        if kind == "busy":
            # Adw.Spinner needs libadwaita 1.6; Ubuntu 24.04 ships 1.5
            mark = Adw.Spinner() if hasattr(Adw, "Spinner") else Gtk.Spinner(spinning=True)
            mark.set_size_request(14, 14)
            mark.add_css_class("o-dot-busy")
        elif kind == "error":
            mark = box(css="o-dot o-dot-error")
            excl = label("!", xalign=0.5, hexpand=True)
            mark.append(excl)
        else:
            mark = box(css=f"o-dot o-dot-{kind}")
        mark.set_halign(Gtk.Align.END)
        mark.set_valign(Gtk.Align.END)
        mark.set_margin_end(6)
        mark.set_margin_bottom(6)
        self.add_overlay(mark)
        self._mark = mark


def load_css() -> None:
    provider = Gtk.CssProvider()
    provider.load_from_path(str(Path(__file__).resolve().parent / "style.css"))
    Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), provider,
                                              Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
