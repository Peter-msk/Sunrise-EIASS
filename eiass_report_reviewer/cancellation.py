# -*- coding: utf-8 -*-
from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass


@dataclass(frozen=True)
class CancellationSnapshot:
    operation_id: str
    name: str
    cancelled: bool
    reason: str
    created_monotonic: float
    cancelled_monotonic: float | None


class CancellationToken:
    """Thread-safe cooperative cancellation shared by workers and services.

    The token does not terminate Python threads.  It gives every network or
    processing layer one stable cancellation contract and an operation id that
    can be written to diagnostics.
    """

    def __init__(self, name: str = "operation", operation_id: str | None = None) -> None:
        self.name = str(name or "operation")
        self.operation_id = operation_id or f"{self.name}-{uuid.uuid4().hex[:12]}"
        self._event = threading.Event()
        self._lock = threading.RLock()
        self._reason = ""
        self._created = time.monotonic()
        self._cancelled_at: float | None = None

    def cancel(self, reason: str = "user_requested") -> bool:
        with self._lock:
            first = not self._event.is_set()
            if first:
                self._reason = str(reason or "user_requested")
                self._cancelled_at = time.monotonic()
                self._event.set()
            elif reason and not self._reason:
                self._reason = str(reason)
            return first

    def is_cancelled(self) -> bool:
        return self._event.is_set()

    def wait(self, timeout: float | None = None) -> bool:
        return self._event.wait(timeout)

    @property
    def reason(self) -> str:
        with self._lock:
            return self._reason

    def snapshot(self) -> CancellationSnapshot:
        with self._lock:
            return CancellationSnapshot(
                operation_id=self.operation_id,
                name=self.name,
                cancelled=self._event.is_set(),
                reason=self._reason,
                created_monotonic=self._created,
                cancelled_monotonic=self._cancelled_at,
            )
