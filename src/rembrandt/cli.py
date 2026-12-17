import argparse
import sys

from rembrandt.render import (
    MODES,
    SHAPES,
    STYLES,
    default_output_path,
    parse_color,
    parse_size,
    style_defaults,
)


def parse_args(argv):
    parser = argparse.ArgumentParser(
        prog="rembrandt",
        description="Generate ASCII art or mosaics from images. Run without arguments to open the terminal UI.",
    )
    parser.add_argument("input", nargs="?", help="image to convert (omit to open the UI)")
    parser.add_argument("-o", "--output", help="output PNG path (default: <input>_<style>.png next to the input)")
    parser.add_argument("--style", choices=STYLES, default="ascii", help="output style (default: %(default)s)")
    parser.add_argument("-w", "--width", type=int, help="grid cells across: characters, tiles, dots or panes (default: per style)")
    parser.add_argument("-m", "--mode", choices=MODES, default="color", help="color mode (default: %(default)s)")
    parser.add_argument("-b", "--boost", type=int, default=35, help="shadow boost 0-100 (default: %(default)s)")
    parser.add_argument(
        "--size",
        type=parse_size,
        metavar="WxH",
        help="exact output size in pixels, e.g. 1200x1900 (overrides --width)",
    )
    cells = parser.add_argument_group("cell options (defaults depend on --style)")
    cells.add_argument("--tile", "--font-size", type=int, help="cell size in pixels: font size (ascii, braille), tile size, dot spacing or pane size")
    cells.add_argument("--gap", type=int, help="grout or lead width in pixels")
    cells.add_argument("--shape", choices=SHAPES, help="tile shape, mosaic and adaptive")
    cells.add_argument("--grout", type=parse_color, help="grout, paper (halftone) or lead (glass) color, name or #hex")
    cells.add_argument("--detail", type=int, help="adaptive: 0-100, higher splits into more small tiles")
    parser.add_argument("--side-by-side", action="store_true", help="put the original image next to the ASCII art")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)

    if args.input is None:
        # Imported lazily so headless renders don't pay for loading Textual
        from rembrandt.app import RembrandtApp

        RembrandtApp().run()
        return 0

    from rembrandt.render import render_image

    output = args.output or default_output_path(args.input, args.style)
    try:
        size = render_image(
            args.input,
            output,
            style_defaults(args.style)["width"] if args.width is None else args.width,
            args.mode,
            args.boost,
            args.side_by_side,
            args.size,
            style=args.style,
            tile=args.tile,
            gap=args.gap,
            shape=args.shape,
            grout=args.grout,
            detail=args.detail,
        )
    except (OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(f"Saved {output} ({size})")
    return 0
