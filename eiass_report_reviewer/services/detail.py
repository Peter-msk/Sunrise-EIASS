# -*- coding: utf-8 -*-
from __future__ import annotations

import threading
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace
from typing import Dict, List

try:
    from PyQt5.QtCore import QObject, pyqtSignal
except ImportError:  # Lightweight test stubs may expose only pyqtSignal.
    from ..workers.pdf import pyqtSignal

    class QObject:  # pragma: no cover - used only by contract stubs
        def __init__(self, parent=None):
            self._parent = parent

from ..client import EIASSClient
from ..logging_config import LOGGER
from ..models import EIASSConfig, Project
from .detail_cache import SHARED_DETAIL_CACHE

_ACTIVE_INTERACTIVE_LOCK = threading.Lock()
_ACTIVE_INTERACTIVE_COUNT = 0


def has_active_interactive_detail_request() -> bool:
    with _ACTIVE_INTERACTIVE_LOCK:
        return _ACTIVE_INTERACTIVE_COUNT > 0


class DetailFetchService(QObject):
    """Persistent detail fetch pool.

    A small fixed executor reuses one EIASSClient per worker thread. This avoids
    creating a new QThread, requests.Session and TLS connection for every row
    click while keeping all UI updates on Qt signals.
    """

    finished_ok = pyqtSignal(int, object, object, object)
    failed = pyqtSignal(int, object, str)

    def __init__(self, max_workers: int = 2, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._executor = ThreadPoolExecutor(
            max_workers=max(1, int(max_workers)),
            thread_name_prefix="eiass-detail",
        )
        self._local = threading.local()
        self._lock = threading.RLock()
        self._clients: List[EIASSClient] = []
        self._futures: Dict[int, Future] = {}
        self._latest_request_id = 0
        self._closed = False

    @staticmethod
    def _config_key(config: EIASSConfig) -> tuple[object, ...]:
        return (
            config.timeout_connect,
            config.timeout_read,
            config.retry_total,
            config.retry_backoff,
        )

    def _client_for_thread(self, config: EIASSConfig) -> EIASSClient:
        config_key = self._config_key(config)
        client = getattr(self._local, "client", None)
        current_key = getattr(self._local, "config_key", None)
        with self._lock:
            if self._closed:
                raise RuntimeError("상세조회 서비스가 종료되었습니다.")
            if client is not None and current_key == config_key:
                return client
        if client is not None:
            try:
                client.close()
            except Exception:
                pass
        with self._lock:
            if self._closed:
                raise RuntimeError("상세조회 서비스가 종료되었습니다.")
            if client is not None:
                try:
                    self._clients.remove(client)
                except ValueError:
                    pass
            interactive_config = replace(
                config,
                request_max_in_flight=max(4, int(config.request_max_in_flight)),
                request_min_interval_seconds=0.0,
            )
            client = EIASSClient(
                interactive_config,
                cancel_check=lambda: (
                    self._closed
                    or getattr(self._local, "request_id", 0) < self._latest_request_id
                ),
            )
            self._local.client = client
            self._local.config_key = config_key
            self._clients.append(client)
        return client

    def submit(self, request_id: int, project: Project, config: EIASSConfig) -> None:
        with self._lock:
            if self._closed:
                return
            self._latest_request_id = max(self._latest_request_id, request_id)
            # Work that has not started is irrelevant after a newer row click.
            for old_id, future in list(self._futures.items()):
                if old_id < request_id and future.cancel():
                    self._futures.pop(old_id, None)
            future = self._executor.submit(self._fetch, request_id, project, config)
            self._futures[request_id] = future
        future.add_done_callback(
            lambda completed, rid=request_id, selected=project:
                self._on_done(rid, selected, completed)
        )

    def _fetch(self, request_id: int, project: Project, config: EIASSConfig):
        global _ACTIVE_INTERACTIVE_COUNT
        self._local.request_id = request_id
        if request_id < self._latest_request_id:
            raise RuntimeError("새로운 사업 선택으로 이전 상세조회가 취소되었습니다.")
        cached = SHARED_DETAIL_CACHE.get(
            project,
            ttl_seconds=config.search_detail_cache_ttl_seconds,
        )
        if cached is not None:
            return request_id, project, cached[0], list(cached[1])
        with _ACTIVE_INTERACTIVE_LOCK:
            _ACTIVE_INTERACTIVE_COUNT += 1
        try:
            client = self._client_for_thread(config)
            detail, attachments = client.get_project_detail(project)
            return request_id, project, detail, attachments
        finally:
            with _ACTIVE_INTERACTIVE_LOCK:
                _ACTIVE_INTERACTIVE_COUNT = max(0, _ACTIVE_INTERACTIVE_COUNT - 1)

    def _on_done(self, request_id: int, project: Project, future: Future) -> None:
        with self._lock:
            self._futures.pop(request_id, None)
            if self._closed or future.cancelled() or request_id < self._latest_request_id:
                return
        try:
            _rid, selected, detail, attachments = future.result()
        except Exception as exc:
            self.failed.emit(request_id, project, str(exc))
            return
        self.finished_ok.emit(request_id, selected, detail, attachments)

    def shutdown(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            futures = list(self._futures.values())
            self._futures.clear()
            clients = list(self._clients)
            self._clients.clear()
        for future in futures:
            future.cancel()
        self._executor.shutdown(wait=False, cancel_futures=True)
        for client in clients:
            try:
                client.close()
            except Exception as exc:
                LOGGER.debug("Detail client close failed: %s", exc)
