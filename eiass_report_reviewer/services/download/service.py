# -*- coding: utf-8 -*-
from __future__ import annotations

import asyncio
import hashlib
import os
import re
import urllib.parse
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Awaitable, Callable, Mapping, Optional

try:
    import aiofiles
except ImportError:
    aiofiles = None
try:
    import aiohttp
except ImportError:
    class _DummyAiohttp:
        class ClientConnectorCertificateError(Exception): pass
        class ClientConnectorSSLError(Exception): pass
        class ClientResponseError(Exception):
            status = 0
            message = ""
            headers = None
        class ClientConnectionError(Exception): pass
        class ClientPayloadError(Exception): pass
        class ServerTimeoutError(Exception): pass
        class ClientSession: pass
    aiohttp = _DummyAiohttp()

from ...constants import APP_NAME, APP_VERSION, BASE_URL, DOWNLOAD_URL_TEMPLATE
from ...exceptions import EIASSDownloadError
from ...models import Attachment, DownloadResult
from ...utils import (
    build_document_download_name,
    decode_filename_text,
    looks_like_html,
    sanitize_filename,
)
from .exceptions import DownloadCancelled
from .integrity import FileIntegrityVerifier

AsyncCheckpoint = Callable[[], Awaitable[None]]
AsyncSleep = Callable[[float], Awaitable[None]]
StatusCallback = Callable[[str], None]


async def _noop_checkpoint() -> None:
    return None


@dataclass
class _AttemptState:
    final_path: Optional[Path] = None
    size: int = 0
    content_type: str = ""
    sha256_hex: str = ""


def _exception_text(exc: BaseException) -> str:
    if isinstance(
        exc,
        (aiohttp.ClientConnectorCertificateError, aiohttp.ClientConnectorSSLError),
    ):
        return "HTTPS TLS 연결에 실패했습니다. 네트워크·서버 연결 설정을 확인해 주세요."
    if isinstance(exc, aiohttp.ClientResponseError):
        message = (exc.message or "HTTP 오류").strip()
        return f"HTTP {int(exc.status or 0)}: {message}"
    try:
        return str(exc)
    except Exception:
        return exc.__class__.__name__


class _DownloadAttemptError(Exception):
    def __init__(self, cause: BaseException, state: _AttemptState):
        super().__init__(_exception_text(cause))
        self.cause = cause
        self.state = state


class AsyncAttachmentDownloadService:
    """Download EIASS originals directly to the user-selected destination.

    The service deliberately avoids the system temporary directory and any
    post-download move/rename.  It reserves the final filename atomically in
    the destination folder, streams directly into that file, validates from
    bytes observed during the stream, and removes only an incomplete file from
    the current attempt.

    Transient HTTP/network failures are retried with exponential backoff.  A
    deterministic EIASS response such as 404, a private-document HTML page, or
    an integrity failure is not retried.
    """

    _DEFAULT_CHUNK_SIZE = 256 * 1024
    _WRITE_BUFFER_FLUSH_BYTES = 512 * 1024
    _HTML_DIAGNOSTIC_LIMIT = 32 * 1024
    _STREAM_TAIL_LIMIT = 1024 * 1024
    _RETRYABLE_HTTP_STATUS = frozenset({408, 425, 429, 500, 502, 503, 504})

    def __init__(
        self,
        verifier: Optional[FileIntegrityVerifier] = None,
        checkpoint: Optional[AsyncCheckpoint] = None,
        *,
        chunk_size: int = _DEFAULT_CHUNK_SIZE,
        retry_total: int = 4,
        retry_backoff: float = 1.0,
        sleep: AsyncSleep = asyncio.sleep,
    ) -> None:
        self.verifier = verifier or FileIntegrityVerifier()
        self.checkpoint = checkpoint or _noop_checkpoint
        self.chunk_size = max(64 * 1024, int(chunk_size))
        self.retry_total = max(0, int(retry_total))
        self.retry_backoff = max(0.05, float(retry_backoff))
        self.sleep = sleep

    @staticmethod
    def _html_response_error(path: Path) -> str:
        """Backward-compatible path facade used by older validators."""
        try:
            raw = path.read_bytes()[: AsyncAttachmentDownloadService._HTML_DIAGNOSTIC_LIMIT]
        except Exception:
            raw = b""
        return AsyncAttachmentDownloadService._html_response_error_bytes(raw)

    @staticmethod
    def _html_response_error_bytes(raw: bytes) -> str:
        decoded_candidates = [
            raw.decode("utf-8", errors="ignore"),
            raw.decode("cp949", errors="ignore"),
            raw.decode("euc-kr", errors="ignore"),
        ]
        text = "\n".join(candidate for candidate in decoded_candidates if candidate)
        normalized = re.sub(r"\s+", "", text)
        if any(marker in normalized for marker in ("로그인이필요", "로그인후", "회원만")):
            return "EIASS 로그인 또는 사용자 권한이 필요한 문서입니다."
        if any(marker in normalized for marker in ("원문은비공개", "비공개요청사업", "열람불가")):
            return "EIASS에서 비공개 또는 열람 제한된 원문입니다."
        if any(marker in normalized for marker in ("원문제공동의사업만다운로드", "다운로드를제공하지", "열람및인쇄만가능")):
            return "원문 제공 동의가 없어 EIASS에서 직접 다운로드를 허용하지 않는 문서입니다."
        if any(marker in normalized for marker in ("평가진행중인사업", "협의결과반려", "취하사업")):
            return "진행 중·반려·취하 상태로 EIASS 원문 다운로드가 제한된 문서입니다."
        return "EIASS 파일 대신 HTML 안내·오류 페이지가 반환되었습니다."

    @staticmethod
    async def _flush_and_sync(file_obj) -> None:
        await file_obj.flush()
        await asyncio.to_thread(os.fsync, file_obj.fileno())

    @staticmethod
    def _cleanup_incomplete(path: Optional[Path]) -> None:
        if path is None:
            return
        try:
            path.unlink(missing_ok=True)
        except Exception:
            # Cleanup failure must never hide the original download error.
            pass

    @staticmethod
    async def _open_unique_destination(path: Path):
        """Atomically create and keep open one final destination file.

        Exclusive create mode avoids the ``exists()`` race between concurrent
        downloads.  The returned handle is the same handle used for the full
        stream, so SecureDisk never sees a reserve-close-reopen sequence.
        """
        path = path.with_name(sanitize_filename(path.name))
        for index in range(0, 10_000):
            candidate = path if index == 0 else path.with_name(f"{path.stem} ({index}){path.suffix}")
            try:
                file_obj = await aiofiles.open(candidate, "xb")
            except FileExistsError:
                continue
            return candidate, file_obj
        raise EIASSDownloadError(f"중복 파일명을 처리할 수 없습니다: {path}")

    @classmethod
    def _is_retryable(cls, exc: BaseException) -> bool:
        if isinstance(
            exc,
            (aiohttp.ClientConnectorCertificateError, aiohttp.ClientConnectorSSLError),
        ):
            return False
        if isinstance(exc, aiohttp.ClientResponseError):
            return int(exc.status or 0) in cls._RETRYABLE_HTTP_STATUS
        return isinstance(
            exc,
            (
                asyncio.TimeoutError,
                aiohttp.ClientConnectionError,
                aiohttp.ClientPayloadError,
                aiohttp.ServerTimeoutError,
            ),
        )

    @staticmethod
    def _retry_after_seconds(headers: Optional[Mapping[str, str]]) -> Optional[float]:
        if not headers:
            return None
        raw = str(headers.get("Retry-After", "")).strip()
        if not raw:
            return None
        try:
            return max(0.0, float(raw))
        except ValueError:
            pass
        try:
            parsed = parsedate_to_datetime(raw)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return max(0.0, (parsed - datetime.now(timezone.utc)).total_seconds())
        except Exception:
            return None

    def _retry_delay(self, exc: BaseException, retry_index: int) -> float:
        if isinstance(exc, aiohttp.ClientResponseError):
            retry_after = self._retry_after_seconds(exc.headers)
            if retry_after is not None:
                return min(60.0, retry_after)
        return min(30.0, self.retry_backoff * (2 ** retry_index))

    async def _retry_sleep(self, seconds: float) -> None:
        remaining = max(0.0, float(seconds))
        if remaining == 0:
            await self.sleep(0.0)
            return
        while remaining > 0:
            await self.checkpoint()
            step = min(0.25, remaining)
            await self.sleep(step)
            remaining -= step

    @staticmethod
    def _source_download_request(attachment: Attachment) -> tuple[str, str]:
        """Honor a verified EIASS board-file URL, never an arbitrary href.

        The /common/file/downloadBoardFile.do route was observed in the
        official notice HTML. Law/write board URLs are honored only if the
        exact same endpoint, requested FILE_SEQ and COMMON namespace appear
        in that specific post's attachment markup.
        """
        default_url = DOWNLOAD_URL_TEMPLATE.format(seq=urllib.parse.quote(str(attachment.seq)))
        href = str(getattr(attachment, "source_href", "") or "").strip()
        referer = str(getattr(attachment, "source_page_url", "") or "")
        src_host = urllib.parse.urlsplit(BASE_URL).hostname
        try:
            parsed = urllib.parse.urlsplit(urllib.parse.urljoin(BASE_URL, href))
            query = urllib.parse.parse_qs(parsed.query)
            if (
                parsed.scheme == "https" and parsed.hostname == src_host
                and parsed.path == "/common/file/downloadBoardFile.do"
                and query.get("FILE_SEQ") == [str(attachment.seq)]
                and query.get("SYSTEM_NAME") == ["COMMON"]
            ):
                default_url = urllib.parse.urlunsplit(parsed)
        except (ValueError, TypeError):
            pass
        try:
            ref = urllib.parse.urlsplit(referer)
            if ref.scheme != "https" or ref.hostname != src_host or not ref.path.endswith(".do"):
                referer = BASE_URL
        except (ValueError, TypeError):
            referer = BASE_URL
        return default_url, referer or BASE_URL

    async def _download_once(
        self,
        session: aiohttp.ClientSession,
        attachment: Attachment,
        target_folder: Path,
        prefix_name: str,
    ) -> DownloadResult:
        seq_str = str(attachment.seq or "").strip()
        if not seq_str.isascii() or not seq_str.isdecimal():
            raise _DownloadAttemptError(
                EIASSDownloadError("실제 EIASS 첨부파일번호(FILE_SEQ)가 없는 문서는 다운로드할 수 없습니다."),
                _AttemptState(),
            )
        url, source_referer = self._source_download_request(attachment)
        headers = {
            "User-Agent": f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) {APP_NAME}/{APP_VERSION}",
            "Referer": source_referer,
        }

        final_path: Optional[Path] = None
        size = 0
        content_type = ""
        sha256 = hashlib.sha256()
        tail = bytearray()
        completed = False
        try:
            target_folder.mkdir(parents=True, exist_ok=True)
            async with session.get(url, headers=headers) as response:
                response.raise_for_status()
                content_type = response.headers.get("Content-Type", "")
                content_disposition = response.headers.get("Content-Disposition", "")
                content_encoding = response.headers.get("Content-Encoding", "").strip()
                content_length_text = response.headers.get("Content-Length", "").strip()
                expected_size = None
                if not content_encoding and content_length_text.isdigit():
                    expected_size = int(content_length_text)
                stream = response.content.iter_chunked(self.chunk_size)

                # A streaming transport may yield only 1-4 bytes initially;
                # accumulate a full sniffing header before classifying content.
                first_bytes = bytearray()
                async for chunk in stream:
                    await self.checkpoint()
                    if chunk:
                        first_bytes.extend(chunk)
                    if len(first_bytes) >= 64:
                        break
                first_chunk = bytes(first_bytes)
                if not first_chunk:
                    raise EIASSDownloadError("빈 파일")

                header = first_chunk[:64]
                if looks_like_html(header, content_type):
                    diagnostic = bytearray(first_chunk[: self._HTML_DIAGNOSTIC_LIMIT])
                    while len(diagnostic) < self._HTML_DIAGNOSTIC_LIMIT:
                        try:
                            chunk = await stream.__anext__()
                        except StopAsyncIteration:
                            break
                        await self.checkpoint()
                        if chunk:
                            remaining = self._HTML_DIAGNOSTIC_LIMIT - len(diagnostic)
                            diagnostic.extend(chunk[:remaining])
                    # HTML is an error or an official viewer redirect, not a PDF file.
                    # Do not create a replacement PDF and do not count it as downloaded.
                    raise EIASSDownloadError(self._html_response_error_bytes(bytes(diagnostic)))

                final_name = build_document_download_name(
                    attachment,
                    content_disposition,
                    header,
                    content_type,
                )
                if prefix_name:
                    safe_prefix = sanitize_filename(prefix_name, 50)
                    final_name = f"[{safe_prefix}] {final_name}"
                final_path, file_obj = await self._open_unique_destination(
                    target_folder / final_name
                )

                # Direct destination stream: the exclusive-create handle remains
                # open for the complete transfer. There is no system-temp file,
                # cross-volume move, rename, or destination-path reopen.
                try:
                    size = len(first_chunk)
                    sha256.update(first_chunk)
                    tail.extend(first_chunk[-self._STREAM_TAIL_LIMIT :])
                    write_buffer = bytearray(first_chunk)
                    if len(write_buffer) >= self._WRITE_BUFFER_FLUSH_BYTES:
                        await file_obj.write(bytes(write_buffer))
                        write_buffer.clear()

                    async for chunk in stream:
                        await self.checkpoint()
                        if not chunk:
                            continue
                        size += len(chunk)
                        sha256.update(chunk)
                        tail.extend(chunk)
                        if len(tail) > self._STREAM_TAIL_LIMIT:
                            del tail[:-self._STREAM_TAIL_LIMIT]
                        write_buffer.extend(chunk)
                        if len(write_buffer) >= self._WRITE_BUFFER_FLUSH_BYTES:
                            await file_obj.write(bytes(write_buffer))
                            write_buffer.clear()
                    if write_buffer:
                        await file_obj.write(bytes(write_buffer))
                        write_buffer.clear()
                    await self._flush_and_sync(file_obj)
                finally:
                    await file_obj.close()

                integrity_status = self.verifier.verify_stream(
                    header=header,
                    tail=bytes(tail),
                    size_bytes=size,
                    content_type=content_type,
                    attachment=attachment,
                    expected_size=expected_size,
                )
                completed = True
                return DownloadResult(
                    seq=attachment.seq,
                    title=decode_filename_text(attachment.title),
                    ok=True,
                    file_path=str(final_path),
                    size_bytes=size,
                    content_type=content_type,
                    sha256=sha256.hexdigest(),
                    integrity_status=f"{integrity_status}; 지정경로 직접저장; {self.chunk_size // 1024}KB 청크",
                )
        except DownloadCancelled:
            raise
        except Exception as exc:
            raise _DownloadAttemptError(
                exc,
                _AttemptState(
                    final_path=final_path,
                    size=size,
                    content_type=content_type,
                    sha256_hex=sha256.hexdigest() if size else "",
                ),
            ) from exc
        finally:
            if not completed:
                self._cleanup_incomplete(final_path)

    async def download(
        self,
        session: aiohttp.ClientSession,
        attachment: Attachment,
        target_folder: Path,
        prefix_name: str = "",
        *,
        status_callback: Optional[StatusCallback] = None,
    ) -> DownloadResult:
        last_state = _AttemptState()
        last_error: BaseException = EIASSDownloadError("알 수 없는 다운로드 오류")

        for attempt in range(self.retry_total + 1):
            await self.checkpoint()
            try:
                return await self._download_once(session, attachment, target_folder, prefix_name)
            except DownloadCancelled:
                raise
            except _DownloadAttemptError as wrapped:
                last_state = wrapped.state
                last_error = wrapped.cause
                if attempt >= self.retry_total or not self._is_retryable(last_error):
                    break
                delay = self._retry_delay(last_error, attempt)
                if status_callback is not None:
                    status_callback(
                        f"일시 오류로 재시도 {attempt + 1}/{self.retry_total} · {delay:.1f}초 대기"
                    )
                await self.checkpoint()
                await self._retry_sleep(delay)

        return DownloadResult(
            seq=attachment.seq,
            title=decode_filename_text(attachment.title),
            ok=False,
            file_path="",  # Incomplete output was removed; never expose an invalid path.
            size_bytes=last_state.size,
            content_type=last_state.content_type,
            sha256=last_state.sha256_hex,
            integrity_status="직접저장 실패",
            error=f"direct_destination_stream: {_exception_text(last_error)}",
        )
