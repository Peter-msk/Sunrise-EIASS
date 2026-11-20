# -*- coding: utf-8 -*-
"""Backward-compatible façade for EIASS response-structure validation."""
from __future__ import annotations

from pathlib import Path
from typing import Iterable

from .compatibility import HtmlStructureGuard
from .constants import HTML_DIAGNOSTIC_DIR as _DEFAULT_HTML_DIAGNOSTIC_DIR

# Kept patchable for existing tests and deployments.
HTML_DIAGNOSTIC_DIR: Path = _DEFAULT_HTML_DIAGNOSTIC_DIR


def validate_search_html(html: str, parsed_count: int, type_code: str, page: int) -> None:
    HtmlStructureGuard(HTML_DIAGNOSTIC_DIR).validate_search(html, parsed_count, type_code, page)


def validate_detail_html(
    html: str,
    project_key: str,
    detail_values: Iterable[str],
    attachment_count: int,
) -> None:
    HtmlStructureGuard(HTML_DIAGNOSTIC_DIR).validate_detail(
        html,
        project_key,
        detail_values,
        attachment_count,
    )
