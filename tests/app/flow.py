"""Drives the real app through the first-use wizard and the first sync
(backup + simulation + confirmation) against local test folders.

Run by tests/app/inner.sh inside the headless shell. Uses an rclone 'alias'
remote that points to a local folder, so no cloud is involved.
"""
import os
import sys
from pathlib import Path

REPO = Path(os.environ["OBSYNC_REPO"])
sys.path.insert(0, str(REPO / "src"))

from gi.repository import GLib  # noqa: E402

from obsync import state  # noqa: E402
from obsync_gui.app import App  # noqa: E402

T = Path(os.environ["OBSYNC_T"])
SHOTS = Path(os.environ["OBSYNC_SHOTS"])
results = []


def check(name, cond):
    results.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name, flush=True)


def wait_for(pred, then, timeout=60):
    deadline = GLib.get_monotonic_time() + timeout * 1_000_000

    def poll():
        if pred():
            then()
            return False
        if GLib.get_monotonic_time() > deadline:
            check("timeout waiting for " + then.__name__, False)
            app.quit()
            return False
        return True
    GLib.timeout_add(200, poll)


app = App()


def shot(name):
    os.system(f"gdbus call --session --dest org.gnome.Shell.Screenshot --object-path "
              f"/org/gnome/Shell/Screenshot --method org.gnome.Shell.Screenshot.ScreenshotWindow "
              f"false false false {SHOTS}/{name}.png >/dev/null 2>&1")


def start():
    win = app.window
    check("wizard shown without config", win.stack.get_visible_child_name() == "wizard")
    wz = win.wizard
    wz._go("vault")
    wz._set_vault(str(T / "vault"))
    check("vault next enabled", wz.vault_next.get_sensitive())
    wz._go("remote")
    wait_for(lambda: wz.remotes, step_remote)


def step_remote():
    wz = app.window.wizard
    wz.folder_entry.set_text("Vault")
    check("remote string", wz._remote_string() == "testremote:Vault")
    GLib.timeout_add(500, lambda: (shot("20-wizard-remote"), step_finish())[1] and False)


dialog = {}


def step_finish():
    wz = app.window.wizard
    wz._finish()
    check("main view after wizard", app.window.stack.get_visible_child_name() == "main")
    dlg = [d for d in app.window.listeners if d.__class__.__name__ == "RepairDialog"]
    check("first-sync dialog opened", dlg)
    dialog["d"] = dlg[0]
    dlg[0]._start_preview()
    wait_for(lambda: dialog["d"].phase == "summary" or dialog["d"].phase == "done", step_summary)


def step_summary():
    d = dialog["d"]
    check("simulation reached summary", d.phase == "summary")
    rep = state.read().get("reparacion") or {}
    check("simulation counts", rep.get("a_remoto") == 3 and rep.get("a_local") == 0)
    check("nothing copied by the simulation", not (T / "cloud" / "Vault" / "a.md").exists())
    GLib.timeout_add(600, lambda: (shot("21-first-sync-summary"), step_confirm())[1] and False)


def step_confirm():
    dialog["d"]._start_repair()
    wait_for(lambda: dialog["d"].phase == "done", step_done)


def step_done():
    check("first sync ok", "o-alert-ok" in dialog["d"].result_label.get_css_classes())
    check("files copied to the cloud", (T / "cloud" / "Vault" / "a.md").exists())
    shot("22-first-sync-done")
    dialog["d"].close()
    # a normal sync from the main button
    (T / "vault" / "nueva.md").write_text("hola\n")
    app.window._on_primary()
    wait_for(lambda: (T / "cloud" / "Vault" / "nueva.md").exists()
             and state.read().get("estado") == "ok", step_synced)


def step_synced():
    st = state.read()
    check("normal sync uploads", st["historial"][0]["detalle"]["subidos"]["notas"] == 1)
    GLib.timeout_add(800, lambda: (shot("23-after-sync"), step_clear())[1] and False)


def step_clear():
    check("clear link visible with history", app.window.clear_btn.get_visible())
    app.window.backend.obsync(["clear-log"], lambda ok, out, err: check("clear-log ok", ok))
    wait_for(lambda: not app.window.clear_btn.get_visible(), step_cleared)


def step_cleared():
    check("history empty after clearing", state.read()["historial"] == [])
    GLib.timeout_add(800, lambda: (shot("24-log-cleared"), app.quit())[1] and False)


def on_activate(*_):
    GLib.timeout_add(1500, lambda: (start(), False)[1])


app.connect("activate", on_activate)
app.run([])
ok = all(r for _, r in results) and results
print("FLOW", "OK" if ok else "FAILED", flush=True)
sys.exit(0 if ok else 1)
