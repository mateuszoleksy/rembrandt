import asyncio

import pytest
from PIL import Image

from rembrandt.browser import PathSuggester, is_image
from rembrandt.cli import main
from rembrandt.render import (
    CHARS,
    FONT_SIZE,
    MODES,
    SHAPES,
    STYLE_DEFAULTS,
    STYLES,
    art_to_image,
    cell_aspect,
    default_output_path,
    make_output,
    mosaic_grid,
    mosaic_to_image,
    output_plan,
    parse_color,
    parse_size,
    render_image,
    to_ascii,
    to_braille,
)


@pytest.fixture
def gradient():
    """Horizontal black-to-white gradient."""
    image = Image.new("RGB", (256, 64))
    for x in range(256):
        for y in range(64):
            image.putpixel((x, y), (x, x, x))
    return image


def test_grid_size_follows_width_and_aspect(gradient):
    art = to_ascii(gradient, width=40, char_aspect=0.5)
    assert art.width == 40
    assert art.height == 5  # 40 * (64 / 256) * 0.5
    assert len(art.colors) == art.height
    assert all(len(row) == art.width for row in art.colors)


def test_dark_maps_to_light_chars_and_bright_to_dense():
    black = to_ascii(Image.new("RGB", (4, 4), (0, 0, 0)), width=1, char_aspect=1)
    white = to_ascii(Image.new("RGB", (4, 4), (255, 255, 255)), width=1, char_aspect=1)
    assert black.chars == [CHARS[0]]
    assert white.chars == [CHARS[-1]]


def test_luminance_weights_green_over_blue():
    green = to_ascii(Image.new("RGB", (4, 4), (0, 200, 0)), width=1, char_aspect=1)
    blue = to_ascii(Image.new("RGB", (4, 4), (0, 0, 200)), width=1, char_aspect=1)
    assert CHARS.index(green.chars[0][0]) > CHARS.index(blue.chars[0][0])


@pytest.mark.parametrize("mode", MODES)
def test_every_mode_produces_valid_colors(gradient, mode):
    art = to_ascii(gradient, width=20, mode=mode, boost=100)
    for row in art.colors:
        for color in row:
            assert all(0 <= c <= 255 for c in color)


def test_art_to_image_size(gradient):
    art = to_ascii(gradient, width=20, char_aspect=cell_aspect())
    image = art_to_image(art)
    assert image.width % art.width == 0
    assert image.height % art.height == 0


def test_render_side_by_side(gradient, tmp_path):
    src, out = tmp_path / "in.png", tmp_path / "out.png"
    gradient.save(src)
    render_image(src, out, width=20)
    single = Image.open(out).size
    render_image(src, out, width=20, side_by_side=True)
    assert Image.open(out).size == (single[0] * 2, single[1])


def test_font_size_scales_text_output(gradient):
    small = make_output(gradient, width=20, style="ascii", tile=10)
    big = make_output(gradient, width=20, style="ascii", tile=28)
    assert big.width > small.width * 2
    with pytest.raises(ValueError):
        make_output(gradient, width=20, style="braille", tile=2)


def test_unset_options_use_style_defaults(gradient):
    # glass defaults to 32 px panes; ascii to 14 px font, the same as before font sizes existed
    assert make_output(gradient, width=5, style="glass").width == 5 * STYLE_DEFAULTS["glass"]["tile"]
    assert make_output(gradient, width=20).size == make_output(gradient, width=20, tile=FONT_SIZE).size


def test_default_output_path_never_overwrites(tmp_path):
    src = tmp_path / "cat.jpg"
    assert default_output_path(src, "glass") == str(tmp_path / "cat_glass.png")
    (tmp_path / "cat_glass.png").touch()
    assert default_output_path(src, "glass") == str(tmp_path / "cat_glass_2.png")
    (tmp_path / "cat_glass_2.png").touch()
    assert default_output_path(src, "glass") == str(tmp_path / "cat_glass_3.png")


@pytest.mark.parametrize("ext", ["png", "jpg", "jpeg", "webp"])
def test_any_input_format_and_output_format_from_extension(gradient, tmp_path, ext):
    src, out = tmp_path / f"in.{ext}", tmp_path / f"out.{ext}"
    gradient.save(src)
    render_image(src, out, width=10, style="mosaic")
    assert Image.open(out).format == {"jpg": "JPEG", "jpeg": "JPEG"}.get(ext, ext.upper())


def test_cli_names_output_after_input_and_style(gradient, tmp_path, capsys):
    src = tmp_path / "cat.png"
    gradient.save(src)
    assert main([str(src), "--style", "halftone", "-w", "10"]) == 0
    assert (tmp_path / "cat_halftone.png").exists()


def test_cli_renders_without_ui(gradient, tmp_path, capsys):
    src, out = tmp_path / "in.png", tmp_path / "out.png"
    gradient.save(src)
    assert main([str(src), "-o", str(out), "-w", "30", "-m", "amber"]) == 0
    assert out.exists()
    assert "Saved" in capsys.readouterr().out


def test_cli_missing_file_returns_error(tmp_path, capsys):
    assert main([str(tmp_path / "nope.png")]) == 1
    assert "error" in capsys.readouterr().err


@pytest.mark.parametrize("text", ["1200x1900", "1200X1900", " 1200 × 1900 "])
def test_parse_size(text):
    assert parse_size(text) == (1200, 1900)


@pytest.mark.parametrize("text", ["", "1200", "1200x", "0x100", "axb", "12.5x10"])
def test_parse_size_rejects_garbage(text):
    with pytest.raises(ValueError):
        parse_size(text)


@pytest.mark.parametrize("side_by_side", [False, True])
def test_exact_size_overrides_width(gradient, tmp_path, side_by_side):
    src, out = tmp_path / "in.png", tmp_path / "out.png"
    gradient.save(src)
    render_image(src, out, width=20, side_by_side=side_by_side, size=(1200, 1900))
    assert Image.open(out).size == (1200, 1900)


def test_cli_size(gradient, tmp_path):
    src, out = tmp_path / "in.png", tmp_path / "out.png"
    gradient.save(src)
    assert main([str(src), "-o", str(out), "--size", "333x777"]) == 0
    assert Image.open(out).size == (333, 777)


def test_mosaic_tiles_are_average_colors_with_grout():
    image = Image.new("RGB", (4, 2), (255, 0, 0))
    image.paste((0, 0, 255), (2, 0, 4, 2))  # left half red, right half blue
    colors = mosaic_grid(image, 2, 1, mode="color", boost=0)
    assert colors[0][0][0] > 200 and colors[0][1][2] > 200
    tiles = mosaic_to_image(colors, tile=10, gap=2, grout=(0, 255, 0))
    assert tiles.size == (20, 10)
    assert tiles.getpixel((5, 5)) == colors[0][0]  # tile center
    assert tiles.getpixel((0, 0)) == (0, 255, 0)  # grout around it


def test_mosaic_without_gap_is_solid():
    tiles = mosaic_to_image([[(10, 20, 30)]], tile=4, gap=0)
    assert tiles.getcolors() == [(16, (10, 20, 30))]


@pytest.mark.parametrize("tile,gap", [(0, 0), (4, 4), (4, -1)])
def test_mosaic_rejects_bad_tiles(tile, gap):
    with pytest.raises(ValueError):
        mosaic_to_image([[(0, 0, 0)]], tile=tile, gap=gap)


@pytest.mark.parametrize("shape", SHAPES)
def test_render_mosaic_size(gradient, tmp_path, shape):
    src, out = tmp_path / "in.png", tmp_path / "out.png"
    gradient.save(src)
    render_image(src, out, width=16, style="mosaic", tile=10, gap=1, shape=shape)
    assert Image.open(out).size == (160, 40)  # 16 tiles across, 4 down (256x64 image)
    render_image(src, out, style="mosaic", tile=10, size=(333, 777), side_by_side=True)
    assert Image.open(out).size == (333, 777)


def test_parse_color():
    assert parse_color("#ff0000") == (255, 0, 0)
    assert parse_color(" black ") == (0, 0, 0)
    with pytest.raises(ValueError):
        parse_color("nope")


def test_cli_mosaic(gradient, tmp_path):
    src, out = tmp_path / "in.png", tmp_path / "out.png"
    gradient.save(src)
    args = [str(src), "-o", str(out), "--style", "mosaic", "-w", "8", "--tile", "5", "--gap", "1", "--grout", "#202020"]
    assert main(args) == 0
    assert Image.open(out).size == (40, 10)


@pytest.mark.parametrize("style", STYLES)
@pytest.mark.parametrize(
    "options",
    [{}, {"tile": 20}, {"side_by_side": True}, {"size": (301, 157)}, {"size": (300, 160), "side_by_side": True}],
)
def test_output_plan_matches_render(gradient, style, options):
    """The size shown in the UI before rendering is exactly what gets rendered."""
    kwargs = {"width": 12, "style": style, "tile": 8, "gap": 1, **options}
    _, _, planned = output_plan(gradient.size, **{k: v for k, v in kwargs.items() if k != "gap"})
    assert make_output(gradient, **kwargs).size == planned


def test_braille_lights_dots_where_bright():
    black = to_braille(Image.new("RGB", (8, 8), (0, 0, 0)), width=2, boost=0, height=1)
    white = to_braille(Image.new("RGB", (8, 8), (255, 255, 255)), width=2, boost=0, height=1)
    assert black.chars == ["\u2800\u2800"]  # no dots
    assert white.chars == ["\u28ff\u28ff"]  # all eight dots


def test_adaptive_uses_big_tiles_on_flat_areas(gradient):
    flat = Image.new("RGB", (64, 64), (200, 50, 50))
    detailed = Image.new("RGB", (16, 16))
    detailed.putdata([((i * 97) % 256, (i * 57) % 256, (i * 31) % 256) for i in range(256)])  # sharp, busy blocks

    def colors(image):
        return len(make_output(image, width=16, style="adaptive", tile=4, gap=0, boost=0).getcolors(10000) or [])

    assert colors(flat) == 1  # one color, however it was split
    assert colors(detailed) > 50


def test_halftone_dot_size_follows_brightness():
    def ink(color, paper):
        out = make_output(Image.new("RGB", (40, 40), color), width=4, style="halftone", tile=10, boost=0, grout=paper)
        return sum(1 for p in out.get_flattened_data() if p != paper)
    assert ink((250, 250, 250), (0, 0, 0)) > ink((60, 60, 60), (0, 0, 0)) > 0  # dark paper: bright = big dots
    assert ink((20, 20, 20), (255, 255, 255)) > ink((200, 200, 200), (255, 255, 255))  # light paper: dark = big dots


def test_glass_is_deterministic_and_has_lead(gradient):
    kwargs = {"width": 10, "style": "glass", "tile": 12, "gap": 3, "grout": (255, 0, 255)}
    a, b = make_output(gradient, **kwargs), make_output(gradient, **kwargs)
    assert a.tobytes() == b.tobytes()  # preview and saved PNG show the same panes
    assert (255, 0, 255) in {c for _, c in a.getcolors(1 << 20)}


@pytest.mark.parametrize("style,kwargs", [("halftone", {"tile": 1}), ("glass", {"tile": 8, "gap": 8}), ("adaptive", {"detail": 101})])
def test_new_styles_reject_bad_settings(gradient, style, kwargs):
    with pytest.raises(ValueError):
        make_output(gradient, width=8, style=style, **kwargs)


def test_cli_glass(gradient, tmp_path):
    src, out = tmp_path / "in.png", tmp_path / "out.png"
    gradient.save(src)
    assert main([str(src), "-o", str(out), "--style", "glass", "-w", "8", "--tile", "10", "--gap", "2"]) == 0
    assert Image.open(out).size == (80, 20)


def test_is_image():
    assert all(is_image(f"a.{e}") for e in ("jpg", "JPEG", "png", "webp", "gif", "bmp", "tiff"))
    assert not is_image("notes.txt")


def test_path_suggester_completes_images_and_folders(tmp_path):
    (tmp_path / "photo.jpeg").touch()
    (tmp_path / "photos").mkdir()
    (tmp_path / "notes.txt").touch()
    suggest = PathSuggester().get_suggestion
    base = str(tmp_path) + "/"
    assert asyncio.run(suggest(base + "ph")) == base + "photo.jpeg"  # images before folders
    assert asyncio.run(suggest(base + "photos")) == base + "photos/"
    assert asyncio.run(suggest(base + "no")) is None  # not an image
