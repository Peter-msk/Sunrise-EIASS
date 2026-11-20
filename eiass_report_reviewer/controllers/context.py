# -*- coding: utf-8 -*-
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Optional

from PyQt5.QtCore import QSettings, QThread
from PyQt5.QtWidgets import QWidget

from ..application_state import ApplicationState
from ..models import EIASSConfig
from ..pdf_cache import PdfCacheManager
from ..worker_registry import WorkerRegistry

if TYPE_CHECKING:
    from .pagination import ResultPaginationModel
    from ..models import Project
    from ..ui.widgets import (
        AppHeader, AppStatusBar, DocumentsPanel, PdfViewerWidget,
        ProjectDetailPanel, ProjectResultsPanel, SearchPanel,
    )


@dataclass(frozen=True)
class AppViews:
    header: "AppHeader"
    search: "SearchPanel"
    results: "ProjectResultsPanel"
    detail: "ProjectDetailPanel"
    documents: "DocumentsPanel"
    status: "AppStatusBar"
    pdf: Optional["PdfViewerWidget"] = None


@dataclass
class ControllerSet:
    search: Optional[Any] = None
    results: Optional[Any] = None
    pdf: Optional[Any] = None
    download: Optional[Any] = None
    update: Optional[Any] = None
    control: Optional[Any] = None
    support: Optional[Any] = None

    def require_search(self) -> Any:
        if self.search is None:
            raise RuntimeError("SearchController가 아직 연결되지 않았습니다.")
        return self.search

    def require_results(self) -> Any:
        if self.results is None:
            raise RuntimeError("ResultsController가 아직 연결되지 않았습니다.")
        return self.results

    def require_update(self) -> Any:
        if self.update is None:
            raise RuntimeError("SunriseUpdateController가 아직 연결되지 않았습니다.")
        return self.update

    def require_control(self) -> Any:
        if self.control is None:
            raise RuntimeError("SunriseControlController가 아직 연결되지 않았습니다.")
        return self.control

    def require_pdf(self) -> Any:
        if self.pdf is None:
            raise RuntimeError("PdfViewerController가 아직 연결되지 않았습니다.")
        return self.pdf

    def require_support(self) -> Any:
        if self.support is None:
            raise RuntimeError("SupportController가 아직 연결되지 않았습니다.")
        return self.support

    def require_download(self) -> Any:
        if self.download is None:
            raise RuntimeError("DownloadController가 아직 연결되지 않았습니다.")
        return self.download


@dataclass
class ControllerContext:
    """Controllers receive explicit state, views and infrastructure."""

    window: QWidget
    state: ApplicationState
    views: AppViews
    settings: QSettings
    result_pages: "ResultPaginationModel[Project]"
    worker_registry: WorkerRegistry
    pdf_cache: PdfCacheManager
    controllers: ControllerSet

    def track_worker(self, worker: QThread) -> QThread:
        return self.worker_registry.track(worker)

    def make_config(self) -> EIASSConfig:
        return EIASSConfig(max_pages=self.views.search.spin_max_pages.value())
