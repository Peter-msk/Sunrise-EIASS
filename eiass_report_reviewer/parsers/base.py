# -*- coding: utf-8 -*-
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import List, Tuple

from ..models import Attachment, Project, ProjectDetail


class EIASSParserAdapter(ABC):
    """Contract for one EIASS response-generation format."""

    name = "unknown"
    version = "0"

    def search_confidence(self, html: str, type_code: str) -> int:
        return 0

    def detail_confidence(self, html: str, project: Project) -> int:
        return 0

    def parse_search_total_count(self, html: str, type_code: str) -> int | None:
        return None

    @abstractmethod
    def parse_search_results(self, html: str, type_code: str) -> List[Project]:
        raise NotImplementedError

    @abstractmethod
    def parse_project_detail(
        self,
        html: str,
        project: Project,
    ) -> Tuple[ProjectDetail, List[Attachment]]:
        raise NotImplementedError
