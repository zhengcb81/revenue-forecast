"""File acquisition and atomic replacement for RF-owned durable artifacts."""

from collections.abc import Iterator
from contextlib import contextmanager, suppress
import errno
import math
import os
from pathlib import Path
import stat
import time
from typing import BinaryIO, Callable
from uuid import uuid4


def native_path(path: Path) -> Path:
    """Address the same file in the Windows extended namespace, including UNC paths."""
    if os.name != "nt":
        return path
    absolute = os.path.abspath(path)
    if absolute.startswith(("\\\\?\\", "\\\\.\\")):
        return Path(absolute)
    if absolute.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + absolute[2:])
    return Path("\\\\?\\" + absolute)


def _ordinary_file(info: os.stat_result) -> bool:
    return stat.S_ISREG(info.st_mode) and not (
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _regular_leaf(path: Path) -> os.stat_result:
    info = path.lstat()
    if not _ordinary_file(info):
        raise OSError(errno.EINVAL, "owner path must have an ordinary file leaf")
    return info


def open_regular_file(path: Path, *, append: bool = False) -> BinaryIO:
    """Open the configured leaf without reading or writing an unverified file."""
    path = native_path(path)
    flags = (os.O_RDWR | os.O_APPEND) if append else os.O_RDONLY
    flags |= getattr(os, "O_BINARY", 0)
    if os.name == "posix":
        flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    before: os.stat_result | None
    fd = None
    try:
        before = _regular_leaf(path)
    except FileNotFoundError:
        if not append:
            raise
        before = None
        try:
            fd = os.open(path, flags | os.O_CREAT | os.O_EXCL, 0o666)
        except FileExistsError:
            # A peer may have created the outbox before this exclusive open.
            # Reacquire that ordinary file once with the existing-file flags.
            before = _regular_leaf(path)

    # Parents may intentionally be configured aliases. Compare the leaf
    # before and after opening and never use the descriptor for I/O first.
    if fd is None:
        fd = os.open(path, flags)
    try:
        opened = os.fstat(fd)
        after = path.lstat()
        if (not _ordinary_file(opened) or not _ordinary_file(after)
                or not os.path.samestat(opened, after)
                or (before is not None and not os.path.samestat(before, opened))):
            raise OSError(errno.EAGAIN, "owner file identity changed while opening")
        return os.fdopen(fd, "a+b" if append else "rb")
    except BaseException:
        os.close(fd)
        raise


def separate_partial_line(stream: BinaryIO) -> None:
    """Preserve the previous bytes before a lock-protected append."""
    if stream.seek(0, os.SEEK_END):
        stream.seek(-1, os.SEEK_END)
        if stream.read(1) != b"\n":
            stream.write(b"\n")


@contextmanager
def _staged_file(path: Path, data: bytes) -> Iterator[tuple[Path, Path]]:
    path = native_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".rf-{uuid4().hex}.tmp")
    try:
        with temporary.open("xb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        yield temporary, path
    finally:
        with suppress(OSError):
            temporary.unlink(missing_ok=True)


def _validate_positive_float(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite positive number")
    try:
        numeric = float(value)
    except OverflowError as exc:
        raise ValueError(f"{name} exceeds finite float range") from exc
    if not math.isfinite(numeric) or numeric <= 0.0:
        raise ValueError(f"{name} must be a finite positive number")
    return numeric


def _validate_retry_bounds(
    max_attempts: int, base_delay: float, max_delay: float,
) -> tuple[int, float, float]:
    if isinstance(max_attempts, bool) or not isinstance(max_attempts, int) or max_attempts <= 0:
        raise ValueError("max_attempts must be a positive integer")
    valid_base = _validate_positive_float(base_delay, "base_delay")
    valid_max = _validate_positive_float(max_delay, "max_delay")
    return max_attempts, valid_base, valid_max


def replace_file_bytes(
    path: Path,
    data: bytes,
    *,
    before_replace: Callable[[], object] | None = None,
    max_attempts: int = 5,
    base_delay: float = 0.01,
    max_delay: float = 0.5,
) -> None:
    """Prepare complete bytes in the same directory, then publish atomically."""
    attempts, valid_base, valid_max = _validate_retry_bounds(max_attempts, base_delay, max_delay)
    with _staged_file(path, data) as (temporary, destination):
        if before_replace is not None:
            before_replace()
        _replace(
            temporary,
            destination,
            max_attempts=attempts,
            base_delay=valid_base,
            max_delay=valid_max,
        )


def create_file_bytes(
    path: Path, data: bytes, *, before_create: Callable[[], object] | None = None,
) -> None:
    """Publish complete bytes once. An existing destination raises FileExistsError."""
    with _staged_file(path, data) as (temporary, destination):
        if before_create is not None:
            before_create()
        if os.name == "nt":
            # Windows rename never replaces an existing destination.
            os.rename(temporary, destination)
        else:
            os.link(temporary, destination, follow_symlinks=False)


def _is_existing_dir(path: Path) -> bool:
    try:
        return stat.S_ISDIR(os.lstat(path).st_mode)
    except OSError:
        return False


def _is_windows_platform() -> bool:
    return os.name == "nt"


def _is_transient_win_replace_error(exc: PermissionError, path: Path) -> bool:
    if not _is_windows_platform():
        return False
    winerror = getattr(exc, "winerror", None)
    if winerror not in (5, 32, 33):
        return False
    if winerror == 5 and _is_existing_dir(path):
        return False
    return True


def _replace(
    temporary: Path,
    path: Path,
    *,
    max_attempts: int = 5,
    base_delay: float = 0.01,
    max_delay: float = 0.5,
) -> None:
    # Windows readers may briefly hold the old or new name without delete
    # sharing. Keep the same fully-written replacement while the handle closes.
    attempts, valid_base, valid_max = _validate_retry_bounds(max_attempts, base_delay, max_delay)
    delay = min(valid_base, valid_max)
    for attempt in range(attempts):
        try:
            os.replace(temporary, path)
        except PermissionError as exc:
            if attempt + 1 >= attempts or not _is_transient_win_replace_error(exc, path):
                raise
            time.sleep(delay)
            delay = min(delay * 2.0, valid_max)
        else:
            return
