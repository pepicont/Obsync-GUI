<p align="center"><img src="design/obsync-icon.svg" width="96" alt=""></p>

# Obsync-GUI

[English](README.md) · **Español**

Mantené tus vaults de Obsidian sincronizados con Google Drive, o con cualquier otra
nube compatible con [rclone](https://rclone.org), desde el escritorio GNOME.

- **App de escritorio**: estado, progreso, actividad, conflictos y preferencias.
- **Extensión de GNOME**: un ícono en la barra superior con un menú rápido.
- **Comando `obsync`**: las mismas acciones desde la terminal.

Sincroniza en los dos sentidos y en segundo plano, aunque la app esté cerrada.

> Obsync-GUI es un proyecto comunitario. No está afiliado a Obsidian ni a rclone.

https://github.com/user-attachments/assets/c5f24a9e-ee59-45fb-9e2b-4ce9f4f4286a

## Capturas

<p align="center">
  <img src="docs/screenshots/es/main.png" width="600" alt="Ventana principal">
  <img src="docs/screenshots/es/menu.png" width="220" alt="Menú de la barra">
</p>

## Requisitos

| | Mínimo |
|---|---|
| rclone | 1.66, con al menos un remoto configurado (`rclone config`) |
| Python | 3.10, con PyGObject |
| GTK / libadwaita | GTK 4, libadwaita 1.5 |
| systemd | servicios de usuario, para la sincronización automática |
| GNOME Shell | 51 probada; 45 o más nueva bajo tu responsabilidad. Solo para la extensión |

Se usa a diario en Fedora 45 con GNOME 51. La instalación, el comando y la app
también se probaron desde cero en contenedores limpios de Fedora 43 y Arch. En otras
versiones de GNOME (45 o más nuevas) la extensión, el ícono de la barra superior,
**no está probada**: el instalador lo avisa y pregunta si querés instalarla igual,
bajo tu responsabilidad (por defecto, no). La app y la sincronización no dependen
de ella, y en KDE, XFCE y otros se usa solo la app.

**Ubuntu 24.04 y Debian 13** traen rclone 1.60, que es muy viejo: instalá antes uno
actual desde [rclone.org/downloads](https://rclone.org/downloads/).

`install.sh` detecta tu distribución y te ofrece instalar lo que falte. Para hacerlo
por tu cuenta:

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

Algunas distribuciones traen un rclone anterior a la 1.66. Si es tu caso, el
instalador te avisa; bajá uno más nuevo de [rclone.org/downloads](https://rclone.org/downloads/).

## Instalación

```bash
git clone https://github.com/pepicont/Obsync-GUI.git
cd Obsync-GUI
./install.sh
```

Todo se instala en tu carpeta personal. El instalador solo usa `sudo` para los
paquetes que falten, y antes te muestra el comando y te pregunta.

Después **cerrá la sesión y volvé a entrar** para ver el ícono en la barra superior, y
abrí **Obsync-GUI** desde el buscador de aplicaciones. La primera vez, un asistente te
pide la carpeta del vault y el remoto de rclone, hace una copia de seguridad, te
muestra qué cambiaría y espera tu confirmación. Cuando termina esa primera
sincronización, se prende la automática.

<p align="center">
  <img src="docs/screenshots/es/wizard.png" width="420" alt="Asistente de primer uso">
  <img src="docs/screenshots/es/first-sync.png" width="340" alt="Resumen antes de la primera sincronización">
</p>

Para actualizar, corré `git pull` y `./install.sh` de nuevo. Tu configuración se
conserva.

## Desinstalación

```bash
./uninstall.sh
```

Nunca borra tus notas, tus archivos de la nube ni tus copias de seguridad. Con
`--purge` también borra la configuración y el registro de actividad.

## Qué hace cada botón

- **Sincronizar ahora** copia los cambios en los dos sentidos. Si una nota se editó en
  dos lados, la versión más nueva conserva el nombre y la otra se guarda al lado como
  `Nota.conflict1.md`. Si se fuera a borrar más del 25 % de los archivos, frena y te
  pregunta antes.
- **Chequear** compara la computadora con la nube y te dice si están iguales. No cambia nada.
- **Reparar** aparece solo cuando rclone pierde el registro de la última
  sincronización. Hace una copia de seguridad, simula la reparación, te muestra el
  resultado y sigue solo si confirmás. Pueden reaparecer notas que habías borrado.

**Cuándo sincroniza** lo elegís vos: cada 5, 15 o 30 minutos, o **solo cuando cambia
algo**, que sincroniza unos 30 segundos después de que dejás de editar, y además una vez
al iniciar sesión. En este segundo modo los cambios hechos en otro dispositivo llegan
con tu siguiente sincronización, así que sirve si escribís en un dispositivo por vez.

<p align="center">
  <img src="docs/screenshots/es/conflicts.png" width="340" alt="Notas en conflicto">
  <img src="docs/screenshots/es/mass-delete.png" width="340" alt="Confirmación de borrado masivo">
</p>
<p align="center">
  <img src="docs/screenshots/es/repair-needed.png" width="500" alt="Hace falta reparar">
  <img src="docs/screenshots/es/repair.png" width="340" alt="Qué hace Reparar">
</p>

No se sincronizan `.obsidian/workspace*` (qué pestañas tenés abiertas) ni `.trash/`. El
resto de `.obsidian`, con tus plugins y tu tema, se sincroniza salvo que lo apagues en
Preferencias. Ahí también están el idioma y las copias periódicas del vault.

<p align="center">
  <img src="docs/screenshots/es/preferences.png" width="360" alt="Preferencias">
  <img src="docs/screenshots/es/commands.png" width="360" alt="Comandos de terminal">
</p>

## Cómo funciona

```
 Extensión de GNOME     App              Terminal
        │                │                  │
        └── systemctl --user start ──┐      │
                                     ▼      ▼
   obsync.timer ───────────────▶  obsync (Python)  ──▶  rclone  ◀──▶  tu nube
   (cada 5, 15 o 30 min)             │
                                     ▼
                                state.json  ──▶  lo leen la app y la extensión
```

- **`obsync`** (Python, solo con la biblioteca estándar) arma el comando `rclone
  bisync`, lo corre y escribe el resultado en `state.json`. Un lock evita dos
  sincronizaciones a la vez.
- **systemd** corre `obsync` con un timer y cuando apretás un botón, siempre con tu
  usuario. Entre una sincronización y otra no queda nada corriendo, salvo en el modo
  "solo cuando cambia algo", donde un proceso chico vigila la carpeta del vault.
- **La app** (Python, GTK 4, libadwaita) y **la extensión** (JavaScript, GJS) solo
  muestran ese estado y piden acciones.

| Qué | Dónde |
|---|---|
| Configuración y filtros | `~/.config/obsync-gui/` |
| Estado y registros | `~/.local/state/obsync-gui/` |
| Copias de seguridad | `~/.local/share/obsync-gui/backups/` |

Obsync-GUI nunca lee las credenciales de tu nube: de eso se encarga rclone.

## Desde la terminal

```bash
obsync sync        # sincroniza ahora
obsync check       # compara sin cambiar nada
obsync status      # estado actual
obsync auto off    # apaga la sincronización automática (o on para prenderla)
obsync on-change on  # sincroniza solo cuando cambia algo
obsync --help      # todo lo demás
```

## Desarrollo

La app y el comando corren directo desde el repositorio con `bin/obsync-gui` y
`bin/obsync`. Usan tu configuración real.

```bash
python3 -m unittest tests/test_local.py   # la sincronización, con carpetas locales
tests/install/run.sh                      # el instalador, en una carpeta personal de prueba
tests/app/run-headless.sh                 # la app, en un GNOME Shell sin pantalla
tests/extension/run-headless.sh           # la extensión, en un GNOME Shell sin pantalla
tools/media/make.sh                       # las capturas y el video de esta página (Pillow, ffmpeg)
```

Las traducciones están en `po/`.

## Licencia

[MIT](LICENSE). La fuente [Inter](https://rsms.me/inter/), incluida en el repositorio,
usa la [SIL Open Font License](data/fonts/Inter/OFL.txt).
