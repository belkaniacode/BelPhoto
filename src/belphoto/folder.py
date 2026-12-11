"""Сканирование папки и навигация по соседним изображениям.

Естественная сортировка по имени без учёта регистра; границы без зацикливания.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from .logging_conf import get_logger

log = get_logger(__name__)

#: Baseline formats remain available even in a headless installation.
IMAGE_EXTENSIONS = frozenset(
    {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tif", ".tiff"}
)


@lru_cache(maxsize=1)
def _image_extensions() -> frozenset[str]:
    """Add only formats advertised by installed GdkPixbuf decoders."""
    extensions = set(IMAGE_EXTENSIONS)
    try:
        import gi

        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import GdkPixbuf

        for image_format in GdkPixbuf.Pixbuf.get_formats():
            if not image_format.is_disabled():
                extensions.update(
                    "." + extension.lower().lstrip(".")
                    for extension in image_format.get_extensions()
                )
    except (ImportError, ValueError, AttributeError, RuntimeError) as exc:
        log.debug("[list_images] format detection unavailable: %s", exc)
    return frozenset(extensions)


def _natural_key(path: Path):
    # Tagged ASCII digit runs avoid mixed int/string comparisons and int limits.
    parts = tuple(
        (1, len(part.lstrip("0") or "0"), part.lstrip("0") or "0")
        if part.isascii() and part.isdigit() else (0, part)
        for part in re.split(r"([0-9]+)", path.name.casefold())
    )
    return parts, path.name

# Кэш сканирования папки: directory -> (mtime_ns, images).
# Инвалидация по mtime каталога (меняется при добавлении/удалении/переименовании
# файлов) — один stat вместо полного iterdir+sort на каждый шаг навигации.
_CACHE: dict[Path, tuple[int, list[Path]]] = {}
_CACHE_MAX = 32


def list_images(directory: Path | str) -> list[Path]:
    """Вернуть изображения папки в естественном порядке без учёта регистра.

    Результат кэшируется по mtime каталога. Несуществующая папка / папка без
    картинок -> пустой список (WARN).
    """
    directory = Path(directory)
    log.debug("[list_images] START dir=%s", directory)
    if not directory.is_dir():
        log.warning("[list_images] папка недоступна: %s", directory)
        return []
    try:
        mtime = directory.stat().st_mtime_ns
    except OSError as exc:
        log.warning("[list_images] не удалось прочитать папку %s: %s", directory, exc)
        return []
    hit = _CACHE.get(directory)
    if hit is not None and hit[0] == mtime:
        log.debug("[list_images] cache hit dir=%s найдено=%d", directory, len(hit[1]))
        return hit[1]
    try:
        entries = list(directory.iterdir())
    except OSError as exc:
        log.warning("[list_images] не удалось прочитать папку %s: %s", directory, exc)
        return []
    extensions = _image_extensions()
    images = [
        p
        for p in entries
        if p.is_file() and p.suffix.lower() in extensions
    ]
    images.sort(key=_natural_key)
    if len(_CACHE) >= _CACHE_MAX:
        _CACHE.clear()
    _CACHE[directory] = (mtime, images)
    log.debug("[list_images] EXIT dir=%s найдено=%d (scan)", directory, len(images))
    return images


def neighbors(
    current: Path | str,
) -> tuple[int, int, Path | None, Path | None]:
    """Вернуть ``(index, total, prev_path, next_path)`` для файла в его папке.

    ``index`` — 0-based позиция текущего файла в списке изображений папки
    (``-1``, если файл не входит в список). На краях списка prev/next = None
    (без зацикливания).
    """
    current = Path(current)
    log.debug("[neighbors] START current=%s", current)
    images = list_images(current.parent)
    total = len(images)
    index = -1
    for i, p in enumerate(images):
        if p == current:
            index = i
            break
    if index == -1:
        log.warning(
            "[neighbors] файл не найден среди изображений папки: %s (всего=%d)",
            current,
            total,
        )
        return -1, total, None, None
    prev_path = images[index - 1] if index > 0 else None
    next_path = images[index + 1] if index + 1 < total else None
    log.debug(
        "[neighbors] EXIT index=%d total=%d prev=%s next=%s",
        index,
        total,
        prev_path.name if prev_path else None,
        next_path.name if next_path else None,
    )
    return index, total, prev_path, next_path
