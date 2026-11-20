# -*- coding: utf-8 -*-
"""EIASS 요청을 서버 친화적으로 조절하는 작은 공유 게이트."""
from __future__ import annotations

import threading
import time
from typing import Callable, Dict, Optional


class EIASSRequestGate:
    """Limit total in-flight requests and pace their start times.

    The gate is deliberately based on a conservative fixed client policy.  It
    does not attempt to discover or evade a remote service's protection limit.
    """

    def __init__(self, max_in_flight: int, min_interval_seconds: float) -> None:
        self.max_in_flight = max(1, int(max_in_flight))
        self.min_interval_seconds = max(0.0, float(min_interval_seconds))
        self._slots = threading.BoundedSemaphore(self.max_in_flight)
        self._lock = threading.RLock()
        self._next_start_at = 0.0

    def acquire(self, cancel_check: Optional[Callable[[], None]] = None) -> int:
        """Reserve one request slot and return milliseconds spent waiting."""
        started = time.monotonic()
        acquired = False
        try:
            while not acquired:
                if cancel_check is not None:
                    cancel_check()
                acquired = self._slots.acquire(timeout=0.1)

            with self._lock:
                now = time.monotonic()
                start_at = max(now, self._next_start_at)
                self._next_start_at = start_at + self.min_interval_seconds

            while True:
                if cancel_check is not None:
                    cancel_check()
                remaining = start_at - time.monotonic()
                if remaining <= 0:
                    break
                time.sleep(min(remaining, 0.05))
            return int(round((time.monotonic() - started) * 1000))
        except Exception:
            if acquired:
                self._slots.release()
            raise

    def release(self) -> None:
        self._slots.release()


_GATES: Dict[tuple[int, float], EIASSRequestGate] = {}
_GATES_LOCK = threading.RLock()


def get_eiass_request_gate(max_in_flight: int, min_interval_seconds: float) -> EIASSRequestGate:
    """Return the process-wide gate for one explicit client policy."""
    key = (max(1, int(max_in_flight)), round(max(0.0, float(min_interval_seconds)), 3))
    with _GATES_LOCK:
        gate = _GATES.get(key)
        if gate is None:
            gate = EIASSRequestGate(*key)
            _GATES[key] = gate
        return gate
