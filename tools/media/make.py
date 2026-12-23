#!/usr/bin/env python3
"""Builds the README screenshots and the demo videos from headless screenshots.

    tools/media/make.sh            (takes the screenshots and runs this)
    make.py SHOTS_DIR [--stills]

SHOTS_DIR holds <lang>/app and <lang>/ext, as written by the headless tests.
Needs Pillow, ffmpeg and rsvg-convert or ImageMagick. Output:
docs/screenshots/<lang>/*.png and build/media/*.mp4 (readme-<lang>.mp4 is the one
uploaded to GitHub for the README)
"""
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

REPO = Path(__file__).resolve().parents[2]
SHOTS = Path(sys.argv[1])
W, H, FPS = 1280, 720, 30

BG1, BG2 = (33, 21, 56), (13, 10, 19)
CARD, BORDER = (26, 22, 34), (61, 53, 80)
TEXT, MUTED = (236, 233, 242), (163, 157, 176)
ACCENT, LILAC, GREEN = (139, 92, 246), (196, 181, 253), (74, 222, 128)

TXT = {
    "en": {
        "tag": ("FOR GNOME", "Obsync-GUI", "Your Obsidian vault, synced with your cloud"),
        "install": ("INSTALL", "Three commands"),
        "bar": ("TOP BAR", "Everything one click away"),
        "app": ("THE APP", "Your vault's status, always at hand"),
        "safe": ("CONFLICTS", "Both versions are kept"),
        "delete": ("SAFETY", "Mass deletes ask first"),
        "end": "Free and open source · MIT",
        "clock": "Tue 22 Dec  10:30",
    },
    "es": {
        "tag": ("PARA GNOME", "Obsync-GUI", "Tu vault de Obsidian, sincronizado con tu nube"),
        "install": ("INSTALACIÓN", "Tres comandos"),
        "bar": ("BARRA SUPERIOR", "Todo a un clic"),
        "app": ("LA APP", "El estado de tu vault, siempre a mano"),
        "safe": ("CONFLICTOS", "Se guardan las dos versiones"),
        "delete": ("SEGURIDAD", "Un borrado masivo pregunta antes"),
        "end": "Libre y de código abierto · MIT",
        "clock": "mar 22 de dic  10:30",
    },
}


# ------------------------------------------------------------------ helpers
@lru_cache(maxsize=None)
def font(size, weight="Regular"):
    return ImageFont.truetype(str(REPO / "data/fonts/Inter" / f"Inter-{weight}.ttf"), size)


@lru_cache(maxsize=None)
def mono(size):
    path = subprocess.run(["fc-match", "-f", "%{file}", "monospace"], capture_output=True,
                          text=True, check=True).stdout
    return ImageFont.truetype(path, size)


def clamp(x):
    return max(0.0, min(1.0, x))


def ease(x):
    x = clamp(x)
    return x * x * (3 - 2 * x)


def lerp(a, b, t):
    return a + (b - a) * t


def rounded(img, radius):
    mask = Image.new("L", (img.width * 2, img.height * 2), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, mask.width - 1, mask.height - 1), radius * 2, fill=255)
    mask = mask.resize(img.size, Image.LANCZOS)
    out = img.convert("RGBA")
    alpha = out.getchannel("A")
    out.putalpha(Image.composite(alpha, Image.new("L", img.size, 0), mask))
    return out


@lru_cache(maxsize=None)
def background():
    small = Image.new("RGB", (160, 90))
    px = small.load()
    for y in range(90):
        for x in range(160):
            d = clamp((((x - 80) / 110) ** 2 + ((y - 30) / 75) ** 2) ** 0.5)
            px[x, y] = tuple(int(lerp(a, b, d)) for a, b in zip(BG1, BG2))
    return small.resize((W, H), Image.BICUBIC).convert("RGBA")


def with_shadow(img, blur=26, strength=150):
    pad = blur * 2
    out = Image.new("RGBA", (img.width + pad * 2, img.height + pad * 2), (0, 0, 0, 0))
    sh = Image.new("RGBA", out.size, (0, 0, 0, 0))
    black = Image.new("RGBA", img.size, (0, 0, 0, strength))
    sh.paste(black, (pad, pad + 14), img.getchannel("A"))
    out = Image.alpha_composite(out, sh.filter(ImageFilter.GaussianBlur(blur)))
    out.alpha_composite(img, (pad, pad))
    return out, pad


def place(canvas, img, cx, cy, scale=1.0, alpha=1.0, focus=(0.5, 0.5), top_edge=None):
    """Draws img scaled, keeping the point `focus` (0..1) of it at (cx, cy)."""
    if alpha <= 0:
        return
    w, h = img.width * scale, img.height * scale
    left, top = cx - focus[0] * w, cy - focus[1] * h
    layer = img.transform((W, H), Image.AFFINE,
                          (1 / scale, 0, -left / scale, 0, 1 / scale, -top / scale),
                          resample=Image.BICUBIC)
    if alpha < 1:
        layer.putalpha(layer.getchannel("A").point(lambda a: int(a * alpha)))
    if top_edge is not None:      # fade out what would cover the heading
        fade = Image.new("L", (1, H))
        fade.putdata([int(255 * clamp((y - top_edge) / 24)) for y in range(H)])
        layer.putalpha(ImageChops.multiply(layer.getchannel("A"), fade.resize((W, H))))
    canvas.alpha_composite(layer)


def text(canvas, xy, value, fnt, fill, alpha=1.0, spacing=0):
    if alpha <= 0:
        return
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    widths = [fnt.getlength(c) + spacing for c in value] if spacing else None
    total = sum(widths) - spacing if spacing else fnt.getlength(value)
    x, y = xy[0] - total / 2, xy[1]
    if spacing:
        for c, w in zip(value, widths):
            d.text((x, y), c, font=fnt, fill=fill + (int(255 * alpha),), anchor="lm")
            x += w
    else:
        d.text((x, y), value, font=fnt, fill=fill + (int(255 * alpha),), anchor="lm")
    canvas.alpha_composite(layer)


def heading(canvas, kicker, title, t):
    a = ease(t / 0.45)
    rise = (1 - a) * 18
    text(canvas, (W / 2, 52 + rise), kicker, font(17, "SemiBold"), ACCENT, a, spacing=4)
    text(canvas, (W / 2, 98 + rise), title, font(42, "Bold"), TEXT, a)


@lru_cache(maxsize=None)
def icon(size):
    svg = REPO / "design/obsync-icon.svg"
    out = REPO / "build/media" / f"icon-{size}.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        subprocess.run(["rsvg-convert", "-w", str(size), "-h", str(size), "-o", str(out), str(svg)],
                       check=True)
    except FileNotFoundError:
        subprocess.run(["magick", "-background", "none", "-density", "600", str(svg),
                        "-resize", f"{size}x{size}", str(out)], check=True)
    return Image.open(out).convert("RGBA")


# ------------------------------------------------------- crops of the shots
def app_shot(lang, name):
    img = Image.open(SHOTS / lang / "app" / f"{name}.png").convert("RGBA")
    return img.crop(img.getchannel("A").point(lambda a: 255 if a > 250 else 0).getbbox())


def dialog_shot(lang, name):
    """Only the dialog, cut out of a window screenshot (lighter than the dim around it)."""
    img = app_shot(lang, name)
    base = img.getpixel((30, 100))[:3]
    diff = Image.new("L", img.size, 0)
    px, out = img.load(), diff.load()
    for y in range(8, img.height - 8):
        for x in range(8, img.width - 8):
            if sum(abs(px[x, y][i] - base[i]) for i in range(3)) > 14:
                out[x, y] = 255
    return rounded(img.crop(diff.getbbox()), 18)


def menu_shot(lang, name):
    img = Image.open(SHOTS / lang / "ext" / f"{name}.png").convert("RGBA")
    ref = img.getpixel((932, 120))[:3]  # menu background, inside its left edge
    bottom = 120
    while bottom < img.height - 1 and sum(
            abs(img.getpixel((932, bottom + 1))[i] - ref[i]) for i in range(3)) < 12:
        bottom += 1
    return rounded(img.crop((925, 39, 1274, bottom + 2)), 18)


def terminal_lines():
    return [
        ("$", "git clone https://github.com/pepicont/Obsync-GUI.git"),
        ("$", "cd Obsync-GUI"),
        ("$", "./install.sh"),
        ("", "Checking dependencies…"),
        ("ok", "Dependencies ready"),
        ("", "Installing…"),
        ("ok", "Command obsync and the app"),
        ("ok", "Translations"),
        ("ok", "App launcher and icon"),
        ("ok", "Sync service and timer"),
        ("ok", "GNOME extension"),
        ("", ""),
        ("", "Obsync-GUI is installed."),
    ]


def terminal(t):
    """The terminal window at second t of its scene; returns (image, caret position)."""
    img = Image.new("RGBA", (900, 500), CARD + (255,))
    d = ImageDraw.Draw(img)
    # header bar as in Ptyxis, Fedora's terminal: new tab, title, menu and close
    d.rectangle((0, 0, 900, 48), fill=(36, 31, 46))
    d.line((17, 24, 29, 24), fill=TEXT, width=2)
    d.line((23, 18, 23, 30), fill=TEXT, width=2)
    d.line(((38, 22), (42, 26), (46, 22)), fill=MUTED, width=2, joint="curve")
    d.text((450, 24), "user@fedora:~", font=font(15, "Bold"), fill=TEXT, anchor="mm")
    for y in (18, 24, 30):
        d.line((832, y, 846, y), fill=TEXT, width=2)
    d.ellipse((862, 12, 886, 36), fill=(58, 52, 72))
    d.line((870, 20, 878, 28), fill=TEXT, width=2)
    d.line((878, 20, 870, 28), fill=TEXT, width=2)
    f, y, clock, caret, folder = mono(19), 66, 0.25, (40, 66), "~"
    for kind, line in terminal_lines():
        if t < clock:
            break
        if kind == "$":
            n = int((t - clock) * 46)
            shown = line[:n]
            prompt = f"[user@fedora {folder}]$ "
            x = 26 + f.getlength(prompt)
            d.text((26, y), prompt, font=f, fill=GREEN)
            d.text((x, y), shown, font=f, fill=TEXT)
            caret = (x + f.getlength(shown), y)
            if n <= len(line) + 10:
                d.rectangle((caret[0] + 2, y + 1, caret[0] + 11, y + 22), fill=LILAC)
            clock += len(line) / 46 + 0.3
            if line.startswith("cd "):
                folder = line[3:]
        else:
            if kind == "ok":
                d.line(((51, y + 12), (56, y + 18), (66, y + 5)), fill=GREEN, width=3, joint="curve")
                d.text((74, y), line, font=f, fill=TEXT)
            else:
                d.text((26, y), line, font=f, fill=MUTED if line.endswith("…") else TEXT)
            clock += 0.2
        y += 31
    return rounded(img, 16), caret


@lru_cache(maxsize=None)
def system_icon(name, size):
    """A symbolic status icon of GNOME (Adwaita), painted in the text colour."""
    svg = Path("/usr/share/icons/Adwaita/symbolic/status") / f"{name}-symbolic.svg"
    out = REPO / "build/media" / f"{name}-{size}.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["magick", "-background", "none", "-density", "600", str(svg),
                    "-resize", f"{size}x{size}", f"PNG32:{out}"], check=True)
    img = Image.new("RGBA", (size, size), TEXT + (255,))
    img.putalpha(Image.open(out).convert("RGBA").getchannel("A"))
    return img


BAR_ICON_X = 857  # centre of the Obsync-GUI button in the top bar
BAR_RES = 3


@lru_cache(maxsize=None)
def top_bar(lang):
    """Drawn at BAR_RES times its size, so the edges stay smooth when zoomed."""
    r = BAR_RES
    img = Image.new("RGBA", (1000 * r, 56 * r), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    def box(*xy):
        return tuple(v * r for v in xy)

    d.rounded_rectangle((0, 0, img.width - 1, img.height - 1), 28 * r, fill=(0, 0, 0, 255),
                        outline=BORDER, width=r)
    d.rounded_rectangle(box(24, 23, 62, 33), 5 * r, fill=TEXT)
    d.ellipse(box(70, 23, 80, 33), fill=(110, 106, 120))
    d.text(box(500, 28), TXT[lang]["clock"], font=font(18 * r, "SemiBold"), fill=TEXT, anchor="mm")
    d.rounded_rectangle(box(BAR_ICON_X - 29, 8, BAR_ICON_X + 29, 48), 20 * r, fill=(48, 44, 60))
    img.alpha_composite(icon(34 * r), box(BAR_ICON_X - 17, 11))
    d.ellipse(box(BAR_ICON_X + 7, 33, BAR_ICON_X + 21, 47), fill=GREEN, outline=(48, 44, 60),
              width=2 * r)
    for i, name in enumerate(("network-wireless-signal-excellent", "audio-volume-high",
                              "battery-level-80")):
        img.alpha_composite(system_icon(name, 20 * r), box(902 + i * 29, 18))
    # smooth outline of the pill itself
    return rounded(img, 28 * r)


# ------------------------------------------------------------------- scenes
def scene_tag(c, t, lang, _cache):
    kicker, title, sub = TXT[lang]["tag"]
    k = ease((t - 0.2) / 1.6)
    zoom = lerp(1.05, 2.1, k)
    place(c, top_bar(lang), lerp(W / 2, W / 2 + 60, k), 150, zoom / BAR_RES, ease(t / 0.4),
          (lerp(0.5, BAR_ICON_X / 1000, k), 0.5))
    a = ease((t - 1.0) / 0.6)
    place(c, icon(150), W / 2, 330 + (1 - a) * 30, lerp(0.7, 1, a), a)
    text(c, (W / 2, 448), kicker, font(17, "SemiBold"), ACCENT, ease((t - 1.3) / 0.5), spacing=4)
    text(c, (W / 2, 510), title, font(68, "Bold"), TEXT, ease((t - 1.45) / 0.5))
    text(c, (W / 2, 580), sub, font(26), MUTED, ease((t - 1.7) / 0.5))


def scene_install(c, t, lang, _cache):
    heading(c, *TXT[lang]["install"], t)
    img, _ = terminal(t)
    shot, _pad = with_shadow(img)
    out = ease((t - 2.5) / 0.9)          # zoomed on the commands, then the whole window
    zoom = lerp(1.42, 1.04, out)
    focus = (lerp(0.43, 0.5, out), lerp(0.24, 0.5, out))
    place(c, shot, W / 2, lerp(330, 425, out), zoom, ease(t / 0.3), focus, top_edge=132)


def scene_bar(c, t, lang, cache):
    heading(c, *TXT[lang]["bar"], t)
    drop = ease((t - 0.7) / 0.5)
    z = ease((t - 1.5) / 1.2)
    place(c, top_bar(lang), W / 2 - 150, 168, 1.0 / BAR_RES, ease(t / 0.4))
    name = "01-ok" if t < 2.3 else "03-transfiriendo" if t < 3.7 else "01-ok"
    menu = cache(("menu", name), lambda: with_shadow(menu_shot(lang, name))[0])
    edge = 52 / menu.height            # the shadow margin above the menu
    place(c, menu, W / 2 - 150 + BAR_ICON_X - 500, 201 - (1 - drop) * 20, lerp(0.98, 1.04, z), drop, (0.5, edge))


def scene_app(c, t, lang, cache):
    heading(c, *TXT[lang]["app"], t)
    win = cache("win", lambda: with_shadow(app_shot(lang, "03-ok"))[0])
    a = ease(t / 0.5)
    z = ease((t - 1.4) / 1.3)
    scale = lerp(0.72, 1.12, z) * lerp(0.94, 1, a)
    focus = (lerp(0.5, 0.30, z), lerp(0.5, 0.36, z))
    place(c, win, W / 2, lerp(430, 420, z), scale, a, focus, top_edge=132)


def scene_safe(c, t, lang, cache):
    heading(c, *TXT[lang]["safe"], t)
    win = cache("conflict", lambda: with_shadow(app_shot(lang, "02-conflicto"))[0])
    a = ease(t / 0.45)
    z = ease((t - 0.9) / 1.0)
    scale = lerp(0.72, 1.45, z)
    focus = (lerp(0.5, 0.29, z), lerp(0.5, 0.52, z))
    place(c, win, W / 2, 430, scale, a, focus, top_edge=132)


def scene_delete(c, t, lang, cache):
    heading(c, *TXT[lang]["delete"], t)
    dlg = cache("delete", lambda: with_shadow(dialog_shot(lang, "08-borrado"))[0])
    a = ease(t / 0.45)
    place(c, dlg, W / 2, 415, lerp(1.1, 1.3, a), a)


def scene_end(c, t, lang, _cache):
    a = ease(t / 0.6)
    place(c, icon(190), W / 2, 225, lerp(0.75, 1, a), a)
    text(c, (W / 2, 385), "Obsync-GUI", font(72, "Bold"), TEXT, ease((t - 0.25) / 0.5))
    chips, b = ["GNOME", "rclone", "systemd", "GTK4"], ease((t - 0.55) / 0.5)
    widths = [font(20, "Medium").getlength(s) + 36 for s in chips]
    x = W / 2 - (sum(widths) + 12 * (len(chips) - 1)) / 2
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    for s, w in zip(chips, widths):
        d.rounded_rectangle((x, 446, x + w, 490), 12, fill=CARD + (int(255 * b),),
                            outline=BORDER + (int(255 * b),))
        d.text((x + w / 2, 468), s, font=font(20, "Medium"), fill=LILAC + (int(255 * b),), anchor="mm")
        x += w + 12
    c.alpha_composite(layer)
    text(c, (W / 2, 545), TXT[lang]["end"], font(22), MUTED, ease((t - 0.85) / 0.5))
    text(c, (W / 2, 590), "github.com/pepicont/Obsync-GUI", font(22, "SemiBold"), TEXT,
         ease((t - 1.05) / 0.5))


SCENES = [(scene_tag, 3.4), (scene_install, 5.8), (scene_bar, 4.6), (scene_app, 3.8),
          (scene_safe, 3.2), (scene_delete, 2.6), (scene_end, 3.4)]
FADE = 0.3
README_SPEED = 1.4  # the README video plays faster than the full one


def frames(lang, speed=1.0):
    """Every frame of the demo; `speed` advances the clock faster, so none is skipped."""
    for scene, length in SCENES:
        store = {}

        def cache(key, make, store=store):
            if key not in store:
                store[key] = make()
            return store[key]

        for i in range(int(length / speed * FPS)):
            t = i * speed / FPS
            front = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            scene(front, t, lang, cache)
            k = ease((length - t) / FADE)
            if k < 1:
                front.putalpha(front.getchannel("A").point(lambda a: int(a * k)))
            yield Image.alpha_composite(background(), front).convert("RGB")


def ffmpeg(*args):
    return ["ffmpeg", "-y", "-loglevel", "error", *args]


def lossless(lang, path, speed=1.0):
    path.parent.mkdir(parents=True, exist_ok=True)
    ff = subprocess.Popen(
        ffmpeg("-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
               "-c:v", "ffv1", str(path)), stdin=subprocess.PIPE)
    for frame in frames(lang, speed):
        ff.stdin.write(frame.tobytes())
    ff.stdin.close()
    if ff.wait():
        sys.exit("ffmpeg failed")


def video(lang):
    out = REPO / "build/media"
    have = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    x264 = "libx264" in have
    # Fedora's ffmpeg has no x264, only OpenH264, which drags leftovers of the previous
    # scene into dark areas: with it every frame is a keyframe, and the README video
    # needs fewer frames to stay under GitHub's 10 MB
    codec = ["libx264", "-crf", "18"] if x264 else ["libopenh264", "-b:v", "16M", "-g", "1"]
    for name, speed, extra in ((f"demo-{lang}", 1.0, []),
                               (f"readme-{lang}", README_SPEED, [] if x264 else ["-r", "20"])):
        master, mp4 = out / f"{name}.mkv", out / f"{name}.mp4"
        lossless(lang, master, speed)
        subprocess.run(ffmpeg("-i", str(master), "-c:v", *codec, *extra, "-pix_fmt", "yuv420p",
                              "-movflags", "+faststart", str(mp4)), check=True)
        master.unlink()
        print(mp4, f"{mp4.stat().st_size / 1e6:.1f} MB")


# -------------------------------------------------------------- screenshots
STILLS = {
    "main": ("app", "03-ok"), "syncing": ("app", "05-transfiriendo"),
    "repair-needed": ("app", "06-reparar"), "conflict": ("app", "02-conflicto"),
    "wizard": ("app", "20-wizard-remote"), "repair": ("dialog", "09-repair"),
    "first-sync": ("dialog", "21-first-sync-summary"), "mass-delete": ("dialog", "08-borrado"),
    "conflicts": ("dialog", "10-conflicts"), "commands": ("dialog", "09-commands"),
    "preferences": ("dialog", "09-preferences"),
    "menu": ("menu", "01-ok"), "menu-syncing": ("menu", "03-transfiriendo"),
    "menu-repair": ("menu", "07-reparar"),
}


def stills(lang):
    out = REPO / "docs/screenshots" / lang
    out.mkdir(parents=True, exist_ok=True)
    take = {"app": app_shot, "dialog": dialog_shot, "menu": menu_shot}
    for name, (kind, shot) in STILLS.items():
        take[kind](lang, shot).save(out / f"{name}.png", optimize=True)


if __name__ == "__main__":
    for language in ("en", "es"):
        stills(language)
        if "--stills" not in sys.argv:
            video(language)
