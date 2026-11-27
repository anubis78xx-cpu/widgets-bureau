"""Draws the Widgets Bureau logo (one job: the icon files).

    python widgets/app/make_logo.py [variant] [--preview out.png]

Style from the 2026 icon guidance: one bold focal element (the bubble, the
signature widget), two colors, a subtle two-step gradient, soft depth (glow and
shadow), no text, readable at 16 px. Writes widgets/app/centre.ico (16 to 256 px)
and widgets/app/logo.png (512 px). Prints one JSON line.
"""
import json
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

HERE = Path(__file__).resolve().parent
N = 1024  # drawn big, then scaled down for crisp edges

VIOLET = (124, 92, 255)
INDIGO = (67, 56, 202)
NIGHT = (22, 18, 44)
WHITE = (250, 250, 255)


def gradient(size, top, bottom):
    """Vertical two-step gradient."""
    g = Image.new("RGB", (1, 256))
    for y in range(256):
        t = y / 255
        g.putpixel((0, y), tuple(round(a + (b - a) * t) for a, b in zip(top, bottom)))
    return g.resize(size, Image.BICUBIC)


def squircle_mask(pad=40, r=230):
    m = Image.new("L", (N, N), 0)
    ImageDraw.Draw(m).rounded_rectangle((pad, pad, N - pad, N - pad), r, fill=255)
    return m


def soft_shadow(shape_mask, offset=(0, 26), blur=38, alpha=120):
    sh = Image.new("L", (N, N), 0)
    sh.paste(shape_mask, offset)
    sh = sh.filter(ImageFilter.GaussianBlur(blur)).point(lambda v: v * alpha // 255)
    return sh


def pill(draw_size=(640, 230), center=(512, 512)):
    w, h = draw_size
    cx, cy = center
    m = Image.new("L", (N, N), 0)
    ImageDraw.Draw(m).rounded_rectangle((cx - w // 2, cy - h // 2, cx + w // 2, cy + h // 2), h // 2, fill=255)
    return m, (cx - w // 2, cy - h // 2, cx + w // 2, cy + h // 2)


def wave(d, box, color, dot_color):
    x0, y0, x1, y1 = box
    h = y1 - y0
    cy = (y0 + y1) // 2
    r = int(h * 0.27)
    dx = x0 + h // 2
    d.ellipse((dx - r, cy - r, dx + r, cy + r), fill=dot_color)
    bars = (0.30, 0.62, 0.42, 0.78, 0.50, 0.30)
    bw = int(h * 0.11)
    start = dx + r + int(h * 0.35)
    step = int(h * 0.22)
    for i, k in enumerate(bars):
        bx = start + i * step
        bh = int(h * k / 2)
        d.rounded_rectangle((bx, cy - bh, bx + bw, cy + bh), bw // 2, fill=color)


def variant_glow():
    """1. Violet squircle, white glass bubble floating with a glow."""
    base = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    sq = squircle_mask()
    bg = gradient((N, N), VIOLET, INDIGO).convert("RGBA")
    base.paste(bg, (0, 0), sq)
    # light from the top: a soft highlight on the upper half
    hi = Image.new("L", (N, N), 0)
    ImageDraw.Draw(hi).ellipse((-300, -700, N + 300, 380), fill=60)
    hi = ImageChops.multiply(hi.filter(ImageFilter.GaussianBlur(160)), sq)  # no visible edge
    base = Image.composite(Image.new("RGBA", (N, N), WHITE + (255,)), base, hi)
    pm, box = pill()
    glow = pm.filter(ImageFilter.GaussianBlur(70)).point(lambda v: v * 150 // 255)
    base = Image.composite(Image.new("RGBA", (N, N), (190, 170, 255, 255)), base, ImageChops.multiply(glow, sq))
    base = Image.composite(Image.new("RGBA", (N, N), NIGHT + (255,)), base, soft_shadow(pm))
    base.paste(Image.new("RGBA", (N, N), WHITE + (255,)), (0, 0), pm)
    wave(ImageDraw.Draw(base), box, INDIGO, VIOLET)
    return base


def variant_night():
    """2. Night squircle, violet gradient bubble (the bubble as it looks on screen)."""
    base = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    sq = squircle_mask()
    base.paste(gradient((N, N), (34, 28, 66), NIGHT).convert("RGBA"), (0, 0), sq)
    edge = Image.new("L", (N, N), 0)
    ImageDraw.Draw(edge).rounded_rectangle((40, 40, N - 40, N - 40), 230, outline=255, width=14)
    base = Image.composite(Image.new("RGBA", (N, N), VIOLET + (255,)), base, edge.point(lambda v: v * 110 // 255))
    pm, box = pill()
    glow = pm.filter(ImageFilter.GaussianBlur(80)).point(lambda v: v * 200 // 255)
    base = Image.composite(Image.new("RGBA", (N, N), VIOLET + (255,)), base, ImageChops.multiply(glow, sq))
    base.paste(gradient((N, N), (150, 120, 255), INDIGO).convert("RGBA"), (0, 0), pm)
    wave(ImageDraw.Draw(base), box, WHITE, WHITE)
    return base


def variant_stack():
    """3. Violet squircle, the bubble above two widget cards (the whole app, in small)."""
    base = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    sq = squircle_mask()
    base.paste(gradient((N, N), VIOLET, INDIGO).convert("RGBA"), (0, 0), sq)
    pm, box = pill((560, 190), (512, 330))
    cards = Image.new("L", (N, N), 0)
    cd = ImageDraw.Draw(cards)
    cd.rounded_rectangle((232, 480, 492, 790), 60, fill=255)
    cd.rounded_rectangle((532, 480, 792, 790), 60, fill=255)
    both = ImageChops.lighter(pm, cards)
    base = Image.composite(Image.new("RGBA", (N, N), NIGHT + (255,)), base, soft_shadow(both, blur=30, alpha=110))
    base.paste(Image.new("RGBA", (N, N), WHITE + (255,)), (0, 0), pm)
    base.paste(Image.new("RGBA", (N, N), (236, 232, 255, 255)), (0, 0), cards)
    d = ImageDraw.Draw(base)
    wave(d, box, INDIGO, VIOLET)
    for x0 in (232, 532):
        for i, k in enumerate((0.75, 0.45, 0.6)):
            y = 560 + i * 70
            d.rounded_rectangle((x0 + 40, y, x0 + 220, y + 26), 13, fill=(214, 206, 250))
            d.rounded_rectangle((x0 + 40, y, x0 + 40 + int(180 * k), y + 26), 13, fill=VIOLET)
    return base


VARIANTS = {"1": variant_glow, "2": variant_night, "3": variant_stack}


def save(img):
    ico = HERE / "centre.ico"
    img.resize((256, 256), Image.LANCZOS).save(ico, sizes=[(16, 16), (24, 24), (32, 32), (48, 48),
                                                          (64, 64), (128, 128), (256, 256)])
    img.resize((512, 512), Image.LANCZOS).save(HERE / "logo.png")
    return ico


def preview(out):
    """Every variant at 256, 64, 32 and 16 px, on dark and light backgrounds."""
    sheet = Image.new("RGB", (3 * 420, 2 * 330), (30, 31, 36))
    d = ImageDraw.Draw(sheet)
    d.rectangle((0, 330, sheet.width, sheet.height), fill=(238, 238, 242))
    for i, key in enumerate(VARIANTS):
        img = VARIANTS[key]()
        for row in (0, 1):
            ox, oy = i * 420 + 20, row * 330 + 20
            sheet.paste(img.resize((256, 256), Image.LANCZOS), (ox, oy), img.resize((256, 256), Image.LANCZOS))
            x = ox + 270
            for s in (64, 32, 16):
                small = img.resize((s, s), Image.LANCZOS)
                sheet.paste(small, (x, oy + 20), small)
                oy += s + 16
            d.text((i * 420 + 20, row * 330 + 290), f"Variante {key}", fill=(140, 140, 150))
    sheet.save(out)


if __name__ == "__main__":
    args = sys.argv[1:]
    if "--preview" in args:
        out = args[args.index("--preview") + 1]
        preview(out)
        print(json.dumps({"success": True, "preview": out}))
    else:
        key = args[0] if args else "1"
        ico = save(VARIANTS[key]())
        print(json.dumps({"success": True, "variant": key, "ico": str(ico)}))
