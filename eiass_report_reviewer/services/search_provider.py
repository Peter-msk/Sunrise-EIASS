# -*- coding: utf-8 -*-
from __future__ import annotations

from typing import Callable, List, Optional, Protocol

from ..client import EIASSClient
from ..models import EIASSConfig, Project, SearchOptions


class SearchProvider(Protocol):
    provider_id: str
    display_name: str

    def search(
        self,
        keyword: str,
        type_filter: str,
        options: SearchOptions,
        progress: Optional[Callable[[str], None]] = None,
        batch_callback: Optional[Callable[[List[Project]], None]] = None,
    ) -> List[Project]: ...

    def close(self) -> None: ...


class BusinessSearchProvider:
    """EIASS 사업 검색 API를 감싸는 기본 SearchProvider."""

    provider_id = "eiass_business"
    display_name = "EIASS 사업 통합검색"

    def __init__(self, config: EIASSConfig, cancel_check: Optional[Callable[[], bool]] = None):
        self.client = EIASSClient(config, cancel_check=cancel_check)

    def search(
        self,
        keyword: str,
        type_filter: str,
        options: SearchOptions,
        progress: Optional[Callable[[str], None]] = None,
        batch_callback: Optional[Callable[[List[Project]], None]] = None,
    ) -> List[Project]:
        return self.client.search_projects(
            keyword,
            type_filter,
            options,
            progress=progress,
            batch_callback=batch_callback,
        )

    def close(self) -> None:
        self.client.close()
