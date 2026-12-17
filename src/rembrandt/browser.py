"""Ways to pick the input image without typing its whole path."""

import os
from pathlib import Path

from PIL import Image
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.suggester import Suggester
from textual.widgets import DirectoryTree, Input, Static

# Everything Pillow can open: .jpg, .jpeg, .png, .webp, .gif, .bmp, .tif, …
IMAGE_EXTENSIONS = frozenset(ext.lower() for ext in Image.registered_extensions())


def is_image(path) -> bool:
    return os.path.splitext(str(path))[1].lower() in IMAGE_EXTENSIONS


def display_path(path) -> str:
    """Relative to the working directory when inside it, else absolute."""
    path = os.path.abspath(path)
    rel = os.path.relpath(path)
    return path if rel.startswith("..") else rel


class PathSuggester(Suggester):
    """Completes the typed path to a matching folder or image (accept with →)."""

    def __init__(self):
        super().__init__(use_cache=False, case_sensitive=True)

    async def get_suggestion(self, value: str) -> str | None:
        folder, prefix = os.path.split(value)
        try:
            entries = sorted(os.scandir(os.path.expanduser(folder) or "."), key=lambda e: e.name.lower())
        except OSError:
            return None
        matches = [
            e
            for e in entries
            if e.name.lower().startswith(prefix.lower())
            and not e.name.startswith(".")
            and (e.is_dir() or is_image(e.name))
        ]
        if not matches:
            return None
        # Prefer images over folders, so "ph" completes to photo.jpg rather than photos/
        match = next((e for e in matches if not e.is_dir()), matches[0])
        return os.path.join(folder, match.name) + ("/" if match.is_dir() else "")


class PathInput(Input):
    """Path field with shell-style completion: Tab accepts the grey suggestion
    (→ too); with nothing to complete, Tab moves to the next field as usual."""

    BINDINGS = [Binding("tab", "complete", "Complete path", show=False)]

    def __init__(self, **kwargs):
        super().__init__(suggester=PathSuggester(), **kwargs)

    def action_complete(self) -> None:
        if self._suggestion and len(self._suggestion) > len(self.value):
            self.value = self._suggestion
            self.cursor_position = len(self.value)
        else:
            self.screen.focus_next()


class ImageTree(DirectoryTree):
    """Directory tree showing only folders and images."""

    def filter_paths(self, paths):
        return [p for p in paths if not p.name.startswith(".") and (p.is_dir() or is_image(p))]


class ImageBrowser(ModalScreen[str | None]):
    """Pick an image from a folder tree; returns its path, or None if cancelled."""

    BINDINGS = [
        Binding("escape", "dismiss(None)", "Cancel"),
        Binding("backspace", "parent", "Parent folder"),
    ]

    DEFAULT_CSS = """
    ImageBrowser {
        align: center middle;
    }
    #browser {
        width: 80%;
        height: 80%;
        border: round #ff9900;
        border-title-color: #ff9900;
        background: #0b0e14;
    }
    #browser-help {
        color: #4a5566;
        padding: 0 1;
    }
    ImageTree {
        background: #0b0e14;
    }
    """

    def __init__(self, start: str):
        super().__init__()
        start = Path(os.path.expanduser(start or ".")).resolve()
        self.start = start if start.is_dir() else start.parent if start.parent.is_dir() else Path.cwd()

    def compose(self) -> ComposeResult:
        with Vertical(id="browser"):
            yield ImageTree(self.start)
            yield Static("Enter open/select · Backspace parent folder · Esc cancel", id="browser-help")

    def on_mount(self) -> None:
        self.query_one("#browser").border_title = str(self.start)
        self.query_one(ImageTree).focus()

    def action_parent(self) -> None:
        tree = self.query_one(ImageTree)
        parent = Path(tree.path).parent
        tree.path = parent
        self.query_one("#browser").border_title = str(parent)

    def on_directory_tree_file_selected(self, event: DirectoryTree.FileSelected) -> None:
        self.dismiss(display_path(event.path))
