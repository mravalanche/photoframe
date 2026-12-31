"""A bounded on-disk cache for provider originals.

The cache is provider-neutral: callers use a stable provider/photo identifier and
the provider remains responsible for acquiring a missing original.  Files are
evicted least-recently-used before a write, so a temporary large asset cannot
silently grow an SD card without bound.
"""

from __future__ import annotations

import errno
import hashlib
import os
import shutil
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from threading import RLock

from .persistence import atomic_write

DECODABILITY_VERSION = "v3"


@dataclass(frozen=True)
class CacheStats:
    files: int
    bytes: int


class PhotoCache:
    def __init__(self, data_dir: Path, max_bytes: int) -> None:
        self.path = data_dir / "photo-cache"
        self.max_bytes = max_bytes
        self._lock = RLock()
        self._verified: dict[Path, int] = {}
        self._evict_until(max_bytes, exclude=Path())

    @staticmethod
    def _name(key: str) -> str:
        return hashlib.sha256(key.encode()).hexdigest() + ".image"

    def _file(self, key: str) -> Path:
        name = self._name(key)
        return self.path / name[:2] / name

    def _decodability_file(self, key: str) -> Path:
        return self._file(key).with_suffix(".decodable")

    def get(self, key: str, *, max_bytes: int | None = None) -> bytes | None:
        with self._lock:
            path = self._file(key)
            try:
                # Older installations may have cached originals before the
                # download limit existed. Never allocate those entire files.
                if max_bytes is not None and path.stat().st_size > max_bytes:
                    return None
                content = path.read_bytes()
                # atime is unreliable on many Pi filesystems; use mtime as an
                # LRU marker instead, without changing the file contents.
                verified = self._verified.get(path) == path.stat().st_ctime_ns
                os.utime(path, None)
                if verified:
                    self._verified[path] = path.stat().st_ctime_ns
                return content
            except FileNotFoundError:
                return None

    def intact(self, key: str) -> bool:
        """Check each file once after restart and after any subsequent change."""
        with self._lock:
            path = self._file(key)
            try:
                info = path.stat()
                if not 0 < info.st_size <= 32 * 1024 * 1024:
                    return False
                if self._verified.get(path) == info.st_ctime_ns:
                    return True
                expected = path.with_suffix(".sha256").read_text(encoding="ascii")
                if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                    return False
                self._verified[path] = info.st_ctime_ns
                return True
            except (OSError, UnicodeError):
                return False

    def adopt_legacy(self, key: str, check: Callable[[bytes], bool]) -> bool:
        """Upgrade a pre-integrity cache entry only after a full decode."""
        with self._lock:
            path = self._file(key)
            if not path.exists() or path.with_suffix(".sha256").exists():
                return False
            source = self.get(key, max_bytes=32 * 1024 * 1024)
            if not source or not check(source):
                return False
            atomic_write(
                path.with_suffix(".sha256"), hashlib.sha256(source).hexdigest().encode(), mode=0o600
            )
            self._verified[path] = path.stat().st_ctime_ns
            return True

    def retain(self, keys: set[str]) -> None:
        names = {self._name(key) for key in keys}
        with self._lock:
            for path in self.path.rglob("*.image"):
                if path.name not in names:
                    path.unlink(missing_ok=True)
                    path.with_suffix(".sha256").unlink(missing_ok=True)
                    self._verified.pop(path, None)

    def stats(self) -> CacheStats:
        with self._lock:
            try:
                entries = [p for p in self.path.rglob("*.image") if p.is_file()]
            except FileNotFoundError:
                return CacheStats(0, 0)
            return CacheStats(len(entries), sum(p.stat().st_size for p in entries))

    def put(self, key: str, content: bytes, *, evict: bool = True) -> None:
        with self._lock:
            if not evict and self.stats().bytes + len(content) > self.max_bytes:
                return
            self._put(key, content)

    def decodability(self, key: str) -> bool | None:
        """Return a persisted pipeline verdict without touching the cached original."""
        with self._lock:
            try:
                value = self._decodability_file(key).read_text(encoding="ascii").strip()
            except (FileNotFoundError, UnicodeError):
                return None
            return {
                f"supported-{DECODABILITY_VERSION}": True,
                f"unsupported-{DECODABILITY_VERSION}": False,
            }.get(value)

    def set_decodability(self, key: str, supported: bool) -> None:
        """Persist an atomic, compact verdict for an immutable provider asset ID."""
        with self._lock:
            target = self._decodability_file(key)
            verdict = "supported" if supported else "unsupported"
            atomic_write(target, f"{verdict}-{DECODABILITY_VERSION}".encode("ascii"))

    def set_max_bytes(self, value: int) -> None:
        with self._lock:
            if self.max_bytes == value:
                return
            self.max_bytes = value
            self._evict_until(value, exclude=Path())

    def clear(self) -> None:
        """Atomically detach the complete cache before removing its contents."""
        with self._lock:
            self._verified.clear()
            # A prior interrupted reset may have detached the cache before its
            # recursive removal failed. Retrying reset must finish that cleanup.
            for detached in self.path.parent.glob(f".{self.path.name}.reset-*"):
                self._remove_detached(detached)
            if not self.path.exists():
                return
            detached = self.path.with_name(f".{self.path.name}.reset-{uuid.uuid4().hex}")
            os.replace(self.path, detached)
            self._remove_detached(detached)

    @staticmethod
    def _remove_detached(path: Path) -> None:
        """Remove detached cache data, tolerating entries already removed."""

        def ignore_missing(_function: object, _path: str, error: BaseException) -> None:
            transient = isinstance(error, FileNotFoundError) or (
                isinstance(error, OSError) and error.errno == errno.ENOTEMPTY
            )
            if not transient:
                raise error

        # Cloud-backed Windows folders can briefly restore a directory entry
        # while its contents are being removed. Retry that transient state,
        # then use a strict final pass so persistent failures remain visible.
        for _attempt in range(4):
            shutil.rmtree(path, onexc=ignore_missing)
            if not path.exists():
                return
        shutil.rmtree(path)

    def _put(self, key: str, content: bytes) -> None:
        if len(content) > self.max_bytes:
            # An original larger than the complete cache cannot be safely kept.
            return
        target = self._file(key)
        existing = target.stat().st_size if target.exists() else 0
        self._evict_until(self.max_bytes - len(content) + existing, exclude=target)
        atomic_write(target, content, mode=0o600)
        atomic_write(
            target.with_suffix(".sha256"), hashlib.sha256(content).hexdigest().encode(), mode=0o600
        )
        self._verified[target] = target.stat().st_ctime_ns

    def _evict_until(self, permitted_bytes: int, exclude: Path) -> None:
        stats = self.stats()
        if stats.bytes <= permitted_bytes:
            return
        files = sorted(
            (p for p in self.path.rglob("*.image") if p != exclude),
            key=lambda p: p.stat().st_mtime,
        )
        remaining = stats.bytes
        for path in files:
            if remaining <= permitted_bytes:
                break
            try:
                size = path.stat().st_size
                path.unlink()
                path.with_suffix(".sha256").unlink(missing_ok=True)
                self._verified.pop(path, None)
                remaining -= size
            except FileNotFoundError:
                pass
