import math
import os
import subprocess
import sys
from dataclasses import dataclass

from PIL import Image
from rich.text import Text
from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, ScrollableContainer, VerticalScroll
from textual.widgets import Button, Footer, Header, Input, Label, Select, Static, Switch
from textual.worker import get_current_worker

from rembrandt.browser import ImageBrowser, PathInput
from rembrandt.render import (
    MODES,
    SHAPES,
    STYLES,
    TERMINAL_CHAR_ASPECT,
    TEXT_STYLES,
    UNITS,
    ascii_grid_size,
    ascii_target,
    default_output_path,
    make_output,
    mosaic_grid,
    mosaic_grid_size,
    mosaic_to_image,
    output_plan,
    parse_color,
    parse_size,
    render_image,
    style_defaults,
    to_ascii,
    to_braille,
)

# Terminals that speak Sixel or the Kitty graphics protocol (iTerm2, WezTerm, Kitty, Ghostty, …) can
# show the rendered PNG with real pixels. textual_image probes the terminal on import, which has to
# happen before Textual takes over the screen; this module is only imported right before the app runs.
try:
    from textual_image.renderable import Image as _BestRenderable
    from textual_image.renderable import SixelImage, TGPImage
    from textual_image.widget import Image as PixelImage
    from textual_image.widget import get_cell_size

    PIXELS = _BestRenderable in (SixelImage, TGPImage) and os.environ.get("REMBRANDT_PIXELS") != "0"
except Exception:  # no usable terminal (e.g. piped output): fall back to character previews
    PIXELS = False

PREVIEW_DELAY = 0.3  # seconds to wait after the last edit before re-rendering the preview

# The form rows each style uses, with their labels; the rest are hidden.
# "width" is shown in Auto size mode only (Custom size replaces it).
TILES = {"gap": "Tile Gap (px):", "shape": "Tile Shape:", "grout": "Grout Color:"}
STYLE_FIELDS = {
    "ascii": {"width": "Width (chars):", "tile": "Font Size (px):"},
    "braille": {"width": "Width (chars):", "tile": "Font Size (px):"},
    "mosaic": {"width": "Tiles Across:", "tile": "Tile Size (px):", **TILES},
    "adaptive": {"width": "Smallest Tiles Across:", "tile": "Smallest Tile (px):", **TILES, "detail": "Detail (0-100):"},
    "halftone": {"width": "Dots Across:", "tile": "Dot Spacing (px):", "grout": "Paper Color:"},
    "glass": {"width": "Panes Across:", "tile": "Pane Size (px):", "gap": "Lead Width (px):", "grout": "Lead Color:"},
}
OPTIONAL_FIELDS = ("tile", "gap", "shape", "grout", "detail")
STARTING = style_defaults("ascii")


def _hex(color):
    r, g, b = color
    return f"#{r:02x}{g:02x}{b:02x}"


def art_to_text(art):
    """Build a Rich Text, merging runs of same-colored characters into one span."""
    text = Text(no_wrap=True, overflow="crop")
    for y, (row_chars, row_colors) in enumerate(zip(art.chars, art.colors)):
        if y:
            text.append("\n")
        run_start = 0
        for x in range(1, len(row_chars) + 1):
            if x == len(row_chars) or row_colors[x] != row_colors[run_start]:
                text.append(row_chars[run_start:x], style=_hex(row_colors[run_start]))
                run_start = x
    return text


def image_to_text(image):
    """Draw an image with half blocks: each character shows two stacked pixels,
    which are about square in a terminal."""
    image = image.convert("RGB")
    w, h = image.size
    px = image.load()
    text = Text(no_wrap=True, overflow="crop")
    for y in range(0, h, 2):
        if y:
            text.append("\n")
        cells = [(px[x, y], px[x, y + 1] if y + 1 < h else (0, 0, 0)) for x in range(w)]
        run_start = 0
        for x in range(1, w + 1):
            if x == w or cells[x] != cells[run_start]:
                top, bottom = cells[run_start]
                text.append("▀" * (x - run_start), style=f"{_hex(top)} on {_hex(bottom)}")
                run_start = x
    return text


def fit(size, max_w, max_h):
    """Largest size with the proportions of `size` that fits max_w x max_h."""
    w, h = size
    s = min(max_w / w, max_h / h)
    return max(1, int(w * s)), max(1, int(h * s))


@dataclass
class Settings:
    style: str
    mode: str
    boost: int
    size: tuple | None  # exact output size; overrides width
    width: int
    side_by_side: bool
    tile: int
    gap: int
    shape: str
    grout: tuple
    detail: int

    def render_args(self):
        """Keyword arguments for make_output / render_image."""
        return {
            "width": self.width,
            "mode": self.mode,
            "boost": self.boost,
            "side_by_side": self.side_by_side,
            "size": self.size,
            "style": self.style,
            "tile": self.tile,
            "gap": self.gap,
            "shape": self.shape,
            "grout": self.grout,
            "detail": self.detail,
        }


class PreviewBox(ScrollableContainer, can_focus=True):
    """Preview panel. Fit mode scales the art to the panel; 1:1 shows every
    character/tile of the real output and scrolls."""

    BINDINGS = [
        Binding("z", "toggle_zoom", "Fit / 1:1"),
        Binding("escape", "app.exit_render_view", "Back", show=False),
    ]

    def on_resize(self) -> None:
        self.app.schedule_preview(now=True)

    def action_toggle_zoom(self) -> None:
        self.toggle_class("actual")
        self.app.schedule_preview(now=True)


class RembrandtApp(App):
    TITLE = "rembrandt"

    CSS = """
    Screen {
        background: #0b0e14;
        color: #00ffcc;
    }
    Header {
        background: #11161f;
        color: #ff9900;
        text-style: bold;
    }
    #body {
        height: 1fr;
    }
    #main-box {
        padding: 1 2;
        width: 64;
        height: 1fr;
        scrollbar-size-vertical: 1;
    }
    .row {
        height: 3;
        align: left middle;
    }
    Label {
        width: 26;
        height: 3;
        content-align: left middle;
        color: #8899aa;
    }
    /* Select draws its box on the inner SelectCurrent, so style that rather than Select itself */
    Input, Select > SelectCurrent, Switch {
        background: #0b0e14;
        border: round #333c4d;
        color: #ffffff;
    }
    Select {
        background: #0b0e14;
    }
    Input, Select {
        width: 33;
    }
    Input:focus, Select:focus > SelectCurrent, Switch:focus {
        border: round #ff9900;
        background-tint: transparent;
    }
    #plan {
        margin-top: 1;
        width: 59;
        color: #ff9900;
        text-align: center;
    }
    #btn-generate {
        margin-top: 1;
        width: 59;
        background: #ff9900;
        color: #000000;
        text-style: bold;
    }
    #status {
        margin-top: 1;
        padding: 1;
        border: round #333c4d;
        color: #00ffcc;
        width: 59;
    }
    #preview-box {
        width: 1fr;
        height: 1fr;
        margin: 1 2 1 0;
        border: round #333c4d;
        border-title-color: #ff9900;
        border-subtitle-color: #4a5566;
        background: #000000;
        overflow: hidden hidden;
        align: center middle;
    }
    #preview-box:focus {
        border: round #ff9900;
    }
    #preview {
        width: 1fr;
        height: 1fr;
        content-align: center middle;
        color: #8899aa;
    }
    #preview-box.actual {
        overflow: auto auto;
    }
    #preview-box.actual #preview {
        width: auto;
        height: auto;
    }
    /* Render view: the preview takes the whole screen */
    Screen.render-view #main-box {
        display: none;
    }
    Screen.render-view #preview-box {
        margin: 0;
    }
    """

    BINDINGS = [
        Binding("q", "quit", "Quit"),
        Binding("ctrl+g", "generate", "Render"),
        Binding("ctrl+f", "toggle_render_view", "Render View"),
        Binding("ctrl+b", "browse", "Browse Images"),
        Binding("ctrl+o", "open_output", "Open Result"),
    ]

    _preview_timer = None
    _focus_before_view = None
    _style = "ascii"  # style whose values the per-style fields hold
    _auto_output = True  # output path follows the input name and style until edited by hand
    _last_saved = None  # the latest render, for Ctrl+O (the output field already shows the next name)

    def __init__(self):
        super().__init__()
        self._style_values = {}  # style -> its field values, restored when switching back
        # Every name filled in automatically; change events can arrive after a newer one was set
        self._auto_outputs = set()

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with Horizontal(id="body"):
            with VerticalScroll(id="main-box"):
                with Horizontal(classes="row"):
                    yield Label("Input Image [Ctrl+B]:")
                    yield PathInput(value="image.jpg", placeholder="path, Tab completes, Ctrl+B browses", id="input_path")
                with Horizontal(classes="row"):
                    yield Label("Output Path:")
                    yield Input(placeholder="<input>_<style>.png", id="output_path")
                with Horizontal(classes="row"):
                    yield Label("Style:")
                    yield Select([(label, key) for key, label in STYLES.items()], value="ascii", allow_blank=False, id="style")
                with Horizontal(classes="row"):
                    yield Label("Color Mode:")
                    yield Select(
                        [(label, key) for key, (label, _) in MODES.items()],
                        value="color",
                        allow_blank=False,
                        id="mode",
                    )
                with Horizontal(classes="row"):
                    yield Label("Shadow Boost (0-100):")
                    yield Input(value="35", id="boost")
                with Horizontal(classes="row", id="row-tile"):
                    yield Label(id="label-tile")
                    yield Input(value=str(STARTING["tile"]), id="tile")
                with Horizontal(classes="row", id="row-gap"):
                    yield Label(id="label-gap")
                    yield Input(value=str(STARTING["gap"]), id="gap")
                with Horizontal(classes="row", id="row-shape"):
                    yield Label(id="label-shape")
                    yield Select([(label, key) for key, label in SHAPES.items()], value="square", allow_blank=False, id="shape")
                with Horizontal(classes="row", id="row-grout"):
                    yield Label(id="label-grout")
                    yield Input(value=STARTING["grout"], placeholder="name or #hex", id="grout")
                with Horizontal(classes="row", id="row-detail"):
                    yield Label(id="label-detail")
                    yield Input(value=str(STARTING["detail"]), id="detail")
                with Horizontal(classes="row"):
                    yield Label("Output Size:")
                    yield Select(
                        [("Auto (from width)", "auto"), ("Custom (W×H px)", "custom")],
                        value="auto",
                        allow_blank=False,
                        id="size_mode",
                    )
                with Horizontal(classes="row", id="row-width"):
                    yield Label(id="label-width")
                    yield Input(value=str(STARTING["width"]), id="width")
                with Horizontal(classes="row", id="row-size"):
                    yield Label("Size (WxH px):")
                    yield Input(placeholder="e.g. 1200x1900", id="size")
                with Horizontal(classes="row"):
                    yield Label("Side-by-Side Original:")
                    yield Switch(value=False, id="side_by_side")

                yield Static(id="plan")
                yield Button("RENDER [Ctrl+G]", id="btn-generate")
                yield Static("Ready. Enter parameters and press Render.", id="status")
            with PreviewBox(id="preview-box"):
                yield Static(id="preview")
                if PIXELS:
                    yield PixelImage(id="preview-img")
        yield Footer()

    def on_mount(self) -> None:
        self.title = "▞▚ REMBRANDT"
        self.sub_title = "chiaroscuro ascii & mosaic engine · by Matteo"
        box = self.query_one("#preview-box", PreviewBox)
        box.border_title = "Preview"
        box.border_subtitle = "Ctrl+F full screen · Z fit / 1:1"
        self.update_visible_rows()
        self.update_output_path()

    # --- form ---

    def _value(self, widget_id):
        return self.query_one(f"#{widget_id}").value

    def update_visible_rows(self) -> None:
        fields = STYLE_FIELDS[self._value("style")]
        custom = self._value("size_mode") == "custom"
        for name in OPTIONAL_FIELDS:
            self.query_one(f"#row-{name}").display = name in fields
            if name in fields:
                self.query_one(f"#label-{name}", Label).update(fields[name])
        self.query_one("#label-width", Label).update(fields["width"])
        self.query_one("#row-width").display = not custom
        self.query_one("#row-size").display = custom

    def read_settings(self) -> Settings:
        """Validate the form; raises ValueError with a readable message."""

        def number(widget_id, name, kind=int):
            text = self._value(widget_id)
            try:
                return kind(text)
            except ValueError:
                raise ValueError(f"{name} must be a {'whole ' if kind is int else ''}number, got '{text}'") from None

        custom = self._value("size_mode") == "custom"
        if custom and not self._value("size").strip():
            raise ValueError("Enter an output size, e.g. 1200x1900")
        width = 160 if custom else number("width", "Width")
        if width < 1:
            raise ValueError("Width must be at least 1")
        return Settings(
            style=self._value("style"),
            mode=self._value("mode"),
            boost=number("boost", "Shadow boost"),
            size=parse_size(self._value("size")) if custom else None,
            width=width,
            side_by_side=self._value("side_by_side"),
            tile=number("tile", "Cell size"),
            gap=number("gap", "Tile gap"),
            shape=self._value("shape"),
            grout=parse_color(self._value("grout")),
            detail=number("detail", "Detail"),
        )

    PER_STYLE_FIELDS = ("width", *OPTIONAL_FIELDS)

    def switch_style(self, style) -> None:
        """Keep the old style's field values and bring back the new style's (or its defaults)."""
        old = STYLE_FIELDS[self._style]
        self._style_values[self._style] = {f: self._value(f) for f in self.PER_STYLE_FIELDS if f in old}
        self._style = style
        values = {k: str(v) for k, v in style_defaults(style).items()} | self._style_values.get(style, {})
        for field in self.PER_STYLE_FIELDS:
            if field in STYLE_FIELDS[style]:
                self.query_one(f"#{field}").value = values[field]

    def input_path(self) -> str:
        return os.path.expanduser(self._value("input_path").strip())

    def action_browse(self) -> None:
        def chosen(path):
            if path:
                self.query_one("#input_path", Input).value = path

        self.push_screen(ImageBrowser(self.input_path()), chosen)

    def output_path(self) -> str:
        return self._value("output_path").strip() or default_output_path(self.input_path(), self._value("style"))

    def update_output_path(self) -> None:
        """Name the output after the input and style, unless the user typed their own path."""
        if self._auto_output:
            path = default_output_path(self.input_path(), self._value("style"))
            self._auto_outputs.add(path)
            self.query_one("#output_path", Input).value = path

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "output_path":
            # Typed by hand: stop renaming it. Cleared: go back to automatic names.
            self._auto_output = event.value == "" or event.value in self._auto_outputs
            return
        if event.input.id == "input_path":
            self.update_output_path()
        self.schedule_preview()

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "style" and event.value != self._style:
            self.switch_style(event.value)
            self.update_output_path()
        if event.select.id in ("style", "size_mode"):
            self.update_visible_rows()
        self.schedule_preview()

    def on_switch_changed(self, event: Switch.Changed) -> None:
        self.schedule_preview()

    # --- render view ---

    def action_toggle_render_view(self) -> None:
        entering = not self.screen.has_class("render-view")
        self.screen.set_class(entering, "render-view")
        if entering:
            self._focus_before_view = self.focused
            self.query_one("#preview-box", PreviewBox).focus()
        elif self._focus_before_view is not None:
            self._focus_before_view.focus()

    def action_exit_render_view(self) -> None:
        if self.screen.has_class("render-view"):
            self.action_toggle_render_view()

    def action_open_output(self) -> None:
        path = os.path.abspath(self._last_saved or self.output_path())
        if not os.path.isfile(path):
            self.notify("Nothing rendered yet, press Ctrl+G first", severity="warning", markup=False)
            return
        try:
            if sys.platform == "win32":
                os.startfile(path)
            else:
                subprocess.Popen(
                    ["open" if sys.platform == "darwin" else "xdg-open", path],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
        except OSError as e:
            self.notify(str(e), title="Can't open image", severity="error", markup=False)

    # --- live preview ---

    def schedule_preview(self, now=False) -> None:
        """Debounce preview renders so typing a path doesn't trigger one per keystroke."""
        if self._preview_timer is not None:
            self._preview_timer.stop()
        self._preview_timer = self.set_timer(0.01 if now else PREVIEW_DELAY, self.refresh_preview)

    def show_preview(self, content, label=None) -> None:
        """Show a Rich renderable, or a PIL image (pixel terminals only) sized in cells, in the preview."""
        preview = self.query_one("#preview", Static)
        if isinstance(content, tuple):
            picture, (cols, rows) = content
            image = self.query_one("#preview-img", PixelImage)
            image.image = picture
            image.styles.width, image.styles.height = cols, rows
            image.display, preview.display = True, False
        else:
            preview.update(content)
            preview.display = True
            if PIXELS:
                self.query_one("#preview-img", PixelImage).display = False
        if label:
            self.query_one("#preview-box").border_title = label

    def refresh_preview(self) -> None:
        box = self.query_one("#preview-box", PreviewBox)
        path = self.input_path()
        if not os.path.isfile(path):
            self.show_preview(Text(f"No image at '{path}'"), "Preview")
            return
        plan = self.query_one("#plan", Static)
        try:
            settings = self.read_settings()
            with Image.open(path) as image:  # only reads the header
                cols, rows, (w, h) = output_plan(
                    image.size, settings.width, settings.side_by_side, settings.size,
                    style=settings.style, tile=settings.tile,
                )
        except (ValueError, OSError) as e:
            plan.update("")
            self.show_preview(Text(str(e)), "Preview")
            return
        unit = UNITS[settings.style]
        plan.update(f"→ {cols} × {rows} {unit}  ·  {w} × {h} px")
        size = box.content_size
        if size.width > 0 and size.height > 0:
            self.render_preview(path, settings, size.width, size.height, box.has_class("actual"))

    @work(thread=True, exclusive=True, group="preview")
    def render_preview(self, path, s: Settings, max_w, max_h, actual) -> None:
        try:
            image = Image.open(path).convert("RGB")
            target = ascii_target(s.size, s.side_by_side)
            if PIXELS:
                content, label = self._pixel_preview(image, s, max_w, max_h, actual)
            elif s.style == "mosaic":
                content, label = self._mosaic_preview(image, s, target, max_w, max_h, actual)
            elif s.style in TEXT_STYLES:
                content, label = self._text_preview(image, s, target, max_w, max_h, actual)
            else:
                content, label = self._blocks_preview(image, s, max_w, max_h, actual)
        except Exception as e:
            content, label = Text(f"Can't preview: {e}"), "Preview"
        if not get_current_worker().is_cancelled:
            self.call_from_thread(self.show_preview, content, label)

    @staticmethod
    def _pixel_preview(image, s, max_w, max_h, actual):
        """The real PNG, pixel for pixel in 1:1 mode, or scaled to fill the panel's pixels."""
        out = make_output(image, **s.render_args())
        cell_w, cell_h = get_cell_size()
        if actual:
            picture, zoom = out, 1.0
        else:
            w, h = fit(out.size, max_w * cell_w, max_h * cell_h)
            zoom = w / out.width
            picture = out if zoom >= 1 else out.resize((w, h), Image.Resampling.LANCZOS)
            zoom = min(zoom, 1.0)  # never blow small outputs up: they'd look blurrier than they are
        # Pad to whole cells so the terminal shows the pixels as-is instead of rescaling them
        cols, rows = math.ceil(picture.width / cell_w), math.ceil(picture.height / cell_h)
        canvas = Image.new("RGB", (cols * cell_w, rows * cell_h))
        canvas.paste(picture, (0, 0))
        mode = "1:1" if actual else f"fit {zoom:.0%}"
        return (canvas, (cols, rows)), f"Preview {mode} · {out.width}×{out.height} px"

    @staticmethod
    def _blocks_preview(image, s, max_w, max_h, actual):
        """Character-cell fallback for the drawn styles: the real output shrunk into half blocks."""
        out = make_output(image, **s.render_args())
        if actual:  # one grid cell per half-block pixel
            cols, rows, _ = output_plan(image.size, s.width, s.side_by_side, s.size, style=s.style, tile=s.tile)
            cols *= 2 if s.side_by_side else 1
            return image_to_text(out.resize((cols, rows), Image.Resampling.BOX)), f"Preview 1:1 · {cols}×{rows} {UNITS[s.style]}"
        w, h = fit(out.size, max_w, max_h * 2)
        return image_to_text(out.resize((w, h), Image.Resampling.LANCZOS)), "Preview · fit"

    @staticmethod
    def _text_preview(image, s, target, max_w, max_h, actual):
        convert = to_braille if s.style == "braille" else to_ascii
        if actual:
            # Exactly the characters the PNG will contain
            cols, rows = ascii_grid_size(image.size, s.width, target, s.tile)
            art = convert(image, cols, s.mode, s.boost, height=rows)
            return art_to_text(art), f"Preview 1:1 · {cols}×{rows} chars"
        # Show the proportions the PNG will have: the exact size if set, else the image's own
        w, h = target or image.size
        ratio = h / w * TERMINAL_CHAR_ASPECT
        # Largest width whose resulting height still fits the panel
        width = max(1, min(max_w, int(max_h / ratio)))
        height = max(1, int(width * ratio))
        return art_to_text(convert(image, width, s.mode, s.boost, height=height)), "Preview · fit"

    @staticmethod
    def _mosaic_preview(image, s, target, max_w, max_h, actual):
        mosaic_to_image([[(0, 0, 0)]], s.tile, s.gap, s.shape)  # validate tile settings up front
        cols, rows = mosaic_grid_size(image.size, s.width, s.tile, target)
        colors = mosaic_grid(image, cols, rows, s.mode, s.boost)
        if actual:
            # One tile per half-block pixel
            grid = Image.new("RGB", (cols, rows))
            grid.putdata([c for row in colors for c in row])
            return image_to_text(grid), f"Preview 1:1 · {cols}×{rows} tiles"
        # Half blocks give two (square) pixels per character row
        out_w, out_h = target or (cols * s.tile, rows * s.tile)
        w, h = fit((out_w, out_h), max_w, max_h * 2)
        # Draw the tiles at panel resolution rather than shrinking the full mosaic,
        # which would blur thin gaps into moiré stripes
        tile = min(w // cols, h // rows)
        if tile >= 3:
            gap = min(tile - 1, max(1 if s.gap else 0, round(s.gap * tile / s.tile)))
            picture = mosaic_to_image(colors, tile, gap, s.shape, s.grout)
        else:  # too small for gaps to show: one color per tile
            picture = Image.new("RGB", (cols, rows))
            picture.putdata([c for row in colors for c in row])
            picture = picture.resize((w, h), Image.Resampling.NEAREST)
        return image_to_text(picture), f"Preview · fit · {cols}×{rows} tiles"

    # --- PNG rendering ---

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-generate":
            self.action_generate()

    def action_generate(self) -> None:
        status = self.query_one("#status", Static)
        in_path = self.input_path()
        out_path = self.output_path()

        if not os.path.exists(in_path):
            status.update(f"[bold red]ERROR:[/] File '{in_path}' not found!")
            return
        try:
            settings = self.read_settings()
        except ValueError as e:
            status.update(Text.assemble(("ERROR: ", "bold red"), str(e)))
            return

        status.update("[yellow]Rendering masterpiece...[/]")
        self.render_png(in_path, out_path, settings)

    @work(thread=True, exclusive=True, group="render")
    def render_png(self, in_path, out_path, s: Settings) -> None:
        status = self.query_one("#status", Static)
        try:
            res_size = render_image(in_path, out_path, **s.render_args())
        except Exception as e:
            self.call_from_thread(status.update, Text.assemble(("ERROR: ", "bold red"), str(e)))
            self.call_from_thread(self.notify, str(e), title="Render failed", severity="error", markup=False)
            return
        self._last_saved = out_path
        self.call_from_thread(status.update, f"[bold green]SUCCESS![/] Saved [white]{out_path}[/] ({res_size})")
        # Move the automatic name on (cat_glass.png -> cat_glass_2.png) so the next render keeps this one
        self.call_from_thread(self.update_output_path)
        self.call_from_thread(
            self.notify,
            f"{os.path.abspath(out_path)}\n{res_size}\nCtrl+O to open it",
            title="Saved",
            markup=False,
            timeout=6,
        )
