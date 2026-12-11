"""Настройка логирования BelPhoto.

Уровень управляется переменной окружения ``LOG_LEVEL`` (по умолчанию DEBUG)
и меняется без правки кода. Формат: ``[%(name)s.%(funcName)s] %(message)s``.
"""

from __future__ import annotations

import logging
import os
import sys

_FORMAT = "[%(name)s.%(funcName)s] %(message)s"
_DEFAULT_LEVEL = "DEBUG"


def setup_logging() -> None:
    """Инициализировать корневой логгер (stderr) уровнем из LOG_LEVEL."""
    level_name = os.environ.get("LOG_LEVEL", _DEFAULT_LEVEL).strip().upper()
    level = getattr(logging, level_name, None)
    if not isinstance(level, int):
        # Неизвестное имя уровня — предупреждаем и используем DEBUG.
        logging.basicConfig(level=logging.DEBUG, format=_FORMAT, stream=sys.stderr)
        logging.getLogger(__name__).warning(
            "[setup_logging] неизвестный LOG_LEVEL=%r, используется DEBUG", level_name
        )
        return
    logging.basicConfig(level=level, format=_FORMAT, stream=sys.stderr)
    logging.getLogger(__name__).debug(
        "[setup_logging] уровень логирования=%s (LOG_LEVEL=%r)",
        logging.getLevelName(level),
        level_name,
    )


def get_logger(name: str) -> logging.Logger:
    """Вернуть именованный логгер модуля."""
    return logging.getLogger(name)
