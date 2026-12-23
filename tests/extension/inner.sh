#!/usr/bin/env bash
# Runs inside dbus-run-session (see run-headless.sh).
set -uo pipefail
UUID="obsync-gui@pepicont.github.io"
OUT="$OBSYNC_SHOTS"
LOG="$OUT/gnome-shell.log"
STATE="$XDG_STATE_HOME/obsync-gui/state.json"
mkdir -p "$(dirname "$STATE")" "$XDG_CONFIG_HOME/obsync-gui"

gsettings set org.gnome.shell enabled-extensions "['$UUID', 'helper@obsync-test']"
gsettings set org.gnome.shell disable-user-extensions false
gsettings set org.gnome.desktop.interface color-scheme prefer-dark
gsettings set org.gnome.shell welcome-dialog-last-shown-version '999'

write_config() {
  cat > "$XDG_CONFIG_HOME/obsync-gui/config.json" <<JSON
{"version": 1, "active_vault": "demo", "interval_min": 5, "max_delete": 25, "language": "${OBSYNC_LANG:-auto}",
 "vaults": [{"id": "demo", "name": "Vault de Obsidian", "local": "$OBSYNC_T/vault", "remote": "${OBSYNC_REMOTE:-/tmp/remote}", "sync_obsidian": true}]}
JSON
}

# write_state '<json fragment merged into a base ok state>'
write_state() {
  python3 - "$STATE" "$1" <<'PY'
import json, sys, os, datetime
now = datetime.datetime.now().astimezone()
iso = lambda m: (now - datetime.timedelta(minutes=m)).isoformat(timespec="seconds")
base = {"version": 1, "vault": "demo", "estado": "ok", "accion": None, "fase": None,
        "porcentaje": None, "archivos_hechos": 0, "archivos_total": 0, "velocidad": 0,
        "archivo_actual": None, "inicio": None, "ultimo_exito": iso(3), "duracion": 4.1,
        "ultimo_error": None, "conflictos": [], "borrado_pendiente": None, "chequeo": None,
        "reparacion": None, "auto_sync": True, "intervalo_min": 5, "historial": []}
extra = json.loads(sys.argv[2].replace("@INICIO@", iso(0.15)).replace("@AYER@", iso(60 * 6)))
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
  sleep "${2:-0.8}"
  gdbus call --session --dest org.gnome.Shell.Screenshot --object-path /org/gnome/Shell/Screenshot \
    --method org.gnome.Shell.Screenshot.Screenshot false false "$OUT/$1.png" >/dev/null 2>&1 \
    || echo "screenshot $1 failed"
}

IND="Main.panel.statusArea['$UUID']"
menu_shot() {  # name, state-json
  write_state "$2"
  sleep 0.5
  shell_eval "$IND.menu.open(false)" >/dev/null
  shot "$1"
  shell_eval "$IND.menu.close(false)" >/dev/null
}

write_config
write_state '{}'
gnome-shell --headless --virtual-monitor 1280x800 --wayland-display obsync-test-0 --no-x11 >"$LOG" 2>&1 &
SHELL_PID=$!
for i in $(seq 1 60); do
  r=$(shell_eval "1")
  [[ "$r" == "(true,"* ]] && break
  sleep 0.5
done
echo "shell ready: $r"
sleep 2
shell_eval "Main.overview.hide(); 'overview hidden'"
sleep 1
shell_eval "$IND ? 'indicator ok' : 'NO INDICATOR'"

menu_shot 01-ok '{}'
menu_shot 02-comparando '{"estado": "sincronizando", "accion": "sync", "fase": "comparando", "inicio": "@INICIO@"}'
menu_shot 03-transfiriendo '{"estado": "sincronizando", "accion": "sync", "fase": "transfiriendo", "porcentaje": 62, "archivos_hechos": 11, "archivos_total": 19, "velocidad": 3565158, "archivo_actual": "Adjuntos/2026-12-viaje-04.jpg", "inicio": "@INICIO@"}'
menu_shot 04-conflicto '{"estado": "conflicto", "conflictos": ["Compras.conflict1.md"]}'
menu_shot 05-sin-conexion '{"estado": "sin_conexion"}'
menu_shot 06-error '{"estado": "error", "ultimo_error": {"codigo": "error", "mensaje": "failed to open source object: permission denied", "fecha": "2026-12-13T10:00:00-03:00"}}'
menu_shot 07-reparar '{"estado": "necesita_reparar", "ultimo_exito": "@AYER@"}'
menu_shot 08-borrado '{"estado": "confirmar_borrado", "borrado_pendiente": {"cantidad": 40, "total": 100, "archivos": []}}'
menu_shot 09-chequeando '{"estado": "sincronizando", "accion": "check", "fase": "comparando", "inicio": "@INICIO@"}'
menu_shot 10-auto-off '{"auto_sync": false}'

# "i" dialog of Repair
write_state '{"estado": "necesita_reparar"}'
sleep 0.5
shell_eval "$IND.menu.open(false)" >/dev/null
sleep 0.5
shell_eval "(function walk(a){ for (const c of a.get_children()) { if (c.has_style_class_name && c.has_style_class_name('obsync-info-badge')) { c.emit('clicked', 1); return 'clicked'; } const r = walk(c); if (r) return r; } return null; })($IND.menu.box)"
shot 11-modal-reparar 1.2
shell_eval "Main.layoutManager.modalDialogGroup.get_children().map(d => { d.close(); return 'closed'; }).join()"
sleep 1
write_state '{}'; sleep 1.5
write_state '{"estado": "conflicto", "conflictos": ["Compras.conflict1.md"]}'
shot 12-notificacion-conflicto 1.2
shell_eval "Main.messageTray.getSources().filter(s => s.title === 'Obsync-GUI').map(s => s.notifications.map(n => n.title + ' | ' + n.body).join(' / ')).join()"
write_state '{"estado": "necesita_reparar"}'
shot 13-notificacion-reparar 1.2
shell_eval "Main.messageTray.getSources().filter(s => s.title === 'Obsync-GUI').map(s => s.notifications.map(n => n.title + ' | ' + n.body).join(' / ')).join()"

# no configuration yet
rm -f "$XDG_CONFIG_HOME/obsync-gui/config.json"
menu_shot 14-sin-config '{}'

# disable() must clean everything
shell_eval "Main.extensionManager.disableExtension('$UUID'); 'disabling'"
sleep 1
shell_eval "$IND === undefined ? 'removed from panel' : 'STILL THERE'"
shell_eval "Main.extensionManager.enableExtension('$UUID'); 'reenabled'"
sleep 1
shell_eval "$IND ? 'indicator back' : 'NO INDICATOR'"

# Language chosen in the app's Preferences (config.json "language")
set_lang() {  # auto | es | en
  python3 - "$XDG_CONFIG_HOME/obsync-gui/config.json" "$1" <<'PY'
import json, sys
p, lang = sys.argv[1], sys.argv[2]
cfg = json.load(open(p))
cfg.pop("language", None) if lang == "auto" else cfg.__setitem__("language", lang)
json.dump(cfg, open(p, "w"))
PY
}
menu_texts() {
  shell_eval "(function walk(a, out){ for (const c of a.get_children()) { if (c.constructor.\$gtype?.name === 'StLabel' && c.text) out.push(c.text); walk(c, out); } return out; })($IND.menu.box, []).slice(0, 12).join(' / ')"
}
write_config
write_state '{}'
sleep 1
expect_es="Carpeta local"; expect_en="Local folder"; expect_auto="Local folder"  # system is English here
for lang in es en auto; do
  set_lang "$lang"
  sleep 5  # file monitor + rebuilding the indicator in the new language
  texts="$(menu_texts)"
  want="expect_$lang"
  if [[ "$texts" == *"${!want}"* ]]; then echo "lang $lang: OK (${!want})"; else echo "lang $lang: FAIL -> $texts"; fi
done

# hiding the icon from its own menu, and showing it again from the command
write_config
write_state '{}'
sleep 3
shell_eval "(function walk(a){ for (const c of a.get_children()) { if (c.has_style_class_name?.('obsync-link') && c.child?.text === 'Hide this icon') { c.emit('clicked', 1); return 'hide clicked'; } const r = walk(c); if (r) return r; } return null; })($IND.menu.box)"
sleep 4
echo "after hide: $(shell_eval "$IND.visible + ' ' + $IND.container.visible")"
shot 16-oculto
"$OBSYNC_REPO/bin/obsync" icon on
sleep 3
shell_eval "Main.messageTray.getSources().filter(s => s.title === 'Obsync-GUI').flatMap(s => s.notifications).map(n => n.title).join()"
echo "after show: $(shell_eval "$IND.visible + ' ' + $IND.container.visible")"

# "only when something changes" excludes the automatic switch (state as obsync writes it)
write_state '{"auto_sync": false, "sync_on_change": true}'
sleep 2
shell_eval "$IND.menu.open()"
sleep 2
echo "on-change: $(shell_eval "[$IND._changeSwitch.state, $IND._switch.state].join()")"
shot 17-on-change
shell_eval "$IND.menu.close()"

kill $SHELL_PID; wait $SHELL_PID 2>/dev/null
echo "--- errors in shell log:"
grep -iE "JS ERROR|obsync|Gjs-CRITICAL|TypeError|ReferenceError" "$LOG" | grep -v "unsafe" | head -30 || true
