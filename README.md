# BelPhoto

An image viewer and annotation editor for Arch Linux, built with Python and GTK 3.
Browse images in a folder, zoom, rotate, crop, and add arrows, shapes, text,
emoji or redactions. Save edits as a new PNG or JPEG copy; originals are not overwritten.

The interface is currently in Russian.

## Screenshots

**View images**

![BelPhoto viewing a snowy forest under the northern lights](docs/images/01-viewer.png)

**Edit mode**

![BelPhoto editor with a city portrait and its tools, colors and size controls](docs/images/02-editor.png)

**Arrows, shapes and text**

![BelPhoto showing a golden retriever with an arrow, an ellipse and a text annotation](docs/images/03-annotations.png)

## Install on Arch Linux

Download the latest `.pkg.tar.zst` from [Releases](https://github.com/belkaniacode/BelPhoto/releases), then run:

```bash
sudo pacman -U ./belphoto-*.pkg.tar.zst
```

Or build from source:

```bash
sudo pacman -S --needed base-devel git python-build python-installer python-setuptools python-wheel
git clone https://github.com/belkaniacode/BelPhoto.git
cd BelPhoto
makepkg -si
```

Optional: `noto-fonts-emoji` for color emoji and `webp-pixbuf-loader` for WebP.

## Use

```bash
belphoto path/to/image.jpg
```

- Left / Right: browse the folder. Mouse wheel: zoom.
- `E`: toggle editing. `Esc`: cancel or leave editing.
- `Ctrl+Z` / `Ctrl+Shift+Z`: undo / redo.
- `Ctrl+S`: save a copy. `Ctrl+Shift+S`: choose a new output path.
- `Ctrl+C` / `Ctrl+V`: copy / paste an image. `F11`: fullscreen.

Supported input formats depend on installed GdkPixbuf decoders. Animated images
are shown as a still frame. Other operating systems have not been tested.

## Development

```bash
PYTHONPATH=src python -m belphoto
PYTHONPATH=src python -m unittest discover -s tests -q
```

GTK integration tests require a graphical session.
