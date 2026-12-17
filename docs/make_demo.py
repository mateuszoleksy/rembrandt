"""Render docs/demo.jpg, the README's showcase of every style.

Usage: uv run python docs/make_demo.py <photo> [docs/demo.jpg]
"""

import sys
import time

from PIL import Image, ImageDraw

from rembrandt.render import STYLES, _font, make_output

src = sys.argv[1]
out = sys.argv[2] if len(sys.argv) > 2 else "docs/demo.jpg"
original = Image.open(src).convert("RGB")
w, h = original.size
# Close in on the apples, keeping 16:9
cw = int(w * 0.6)
ch = cw * 9 // 16
left, top = int(w * 0.2), min(h - ch, int(h * 0.3))
original = original.crop((left, top, left + cw, top + ch))
original.thumbnail((2400, 2400))  # plenty for 800 px tiles
W, H, GAP = 800, 450, 12
settings = {
    "ascii": dict(tile=14, boost=20),
    "braille": dict(tile=9, boost=0),
    "mosaic": dict(tile=12, gap=2, shape="rounded", grout="#0b0e14", boost=0),
    "adaptive": dict(tile=6, gap=1, detail=60, grout="#0b0e14", boost=0),
    "halftone": dict(tile=9, grout="#0b0e14", boost=0),
    "glass": dict(tile=20, gap=2, boost=0),
}
cols, rows = 3, 2
sheet = Image.new("RGB", (cols * W + (cols + 1) * GAP, rows * H + (rows + 1) * GAP), (11, 14, 20))
font = _font(18)
for i, (style, kw) in enumerate(settings.items()):
    t = time.time()
    tile = make_output(original, size=(W, H), style=style, **kw)
    x, y = GAP + (i % cols) * (W + GAP), GAP + (i // cols) * (H + GAP)
    sheet.paste(tile, (x, y))
    label = f" {STYLES[style]} "
    draw = ImageDraw.Draw(sheet)
    lw = int(font.getlength(label)) + 8
    draw.rectangle((x, y + H - 30, x + lw, y + H), fill=(11, 14, 20))
    draw.text((x + 4, y + H - 26), label, font=font, fill=(255, 153, 0))
    print(style, f"{time.time() - t:.2f}s")
sheet.save(out, quality=90, optimize=True)
print(sheet.size)
