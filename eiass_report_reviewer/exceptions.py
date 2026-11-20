# -*- coding: utf-8 -*-
"""Sunrise EIASS typed error hierarchy.

User-facing controllers may translate these errors into concise Korean messages,
while logs retain an error code and operation context.  Legacy names remain as
subclasses for compatibility with existing callers.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping


@dataclass(frozen=True)
class ErrorContext:
    operation_id: str = ""
    stage: str = ""
    details: Mapping[str, object] | None = None


class EIASSApplicationError(RuntimeError):
    code = "EIASS_APPLICATION_ERROR"
    user_message = "작업을 완료하지 못했습니다."

    def __init__(self, message: str = "", *, context: ErrorContext | None = None) -> None:
        super().__init__(message or self.user_message)
        self.context = context or ErrorContext()


class EIASSCancelledError(EIASSApplicationError):
    code = "EIASS_CANCELLED"
    user_message = "사용자가 작업을 중지했습니다."


class EIASSNetworkError(EIASSApplicationError):
    code = "EIASS_NETWORK_ERROR"
    user_message = "EIASS 서버와 통신하지 못했습니다."


class EIASSRateLimitError(EIASSNetworkError):
    code = "EIASS_RATE_LIMIT"
    user_message = "EIASS 서버 요청이 일시적으로 제한되었습니다."


class EIASSParseError(EIASSApplicationError):
    code = "EIASS_PARSE_ERROR"
    user_message = "EIASS 화면 구조를 해석하지 못했습니다."


class EIASSHtmlStructureError(EIASSParseError):
    code = "EIASS_HTML_STRUCTURE_CHANGED"
    user_message = "EIASS 화면 구조가 변경되어 결과를 확인하지 못했습니다."


class EIASSFilterMismatchError(EIASSApplicationError):
    code = "EIASS_FILTER_MISMATCH"
    user_message = "검색조건과 일치하지 않는 결과가 확인되었습니다."


class EIASSDetailUnavailableError(EIASSApplicationError):
    code = "EIASS_DETAIL_UNAVAILABLE"
    user_message = "사업 상세정보를 확인하지 못했습니다."


class EIASSDocumentUnavailableError(EIASSApplicationError):
    code = "EIASS_DOCUMENT_UNAVAILABLE"
    user_message = "원문을 확인하거나 내려받을 수 없습니다."


class EIASSDownloadError(EIASSApplicationError):
    code = "EIASS_DOWNLOAD_ERROR"
    user_message = "원문 다운로드에 실패했습니다."


class SecureDiskWriteError(EIASSDownloadError):
    code = "SECUREDISK_WRITE_ERROR"
    user_message = "지정된 저장경로에 파일을 기록하지 못했습니다."


class DownloadIntegrityError(EIASSDownloadError):
    code = "DOWNLOAD_INTEGRITY_ERROR"
    user_message = "내려받은 파일의 형식 또는 크기가 올바르지 않습니다."


class UpdateTransactionError(EIASSApplicationError):
    code = "UPDATE_TRANSACTION_ERROR"
    user_message = "새 버전으로 전환하지 못해 기존 버전을 유지했습니다."


class BuildPublishError(EIASSApplicationError):
    code = "BUILD_PUBLISH_ERROR"
    user_message = "빌드는 완료됐지만 공식 결과 폴더 게시에 실패했습니다."
