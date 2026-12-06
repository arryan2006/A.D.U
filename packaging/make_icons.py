"""Draw ADU's app icon and write every size the desktop and mobile apps need.

    .venv/bin/python packaging/make_icons.py

Writes assets/icon.png (1024px master), assets/ADU.icns (macOS), assets/ADU.ico (Windows)
and assets/icon-192.png (phone home-screen icon served by the web app).
Needs Pillow (pip install pillow).
"""
import os
import shutil
import subprocess
import sys

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(ROOT, "assets")
A, B = (91, 141, 239), (124, 108, 242)          # --accent, --accent-2 in the chat UI


def _font(size):
    for path, index in (("/System/Library/Fonts/HelveticaNeue.ttc", 1),    # Helvetica Neue Bold
                        ("/System/Library/Fonts/Helvetica.ttc", 1),
                        ("C:/Windows/Fonts/segoeuib.ttf", 0)):
        try:
            return ImageFont.truetype(path, size, index=index)
        except (OSError, ValueError):
            continue
    return ImageFont.load_default()


def draw(size=1024, rounded=True, pad=0.0):
    """Gradient tile with 'AD'. rounded=False gives a full-bleed square (iOS masks it itself)."""
    s = size * 4                                   # draw large, downsample for smooth edges
    grad = Image.new("RGB", (s, s))
    px = grad.load()
    for y in range(s):
        for x in range(s):
            t = (x + y) / (2 * s - 2)
            px[x, y] = tuple(round(A[i] + (B[i] - A[i]) * t) for i in range(3))
    inset = round(s * pad)
    tile = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    mask = Image.new("L", (s, s), 0)
    box = (inset, inset, s - inset, s - inset)
    if rounded:
        ImageDraw.Draw(mask).rounded_rectangle(box, radius=round((s - 2 * inset) * 0.225), fill=255)
    else:
        ImageDraw.Draw(mask).rectangle(box, fill=255)
    tile.paste(grad, (0, 0), mask)

    d = ImageDraw.Draw(tile)
    font = _font(round((s - 2 * inset) * 0.40))
    l, t, r, b = d.textbbox((0, 0), "AD", font=font)
    d.text(((s - (r - l)) / 2 - l, (s - (b - t)) / 2 - t), "AD", font=font, fill=(255, 255, 255))
    return tile.resize((size, size), Image.LANCZOS)


def main():
    os.makedirs(ASSETS, exist_ok=True)
    # macOS icons sit inside a transparent margin (~10%) like every other Dock icon.
    mac = draw(1024, rounded=True, pad=0.098)
    mac.save(os.path.join(ASSETS, "icon-mac.png"))
    # Phones apply their own mask, so the master is a full-bleed square.
    full = draw(1024, rounded=False)
    full.convert("RGB").save(os.path.join(ASSETS, "icon.png"))
    draw(192, rounded=False).convert("RGB").save(os.path.join(ASSETS, "icon-192.png"), optimize=True)
    # Windows .exe icon (all the sizes Explorer and the taskbar use).
    mac.save(os.path.join(ASSETS, "ADU.ico"), sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])

    if sys.platform == "darwin" and shutil.which("iconutil"):
        iconset = os.path.join(ASSETS, "ADU.iconset")
        os.makedirs(iconset, exist_ok=True)
        for pt in (16, 32, 128, 256, 512):
            for scale in (1, 2):
                name = f"icon_{pt}x{pt}{'@2x' if scale == 2 else ''}.png"
                mac.resize((pt * scale, pt * scale), Image.LANCZOS).save(os.path.join(iconset, name))
        subprocess.run(["iconutil", "-c", "icns", iconset, "-o", os.path.join(ASSETS, "ADU.icns")], check=True)
        shutil.rmtree(iconset)
    print("Icons written to", ASSETS)


if __name__ == "__main__":
    main()
