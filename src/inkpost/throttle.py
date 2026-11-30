"""Failure counters for the console and the OAuth endpoints.

Console logins and the consent page do not share a bucket. A public client that
can reach the consent page must not be able to lock the LAN console.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

LOGIN_LIMIT = 5
LOGIN_WINDOW = 10 * 60
CONSENT_GLOBAL_LIMIT = 20
_SCRYPT_CONCURRENCY = 2

_guard = threading.Lock()
_by_directory: dict[str, LoginThrottle] = {}


class LoginThrottle:
    """Count events per named bucket inside one process."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._failures: dict[str, list[float]] = {}
        self._scrypt = threading.BoundedSemaphore(_SCRYPT_CONCURRENCY)

    def reserve(self, bucket: str) -> bool:
        """Record an attempt. False means this bucket is already over the login limit."""
        return self.allow(bucket, LOGIN_LIMIT)

    def allow(self, bucket: str, limit: int) -> bool:
        """Record an event. False means the bucket is already at ``limit``."""
        now = time.monotonic()
        with self._lock:
            recent = [
                stamp for stamp in self._failures.get(bucket, []) if now - stamp < LOGIN_WINDOW
            ]
            if len(recent) >= limit:
                self._failures[bucket] = recent
                return False
            recent.append(now)
            self._failures[bucket] = recent
            return True

    def blocked(self, bucket: str, limit: int) -> bool:
        """True when this bucket is already at ``limit``. Does not record a new event."""
        now = time.monotonic()
        with self._lock:
            recent = [
                stamp for stamp in self._failures.get(bucket, []) if now - stamp < LOGIN_WINDOW
            ]
            self._failures[bucket] = recent
            return len(recent) >= limit

    def add_failure(self, bucket: str) -> None:
        now = time.monotonic()
        with self._lock:
            recent = [
                stamp for stamp in self._failures.get(bucket, []) if now - stamp < LOGIN_WINDOW
            ]
            recent.append(now)
            self._failures[bucket] = recent

    def clear(self, bucket: str) -> None:
        with self._lock:
            self._failures.pop(bucket, None)

    @contextmanager
    def slot(self) -> Iterator[None]:
        self._scrypt.acquire()
        try:
            yield
        finally:
            self._scrypt.release()

    def try_slot(self) -> bool:
        """Take a scrypt slot without waiting. False means the pool is busy."""
        return self._scrypt.acquire(blocking=False)

    def release_slot(self) -> None:
        self._scrypt.release()


def throttle_for(directory: Path) -> LoginThrottle:
    """One counter per data directory, shared inside this process."""
    key = str(directory.expanduser().resolve())
    with _guard:
        found = _by_directory.get(key)
        if found is None:
            found = LoginThrottle()
            _by_directory[key] = found
        return found
