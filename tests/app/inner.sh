#!/usr/bin/env bash
# Runs inside dbus-run-session (see run-headless.sh).
set -uo pipefail
OUT="$OBSYNC_SHOTS"
STATE="$XDG_STATE_HOME/obsync-gui/state.json"
CONF="$XDG_CONFIG_HOME/obsync-gui/config.json"
mkdir -p "$(dirname "$STATE")" "$(dirname "$CONF")"
gsettings set org.gnome.shell enabled-extensions "['helper@obsync-test']"
gsettings set org.gnome.shell disable-user-extensions false
gsettings set org.gnome.desktop.interface color-scheme prefer-dark
gsettings set org.gnome.shell welcome-dialog-last-shown-version '999'

write_config() {
  cat > "$CONF" <<JSON
{"version": 1, "active_vault": "demo", "interval_min": 5, "max_delete": 25, "backup": {"enabled": true, "days": 7}, "language": "${OBSYNC_LANG:-es}",
 "vaults": [{"id": "demo", "name": "Vault", "local": "${OBSYNC_VAULT:-$OBSYNC_T/vault}", "remote": "gdrive:Obsidian/Vault", "sync_obsidian": true}]}
JSON
}

write_state() {
  python3 - "$STATE" "$1" <<'PY'
import json, sys, os, datetime
now = datetime.datetime.now().astimezone()
iso = lambda m: (now - datetime.timedelta(minutes=m)).isoformat(timespec="seconds")
def h(m, accion, res, dur, det=None, err=None):
    return {"fin": iso(m), "accion": accion, "resultado": res, "duracion": dur,
            "transferidos": 0, "error": err, "detalle": det or {}}
hist = [h(2, "sync", "ok", 6),
        h(7, "sync", "ok", 8, {"subidos": {"notas": 3}}),
        h(12, "sync", "ok", 41, {"bajados": {"notas": 1, "fotos": 12}}),
        h(95, "sync", "conflicto", 5, {"conflictos": ["Compras.conflict1.md"]}),
        h(110, "sync", "sin_conexion", 2, err="no such host")]
base = {"version": 1, "vault": "demo", "estado": "ok", "accion": None, "fase": None,
        "porcentaje": None, "archivos_hechos": 0, "archivos_total": 0, "velocidad": 0,
        "archivo_actual": None, "inicio": None, "ultimo_exito": iso(2), "duracion": 6,
        "ultimo_error": None, "conflictos": [], "borrado_pendiente": None, "chequeo": None,
        "reparacion": None, "auto_sync": True, "intervalo_min": 5, "historial": hist}
extra = json.loads(sys.argv[2].replace("@INICIO@", iso(0.2)))
base.update(extra)
tmp = sys.argv[1] + ".tmp"
open(tmp, "w").write(json.dumps(base))
os.replace(tmp, sys.argv[1])
PY
}

shell_eval() {
  gdbus call --session --dest org.gnome.Shell --object-path /org/gnome/Shell \
    --method org.gnome.Shell.Eval "$1" 2>&1
}
shot() {
  sleep "${2:-1.2}"
  gdbus call --session --dest org.gnome.Shell.Screenshot --object-path /org/gnome/Shell/Screenshot \
    --method org.gnome.Shell.Screenshot.ScreenshotWindow false false false "$OUT/$1.png" >/dev/null 2>&1 \
    || echo "screenshot $1 failed"
}
APP_PID=""
app() {
  WAYLAND_DISPLAY=obsync-test-0 GDK_BACKEND=wayland "$OBSYNC_REPO/bin/obsync-gui" "$@" >>"$OUT/app.log" 2>&1 &
  [ -z "$APP_PID" ] && APP_PID=$!
}

gnome-shell --headless --virtual-monitor 1280x800 --wayland-display obsync-test-0 --no-x11 >"$OUT/gnome-shell.log" 2>&1 &
SHELL_PID=$!
for i in $(seq 1 60); do
  r=$(shell_eval "1"); [[ "$r" == "(true,"* ]] && break; sleep 0.5
done
echo "shell ready: $r"
sleep 2
shell_eval "Main.overview.hide(); 'ok'" >/dev/null
sleep 1

# 1. First use: no config -> wizard
app; sleep 3
shot 01-wizard

# 2. Main window states
# demo screenshots (OBSYNC_DEMO): look like an installed app
if [ -n "${OBSYNC_DEMO:-}" ]; then
  mkdir -p "$XDG_CONFIG_HOME/systemd/user" "$XDG_DATA_HOME/gnome-shell/extensions/obsync-gui@pepicont.github.io" "$OBSYNC_VAULT"
  : > "$XDG_CONFIG_HOME/systemd/user/obsync.timer"
fi
write_config
write_state '{"conflictos": ["Compras.conflict1.md"], "estado": "conflicto"}'
shot 02-conflicto 2
write_state '{}'
shot 03-ok
write_state '{"estado": "sincronizando", "accion": "sync", "fase": "comparando", "inicio": "@INICIO@"}'
shot 04-comparando
write_state '{"estado": "sincronizando", "accion": "sync", "fase": "transfiriendo", "porcentaje": 62, "archivos_hechos": 11, "archivos_total": 19, "velocidad": 3565158, "archivo_actual": "Adjuntos/2026-12-viaje-04.jpg", "inicio": "@INICIO@"}'
shot 05-transfiriendo
write_state '{"estado": "necesita_reparar", "ultimo_error": {"codigo": "necesita_reparar", "mensaje": "Bisync critical error: cannot find prior Path1 or Path2 listings, likely due to critical error on prior run. Must run --resync to recover.", "fecha": "x"}}'
shot 06-reparar
write_state '{"estado": "error", "ultimo_error": {"codigo": "error", "mensaje": "couldnt connect: permission denied", "fecha": "x"}}'
shot 07-error
write_state '{"estado": "confirmar_borrado", "borrado_pendiente": {"vault": "demo", "cantidad": 142, "total": 518, "archivos": [{"lado": "local", "archivo": "Diario/2025-01-01.md"}, {"lado": "local", "archivo": "Diario/2025-01-02.md"}], "ts": 1, "fecha": "f1"}}'
shot 08-borrado 2

# 3. Dialogs (via --page on the running instance)
shell_eval "global.display.get_focus_window()?.get_title() ?? 'none'"
write_state '{}'
sleep 1
for page in commands repair log preferences; do
  app --page "$page"
  shot "09-$page" 2
  shell_eval "1" >/dev/null
  WAYLAND_DISPLAY=obsync-test-0 python3 - <<'PY' >/dev/null 2>&1 || true
PY
  # close the dialog with Escape on the focused window
  shell_eval "const s = global.stage; const ev = Clutter.get_default_backend().get_default_seat().create_virtual_device(Clutter.InputDeviceType.KEYBOARD_DEVICE); ev.notify_keyval(Clutter.get_current_event_time()*1000, Clutter.KEY_Escape, Clutter.KeyState.PRESSED); ev.notify_keyval(Clutter.get_current_event_time()*1000, Clutter.KEY_Escape, Clutter.KeyState.RELEASED); 'esc'" >/dev/null
  sleep 1
done
write_state '{"estado": "conflicto", "conflictos": ["Compras.conflict1.md", "Ideas/Proyecto.conflict2.md"]}'
app --page conflicts
shot 10-conflicts 2

# 4. End-to-end: wizard + first sync + normal sync against local folders
[ -n "$APP_PID" ] && kill "$APP_PID" 2>/dev/null; sleep 1
rm -rf "$XDG_CONFIG_HOME/obsync-gui" "$XDG_STATE_HOME/obsync-gui"
mkdir -p "$OBSYNC_T/cloud/Vault" "$OBSYNC_T/vault/.obsidian"
printf 'a\n' > "$OBSYNC_T/vault/a.md"; printf 'b\n' > "$OBSYNC_T/vault/b.md"
printf '{}' > "$OBSYNC_T/vault/.obsidian/app.json"
printf '[testremote]\ntype = alias\nremote = %s\n' "$OBSYNC_T/cloud" > "$RCLONE_CONFIG"
WAYLAND_DISPLAY=obsync-test-0 GDK_BACKEND=wayland python3 "$OBSYNC_REPO/tests/app/flow.py" 2>>"$OUT/app.log" | tee "$OUT/flow.txt"

kill $SHELL_PID 2>/dev/null; wait $SHELL_PID 2>/dev/null
echo "done: $OUT"
