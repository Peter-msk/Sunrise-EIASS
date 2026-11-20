# -*- coding: utf-8 -*-
from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Optional

try:
    import pymupdf as fitz
except ImportError:
    try:
        import fitz
    except ImportError:
        fitz = None

from ...exceptions import EIASSDownloadError
from ...models import Attachment
from ...utils import looks_like_html


class FileIntegrityVerifier:
    """Downloaded-file validation independent from worker and network code.

    ``verify`` is the legacy path-based validator used for ordinary local
    files. ``verify_stream`` validates report downloads from bytes already
    observed while streaming. The latter deliberately avoids reopening a file
    on SecureDisk because some corporate security products allow the initial
    write but reject a second path-based open immediately afterwards.
    """

    _PDF_EOF_SEARCH_LIMIT = 1024 * 1024

    def verify(
        self,
        path: Path,
        header: bytes,
        content_type: str,
        attachment: Attachment,
    ) -> str:
        size = path.stat().st_size if path.exists() else 0
        if size <= 0:
            raise EIASSDownloadError("빈 파일")
        if looks_like_html(header, content_type):
            raise EIASSDownloadError("HTML 오류 페이지 응답")

        normalized_content_type = (content_type or "").lower()
        is_pdf = header.startswith(b"%PDF-")
        if "application/pdf" in normalized_content_type and not is_pdf:
            raise EIASSDownloadError("PDF 응답의 실제 파일 헤더가 올바르지 않습니다.")
        if attachment.preview_guess and not is_pdf:
            raise EIASSDownloadError("PDF로 표시된 문서의 실제 파일 형식이 PDF가 아닙니다.")

        if is_pdf:
            self._verify_pdf(path)
            return "정상(PDF 구조·페이지 확인)"

        if header.startswith(b"PK\x03\x04"):
            self._verify_zip(path)
            return "정상(ZIP 계열 구조 확인)"

        if header.startswith(b"\xd0\xcf\x11\xe0"):
            return "정상(OLE/HWP 시그니처 확인)"

        return "정상(파일 크기·응답 형식 확인)"

    def verify_stream(
        self,
        *,
        header: bytes,
        tail: bytes,
        size_bytes: int,
        content_type: str,
        attachment: Attachment,
        expected_size: Optional[int] = None,
    ) -> str:
        """Validate a completed direct-destination stream without reopening it.

        The network stream already provides the bytes needed for transport
        validation. aiohttp additionally raises on a truncated HTTP body. When
        Content-Length is available it is compared with the bytes written.
        PDF downloads are checked for the PDF signature and terminal EOF marker
        from the rolling tail buffer. This is intentionally path-independent.
        """
        if size_bytes <= 0:
            raise EIASSDownloadError("빈 파일")
        if looks_like_html(header, content_type):
            raise EIASSDownloadError("HTML 오류 페이지 응답")
        if expected_size is not None and expected_size >= 0 and size_bytes != expected_size:
            raise EIASSDownloadError(
                f"응답 크기 불일치: 예상 {expected_size:,} bytes, 수신 {size_bytes:,} bytes"
            )

        normalized_content_type = (content_type or "").lower()
        is_pdf = header.startswith(b"%PDF-")
        if "application/pdf" in normalized_content_type and not is_pdf:
            raise EIASSDownloadError("PDF 응답의 실제 파일 헤더가 올바르지 않습니다.")
        if attachment.preview_guess and not is_pdf:
            raise EIASSDownloadError("PDF로 표시된 문서의 실제 파일 형식이 PDF가 아닙니다.")

        if is_pdf:
            if not header.startswith(b"%PDF-"):
                raise EIASSDownloadError("PDF 헤더가 올바르지 않습니다.")
            pdf_tail = tail[-self._PDF_EOF_SEARCH_LIMIT :]
            if b"%%EOF" not in pdf_tail:
                raise EIASSDownloadError("PDF 종료 표식(%%EOF)을 확인할 수 없습니다.")
            return "정상(PDF 스트림 헤더·EOF·수신크기 확인)"

        if header.startswith(b"PK\x03\x04"):
            if b"PK\x05\x06" not in tail and b"PK\x06\x06" not in tail:
                raise EIASSDownloadError("ZIP 종료 레코드를 확인할 수 없습니다.")
            return "정상(ZIP 스트림 시그니처·종료레코드 확인)"

        if header.startswith(b"\xd0\xcf\x11\xe0"):
            return "정상(OLE/HWP 스트림 시그니처 확인)"

        return "정상(스트림 크기·응답 형식 확인)"

    @staticmethod
    def _verify_pdf(path: Path) -> None:
        try:
            document = fitz.open(str(path))
            try:
                if document.page_count <= 0:
                    raise EIASSDownloadError("PDF 페이지가 없습니다.")
            finally:
                document.close()
        except EIASSDownloadError:
            raise
        except Exception as exc:
            raise EIASSDownloadError(f"PDF 구조 검사 실패: {exc}") from exc

    @staticmethod
    def _verify_zip(path: Path) -> None:
        try:
            with zipfile.ZipFile(path) as archive:
                bad_member = archive.testzip()
                if bad_member:
                    raise EIASSDownloadError(f"압축 내부 손상 파일: {bad_member}")
        except EIASSDownloadError:
            raise
        except Exception as exc:
            raise EIASSDownloadError(f"ZIP 계열 구조 검사 실패: {exc}") from exc
