# -*- coding: utf-8 -*-
"""Backward-compatible parser façade.

New code should depend on ``parsers.ParserAdapterRegistry``. Existing imports of
``EIASSParser`` continue to work while the current implementation lives in the
versioned HTML adapter.
"""
from __future__ import annotations

from typing import List, Optional, Tuple

from bs4 import BeautifulSoup

from .models import Attachment, Project, ProjectDetail
from .parsers import (
    DEFAULT_PARSER_REGISTRY,
    EIASSHtmlV1Adapter,
    FileSequenceParser,
    ParserAdapterRegistry,
)


class EIASSParser:
    VIEW_RE = EIASSHtmlV1Adapter.VIEW_RE
    DATE_RE = EIASSHtmlV1Adapter.DATE_RE
    FILE_SEQ_RE_LIST = FileSequenceParser.PATTERNS
    registry: ParserAdapterRegistry = DEFAULT_PARSER_REGISTRY
    _legacy_adapter = EIASSHtmlV1Adapter()

    @classmethod
    def parse_search_results(cls, html: str, type_code: str) -> List[Project]:
        return cls.registry.parse_search_results(html, type_code)

    @classmethod
    def parse_search_total_count(cls, html: str, type_code: str) -> int | None:
        return cls.registry.parse_search_total_count(html, type_code)

    @classmethod
    def parse_project_detail(
        cls,
        html: str,
        project: Project,
    ) -> Tuple[ProjectDetail, List[Attachment]]:
        return cls.registry.parse_project_detail(html, project)

    @classmethod
    def _parse_file_seq(cls, href: str, link_text: str) -> Optional[str]:
        return FileSequenceParser.parse(href, link_text)

    @classmethod
    def _parse_attachments(cls, soup: BeautifulSoup) -> List[Attachment]:
        return cls._legacy_adapter.attachment_parser.parse(soup)

    @classmethod
    def _extract_value_v5_style(cls, soup: BeautifulSoup, keywords: List[str]) -> str:
        return cls._legacy_adapter.extract_value(soup, keywords)

    @classmethod
    def _clean_text(cls, cell, keyword: str = "") -> str:
        return cls._legacy_adapter.clean_text(cell, keyword)
