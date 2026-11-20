# -*- coding: utf-8 -*-
from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from typing import Dict, List, Tuple

try:
    import aiohttp
except ImportError:
    aiohttp = None
try:
    from PyQt5.QtCore import pyqtSignal
except ImportError:
    class _StubBoundSignal:
        def __init__(self):
            self._slots = []
        def connect(self, slot):
            self._slots.append(slot)
        def emit(self, *args):
            for slot in list(self._slots):
                slot(*args)
    class pyqtSignal:
        def __init__(self, *args, **kwargs):
            self._name = ""
        def __set_name__(self, owner, name):
            self._name = f"_sig_{name}"
        def __get__(self, instance, owner=None):
            if instance is None:
                return self
            sig = getattr(instance, self._name, None)
            if sig is None:
                sig = _StubBoundSignal()
                setattr(instance, self._name, sig)
            return sig

from ..constants import APP_NAME, APP_VERSION, BASE_URL
from ..logging_config import LOGGER
from ..models import Attachment, DownloadResult, EIASSConfig
from ..services.download import (
    AsyncAttachmentDownloadService,
    DownloadCancelled,
    DownloadLogWriter,
    FileIntegrityVerifier,
    DownloadIndex,
)
from ..utils import decode_filename_text, sanitize_filename
from .base import CancellableWorker

DownloadTask = Tuple[Attachment, Path, str]
_DownloadStopped = DownloadCancelled  # backward-compatible private alias


class DownloadWorker(CancellableWorker):
    """Bounded-concurrency orchestration for report downloads.

    The worker owns queueing, progress, pause/stop, and one shared HTTP session.
    File transfer, direct SecureDisk writing, retry classification, integrity
    checks, and per-file results remain in the download service.
    """

    progress = pyqtSignal(int, int, str)
    state_changed = pyqtSignal(str)
    finished_all = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(
        self,
        tasks: List[DownloadTask],
        log_folder: Path,
        config: EIASSConfig,
        *,
        download_index: DownloadIndex | None = None,
        reuse_existing: bool = True,
    ):
        super().__init__()
        self.tasks = list(tasks)
        self.log_folder = log_folder
        self.config = config
        self.download_index = download_index or DownloadIndex()
        self.reuse_existing = bool(reuse_existing)
        self._pause_event = threading.Event()
        self._stop_event = threading.Event()
        self._integrity_verifier = FileIntegrityVerifier()
        self._download_service = AsyncAttachmentDownloadService(
            verifier=self._integrity_verifier,
            checkpoint=self._wait_if_paused,
            chunk_size=self.config.download_chunk_size,
            retry_total=self.config.download_retry_total,
            retry_backoff=self.config.download_retry_backoff,
        )
        self._log_writer = DownloadLogWriter()

    def pause_download(self) -> None:
        if not self._stop_event.is_set():
            self._pause_event.set()
            self.state_changed.emit("paused")

    def resume_download(self) -> None:
        self._pause_event.clear()
        self.state_changed.emit("running")

    def request_cancel(self) -> None:
        super().request_cancel()
        self.stop_download()

    def stop_download(self) -> None:
        self._stop_event.set()
        self._pause_event.clear()
        self.state_changed.emit("stopping")

    async def _wait_if_paused(self) -> None:
        while self._pause_event.is_set() and not self._stop_event.is_set():
            await asyncio.sleep(0.15)
        if self._stop_event.is_set():
            raise DownloadCancelled()

    def run(self) -> None:
        try:
            asyncio.run(self.async_download_all())
        except Exception as exc:
            LOGGER.exception("다운로드 작업 실패")
            self.failed.emit(str(exc))

    async def async_download_all(self) -> None:
        self.log_folder.mkdir(parents=True, exist_ok=True)
        total = len(self.tasks)
        if total == 0:
            log_path = self._write_download_log([])
            self.finished_all.emit({
                "folder": str(self.log_folder),
                "log_path": str(log_path),
                "results": [],
                "success_count": 0,
                "fail_count": 0,
                "stopped": False,
                "pending_tasks": [],
            })
            return

        concurrency = min(max(1, int(self.config.download_concurrency)), total)
        connector_limit = max(concurrency, int(self.config.download_connector_limit))
        results_by_index: Dict[int, DownloadResult] = {}
        queue: asyncio.Queue[Tuple[int, DownloadTask]] = asyncio.Queue()
        for index, task in enumerate(self.tasks):
            queue.put_nowait((index, task))

        completed_count = 0
        active_count = 0
        stopped = False
        stats_lock = asyncio.Lock()

        timeout = aiohttp.ClientTimeout(
            total=None,
            sock_connect=self.config.timeout_connect,
            sock_read=self.config.timeout_read,
        )
        # EIASS 호환 운영정책에 따라 원문 다운로드도 TLS 인증서 검증을
        # 사용하지 않는다. 검색·상세의 requests 정책과 명시적으로 일치시킨다.
        connector = aiohttp.TCPConnector(ssl=False, limit=connector_limit)

        def progress_message(detail: str) -> str:
            return f"완료 {completed_count}/{total} · 진행 {active_count} · {detail}"

        async with aiohttp.ClientSession(connector=connector, timeout=timeout) as session:
            await self._warmup_session(session)

            async def queue_worker(worker_number: int) -> None:
                nonlocal completed_count, active_count, stopped
                while not self._stop_event.is_set():
                    try:
                        index, task = queue.get_nowait()
                    except asyncio.QueueEmpty:
                        return

                    attachment, target_folder, prefix_name = task
                    display = sanitize_filename(decode_filename_text(attachment.title), max_length=45)
                    started = False
                    try:
                        await self._wait_if_paused()
                        target_folder.mkdir(parents=True, exist_ok=True)
                        async with stats_lock:
                            active_count += 1
                            started = True
                            self.progress.emit(
                                completed_count,
                                total,
                                progress_message(f"[{index + 1}/{total}] {display} 다운로드 중"),
                            )

                        def retry_status(message: str) -> None:
                            self.progress.emit(
                                completed_count,
                                total,
                                progress_message(f"{display}: {message}"),
                            )

                        existing = (
                            self.download_index.find_existing(attachment.seq)
                            if self.reuse_existing else None
                        )
                        if existing is not None:
                            result = DownloadResult(
                                seq=attachment.seq,
                                title=decode_filename_text(attachment.title),
                                ok=True,
                                file_path=existing.file_path,
                                size_bytes=existing.size_bytes,
                                sha256=existing.sha256,
                                integrity_status="기존 다운로드 인덱스 재사용",
                                skipped=True,
                                existing_file=True,
                            )
                        else:
                            result = await self.download_attachment_async(
                                session,
                                attachment,
                                target_folder,
                                prefix_name,
                                status_callback=retry_status,
                            )
                            if result.ok:
                                self.download_index.record(result, prefix_name)
                        results_by_index[index] = result
                        async with stats_lock:
                            active_count = max(0, active_count - 1)
                            started = False
                            completed_count += 1
                            if result.skipped:
                                detail = f"기존 파일 재사용: {Path(result.file_path).name}"
                            elif result.ok:
                                detail = f"성공: {Path(result.file_path).name}"
                            else:
                                detail = f"실패: {display}"
                            self.progress.emit(completed_count, total, progress_message(detail))
                    except DownloadCancelled:
                        stopped = True
                        return
                    finally:
                        if started:
                            async with stats_lock:
                                active_count = max(0, active_count - 1)
                        queue.task_done()

            self.state_changed.emit("running")
            self.progress.emit(
                0,
                total,
                f"동시 {concurrency}개 다운로드 시작 · 정상 완료 파일은 즉시 다음 작업으로 연결",
            )
            workers = [
                asyncio.create_task(queue_worker(number), name=f"eiass-download-{number}")
                for number in range(1, concurrency + 1)
            ]
            await asyncio.gather(*workers)

        stopped = stopped or self._stop_event.is_set()
        results = [results_by_index[index] for index in sorted(results_by_index)]
        pending_tasks = [
            task for index, task in enumerate(self.tasks)
            if index not in results_by_index
        ] if stopped else []
        log_path = self._write_download_log(results)
        self.finished_all.emit({
            "folder": str(self.log_folder),
            "log_path": str(log_path),
            "results": results,
            "success_count": sum(1 for result in results if result.ok),
            "fail_count": sum(1 for result in results if not result.ok),
            "reused_count": sum(1 for result in results if result.skipped),
            "stopped": stopped,
            "pending_tasks": pending_tasks,
            "download_concurrency": concurrency,
        })

    async def _warmup_session(self, session: aiohttp.ClientSession) -> None:
        """Establish EIASS cookies without buffering the landing-page body."""
        try:
            async with session.get(
                f"{BASE_URL}/",
                headers={"User-Agent": f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) {APP_NAME}/{APP_VERSION}"},
            ) as warmup_response:
                warmup_response.release()
        except Exception as exc:
            # The file endpoint can remain usable while the landing page is
            # temporarily unavailable. Keep the transfer path available.
            LOGGER.warning("EIASS aiohttp session warmup failed: %s", exc)

    async def download_attachment_async(
        self,
        session: aiohttp.ClientSession,
        attachment: Attachment,
        target_folder: Path,
        prefix_name: str,
        *,
        status_callback=None,
    ) -> DownloadResult:
        """Compatibility method delegating one-file work to the service layer."""
        return await self._download_service.download(
            session,
            attachment,
            target_folder,
            prefix_name,
            status_callback=status_callback,
        )

    @staticmethod
    def _verify_integrity(
        path: Path,
        header: bytes,
        content_type: str,
        attachment: Attachment,
    ) -> str:
        """Compatibility façade retained for existing callers and tests."""
        return FileIntegrityVerifier().verify(path, header, content_type, attachment)

    def _write_download_log(self, results: List[DownloadResult]) -> Path:
        return self._log_writer.write(self.log_folder, results)
