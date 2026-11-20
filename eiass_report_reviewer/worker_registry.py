# -*- coding: utf-8 -*-
from __future__ import annotations

import threading
import time
from dataclasses import asdict, dataclass
from typing import Dict, List

from PyQt5.QtCore import QThread

from .logging_config import LOGGER


@dataclass(frozen=True)
class WorkerSnapshot:
    worker_name: str
    operation_id: str
    running: bool
    tracked_seconds: float
    cancellation_requested: bool
    cancellation_reason: str


@dataclass
class _WorkerRecord:
    worker: QThread
    worker_name: str
    operation_id: str
    tracked_at: float


class WorkerRegistry:
    """Tracks long-running QThreads and coordinates cooperative shutdown.

    Existing callers still receive a list of remaining workers from
    :meth:`shutdown_all`.  Diagnostics gain operation ids, worker names and
    cancellation state without coupling UI widgets to worker internals.
    """

    def __init__(self) -> None:
        self._records: Dict[int, _WorkerRecord] = {}
        self._lock = threading.RLock()
        self._last_shutdown_report: dict[str, object] = {}

    def track(self, worker: QThread, *, name: str | None = None) -> QThread:
        key = id(worker)
        with self._lock:
            if key not in self._records:
                operation_id = str(
                    getattr(worker, "operation_id", "")
                    or getattr(getattr(worker, "cancellation_token", None), "operation_id", "")
                    or f"worker-{key:x}"
                )
                worker_name = name or worker.__class__.__name__
                self._records[key] = _WorkerRecord(
                    worker=worker,
                    worker_name=str(worker_name),
                    operation_id=operation_id,
                    tracked_at=time.monotonic(),
                )

        def cleanup() -> None:
            with self._lock:
                self._records.pop(key, None)

        worker.finished.connect(cleanup)
        return worker

    def _records_snapshot(self) -> List[_WorkerRecord]:
        with self._lock:
            return list(self._records.values())

    def running_workers(self) -> List[QThread]:
        return [record.worker for record in self._records_snapshot() if record.worker.isRunning()]

    @staticmethod
    def _request_cancel(worker: QThread, reason: str = "application_shutdown") -> None:
        try:
            if hasattr(worker, "request_cancel"):
                try:
                    worker.request_cancel(reason=reason)
                except TypeError:
                    worker.request_cancel()
            elif hasattr(worker, "stop_download"):
                worker.stop_download()
            elif hasattr(worker, "requestInterruption"):
                worker.requestInterruption()
        except Exception as exc:
            LOGGER.warning("Worker cancellation request failed: %s", exc)

    @staticmethod
    def _worker_cancel_state(worker: QThread) -> tuple[bool, str]:
        token = getattr(worker, "cancellation_token", None)
        if token is not None:
            try:
                return bool(token.is_cancelled()), str(token.reason or "")
            except Exception:
                pass
        try:
            return bool(worker.isInterruptionRequested()), "qt_interruption"
        except Exception:
            return False, ""

    def snapshots(self) -> List[WorkerSnapshot]:
        now = time.monotonic()
        result: List[WorkerSnapshot] = []
        for record in self._records_snapshot():
            cancelled, reason = self._worker_cancel_state(record.worker)
            try:
                running = bool(record.worker.isRunning())
            except Exception:
                running = False
            result.append(
                WorkerSnapshot(
                    worker_name=record.worker_name,
                    operation_id=record.operation_id,
                    running=running,
                    tracked_seconds=max(0.0, now - record.tracked_at),
                    cancellation_requested=cancelled,
                    cancellation_reason=reason,
                )
            )
        return result

    def shutdown_all(self, timeout_ms: int = 8000) -> List[QThread]:
        records = [record for record in self._records_snapshot() if record.worker.isRunning()]
        started = time.monotonic()
        for record in records:
            self._request_cancel(record.worker)

        deadline = started + max(0, timeout_ms) / 1000.0
        # Small wait slices allow each worker to observe cancellation without one
        # blocked worker consuming the complete shutdown budget.
        while time.monotonic() < deadline:
            remaining = [record for record in records if record.worker.isRunning()]
            if not remaining:
                break
            slice_ms = min(250, max(1, int((deadline - time.monotonic()) * 1000)))
            for record in remaining:
                try:
                    record.worker.wait(slice_ms)
                except Exception as exc:
                    LOGGER.warning("Worker wait failed (%s): %s", record.worker_name, exc)
            time.sleep(0.01)

        remaining_records = [record for record in records if record.worker.isRunning()]
        report = {
            "requested": len(records),
            "stopped": len(records) - len(remaining_records),
            "remaining": [
                asdict(snapshot)
                for snapshot in self.snapshots()
                if snapshot.running
            ],
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }
        self._last_shutdown_report = report
        if remaining_records:
            LOGGER.warning("Worker shutdown incomplete: %s", report)
        else:
            LOGGER.info("Worker shutdown complete: %s", report)
        return [record.worker for record in remaining_records]

    def last_shutdown_report(self) -> dict[str, object]:
        return dict(self._last_shutdown_report)
