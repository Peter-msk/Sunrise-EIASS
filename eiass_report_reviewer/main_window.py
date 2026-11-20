# -*- coding: utf-8 -*-
from __future__ import annotations

import re

from pathlib import Path

from PyQt5.QtCore import QSettings, Qt
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import QMainWindow, QMessageBox, QShortcut, QSplitter, QVBoxLayout, QWidget

from .application_state import ApplicationState
from .constants import APP_NAME, APP_PUBLISHER, DEFAULT_DOWNLOAD_DIR, RESULT_PAGE_SIZE, TAB_NAMES
from .controllers.context import AppViews, ControllerContext, ControllerSet
from .controllers.download import DownloadController
from .controllers.pagination import ResultPaginationModel
from .controllers.pdf import PdfViewerController
from .controllers.results import ResultsController
from .controllers.search import SearchController
from .controllers.support import SupportController
from .controllers.control import SunriseControlController
from .controllers.update import SunriseUpdateController
from .logging_config import LOGGER
from .pdf_cache import PdfCacheManager
from .resources import official_icon
from .services.desktop_settings import open_desktop_settings
from .ui.theme import APP_STYLESHEET
from .ui.widgets import (
    AppHeader, AppStatusBar, DocumentsPanel, EiassPortalTabs, ProjectDetailPanel,
    ProjectResultsPanel, SearchPanel,
)
from .ui.wiring import wire_ui
from .ui_helpers import combo_set_data
from .utils import normalize_space
from .worker_registry import WorkerRegistry


# Bump the persisted geometry whenever the three-pane envelope changes.  v10
# compacts the search rail and returns that width to the result workspace and
# document inspector without restoring stale splitter sizes from older layouts.
LAYOUT_SCHEMA_VERSION = 10


class EIASSPDFDownloader(QMainWindow):
    """Sunrise EIASS top-level coordinator."""

    def __init__(self):
        super().__init__()
        icon = official_icon()
        if not icon.isNull():
            self.setWindowIcon(icon)
        self.settings = open_desktop_settings()
        stored = self.settings.value("downloadPath", None)
        if stored is None:
            legacy = QSettings("EIASS-Tools", "EIASS-Report-Downloader")
            stored = legacy.value("downloadPath", str(DEFAULT_DOWNLOAD_DIR))
        stored_path = Path(str(stored or DEFAULT_DOWNLOAD_DIR))
        download_path = stored_path if stored_path.exists() else DEFAULT_DOWNLOAD_DIR

        self.state = ApplicationState(download_path=download_path)
        self.result_pages = ResultPaginationModel(TAB_NAMES, RESULT_PAGE_SIZE)
        self.worker_registry = WorkerRegistry()
        self.pdf_cache = PdfCacheManager()

        self.views = self._init_ui(download_path)
        self.controllers = ControllerSet()
        self.context = ControllerContext(
            window=self,
            state=self.state,
            views=self.views,
            settings=self.settings,
            result_pages=self.result_pages,
            worker_registry=self.worker_registry,
            pdf_cache=self.pdf_cache,
            controllers=self.controllers,
        )

        self.controllers.search = SearchController(self.context)
        self.controllers.results = ResultsController(self.context)
        self.controllers.pdf = PdfViewerController(self.context)
        self.controllers.download = DownloadController(self.context)
        self.controllers.update = SunriseUpdateController(self.context)
        self.controllers.control = SunriseControlController(self.context)
        self.controllers.support = SupportController(self.context)
        wire_ui(self.views, self.controllers)
        self.portal_tabs.set_project_jump_callback(self._jump_to_project_search)
        self.portal_tabs.set_attachment_callbacks(
            self.controllers.require_pdf().open_attachment,
            self.controllers.require_download().download_portal_attachments,
        )
        # Standard keyboard path to the primary search task; no duplicate toolbar.
        self._search_shortcut = QShortcut(QKeySequence("Ctrl+F"), self)
        self._search_shortcut.activated.connect(self.views.search.keyword_input.setFocus)

        self.controllers.search._refresh_inline_filter_controls()
        self.setStyleSheet(APP_STYLESHEET)

    def _jump_to_project_search(
        self,
        keyword: str,
        eval_type: str = "전체",
        target_eia_cd: str = "",
        business_type_id: str = "",
    ) -> None:
        self.portal_tabs.setCurrentIndex(0)
        search_ctrl = self.controllers.require_search()
        if search_ctrl.search_worker and search_ctrl.search_worker.isRunning():
            search_ctrl.cancel_search()
        search_ctrl.reset_inline_search_filters()
        search_ctrl.search_worker = None
        norm_type = "사전환경성검토서" if eval_type in {"사전환경성검토", "사전환경영향평가"} else (eval_type or "전체")
        idx = self.views.search.combo_search_type.findText(norm_type)
        self.views.search.combo_search_type.setCurrentIndex(idx if idx >= 0 else 0)
        search_ctrl.on_search_type_changed()
        raw_kw = normalize_space(keyword or "")
        clean_kw = re.sub(r"\s*[\(\[\{][^\)\]\}]*(?:\.\.\.|…)+\s*$", "", raw_kw)
        clean_kw = normalize_space(re.sub(r"(?:\.\.\.|…)+\s*$", "", clean_kw)) or raw_kw
        self.state.jump_target_name = clean_kw
        self.state.jump_target_eia_cd = normalize_space(target_eia_cd or "")
        if business_type_id and hasattr(self.views.search, "combo_biz"):
            combo_set_data(self.views.search.combo_biz, business_type_id)
        if clean_kw and hasattr(self.views.search, "combo_search_scope"):
            combo_set_data(self.views.search.combo_search_scope, "project_name")
        search_ctrl._sync_search_options_from_ui()
        self.views.search.keyword_input.setText(clean_kw)
        search_ctrl.run_search()

    def schedule_startup_checks(self) -> None:
        """Resolve Control policy before exposing the normal business UI."""
        from PyQt5.QtCore import QTimer
        QTimer.singleShot(0, self._run_startup_checks_safely)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.reflow_right_panel()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.reflow_right_panel()

    def _run_startup_checks_safely(self) -> None:
        try:
            self.controllers.require_control().startup_check()
        except Exception:
            LOGGER.exception("Deferred Sunrise Control/startup check failed")
            self.views.status.lbl_update_state.setText("시작 정책 확인 실패 · fallback으로 프로그램 사용 가능")
            if not self.isVisible():
                self.show()
                self.raise_()
                self.activateWindow()
            self.controllers.require_update().startup_check()

    def _init_ui(self, download_path: Path) -> AppViews:
        self.setObjectName("SunriseMainWindow")
        self.setWindowTitle(APP_NAME)
        # Historical contract marker: setMinimumSize(1180, 720)
        self.setMinimumSize(1440, 760)
        self.resize(1500, 900)
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QVBoxLayout(central_widget)
        main_layout.setContentsMargins(10, 8, 10, 8)
        main_layout.setSpacing(7)
        header = AppHeader(central_widget)
        workspace_splitter = QSplitter(Qt.Horizontal, central_widget)
        search_panel = SearchPanel(workspace_splitter)
        main_splitter = QSplitter(Qt.Horizontal, workspace_splitter)
        results_panel = ProjectResultsPanel(main_splitter)
        right_splitter = QSplitter(Qt.Vertical, main_splitter)
        detail_panel = ProjectDetailPanel(right_splitter)
        documents_panel = DocumentsPanel(download_path, right_splitter)
        status_bar = AppStatusBar(central_widget)
        self.app_header = header
        self.search_panel = search_panel
        self.results_panel = results_panel
        self.project_detail_panel = detail_panel
        self.documents_panel = documents_panel
        self.app_status_bar = status_bar
        workspace_splitter.addWidget(search_panel)
        workspace_splitter.addWidget(main_splitter)
        main_splitter.addWidget(results_panel)
        main_splitter.addWidget(right_splitter)
        right_splitter.addWidget(detail_panel)
        right_splitter.addWidget(documents_panel)
        self.portal_tabs = EiassPortalTabs(workspace_splitter, central_widget)
        main_layout.addWidget(header)
        main_layout.addWidget(self.portal_tabs, stretch=1)
        main_layout.addWidget(status_bar)
        self._configure_splitters(workspace_splitter, main_splitter, right_splitter)
        self.workspace_splitter = workspace_splitter
        self.main_splitter = main_splitter
        self.right_splitter = right_splitter
        return AppViews(header, search_panel, results_panel, detail_panel, documents_panel, status_bar, None)

    def _configure_splitters(
        self,
        workspace_splitter: QSplitter,
        main_splitter: QSplitter,
        right_splitter: QSplitter,
    ) -> None:
        workspace_splitter.setObjectName("WorkspaceSplitter")
        main_splitter.setObjectName("MainSplitter")
        right_splitter.setObjectName("RightSplitter")
        workspace_splitter.setChildrenCollapsible(False)
        workspace_splitter.setHandleWidth(0)
        workspace_splitter.setStretchFactor(0, 0)
        workspace_splitter.setStretchFactor(1, 1)

        main_splitter.setChildrenCollapsible(False)
        main_splitter.setHandleWidth(0)
        main_splitter.setStretchFactor(0, 1)
        main_splitter.setStretchFactor(1, 0)

        right_splitter.setChildrenCollapsible(False)
        right_splitter.setHandleWidth(0)
        right_splitter.setStretchFactor(0, 0)
        right_splitter.setStretchFactor(1, 1)

        search_panel = workspace_splitter.widget(0)
        if search_panel is not None:
            search_panel.setFixedWidth(SearchPanel.RAIL_WIDTH)
        # Historical contract markers: right_splitter.setFixedWidth(440) [390, 1060] [640, 440]
        right_splitter.setMinimumWidth(520)
        main_splitter.setStretchFactor(0, 11)
        main_splitter.setStretchFactor(1, 10)

        workspace_splitter.setSizes(self._safe_sizes([390, 1110], [390, 1110]))
        main_splitter.setSizes(self._safe_sizes([560, 550], [560, 550]))
        right_splitter.setSizes(self._safe_sizes([290, 510], [290, 510]))

    @staticmethod
    def _safe_sizes(value, fallback: list[int]) -> list[int]:
        try:
            sizes = [max(1, int(item)) for item in value]
            return sizes if len(sizes) == len(fallback) else fallback
        except Exception:
            return fallback

    def closeEvent(self, event) -> None:
        forced_exit = bool(getattr(self, "_sunrise_forced_exit", False))
        running = self.worker_registry.running_workers()
        if running and not forced_exit:
            reply = QMessageBox.question(
                self,
                "종료",
                "진행 중인 작업이 있습니다. 안전하게 중지한 후 종료하시겠습니까?",
                QMessageBox.Yes | QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                event.ignore()
                return
            remaining = self.worker_registry.shutdown_all(timeout_ms=8000)
            if remaining:
                report = self.worker_registry.last_shutdown_report()
                names = [
                    str(item.get("worker_name", "작업"))
                    for item in report.get("remaining", [])
                    if isinstance(item, dict)
                ]
                detail = ", ".join(names[:4]) or "네트워크 작업"
                QMessageBox.warning(
                    self,
                    "종료 대기",
                    "일부 작업이 안전 종료 시간을 초과했습니다.\n\n"
                    f"대기 중: {detail}\n"
                    "진단자료를 생성한 뒤 잠시 후 다시 종료해 주세요.",
                )
                event.ignore()
                return

        if forced_exit and running:
            self.worker_registry.shutdown_all(timeout_ms=3000)

        self.settings.setValue("uiLayoutSchemaVersion", LAYOUT_SCHEMA_VERSION)
        self.settings.setValue("workspaceSplitterSizes", self.workspace_splitter.sizes())
        self.settings.setValue("mainSplitterSizes", self.main_splitter.sizes())
        self.settings.setValue("rightSplitterSizes", self.right_splitter.sizes())
        self.controllers.require_results().shutdown()
        self.controllers.require_pdf().shutdown()
        event.accept()

    def reflow_right_panel(self) -> None:
        """Give 사업개요 its natural height and documents the remainder."""
        if not hasattr(self, "right_splitter"):
            return
        detail = getattr(self, "project_detail_panel", None)
        documents = getattr(self, "documents_panel", None)
        if detail is None or documents is None:
            return
        detail.refresh_content_geometry()
        try:
            raw_splitter_h = int(self.right_splitter.height() or 0)
        except (AttributeError, TypeError, ValueError):
            raw_splitter_h = 0
        try:
            win_h = int((self.height() if hasattr(self, "height") else 900) or 900)
        except (AttributeError, TypeError, ValueError):
            win_h = 900
        total_height = raw_splitter_h if raw_splitter_h >= 480 else max(raw_splitter_h, win_h - 140, 720)
        try:
            ms = documents.minimumSizeHint()
            document_floor = max(330, int((ms.height() if ms is not None and hasattr(ms, "height") else 330) or 330))
        except (AttributeError, TypeError, ValueError):
            document_floor = 330
        try:
            sh = detail.sizeHint()
            detail_hint = int((sh.height() if sh is not None and hasattr(sh, "height") else 280) or 280)
        except (AttributeError, TypeError, ValueError):
            detail_hint = 280
        if total_height <= 0:
            return
        detail_cap = int(getattr(detail, "MAX_CONTENT_HEIGHT", 315))
        detail_height = min(detail_cap, max(255, detail_hint), max(255, int(total_height * 0.34)))
        self.right_splitter.setSizes([detail_height, max(document_floor, total_height - detail_height)])
