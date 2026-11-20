# -*- coding: utf-8 -*-
from __future__ import annotations

try:
    from PyQt5.QtCore import QThread
except ImportError:
    class QThread:
        def __init__(self, *args, **kwargs):
            pass

from ..cancellation import CancellationToken


class CancellableWorker(QThread):
    def __init__(self, *args, operation_name: str | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self.cancellation_token = CancellationToken(operation_name or self.__class__.__name__)
        self.operation_id = self.cancellation_token.operation_id
        self._active_client = None

    def request_cancel(self, reason: str = "user_requested") -> None:
        self.cancellation_token.cancel(reason)
        client = self._active_client
        if client is not None:
            try:
                client.close()
            except Exception:
                pass
        if hasattr(self, "requestInterruption"):
            try:
                self.requestInterruption()
            except Exception:
                pass

    def is_cancelled(self) -> bool:
        interrupted = False
        if hasattr(self, "isInterruptionRequested"):
            try:
                interrupted = bool(self.isInterruptionRequested())
            except Exception:
                interrupted = False
        return self.cancellation_token.is_cancelled() or interrupted
