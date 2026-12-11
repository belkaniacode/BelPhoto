"""Загрузка изображений через GdkPixbuf с EXIF-ориентацией.

GTK-зависимости импортируются лениво (внутри функций), чтобы модуль можно
было импортировать и тестировать в среде без GTK.
"""

from __future__ import annotations

from pathlib import Path

from .logging_conf import get_logger

log = get_logger(__name__)


class ImageLoadError(Exception):
    """Не удалось загрузить изображение (битый файл, нет плагина формата и т.п.)."""


def load_image(path: Path | str):
    """Загрузить изображение и вернуть ``GdkPixbuf.Pixbuf``.

    Анимированный GIF загружается как первый кадр (поведение
    ``Pixbuf.new_from_file``). EXIF-ориентация применяется автоматически.

    :raises ImageLoadError: файл не существует, повреждён или формат не
        поддерживается (например, WebP без ``webp-pixbuf-loader``).
    """
    path = Path(path)
    log.debug("[load_image] START path=%s", path)
    if not path.is_file():
        log.warning("[load_image] файл не найден: %s", path)
        raise ImageLoadError(f"Файл не найден: {path}")
    try:
        import gi

        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import GdkPixbuf
    except (ImportError, ValueError) as exc:
        log.error("[load_image] GdkPixbuf недоступен: %s", exc)
        raise ImageLoadError(
            "GdkPixbuf недоступен: установите python-gobject и gdk-pixbuf2"
        ) from exc
    try:
        pixbuf = GdkPixbuf.Pixbuf.new_from_file(str(path))
        oriented = pixbuf.apply_embedded_orientation()
        if oriented is not None:
            pixbuf = oriented
    except Exception as exc:  # noqa: BLE001 — GLib.Error и ошибки плагинов
        log.warning("[load_image] ошибка загрузки %s: %s", path, exc)
        raise ImageLoadError(
            f"Не удалось загрузить «{path.name}»: {exc}. "
            "Возможно, файл повреждён или не поддерживается формат "
            "(для WebP нужен пакет webp-pixbuf-loader)."
        ) from exc
    log.info(
        "[load_image] загружено %s (%dx%d)",
        path.name,
        pixbuf.get_width(),
        pixbuf.get_height(),
    )
    log.debug("[load_image] EXIT path=%s", path)
    return pixbuf
