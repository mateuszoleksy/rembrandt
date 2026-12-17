import math
import os
import re
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
from PIL import Image, ImageColor, ImageDraw, ImageFont, ImageStat

CHARS = ".:-=+*#%@▓█"

# Tried in order; falls back to Pillow's bundled font if none is installed
MONOSPACE_FONTS = ["Menlo.ttc", "DejaVuSansMono.ttf", "consola.ttf", "LiberationMono-Regular.ttf"]
FONT_SIZE = 14

# Terminal cells are roughly twice as tall as they are wide
TERMINAL_CHAR_ASPECT = 0.5


def _true_color(r, g, b, lum, boost):
    return (min(255, int(r * 1.4) + boost), min(255, int(g * 1.4) + boost), min(255, int(b * 1.4) + boost))


def _green(r, g, b, lum, boost):
    return (0, min(255, lum + boost), 0)


def _amber(r, g, b, lum, boost):
    v = min(255, lum + boost)
    return (v, int(v * 0.65), 0)


def _bw(r, g, b, lum, boost):
    v = min(255, lum + boost)
    return (v, v, v)


# key -> (label, colorizer)
MODES = {
    "color": ("Vivid Color", _true_color),
    "green": ("CRT Green", _green),
    "amber": ("Amber Terminal", _amber),
    "bw": ("Monochrome B&W", _bw),
}


STYLES = {
    "ascii": "ASCII Art",
    "braille": "Braille",
    "mosaic": "Mosaic",
    "adaptive": "Adaptive Mosaic",
    "halftone": "Halftone",
    "glass": "Stained Glass",
}
# What one grid cell is called in each style
UNITS = {"ascii": "chars", "braille": "chars", "mosaic": "tiles", "adaptive": "tiles", "halftone": "dots", "glass": "panes"}
TEXT_STYLES = ("ascii", "braille")

# Starting values for each style's settings. "tile" is the cell size in px: the font
# size for text styles, else the tile size, dot spacing or pane size.
STYLE_DEFAULTS = {
    "ascii": {"width": 160, "tile": 14},
    "braille": {"width": 160, "tile": 14},
    "mosaic": {"width": 80, "tile": 16, "gap": 2, "shape": "square", "grout": "black"},
    "adaptive": {"width": 128, "tile": 8, "gap": 1, "shape": "square", "grout": "black", "detail": 50},
    "halftone": {"width": 120, "tile": 12, "grout": "white"},
    "glass": {"width": 50, "tile": 32, "gap": 3, "grout": "black"},
}
COMMON_DEFAULTS = {"width": 160, "tile": 16, "gap": 2, "shape": "square", "grout": "black", "detail": 50}


def default_output_path(input_path, style):
    """photos/cat.jpg + glass -> photos/cat_glass.png, or cat_glass_2.png, _3, … if that
    exists already, so each style and each new render gets its own file."""
    root, _ = os.path.splitext(os.path.expanduser(os.fspath(input_path)))
    path, n = f"{root}_{style}.png", 1
    while os.path.exists(path):
        n += 1
        path = f"{root}_{style}_{n}.png"
    return path


def style_defaults(style):
    """Every setting's starting value for `style`."""
    return {**COMMON_DEFAULTS, **STYLE_DEFAULTS[style]}
SHAPES = {"square": "Square", "rounded": "Rounded", "circle": "Circle"}


@dataclass
class AsciiArt:
    """Grid of characters with one RGB color per character."""

    chars: list[str]
    colors: list[list[tuple[int, int, int]]]

    @property
    def width(self):
        return len(self.chars[0]) if self.chars else 0

    @property
    def height(self):
        return len(self.chars)


def parse_size(text):
    """Parse '1200x1900' (also 'X', '×' or spaces around it) into (1200, 1900)."""
    match = re.fullmatch(r"\s*(\d+)\s*[xX×]\s*(\d+)\s*", text)
    if not match or 0 in (w := int(match[1]), h := int(match[2])):
        raise ValueError(f"invalid size '{text}', expected e.g. 1200x1900")
    return w, h


def parse_color(text):
    """Parse a color name or hex code ('black', '#202020') into an RGB tuple."""
    try:
        return ImageColor.getrgb(text.strip())[:3]
    except ValueError:
        raise ValueError(f"invalid color '{text}', expected e.g. black or #202020") from None


def _color_grid(image, width, height, mode, boost, resample=Image.Resampling.BICUBIC):
    """Resize image to width x height and colorize it: rows of luminances and rows of colors."""
    data = iter(image.convert("RGB").resize((width, height), resample).tobytes())
    pixels = list(zip(data, data, data))
    colorize = MODES[mode][1]
    lums, colors = [], []
    for y in range(height):
        row_lums, row_colors = [], []
        for r, g, b in pixels[y * width:(y + 1) * width]:
            lum = int(0.299 * r + 0.587 * g + 0.114 * b)
            row_lums.append(lum)
            row_colors.append(colorize(r, g, b, lum, boost))
        lums.append(row_lums)
        colors.append(row_colors)
    return lums, colors


def to_ascii(image, width=160, mode="color", boost=35, char_aspect=TERMINAL_CHAR_ASPECT, height=None):
    """Convert a PIL image to an AsciiArt grid.

    char_aspect is the width/height ratio of one character cell, used to keep
    the picture's proportions. Passing height overrides that and stretches the
    image to exactly width x height characters.
    """
    if height is None:
        w, h = image.size
        height = max(1, int(width * (h / w) * char_aspect))
    lums, colors = _color_grid(image, width, height, mode, boost)
    last = len(CHARS) - 1
    chars = ["".join(CHARS[lum * last // 255] for lum in row) for row in lums]
    return AsciiArt(chars, colors)


# --- braille ---

# Dot bit for each (row, column) of a braille character's 2x4 grid, added to U+2800
BRAILLE_BITS = ((0x01, 0x08), (0x02, 0x10), (0x04, 0x20), (0x40, 0x80))


def to_braille(image, width=160, mode="color", boost=35, char_aspect=TERMINAL_CHAR_ASPECT, height=None):
    """Like to_ascii, but each character is a 2x4 grid of dots (Floyd-Steinberg dithered),
    so the art has 8x as many "pixels". A dot is lit where the image is bright."""
    if height is None:
        w, h = image.size
        height = max(1, int(width * (h / w) * char_aspect))
    dots = image.convert("L").resize((width * 2, height * 4), Image.Resampling.BOX)
    dots = dots.point(lambda v: min(255, v + boost)).convert("1")
    px = dots.load()
    chars = []
    for y in range(height):
        row = []
        for x in range(width):
            code = 0
            for dy, bits in enumerate(BRAILLE_BITS):
                for dx, bit in enumerate(bits):
                    if px[x * 2 + dx, y * 4 + dy]:
                        code |= bit
            row.append(chr(0x2800 + code))
        chars.append("".join(row))
    colors = _color_grid(image, width, height, mode, boost, Image.Resampling.BOX)[1]
    return AsciiArt(chars, colors)


@lru_cache(maxsize=4)
def _braille_masks(font_size=FONT_SIZE):
    """Masks for all 256 braille characters, drawn as dots so no braille font is needed."""
    cell_w, cell_h, _ = _glyphs(font_size)
    ss = 4
    radius = min(cell_w / 2, cell_h / 4) * 0.42 * ss
    masks = {}
    for code in range(256):
        mask = Image.new("L", (cell_w * ss, cell_h * ss), 0)
        draw = ImageDraw.Draw(mask)
        for dy, bits in enumerate(BRAILLE_BITS):
            for dx, bit in enumerate(bits):
                if code & bit:
                    cx, cy = (dx + 0.5) * cell_w / 2 * ss, (dy + 0.5) * cell_h / 4 * ss
                    draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=255)
        masks[chr(0x2800 + code)] = mask.resize((cell_w, cell_h), Image.Resampling.LANCZOS)
    return masks


# --- mosaic ---


def mosaic_grid_size(image_size, width, tile, target=None):
    """Tiles across and down: `width` tiles across keeping the image's proportions,
    or as many tile-sized squares as fit `target` (w, h) pixels."""
    if target:
        return max(1, round(target[0] / tile)), max(1, round(target[1] / tile))
    w, h = image_size
    return width, max(1, round(width * h / w))


def mosaic_grid(image, cols, rows, mode="color", boost=35):
    """Average color of each tile, as rows of RGB tuples."""
    return _color_grid(image, cols, rows, mode, boost, Image.Resampling.BOX)[1]


def _check_tiles(tile, gap, shape):
    if tile < 1:
        raise ValueError("tile size must be at least 1 px")
    if not 0 <= gap < tile:
        raise ValueError(f"gap must be between 0 and {tile - 1} px (smaller than the tile)")
    if shape not in SHAPES:
        raise ValueError(f"unknown tile shape '{shape}'")


def _tile_mask(tile, gap, shape):
    """Mask for one tile: 255 where the grout shows through, 0 where the tile is."""
    ss = 1 if shape == "square" else 4  # supersample curved shapes for smooth edges
    size = tile * ss
    mask = Image.new("L", (size, size), 255)
    lo, hi = (gap // 2) * ss, size - (gap - gap // 2) * ss - 1
    box = (lo, lo, hi, hi)
    draw = ImageDraw.Draw(mask)
    if shape == "square":
        draw.rectangle(box, fill=0)
    elif shape == "rounded":
        draw.rounded_rectangle(box, radius=(hi - lo) // 4, fill=0)
    else:
        draw.ellipse(box, fill=0)
    return mask if ss == 1 else mask.resize((tile, tile), Image.Resampling.LANCZOS)


def mosaic_to_image(colors, tile=16, gap=2, shape="square", grout=(0, 0, 0)):
    """Draw a grid of tile colors as tile x tile px squares separated by `gap` px of grout."""
    _check_tiles(tile, gap, shape)
    rows, cols = len(colors), len(colors[0])
    grid = Image.new("RGB", (cols, rows))
    grid.putdata([c for row in colors for c in row])
    result = grid.resize((cols * tile, rows * tile), Image.Resampling.NEAREST)
    if gap or shape != "square":
        # Tile one mask across a strip, then the strip down the image: cols + rows pastes instead of cols * rows
        tile_mask = _tile_mask(tile, gap, shape)
        strip = Image.new("L", (result.width, tile))
        for x in range(cols):
            strip.paste(tile_mask, (x * tile, 0))
        mask = Image.new("L", result.size)
        for y in range(rows):
            mask.paste(strip, (0, y * tile))
        result = Image.composite(Image.new("RGB", result.size, grout), result, mask)
    return result


def make_mosaic(image, width=160, mode="color", boost=35, tile=16, gap=2, shape="square", grout=(0, 0, 0), target=None):
    _check_tiles(tile, gap, shape)
    cols, rows = mosaic_grid_size(image.size, width, tile, target)
    return mosaic_to_image(mosaic_grid(image, cols, rows, mode, boost), tile, gap, shape, grout)


def _colorize(color, mode, boost):
    r, g, b = (int(c) for c in color[:3])
    return MODES[mode][1](r, g, b, int(0.299 * r + 0.587 * g + 0.114 * b), boost)


# --- adaptive mosaic (quadtree) ---

ADAPTIVE_MAX_BLOCK = 16  # largest tile, in smallest tiles


def make_adaptive(image, width=160, mode="color", boost=35, tile=16, gap=2, shape="square", grout=(0, 0, 0), detail=50, target=None):
    """Mosaic whose tiles shrink where the image has detail: each block is split in four
    while its colors vary more than `detail` (0-100) allows, down to `tile` px."""
    _check_tiles(tile, gap, shape)
    if not 0 <= detail <= 100:
        raise ValueError("detail must be between 0 and 100")
    cols, rows = mosaic_grid_size(image.size, width, tile, target)
    grid = image.resize((cols, rows), Image.Resampling.BOX)  # smallest-tile averages
    threshold = (100 - detail) * 0.6  # max color standard deviation of a block
    start = 1
    while start * 2 <= min(ADAPTIVE_MAX_BLOCK, max(cols, rows) // 2):
        start *= 2

    leaves = []
    stack = [(x, y, start) for y in range(0, rows, start) for x in range(0, cols, start)]
    while stack:
        x, y, s = stack.pop()
        box = (x, y, min(x + s, cols), min(y + s, rows))
        stat = ImageStat.Stat(grid.crop(box))
        if s > 1 and max(stat.stddev) > threshold:
            h = s // 2
            stack.extend((cx, cy, h) for cy in (y, y + h) for cx in (x, x + h) if cx < cols and cy < rows)
        else:
            leaves.append((box, stat.mean))

    ss = 1 if shape == "square" else 2  # supersample curved shapes for smooth edges
    canvas = Image.new("RGB", (cols * tile * ss, rows * tile * ss), grout)
    draw = ImageDraw.Draw(canvas)
    lo, hi = (gap // 2) * ss, (gap - gap // 2) * ss
    for (x0, y0, x1, y1), mean in leaves:
        rect = (x0 * tile * ss + lo, y0 * tile * ss + lo, x1 * tile * ss - hi - 1, y1 * tile * ss - hi - 1)
        color = _colorize(mean, mode, boost)
        if shape == "square":
            draw.rectangle(rect, fill=color)
        elif shape == "rounded":
            draw.rounded_rectangle(rect, radius=min(rect[2] - rect[0], rect[3] - rect[1]) // 4, fill=color)
        else:
            draw.ellipse(rect, fill=color)
    return canvas if ss == 1 else canvas.resize((cols * tile, rows * tile), Image.Resampling.LANCZOS)


# --- halftone ---

HALFTONE_LEVELS = 32
HALFTONE_MAX_RADIUS = 0.62  # of the dot spacing: full-size dots just touch on the staggered grid


@lru_cache(maxsize=8)
def _dot_masks(spacing):
    """Antialiased dot masks for each coverage level, all the same (square) size."""
    ss = 4
    size = math.ceil(2 * HALFTONE_MAX_RADIUS * spacing) + 2
    masks = []
    for level in range(HALFTONE_LEVELS + 1):
        mask = Image.new("L", (size * ss, size * ss), 0)
        r = HALFTONE_MAX_RADIUS * spacing * math.sqrt(level / HALFTONE_LEVELS) * ss
        c = size * ss / 2
        ImageDraw.Draw(mask).ellipse((c - r, c - r, c + r, c + r), fill=255)
        masks.append(mask.resize((size, size), Image.Resampling.LANCZOS))
    return size, masks


def make_halftone(image, width=160, mode="color", boost=35, tile=16, paper=(0, 0, 0), target=None):
    """Print-style halftone: dots on a staggered grid `tile` px apart, sized by brightness
    (bright = big dots on dark paper; on light paper dark areas get the big dots)."""
    if tile < 2:
        raise ValueError("dot spacing must be at least 2 px")
    cols, rows = mosaic_grid_size(image.size, width, tile, target)
    # Sample at half-dot columns so the shifted (odd) rows can average their own pair
    half = _color_grid(image, cols * 2, rows, mode, boost, Image.Resampling.BOX)[1]
    light_paper = 0.299 * paper[0] + 0.587 * paper[1] + 0.114 * paper[2] > 127
    size, masks = _dot_masks(tile)
    canvas = Image.new("RGB", (cols * tile, rows * tile), paper)
    for y in range(rows):
        odd = y % 2
        for x in range(-odd, cols):
            a, b = half[y][max(0, 2 * x + odd)], half[y][min(2 * cols - 1, 2 * x + odd + 1)]
            color = tuple((p + q) // 2 for p, q in zip(a, b))
            lum = (0.299 * color[0] + 0.587 * color[1] + 0.114 * color[2]) / 255
            level = round((1 - lum if light_paper else lum) * HALFTONE_LEVELS)
            if level:
                cx, cy = x * tile + tile / 2 + odd * tile / 2, y * tile + tile / 2
                left, top = round(cx - size / 2), round(cy - size / 2)
                canvas.paste(color, (left, top, left + size, top + size), masks[level])
    return canvas


# --- stained glass ---

GLASS_ROWS_PER_CHUNK = 128  # bounds memory: the Voronoi search works on this many pixel rows at a time


def make_glass(image, width=160, mode="color", boost=35, tile=16, lead=2, lead_color=(0, 0, 0), target=None, seed=1):
    """Stained glass: irregular panes (a Voronoi diagram of one jittered seed per `tile` px
    cell) in the average color of the image under them, joined by `lead` px wide lines."""
    if tile < 2:
        raise ValueError("pane size must be at least 2 px")
    if not 0 <= lead < tile:
        raise ValueError(f"lead width must be between 0 and {tile - 1} px (smaller than the pane)")
    cols, rows = mosaic_grid_size(image.size, width, tile, target)
    w, h = cols * tile, rows * tile
    # One seed per cell, plus a ring of cells around the picture so edge panes are closed
    rng = np.random.default_rng(seed)
    pad_cols, pad_rows = cols + 2, rows + 2
    seed_x = (np.arange(-1, cols + 1)[None, :] + rng.uniform(0.15, 0.85, (pad_rows, pad_cols))) * tile
    seed_y = (np.arange(-1, rows + 1)[:, None] + rng.uniform(0.15, 0.85, (pad_rows, pad_cols))) * tile

    xs = np.arange(w, dtype=np.float32) + 0.5
    gx = (np.arange(w) // tile)[None, :] + 1
    labels = np.empty((h, w), dtype=np.int32)
    edge = np.empty((h, w), dtype=np.float32)  # distance to the 2nd nearest seed minus the nearest
    for y0 in range(0, h, GLASS_ROWS_PER_CHUNK):
        y1 = min(h, y0 + GLASS_ROWS_PER_CHUNK)
        ys = (np.arange(y0, y1, dtype=np.float32) + 0.5)[:, None]
        gy = (np.arange(y0, y1) // tile)[:, None] + 1
        d1 = np.full((y1 - y0, w), np.inf, dtype=np.float32)
        d2 = d1.copy()
        lab = np.zeros((y1 - y0, w), dtype=np.int32)
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                cy, cx = gy + dy, gx + dx
                d = np.hypot(seed_x[cy, cx] - xs, seed_y[cy, cx] - ys).astype(np.float32)
                closer = d < d1
                d2 = np.where(closer, d1, np.minimum(d2, d))
                lab = np.where(closer, cy * pad_cols + cx, lab)
                d1 = np.where(closer, d, d1)
        labels[y0:y1], edge[y0:y1] = lab, d2 - d1

    # Average color of the image under each pane
    pixels = np.asarray(image.convert("RGB").resize((w, h), Image.Resampling.BILINEAR), dtype=np.float64)
    flat = labels.ravel()
    count = np.maximum(np.bincount(flat, minlength=pad_rows * pad_cols), 1)
    means = np.stack([np.bincount(flat, pixels[..., c].ravel(), pad_rows * pad_cols) / count for c in range(3)], axis=1)
    palette = np.array([_colorize(m, mode, boost) for m in means], dtype=np.float32)

    # Glass glows in the middle of a pane and darkens toward the lead
    shade = 0.8 + 0.3 * np.clip(edge / (tile * 0.6), 0, 1)
    out = palette[labels] * shade[..., None]
    if lead:
        # edge is about twice the distance to the pane border; blend for antialiased lines
        alpha = np.clip(lead - edge + 0.5, 0, 1)[..., None]
        out = out * (1 - alpha) + np.array(lead_color, dtype=np.float32) * alpha
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), "RGB")


FONT_SIZES = range(6, 201)


@lru_cache(maxsize=4)
def _font(size=FONT_SIZE):
    if size not in FONT_SIZES:
        raise ValueError(f"font size must be between {FONT_SIZES.start} and {FONT_SIZES.stop - 1} px")
    for name in MONOSPACE_FONTS:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


@lru_cache(maxsize=4)
def _glyphs(font_size=FONT_SIZE):
    """Pre-rendered glyph masks, so each character is a cheap paste instead of a text draw."""
    font = _font(font_size)
    ascent, descent = font.getmetrics()
    cell_w = int(max(font.getlength(c) for c in CHARS))
    cell_h = ascent + descent
    masks = {}
    for c in CHARS:
        mask = Image.new("L", (cell_w, cell_h), 0)
        offset = (cell_w - font.getlength(c)) / 2
        ImageDraw.Draw(mask).text((offset, 0), c, font=font, fill=255)
        masks[c] = mask
    return cell_w, cell_h, masks


def cell_aspect(font_size=FONT_SIZE):
    cell_w, cell_h, _ = _glyphs(font_size)
    return cell_w / cell_h


def art_to_image(art, masks=None, font_size=FONT_SIZE):
    cell_w, cell_h, glyph_masks = _glyphs(font_size)
    masks = masks or glyph_masks
    result = Image.new("RGB", (art.width * cell_w, art.height * cell_h), (0, 0, 0))
    for y, (row_chars, row_colors) in enumerate(zip(art.chars, art.colors)):
        for x, (char, color) in enumerate(zip(row_chars, row_colors)):
            px, py = x * cell_w, y * cell_h
            result.paste(color, (px, py, px + cell_w, py + cell_h), masks[char])
    return result


def ascii_grid_size(image_size, width, target=None, font_size=FONT_SIZE):
    """Characters across and down in the PNG: `width` chars keeping the image's
    proportions, or the grid that comes closest to `target` (w, h) pixels."""
    cell_w, cell_h, _ = _glyphs(font_size)
    if target:
        return max(1, round(target[0] / cell_w)), max(1, round(target[1] / cell_h))
    w, h = image_size
    return width, max(1, int(width * (h / w) * cell_w / cell_h))


def make_ascii(image, width=160, mode="color", boost=35, font_size=FONT_SIZE, target=None):
    cols, rows = ascii_grid_size(image.size, width, target, font_size)
    return art_to_image(to_ascii(image, cols, mode, boost, height=rows), font_size=font_size)


def make_braille(image, width=160, mode="color", boost=35, font_size=FONT_SIZE, target=None):
    cols, rows = ascii_grid_size(image.size, width, target, font_size)
    art = to_braille(image, cols, mode, boost, height=rows)
    return art_to_image(art, _braille_masks(font_size), font_size)


def ascii_target(size, side_by_side):
    """Pixel size of the art itself when the whole output must be `size`."""
    if not size:
        return None
    return (max(1, size[0] // 2), size[1]) if side_by_side else tuple(size)


def make_output(
    original,
    width=160,
    mode="color",
    boost=35,
    side_by_side=False,
    size=None,
    *,
    style="ascii",
    tile=None,
    gap=None,
    shape=None,
    grout=None,
    detail=None,
):
    """Build the final picture (what render_image saves) from an RGB PIL image.

    tile is the cell size in px: the font size for text styles, else the tile size,
    dot spacing or pane size. grout is the grout (mosaics), paper (halftone) or lead
    (stained glass) color, a tuple or anything parse_color takes; gap is the grout
    or lead width. Options left as None use the style's defaults (STYLE_DEFAULTS).
    """
    if style not in STYLES:
        raise ValueError(f"unknown style '{style}'")
    defaults = style_defaults(style)
    tile = defaults["tile"] if tile is None else tile
    gap = defaults["gap"] if gap is None else gap
    shape = shape or defaults["shape"]
    grout = parse_color(grout or defaults["grout"]) if not isinstance(grout, tuple) else grout
    detail = defaults["detail"] if detail is None else detail
    # With an exact size, pick the grid that comes closest to the target, so the
    # final resize barely changes the glyphs/tiles and they stay sharp
    target = ascii_target(size, side_by_side)
    if style == "mosaic":
        result = make_mosaic(original, width, mode, boost, tile, gap, shape, grout, target)
    elif style == "adaptive":
        result = make_adaptive(original, width, mode, boost, tile, gap, shape, grout, detail, target)
    elif style == "halftone":
        result = make_halftone(original, width, mode, boost, tile, grout, target)
    elif style == "glass":
        result = make_glass(original, width, mode, boost, tile, gap, grout, target)
    elif style == "braille":
        result = make_braille(original, width, mode, boost, tile, target)
    else:
        result = make_ascii(original, width, mode, boost, tile, target)

    if side_by_side:
        orig_res = original.resize(result.size, Image.Resampling.LANCZOS)
        combined = Image.new("RGB", (result.width * 2, result.height))
        combined.paste(orig_res, (0, 0))
        combined.paste(result, (result.width, 0))
        result = combined

    if size and result.size != tuple(size):
        result = result.resize(size, Image.Resampling.LANCZOS)
    return result


def output_plan(image_size, width=160, side_by_side=False, size=None, *, style="ascii", tile=None):
    """(cols, rows, (w, h)): the grid and final pixel size make_output will produce, without rendering."""
    tile = style_defaults(style)["tile"] if tile is None else tile
    target = ascii_target(size, side_by_side)
    if style in TEXT_STYLES:
        cols, rows = ascii_grid_size(image_size, width, target, tile)
        cell_w, cell_h, _ = _glyphs(tile)
        w, h = cols * cell_w, rows * cell_h
    else:
        cols, rows = mosaic_grid_size(image_size, width, tile, target)
        w, h = cols * tile, rows * tile
    if side_by_side:
        w *= 2
    if size:
        w, h = size
    return cols, rows, (w, h)


def render_image(input_path, output_path, width=160, mode="color", boost=35, side_by_side=False, size=None, **options):
    """Render an image to a PNG in one of the STYLES.

    width is grid cells (characters, tiles, dots or panes) across. size=(w, h)
    produces exactly that many pixels and overrides width; the picture
    is stretched if its proportions differ. options: see make_output.
    """
    original = Image.open(os.path.expanduser(os.fspath(input_path))).convert("RGB")
    result = make_output(original, width, mode, boost, side_by_side, size, **options)
    result.save(os.path.expanduser(os.fspath(output_path)))  # the extension picks the format: .png, .jpg, .webp, …
    return f"{result.width}x{result.height} px"
