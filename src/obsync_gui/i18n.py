"""gettext setup. Same domain as the GNOME extension: obsync-gui."""

import gettext
import json
import locale
import os
from pathlib import Path

DOMAIN = "obsync-gui"


def _localedir() -> str | None:
    here = Path(__file__).resolve()
    candidates = [
        here.parent.parent.parent / "build" / "locale",           # running from the repo
        here.parent.parent.parent.parent / "locale",               # ~/.local/share/obsync-gui/lib -> share/locale
        Path.home() / ".local" / "share" / "locale",
    ]
    for cand in candidates:
        if any(cand.glob(f"*/LC_MESSAGES/{DOMAIN}.mo")):
            return str(cand)
    return None


def configured_language() -> str:
    """'auto', 'es' or 'en' from config.json (read directly: this runs before anything else)."""
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    try:
        lang = json.loads((Path(base) / "obsync-gui" / "config.json").read_text()).get("language")
    except (OSError, ValueError, AttributeError):
        return "auto"
    return lang if lang in ("es", "en") else "auto"


LANGUAGE = configured_language()
# Remember the user's own LANGUAGE once, so a restart with "auto" goes back to it.
os.environ.setdefault("OBSYNC_ORIG_LANGUAGE", os.environ.get("LANGUAGE", ""))
if LANGUAGE != "auto":
    # Also makes GTK's own texts (file chooser, About) follow the choice.
    os.environ["LANGUAGE"] = LANGUAGE
elif os.environ["OBSYNC_ORIG_LANGUAGE"]:
    os.environ["LANGUAGE"] = os.environ["OBSYNC_ORIG_LANGUAGE"]
else:
    os.environ.pop("LANGUAGE", None)
LOCALEDIR = _localedir()
try:
    locale.setlocale(locale.LC_ALL, "")
except locale.Error:
    pass
if LOCALEDIR:
    try:
        locale.bindtextdomain(DOMAIN, LOCALEDIR)  # for GtkBuilder / C code
    except AttributeError:
        pass
if LANGUAGE == "en":
    _t = gettext.NullTranslations()
elif LANGUAGE == "es":
    _t = gettext.translation(DOMAIN, LOCALEDIR, languages=["es"], fallback=True)
else:
    _t = gettext.translation(DOMAIN, LOCALEDIR, fallback=True)
_ = _t.gettext
ngettext = _t.ngettext
