# -*- coding: utf-8 -*-
from __future__ import annotations

from typing import Iterable, List, Tuple

from ..models import Attachment, Project, ProjectDetail
from .base import EIASSParserAdapter


class ParserAdapterRegistry:
    """Select the best registered parser without coupling client code to HTML layout."""

    def __init__(self, adapters: Iterable[EIASSParserAdapter] | None = None) -> None:
        self._adapters: list[EIASSParserAdapter] = list(adapters or [])

    @property
    def adapters(self) -> tuple[EIASSParserAdapter, ...]:
        return tuple(self._adapters)

    def register(self, adapter: EIASSParserAdapter, *, prepend: bool = False) -> None:
        if prepend:
            self._adapters.insert(0, adapter)
        else:
            self._adapters.append(adapter)

    def parse_search_results(self, html: str, type_code: str) -> List[Project]:
        adapter = self._select_search_adapter(html, type_code)
        return adapter.parse_search_results(html, type_code)

    def parse_search_total_count(self, html: str, type_code: str) -> int | None:
        adapter = self._select_search_adapter(html, type_code)
        return adapter.parse_search_total_count(html, type_code)

    def parse_project_detail(
        self,
        html: str,
        project: Project,
    ) -> Tuple[ProjectDetail, List[Attachment]]:
        adapter = self._select_detail_adapter(html, project)
        return adapter.parse_project_detail(html, project)

    def selected_search_adapter_name(self, html: str, type_code: str) -> str:
        return self._select_search_adapter(html, type_code).name

    def selected_detail_adapter_name(self, html: str, project: Project) -> str:
        return self._select_detail_adapter(html, project).name

    def _select_search_adapter(self, html: str, type_code: str) -> EIASSParserAdapter:
        return self._select(lambda adapter: adapter.search_confidence(html, type_code))

    def _select_detail_adapter(self, html: str, project: Project) -> EIASSParserAdapter:
        return self._select(lambda adapter: adapter.detail_confidence(html, project))

    def _select(self, scorer) -> EIASSParserAdapter:
        if not self._adapters:
            raise RuntimeError("등록된 EIASS 파서 어댑터가 없습니다.")
        # Registration order resolves ties and keeps current-version behavior deterministic.
        return max(self._adapters, key=scorer)
