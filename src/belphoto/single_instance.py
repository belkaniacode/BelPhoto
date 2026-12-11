"""Единственный экземпляр через Unix-socket (fallback без D-Bus).

GApplication уникален только при рабочем D-Bus session bus; без него каждый
запуск становится primary и плодит окна. Локальный socket гарантирует один
экземпляр независимо от D-Bus: второй процесс пересылает путь/активацию
первому и завершается.
"""

from __future__ import annotations

import atexit
import fcntl
import json
import os
import socket
import struct
import time
from pathlib import Path

from .logging_conf import get_logger

log = get_logger(__name__)


def socket_path(runtime: str | None = None) -> Path:
    """Стабильный путь, НЕ зависящий от env (XDG_RUNTIME_DIR/TMPDIR).

    Запуск из файлового менеджера может иметь очищенное окружение, а из
    терминала — полное; разные пути socket давали два primary-экземпляра
    и два окна одного билда. /tmp общий для сессий пользователя.
    """
    base = runtime or "/tmp"
    return Path(base) / f"belphoto-{os.getuid()}.sock"


def candidate_paths() -> list[Path]:
    """Стабильный путь + legacy-путь XDG (экземпляры билдов ≤15)."""
    paths = [socket_path()]
    xdg = os.environ.get("XDG_RUNTIME_DIR")
    if xdg:
        legacy = Path(xdg) / f"belphoto-{os.getuid()}.sock"
        if legacy not in paths:
            paths.append(legacy)
    return paths


def lock_path() -> Path:
    """Lock-файл в $HOME/.cache: одинаков для FM/терминала/любого env.

    flock держится ядром до смерти процесса — не зависит от socket-путей,
    abstract-namespace, PrivateTmp и очищенного окружения.
    """
    base = Path.home() / ".cache" / "belphoto"
    base.mkdir(parents=True, exist_ok=True)
    return base / f"instance-{os.getuid()}.lock"


_lock_fd: int | None = None


def acquire_lock() -> int | None:
    """Эксклюзивный flock на время жизни процесса. None — экземпляр уже жив."""
    global _lock_fd
    fd = os.open(str(lock_path()), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    _lock_fd = fd

    def _release() -> None:
        try:
            os.close(fd)
        except OSError:
            pass  # уже закрыт вручную (тесты/явный shutdown)

    atexit.register(_release)
    return fd


def release_lock() -> None:
    """Явное освобождение flock (тесты/корректный shutdown)."""
    global _lock_fd
    if _lock_fd is not None:
        try:
            os.close(_lock_fd)
        except OSError:
            pass
        _lock_fd = None


def abstract_name() -> str:
    """Abstract-namespace socket: не зависит от ФС/env/PrivateTmp вовсе."""
    return f"\0belphoto-{os.getuid()}"


def _connect(target: str) -> socket.socket | None:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(0.5)
    try:
        sock.connect(target)
        return sock
    except OSError:
        sock.close()
        return None


def try_forward(message: dict, path: Path | None = None) -> bool:
    """Переслать сообщение работающему экземпляру. False — никто не слушает."""
    if path is not None:
        targets = [str(path)]
    else:
        targets = [abstract_name()] + [str(p) for p in candidate_paths()]
    for target in targets:
        sock = _connect(target)
        if sock is None:
            continue
        try:
            sock.sendall((json.dumps(message) + "\n").encode("utf-8"))
            return True
        except OSError:
            continue
        finally:
            sock.close()
    return False


def _cleanup(path: Path, sock: socket.socket) -> None:
    try:
        sock.close()
    finally:
        path.unlink(missing_ok=True)


def listen(path: Path | None = None) -> socket.socket | None:
    """Занять socket экземпляра. None — уже слушает живой процесс."""
    p = Path(path or socket_path())
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.bind(str(p))
    except OSError:
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        probe.settimeout(0.5)
        try:
            probe.connect(str(p))
        except OSError:
            # мёртвый socket после краха — убираем и занимаем
            p.unlink(missing_ok=True)
            sock.bind(str(p))
        else:
            probe.close()
            sock.close()
            return None
        finally:
            probe.close()
    sock.listen(4)
    sock.setblocking(False)
    try:
        os.chmod(p, 0o600)  # socket только владельцу
    except OSError:
        pass
    atexit.register(_cleanup, p, sock)
    return sock


def listen_abstract() -> socket.socket | None:
    """Занять abstract-socket экземпляра. None — уже слушает живой процесс."""
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.bind(abstract_name())
    except OSError:
        sock.close()
        return None
    sock.listen(4)
    sock.setblocking(False)
    return sock


def listen_all() -> list[socket.socket]:
    """Все каналы экземпляра: abstract (основной) + файловый (legacy ≤17)."""
    socks = []
    abstract = listen_abstract()
    if abstract is not None:
        socks.append(abstract)
    file_sock = listen()
    if file_sock is not None:
        socks.append(file_sock)
    return socks


def read_connection(conn: socket.socket) -> dict | None:
    """Прочитать JSON-строку от пира, проверив его uid (SO_PEERCRED).

    Abstract-socket не имеет прав ФС: без проверки uid любой локальный
    процесс мог бы прислать путь и открыть файл в окне владельца.
    Вызывается ИЗ ПОТОКА, чтобы recv не стопорил UI-цикл GLib.
    """
    with conn:
        try:
            cred = conn.getsockopt(
                socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")
            )
            _pid, uid, _gid = struct.unpack("3i", cred)
            if uid != os.getuid():
                log.warning(
                    "[FIX] read_connection: чужой uid=%s (ожидался %s) — отклонено",
                    uid, os.getuid(),
                )
                return None
        except (OSError, struct.error):
            log.debug("[FIX] read_connection: SO_PEERCRED недоступен, пропуск проверки")
        conn.settimeout(0.5)
        data = b""
        try:
            while not data.endswith(b"\n"):
                chunk = conn.recv(4096)
                if not chunk:
                    break
                data += chunk
        except OSError as exc:
            log.warning("[FIX] read_connection: ошибка чтения: %s", exc)
            return None
    try:
        msg = json.loads(data.decode("utf-8") or "{}")
    except ValueError:
        log.warning("[FIX] read_connection: не-JSON сообщение отброшено")
        return None
    log.debug("[FIX] read_connection: принято сообщение %r", msg)
    return msg


def read_message(sock: socket.socket) -> dict | None:
    """Принять соединение и прочитать JSON-строку сообщения."""
    try:
        conn, _ = sock.accept()
    except OSError:
        return None
    return read_connection(conn)


def claim(message: dict) -> tuple[str, list[socket.socket]]:
    """Рубеж единственного экземпляра: 'forwarded' | 'primary' | 'exit'.

    Окно создаётся ТОЛЬКО при 'primary'. Если каналы заняты живым процессом
    без flock (билды ≤19), а forward не удался — выходим без окна, а не
    плодим дубль рядом со старым экземпляром.
    """
    log.debug("[FIX] claim: вход message=%r", message)
    if try_forward(message):
        log.info("[FIX] claim: сообщение переслано работающему экземпляру")
        return "forwarded", []
    lock = acquire_lock()
    if lock is None:
        for _ in range(5):
            if try_forward(message):
                log.info("[FIX] claim: lock занят, сообщение переслано")
                return "forwarded", []
            time.sleep(0.2)
        log.warning("[FIX] claim: lock занят, forward не удался — выход без окна")
        return "exit", []
    try:
        socks = listen_all()
    except OSError as exc:
        log.warning("[FIX] claim: socket экземпляра недоступен: %s", exc)
        socks = []
    if not socks:
        for _ in range(5):
            if try_forward(message):
                log.info("[FIX] claim: каналы заняты, сообщение переслано")
                return "forwarded", []
            time.sleep(0.2)
        log.warning("[FIX] claim: каналы заняты, forward не удался — выход без окна")
        return "exit", []
    log.info("[FIX] claim: primary, каналов=%d", len(socks))
    return "primary", socks
