"""Render the PWA icons (PNG) from the same shapes as static/icons/icon.svg.

Run once:  venv\\Scripts\\python.exe tools/make_icons.py
"""
import os

from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "static", "icons")
INK = (13, 15, 15)
PAPER = (244, 245, 244)


def draw_icon(size, maskable=False):
    scale = size / 512
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    def box(x, y, w, h):
        return [round(x * scale), round(y * scale), round((x + w) * scale), round((y + h) * scale)]

    radius = round((size if maskable else 112 * scale))
    draw.rounded_rectangle([0, 0, size - 1, size - 1], radius=radius, fill=INK)
    pad = 0.18 if maskable else 0.0  # maskable icons need their art inside the safe zone
    art = 1 - pad * 2
    off = size * pad

    def art_box(x, y, w, h):
        return [round(off + x * scale * art), round(off + y * scale * art),
                round(off + (x + w) * scale * art), round(off + (y + h) * scale * art)]

    width = max(2, round(18 * scale * art))
    draw.rounded_rectangle(art_box(96, 150, 320, 212), radius=round(26 * scale * art),
                           outline=PAPER, width=width)
    draw.rounded_rectangle(art_box(140, 252, 92, 70), radius=round(12 * scale * art), fill=PAPER)
    line_width = max(2, round(16 * scale * art))
    for x1, y1, x2 in ((252, 236, 372), (252, 272, 348), (252, 308, 320)):
        draw.line([round(off + x1 * scale * art), round(off + y1 * scale * art),
                   round(off + x2 * scale * art), round(off + y1 * scale * art)],
                  fill=PAPER, width=line_width)
    return image


def main():
    os.makedirs(OUT, exist_ok=True)
    for size in (192, 512):
        draw_icon(size).save(os.path.join(OUT, f"icon-{size}.png"))
        print("wrote icon-%d.png" % size)
    draw_icon(512, maskable=True).save(os.path.join(OUT, "icon-maskable-512.png"))
    print("wrote icon-maskable-512.png")
    draw_icon(180).save(os.path.join(OUT, "apple-touch-icon.png"))
    print("wrote apple-touch-icon.png")


if __name__ == "__main__":
    main()
