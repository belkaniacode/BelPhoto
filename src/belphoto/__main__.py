"""Точка входа BelPhoto: ``belphoto [путь_к_картинке]`` / ``python -m belphoto``."""

from __future__ import annotations

import argparse
import os
import sys
import threading
from pathlib import Path

from . import __version__
from .logging_conf import get_logger, setup_logging


def build_gapplication_argv(image: str | None) -> list[str]:
    """Собрать argv для GApplication (флаг HANDLES_OPEN).

    Файл передаётся абсолютным путём, чтобы работающий экземпляр получил
    его через do_open (повторный запуск/клик по фото), а имя файла не могло
    быть интерпретировано как CLI-опция. Пустой список — активация без файла.
    """
    if not image:
        return []
    path = str(Path(image).expanduser().resolve())
    return ["belphoto", path]


def configure_window_backend(environ=None) -> None:
    """Use KWin decorations on Plasma; GTK3 Wayland only provides CSD."""
    env = os.environ if environ is None else environ
    desktops = env.get("XDG_CURRENT_DESKTOP", "").upper().split(":")
    if "KDE" not in desktops:
        return
    # GTK3 cannot negotiate server-side decorations with KWin over Wayland.
    # XWayland gives KWin ownership of the frame, including theme/button sizes.
    if env.get("WAYLAND_DISPLAY") and env.get("DISPLAY"):
        env.setdefault("GDK_BACKEND", "x11")
    env.setdefault("GTK_CSD", "0")


def main(argv: list[str] | None = None) -> int:
    """Разобрать аргументы и запустить GTK-приложение."""
    parser = argparse.ArgumentParser(
        prog="belphoto",
        description="BelPhoto — просмотрщик фото и картинок с пометками и сохранением новой копией",
    )
    parser.add_argument("image", nargs="?", help="путь к открываемому изображению")
    parser.add_argument(
        "--version", action="version", version=f"BelPhoto {__version__}"
    )
    args = parser.parse_args(argv)

    setup_logging()
    log = get_logger(__name__)
    log.debug("[main] START image=%r", args.image)

    configure_window_backend()
    try:
        from .app import BelPhotoApplication
    except Exception as exc:  # noqa: BLE001 — отсутствие GTK/GDK — ожидаемая ошибка среды
        log.error("[main] не удалось инициализировать GTK: %s", exc)
        print(
            "BelPhoto требует GTK3 и PyGObject.\n"
            "Arch Linux: sudo pacman -S python-gobject gtk3 gdk-pixbuf2 python-cairo",
            file=sys.stderr,
        )
        return 1

    # Единственный экземпляр даже без D-Bus: claim решает forwarded/primary/exit;
    # окно создаётся только при primary (flock + каналы заняты нами).
    from . import single_instance

    message = (
        {"path": str(Path(args.image).expanduser().resolve())}
        if args.image
        else {"activate": True}
    )
    state, socks = single_instance.claim(message)
    if state != "primary":
        log.info("[main] экземпляр не primary (%s), выход без нового окна", state)
        return 0

    app = BelPhotoApplication()
    from gi.repository import GLib

    def _dispatch(msg: dict) -> bool:
        window = app._ensure_window()
        if msg.get("path"):
            window.open_path(msg["path"])
        window.present()
        return False

    def _reader(conn) -> None:
        # [FIX] чтение в потоке: молчащий коннектор не стопорит UI-цикл
        msg = single_instance.read_connection(conn)
        if msg:
            log.debug("[FIX] incoming: сообщение %r передано в UI-поток", msg)
            GLib.idle_add(_dispatch, msg)

    def _on_incoming(source, _cond) -> bool:
        try:
            conn, _ = source.accept()
        except OSError:
            return True
        threading.Thread(target=_reader, args=(conn,), daemon=True).start()
        return True

    for sock in socks:
        GLib.io_add_watch(sock, GLib.IO_IN, _on_incoming)
    log.info("[main] каналы экземпляра заняты (%d), слушаем новые запуски", len(socks))

    gargv = build_gapplication_argv(args.image)
    log.debug("[main] GApplication argv=%r", gargv)
    code = app.run(gargv)
    log.debug("[main] EXIT code=%s", code)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
