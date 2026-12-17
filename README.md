```
 ██████╗ ███████╗███╗   ███╗██████╗ ██████╗  █████╗ ███╗   ██╗██████╗ ████████╗
 ██╔══██╗██╔════╝████╗ ████║██╔══██╗██╔══██╗██╔══██╗████╗  ██║██╔══██╗╚══██╔══╝
 ██████╔╝█████╗  ██╔████╔██║██████╔╝██████╔╝███████║██╔██╗ ██║██║  ██║   ██║
 ██╔══██╗██╔══╝  ██║╚██╔╝██║██╔══██╗██╔══██╗██╔══██║██║╚██╗██║██║  ██║   ██║
 ██║  ██║███████╗██║ ╚═╝ ██║██████╔╝██║  ██║██║  ██║██║ ╚████║██████╔╝   ██║
 ╚═╝  ╚═╝╚══════╝╚═╝     ╚═╝╚═════╝ ╚═╝  ╚═╝╚═╝  ╚═╝╚═╝  ╚═══╝╚═════╝    ╚═╝
               [ by Matteo ]
```

Turn any image into ASCII art, Braille, mosaics, halftone or stained glass, with a live preview in your terminal.

![The same photo in all six styles](docs/demo.jpg)

## Install

Requires [uv](https://docs.astral.sh/uv/):

```sh
uv tool install git+https://github.com/mateuszoleksy/rembrandt
rembrandt
```

Or try it without installing: `uvx --from git+https://github.com/mateuszoleksy/rembrandt rembrandt`

## Usage

Run `rembrandt`, pick an image and a style, then press `Ctrl+G` to save.

| Key | Action |
| --- | --- |
| `Tab` | Complete the image path |
| `Ctrl+B` | Browse for an image |
| `Ctrl+G` | Render and save |
| `Ctrl+F` | Full-screen preview |
| `Z` | Preview: fit / actual size |
| `Ctrl+O` | Open the last result |
| `q` | Quit |

Or render from the command line:

```sh
rembrandt photo.jpg                       # → photo_ascii.png
rembrandt photo.jpg --style glass         # → photo_glass.png
rembrandt photo.jpg --style mosaic -w 60 --shape circle -o out.jpg
```

Styles: `ascii`, `braille`, `mosaic`, `adaptive`, `halftone`, `glass`. See `rembrandt --help` for all options.

## Development

```sh
uv run rembrandt   # run from source
uv run pytest      # run the tests
```

## License

Apache 2.0
