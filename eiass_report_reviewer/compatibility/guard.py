# -*- coding: utf-8 -*-
from __future__ import annotations

from pathlib import Path
from typing import Iterable

from bs4 import BeautifulSoup

from ..exceptions import EIASSParseError
from ..logging_config import LOGGER
from .diagnostics import HtmlDiagnosticStore

NO_RESULT_MARKERS = (
    "검색결과가 없습니다",
    "조회된 데이터가 없습니다",
    "조회 결과가 없습니다",
    "등록된 자료가 없습니다",
    "등록된 내용이 없습니다",
    "검색된 결과가 없습니다",
    "검색 결과가 존재하지 않습니다",
    "조회된 결과가 없습니다",
    "데이터가 존재하지 않습니다",
    "총 0건",
)


class HtmlStructureGuard:
    """Response-contract checks kept separate from parser implementation."""

    def __init__(self, diagnostic_dir: Path) -> None:
        self.diagnostics = HtmlDiagnosticStore(diagnostic_dir)

    @staticmethod
    def _contains_any(text: str, markers: Iterable[str]) -> bool:
        return any(marker in text for marker in markers)

    def validate_search(self, html: str, parsed_count: int, type_code: str, page: int) -> None:
        text = html or ""
        if parsed_count > 0 or self._contains_any(text, NO_RESULT_MARKERS):
            return

        soup = BeautifulSoup(text, "html.parser")
        has_result_container = bool(
            soup.select("table.disTm, table tbody, .search_result, .result_list, .list_type")
        )
        has_result_rows = bool(soup.select("table tbody tr, .search_result li, .result_list li"))
        has_detail_link_pattern = any(
            token in text for token in (
                "eiaInfo.do", "afterInfo.do", "perInfo.do", "REVIRPT_SEQ", "AES_SEQ",
                "'eia'", "'after'", "'per'", '"eia"', '"after"', '"per"',
            )
        )
        suspicious_page = self._contains_any(
            text,
            ("로그인", "서비스 점검", "시스템 오류", "오류가 발생", "접근이 제한", "권한이 없습니다"),
        )

        if has_result_container and not has_result_rows and not suspicious_page:
            return
        if has_result_rows and not has_detail_link_pattern:
            LOGGER.error("EIASS 검색 결과행은 있으나 상세 링크 패턴을 찾지 못했습니다.")

        path = self.diagnostics.save(f"search_{type_code}_page_{page}", text)
        LOGGER.error("EIASS 검색 HTML 구조 이상 감지: type=%s page=%s saved=%s", type_code, page, path)
        raise EIASSParseError(
            "EIASS 검색 화면 구조가 변경되었거나 비정상 응답이 수신되었습니다. "
            f"진단 HTML을 저장했습니다: {path}"
        )

    def validate_detail(
        self,
        html: str,
        project_key: str,
        detail_values: Iterable[str],
        attachment_count: int,
    ) -> None:
        text = html or ""
        meaningful_detail = any(value and value != "-" for value in detail_values)
        folded = text.casefold()
        has_attachment_markers = any(
            token.casefold() in folded
            for token in (
                "FILE_SEQ", "fileSeq", "downloadFileByFileSeq", "data-file-seq",
                "data-fileseq", "fileDown(", "downloadFile(", "viewFile(", "원문정보",
            )
        )
        explicit_no_attachments = self._contains_any(
            text,
            (
                "등록된 첨부", "첨부문서가 없습니다", "등록된 자료가 없습니다",
                "원문은 비공개", "원문은 열람", "원문 제공 동의 사업만 다운로드",
                "평가진행중인 사업", "비공개 요청 사업", "원문을 제공하지",
                "다운로드를 제공하지", "열람 및 인쇄만 가능",
            ),
        )

        if meaningful_detail and attachment_count > 0:
            return
        if meaningful_detail and attachment_count == 0 and not has_attachment_markers:
            return
        if meaningful_detail and attachment_count == 0 and explicit_no_attachments:
            return

        soup = BeautifulSoup(text, "html.parser")
        has_expected_structure = bool(
            soup.select("table, ul.accordion_list, .accordion_cont")
        ) and any(token in text for token in ("사업위치", "협의기관", "승인기관", "원문정보"))

        # If attachment markers remain but no attachment was parsed, do not silently accept.
        if has_expected_structure and not (has_attachment_markers and attachment_count == 0):
            return

        path = self.diagnostics.save(f"detail_{project_key}", text)
        LOGGER.error("EIASS 상세 HTML 구조 이상 감지: project=%s saved=%s", project_key, path)
        raise EIASSParseError(
            "EIASS 상세화면 구조가 변경되었거나 비정상 응답이 수신되었습니다. "
            f"진단 HTML을 저장했습니다: {path}"
        )
