# -*- coding: utf-8 -*-
from __future__ import annotations

import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Dict, Iterable, List

try:
    from PyQt5.QtCore import QObject, pyqtSignal
except ImportError:
    from ..workers.pdf import pyqtSignal

    class QObject:
        def __init__(self, parent=None):
            self._parent = parent

from ..client import EIASSClient
from ..logging_config import LOGGER
from ..models import EIASSConfig, Project
from .detail import has_active_interactive_detail_request
from .detail_cache import SHARED_DETAIL_CACHE


class OriginalStatusVerificationService(QObject):
    """Verify original-document availability for the currently visible result page."""

    verified = pyqtSignal(int, object, object, object)
    failed = pyqtSignal(int, object, str)
    batch_finished = pyqtSignal(int, int, int)

    def __init__(self, max_workers: int = 2, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._executor = ThreadPoolExecutor(
            max_workers=max(1, int(max_workers)),
            thread_name_prefix="eiass-original",
        )
        self._local = threading.local()
        self._lock = threading.RLock()
        self._clients: List[EIASSClient] = []
        self._futures: Dict[Future, tuple[int, Project]] = {}
        self._generation_counts: Dict[int, list[int]] = {}
        self._active_generation = 0
        self._closed = False

    def _client_for_thread(self, config: EIASSConfig) -> EIASSClient:
        with self._lock:
            if self._closed:
                raise RuntimeError("원문 상태 확인 서비스가 종료되었습니다.")
            client = getattr(self._local, "client", None)
            if client is not None:
                return client
            client = EIASSClient(
                config,
                cancel_check=lambda: (
                    self._closed
                    or getattr(self._local, "generation", 0) != self._active_generation
                ),
            )
            self._local.client = client
            self._clients.append(client)
        return client

    def submit_many(self, generation: int, projects: Iterable[Project], config: EIASSConfig) -> int:
        selected = list(projects)
        with self._lock:
            if self._closed or generation != self._active_generation:
                return 0
            counts = self._generation_counts.setdefault(generation, [0, 0, 0])
            counts[0] += len(selected)
            for project in selected:
                future = self._executor.submit(self._fetch, generation, project, config)
                self._futures[future] = (generation, project)
                future.add_done_callback(self._on_done)
        if not selected:
            self.batch_finished.emit(generation, 0, 0)
        return len(selected)

    def _fetch(self, generation: int, project: Project, config: EIASSConfig):
        self._local.generation = generation
        if generation != self._active_generation:
            raise RuntimeError("이전 검색의 원문 상태 확인이 취소되었습니다.")
        cached = SHARED_DETAIL_CACHE.get(
            project,
            ttl_seconds=config.search_detail_cache_ttl_seconds,
        )
        if cached is not None:
            return generation, project, cached[0], list(cached[1])
        # Yield briefly when the user has clicked a row so interactive detail loading never waits.
        wait_loops = 0
        while has_active_interactive_detail_request() and wait_loops < 160:
            if self._closed or generation != self._active_generation:
                raise RuntimeError("이전 검색의 원문 상태 확인이 취소되었습니다.")
            time.sleep(0.025)
            wait_loops += 1
        cached_after = SHARED_DETAIL_CACHE.get(
            project,
            ttl_seconds=config.search_detail_cache_ttl_seconds,
        )
        if cached_after is not None:
            return generation, project, cached_after[0], list(cached_after[1])
        detail, attachments = self._client_for_thread(config).get_project_detail(project)
        return generation, project, detail, attachments

    def activate_generation(self, generation: int) -> None:
        """새 결과 집합을 활성화하고 시작 전인 이전 작업을 즉시 폐기한다."""
        with self._lock:
            if self._closed:
                return
            self._active_generation = int(generation)
            stale = [
                future
                for future, (queued_generation, _project) in self._futures.items()
                if queued_generation != self._active_generation
            ]
            for future in stale:
                future.cancel()
            for old_generation in list(self._generation_counts):
                if old_generation != self._active_generation:
                    self._generation_counts.pop(old_generation, None)

    def _on_done(self, future: Future) -> None:
        with self._lock:
            generation, project = self._futures.pop(future, (0, None))
        if project is None or self._closed or generation != self._active_generation:
            return
        ok = False
        try:
            _generation, selected, detail, attachments = future.result()
            ok = True
            self.verified.emit(generation, selected, detail, attachments)
        except Exception as exc:
            self.failed.emit(generation, project, str(exc))
        finally:
            with self._lock:
                counts = self._generation_counts.get(generation)
                if counts is None:
                    return
                counts[1] += 1
                counts[2] += int(ok)
                total, done, success = counts
                if done >= total:
                    self._generation_counts.pop(generation, None)
                    self.batch_finished.emit(generation, success, total - success)

    def shutdown(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            futures = list(self._futures)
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
                LOGGER.debug("Original verifier client close failed: %s", exc)
