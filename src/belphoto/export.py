"""Экспорт изображения с аннотациями в НОВУЮ копию.

Оригинал никогда не открывается на запись и не перезаписывается.
Запись атомарная: временный файл в той же папке + rename.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from .logging_conf import get_logger

log = get_logger(__name__)

_JPEG_EXTS = {".jpg", ".jpeg"}


def build_copy_path(src: Path | str) -> Path:
    """Путь новой копии: ``<stem>_edited<ext>``; коллизии — ``_edited_1`` и т.д.

    PNG остаётся PNG, JPEG остаётся JPEG; прочие форматы сохраняются как PNG.
    """
    src = Path(src)
    ext = src.suffix.lower()
    out_ext = ext if ext in _JPEG_EXTS or ext == ".png" else ".png"
    stem = src.stem
    candidate = src.parent / f"{stem}_edited{out_ext}"
    i = 1
    while candidate.exists():
        candidate = src.parent / f"{stem}_edited_{i}{out_ext}"
        i += 1
    log.debug("[build_copy_path] src=%s -> %s", src, candidate)
    return candidate


def render_surface(pixbuf, layer, opaque=False):
    """Render without modifying the source, preserving alpha except for JPEG."""
    import cairo
    import gi
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk

    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, pixbuf.get_width(), pixbuf.get_height())
    cr = cairo.Context(surface)
    if opaque:
        cr.set_source_rgb(1, 1, 1)
        cr.paint()
    Gdk.cairo_set_source_pixbuf(cr, pixbuf, 0, 0)
    cr.paint()
    layer.draw(cr, pixbuf)
    return surface


def flatten_pixbuf(pixbuf, layer):
    import gi
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk

    surface = render_surface(pixbuf, layer)
    return Gdk.pixbuf_get_from_surface(surface, 0, 0, surface.get_width(), surface.get_height())


def save_annotated(pixbuf, layer, dest: Path | str) -> Path:
    """Свести pixbuf и аннотации и сохранить в ``dest`` (новый файл).

    :raises FileExistsError: ``dest`` уже существует — копия не перезаписывает
        существующие файлы (в т.ч. оригинал).
    :raises OSError: сбой записи (лог ERROR с контекстом).
    """
    dest = Path(dest)
    log.debug(
        "[save_annotated] START dest=%s аннотаций=%d", dest, len(layer)
    )
    if dest.exists():
        log.error("[save_annotated] отказ: файл уже существует: %s", dest)
        raise FileExistsError(f"Файл уже существует, перезапись запрещена: {dest}")
    try:
        import cairo
        import gi

        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk
    except (ImportError, ValueError) as exc:
        log.error("[save_annotated] Cairo/GDK недоступны: %s", exc)
        raise OSError("Для сохранения нужны python-cairo и python-gobject (GDK)") from exc

    surface = render_surface(pixbuf, layer, opaque=dest.suffix.lower() in _JPEG_EXTS)
    width, height = surface.get_width(), surface.get_height()
    log.debug(
        "[save_annotated] flatten %dx%d, аннотаций=%d", width, height, len(layer)
    )

    ext = dest.suffix.lower()
    tmp = tempfile.NamedTemporaryFile(
        dir=dest.parent, prefix=".belphoto-", suffix=ext, delete=False
    )
    tmp_path = Path(tmp.name)
    tmp.close()
    try:
        if ext in _JPEG_EXTS:
            out_pixbuf = Gdk.pixbuf_get_from_surface(surface, 0, 0, width, height)
            # Some JPEG encoders reject RGBA even when every pixel is opaque.
            if out_pixbuf.get_has_alpha():
                from gi.repository import GdkPixbuf
                rgb = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, width, height)
                out_pixbuf.composite(rgb, 0, 0, width, height, 0, 0, 1, 1,
                                     GdkPixbuf.InterpType.NEAREST, 255)
                out_pixbuf = rgb
            out_pixbuf.savev(str(tmp_path), "jpeg", ["quality"], ["90"])
            log.debug("[save_annotated] кодирование jpeg quality=90")
        else:
            surface.write_to_png(str(tmp_path))
            log.debug("[save_annotated] кодирование png")
        # Publish atomically without replacing a file created after our check.
        os.link(tmp_path, dest)
        tmp_path.unlink()
    except Exception as exc:
        log.error("[save_annotated] сбой записи %s: %s", dest, exc)
        tmp_path.unlink(missing_ok=True)
        raise
    log.info("[save_annotated] сохранена копия %s (%dx%d)", dest, width, height)
    return dest
