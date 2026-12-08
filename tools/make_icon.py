"""Draw the app icon (same design as frontend/logo.svg) and save assets/icon.ico + a PNG preview.

Run:  .venv\\Scripts\\python tools\\make_icon.py
"""
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
S = 1024  # draw big, then downscale for smooth edges
k = S / 64  # logo.svg uses a 64x64 grid


def P(*xy):
    return [v * k for v in xy]


def bubble(draw, box, tail, fill):
    draw.rounded_rectangle(P(*box), radius=6 * k, fill=fill)
    draw.polygon([tuple(P(x, y)) for x, y in tail], fill=fill)


def make() -> Image.Image:
    # Diagonal gradient background, rounded square.
    grad = Image.new("RGBA", (S, S))
    a, b = (0x5B, 0x5B, 0xF0), (0xA0, 0x46, 0xF0)
    px = grad.load()
    for y in range(S):
        for x in range(S):
            t = (x + y) / (2 * (S - 1))
            px[x, y] = tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3)) + (255,)
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, S - 1, S - 1], radius=16 * k, fill=255)
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    img.paste(grad, (0, 0), mask)

    # Back bubble (translucent white).
    layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    bubble(ImageDraw.Draw(layer), (24, 11, 57, 34), [(43, 33), (50, 33), (50, 40)], (255, 255, 255, 97))
    img = Image.alpha_composite(img, layer)

    # Front bubble (white) + voice wave.
    d = ImageDraw.Draw(img)
    bubble(d, (7, 22, 42, 47), [(14, 46), (22, 46), (14, 54)], (255, 255, 255, 255))
    w = 3.2 * k
    for x, y1, y2 in [(15, 32.5, 36.5), (20.5, 29, 40), (26, 31, 38), (31.5, 27.5, 41.5), (37, 32, 37)]:
        d.line(P(x, y1, x, y2), fill=(0x5B, 0x5B, 0xF0, 255), width=round(w))
        for yy in (y1, y2):  # round caps
            cx, cy = x * k, yy * k
            d.ellipse([cx - w / 2, cy - w / 2, cx + w / 2, cy + w / 2], fill=(0x5B, 0x5B, 0xF0, 255))
    return img


if __name__ == "__main__":
    out = ROOT / "assets"
    out.mkdir(exist_ok=True)
    img = make()
    img.resize((256, 256), Image.LANCZOS).save(out / "icon.png")
    img.resize((256, 256), Image.LANCZOS).save(
        out / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    )
    print("wrote", out / "icon.ico")
