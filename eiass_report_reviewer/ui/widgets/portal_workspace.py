# -*- coding: utf-8 -*-
"""Top-level EIASS Sitemap 4-Tab Workspace and Live In-App Search Engines (v4.6.3).

Strictly mirrors the 4 top-level menus in the official Sitemap (사이트 맵) of https://www.eiass.go.kr/:
  1. 사업조회 (평가정보조회 — 전체/전략/소규모/환경/사후/사전/기후변화영향평가)
  2. 환경영향평가소개 (환경영향평가제도안내 · 법령정보 · 작성가이드라인 · 측정망연계)
  3. 협의통계 (협의현황 조회 · 협의대장 조회)
  4. 국민참여 (협의진행현황 · 평가항목 결정내용 공람 · 평가서 초안 공람 · 행정처분현황 · 공지사항 · Q&A · FAQ · 튜토리얼)

All external EIASS web-redirect buttons are removed so every feature (search, detail overview,
PDF preview, single/selected/all download, and cross-tab project lookup) operates 100% natively in-app.
"""
from __future__ import annotations

import csv
import math
import webbrowser
import urllib.parse
from dataclasses import replace
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...constants import BASE_URL, DOC_FILTER_ALL, DOWNLOAD_URL_TEMPLATE
from ...models import Attachment, EIASSConfig, Project, ProjectDetail
from ...services.detail_cache import SHARED_DETAIL_CACHE
from .document_filter_bar import DocumentFilterBar
from ...services.eiass_portal_service import (
    BoardPostItem,
    EIA_17_SECTORS,
    EIA_SYSTEM_OVERVIEW_TEXT,
    EIASSPortalService,
    MONITORING_NETWORK_SYSTEMS,
    OFFICIAL_TUTORIAL_STEPS,
    PublicParticipationItem,
    StatisticRecordItem,
    build_default_participation_attachments,
    build_default_participation_details,
    register_portal_synth_pdf,
)
from ...utils import clean_naver_map_address, naver_map_search_url
from ..delegates import CenteredCheckBoxDelegate, TableActionDelegate


PAGE_SIZE_OPTIONS = ("10개", "20개", "30개", "40개", "50개")
DEFAULT_PORTAL_PAGE_SIZE = 20


def _parse_page_size_text(text: str, default: int = DEFAULT_PORTAL_PAGE_SIZE) -> int:
    digits = "".join(ch for ch in str(text or "") if ch.isdigit())
    try:
        val = int(digits)
        return val if val in (10, 20, 30, 40, 50) else default
    except Exception:
        return default


def _make_page_size_combo(default: int = DEFAULT_PORTAL_PAGE_SIZE) -> QComboBox:
    combo = QComboBox()
    combo.setObjectName("PortalPageSizeCombo")
    combo.setMinimumWidth(82)
    combo.addItems(list(PAGE_SIZE_OPTIONS))
    target = f"{default}개"
    idx = combo.findText(target)
    combo.setCurrentIndex(idx if idx >= 0 else 1)
    combo.setToolTip("한 화면에 표시할 목록 개수 (10개 / 20개 / 30개 / 40개 / 50개)")
    return combo


class _PortalFetchWorker(QThread):
    """Background worker for live EIASS portal board/participation/statistics queries."""

    finished_items = pyqtSignal(str, object, str)

    def __init__(self, task_kind: str, fn: Callable[[], object], parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.task_kind = task_kind
        self._fn = fn

    def run(self) -> None:
        try:
            result = self._fn()
            self.finished_items.emit(self.task_kind, result, "")
        except Exception as exc:
            self.finished_items.emit(self.task_kind, None, str(exc))


def _configure_portal_table(
    table: QTableWidget,
    headers: List[str],
    stretch_col: int = 1,
    col_widths: Optional[Dict[int, int]] = None,
) -> None:
    table.setObjectName("PortalDataTable")
    table.setColumnCount(len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.setAlternatingRowColors(True)
    table.setWordWrap(True)
    vh = table.verticalHeader()
    if vh is not None:
        vh.setVisible(False)
        if hasattr(vh, "setMinimumSectionSize"):
            vh.setMinimumSectionSize(34)
        vh.setDefaultSectionSize(36)
    hh = table.horizontalHeader()
    if hh is not None:
        if hasattr(hh, "setStretchLastSection"):
            hh.setStretchLastSection(stretch_col == len(headers) - 1)
        for idx in range(len(headers)):
            if idx == stretch_col:
                hh.setSectionResizeMode(idx, QHeaderView.Stretch)
            else:
                hh.setSectionResizeMode(idx, QHeaderView.Interactive)
                if col_widths and idx in col_widths:
                    table.setColumnWidth(idx, col_widths[idx])


def _auto_fit_rows(table: QTableWidget) -> None:
    try:
        rc = int(table.rowCount())
        if rc <= 0:
            return
        if hasattr(table, "setUpdatesEnabled"):
            table.setUpdatesEnabled(False)
        try:
            table.resizeRowsToContents()
            for r in range(rc):
                rh = int(table.rowHeight(r)) if hasattr(table, "rowHeight") else 35
                if hasattr(table, "setRowHeight"):
                    table.setRowHeight(r, max(35, min(58, rh if rh > 0 else 35)))
        finally:
            if hasattr(table, "setUpdatesEnabled"):
                table.setUpdatesEnabled(True)
    except Exception:
        pass


def _selected_table_row(table: QTableWidget) -> int:
    items = table.selectedItems() if hasattr(table, "selectedItems") else []
    cur = table.currentRow() if hasattr(table, "currentRow") else -1
    if 0 <= cur < table.rowCount() and (not items or any(it.row() == cur for it in items)):
        return cur
    if items:
        return items[-1].row()
    return cur


def _select_table_row(table: QTableWidget, row: int) -> None:
    if row < 0 or row >= table.rowCount():
        return
    was_blocked = table.signalsBlocked() if hasattr(table, "signalsBlocked") else False
    if hasattr(table, "blockSignals"):
        table.blockSignals(True)
    try:
        if hasattr(table, "clearSelection"):
            table.clearSelection()
        if hasattr(table, "setCurrentCell"):
            table.setCurrentCell(row, 0)
        if hasattr(table, "selectRow"):
            table.selectRow(row)
    finally:
        if hasattr(table, "blockSignals"):
            table.blockSignals(was_blocked)


def _make_scrollable_detail_label(object_name: str = "PortalDetailContent") -> tuple[QScrollArea, QLabel]:
    scroll = QScrollArea()
    scroll.setObjectName("PortalDetailScroll")
    scroll.setWidgetResizable(True)
    container = QWidget()
    container.setObjectName("PortalDetailContainer")
    layout = QVBoxLayout(container)
    layout.setContentsMargins(12, 10, 12, 10)
    layout.setSpacing(6)
    label = QLabel("목록에서 항목을 선택하면 상세 본문과 첨부파일 정보를 이 영역에서 열람할 수 있습니다.")
    label.setObjectName(object_name)
    label.setWordWrap(True)
    label.setAlignment(Qt.AlignTop | Qt.AlignLeft)
    label.setTextInteractionFlags(Qt.TextSelectableByMouse)
    layout.addWidget(label)
    layout.addStretch(1)
    scroll.setWidget(container)
    return scroll, label


class EiassPortalTabs(QTabWidget):
    """Top-level 4-Tab Sitemap Workspace matching https://www.eiass.go.kr/."""

    TOP_TAB_TITLES = (
        "사업조회",
        "환경영향평가소개",
        "협의통계",
        "국민참여",
    )

    def __init__(
        self,
        project_workspace: QWidget,
        parent: Optional[QWidget] = None,
        portal_service: Optional[EIASSPortalService] = None,
    ):
        super().__init__(parent)
        self.setObjectName("EiassPortalTabs")
        self.project_workspace = project_workspace
        self.portal_service = portal_service or EIASSPortalService(EIASSConfig())
        self._active_workers: List[_PortalFetchWorker] = []
        self._portal_req_ids: Dict[str, int] = {}
        self._worker_req_ids: Dict[str, int] = {}
        self._project_jump_callback: Optional[Callable[[str, str], None]] = None
        self._attachment_preview_callback: Optional[Callable[..., None]] = None
        self._attachment_download_callback: Optional[Callable[[Sequence[Attachment], str], None]] = None

        self._board_pages: Dict[str, int] = {"law": 1, "write": 1, "notice": 1, "qna": 1}
        self._board_totals: Dict[str, int] = {"law": 121, "write": 39, "notice": 391, "qna": 443, "faq": 10}
        self._part_pages: Dict[str, int] = {"state": 1, "result": 1, "choan": 1}
        self._part_totals: Dict[str, int] = {"state": 7517, "result": 2, "choan": 15}
        self._stat_pages: Dict[str, int] = {"status": 1, "register": 1}
        self._stat_totals: Dict[str, int] = {"status": 50, "register": 50}
        self._part_selected_item: Dict[str, Optional[PublicParticipationItem]] = {
            "state": None,
            "result": None,
            "choan": None,
        }
        self._part_filtered_attachments: Dict[str, List[Attachment]] = {
            "state": [],
            "result": [],
            "choan": [],
        }
        self._stat_searched: Dict[str, bool] = {"status": False, "register": False}
        self._stat_all_records: Dict[str, List[StatisticRecordItem]] = {"status": [], "register": []}
        self._stat_cached_summary: Dict[str, Dict[str, object]] = {"status": {}, "register": {}}
        self._part_searched: Dict[str, bool] = {"state": False, "result": True, "choan": False}

        # Tab 0: 사업조회 (평가정보조회)
        self.addTab(self.project_workspace, self.TOP_TAB_TITLES[0])

        # Tab 1: 환경영향평가소개
        self.intro_tab = self._build_intro_tab()
        self.addTab(self.intro_tab, self.TOP_TAB_TITLES[1])

        # Tab 2: 협의통계
        self.statistics_tab = self._build_statistics_tab()
        self.addTab(self.statistics_tab, self.TOP_TAB_TITLES[2])

        # Tab 3: 국민참여 (협의진행현황 · 항목결정공람 · 초안공람 · 행정처분현황 · 공지사항 · Q&A · FAQ · 튜토리얼)
        self.participation_tab = self._build_participation_tab()
        self.addTab(self.participation_tab, self.TOP_TAB_TITLES[3])

        self._live_synced_tabs: set[int] = set()
        self._initial_populating: bool = True
        try:
            self._populate_initial_data()
        finally:
            self._initial_populating = False
        self.currentChanged.connect(self._on_top_tab_changed)

    def _refit_all_portal_tables(self) -> None:
        for attr in (
            "table_system_intro", "table_law", "table_guide", "table_ref_sites",
            "table_stat_status", "table_stat_register",
            "table_part_state", "table_part_result", "table_part_choan",
            "table_notice", "table_qna", "table_faq", "table_tutorial",
        ):
            tbl = getattr(self, attr, None)
            if tbl is not None:
                _auto_fit_rows(tbl)

    def _refit_active_tab_tables(self) -> None:
        idx = self.currentIndex()
        if idx == 1:
            attrs = ("table_system_intro", "table_law", "table_guide", "table_ref_sites")
        elif idx == 2:
            attrs = ("table_stat_status", "table_stat_register")
        elif idx == 3:
            attrs = ("table_part_state", "table_part_result", "table_part_choan", "table_notice", "table_qna", "table_faq", "table_tutorial")
        else:
            return
        for attr in attrs:
            tbl = getattr(self, attr, None)
            if tbl is not None:
                _auto_fit_rows(tbl)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._refit_active_tab_tables()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)

    def _on_top_tab_changed(self, index: int) -> None:
        self._refit_active_tab_tables()
        if index <= 0 or index in self._live_synced_tabs:
            return
        self._live_synced_tabs.add(index)
        if index == 1:
            self._search_board("law", live=True, page=1)
            self._search_board("write", live=True, page=1)
        elif index == 2:
            pass
        elif index == 3:
            self._result_live_synced = True
            self._search_participation("result", live=True, page=1)
            self._search_board("notice", live=True, page=1)
            self._search_board("qna", live=True, page=1)

    def set_project_jump_callback(self, callback: Callable[[str, str], None]) -> None:
        self._project_jump_callback = callback

    def set_attachment_callbacks(
        self,
        preview_cb: Optional[Callable[..., None]] = None,
        download_cb: Optional[Callable[[Sequence[Attachment], str], None]] = None,
    ) -> None:
        self._attachment_preview_callback = preview_cb
        self._attachment_download_callback = download_cb

    def open_participation_for_project(self, section_key: str, project: Project) -> bool:
        """Open 국민참여 subtab (state / result / choan) for a given Project from 사업조회."""
        tab_idx_map = {"state": 0, "result": 1, "choan": 2}
        if section_key not in tab_idx_map:
            section_key = "choan"

        combo_eval: QComboBox = getattr(self, f"combo_part_{section_key}_eval")
        combo_agency: QComboBox = getattr(self, f"combo_part_{section_key}_agency")
        input_kw: QLineEdit = getattr(self, f"input_part_{section_key}_kw")

        self._live_synced_tabs.add(3)
        combo_eval.blockSignals(True)
        combo_agency.blockSignals(True)
        try:
            idx_eval = combo_eval.findText(getattr(project, "type", "") or "")
            if idx_eval < 0:
                idx_eval = combo_eval.findText("전체")
            if idx_eval >= 0:
                combo_eval.setCurrentIndex(idx_eval)
            combo_agency.setCurrentIndex(0)
            input_kw.setText(project.name)
        finally:
            combo_eval.blockSignals(False)
            combo_agency.blockSignals(False)

        self.setCurrentIndex(3)
        self.part_subtabs.setCurrentIndex(tab_idx_map[section_key])
        self._bump_portal_req_id(f"part:{section_key}")
        self._bump_portal_req_id(f"part_detail:{section_key}")
        self._search_participation(section_key, live=True, page=1)
        table_check: QTableWidget = getattr(self, f"table_part_{section_key}")
        for r_i in range(table_check.rowCount()):
            c_it = table_check.item(r_i, 0)
            p_it = c_it.data(Qt.UserRole) if c_it is not None else None
            if isinstance(p_it, PublicParticipationItem) and (
                (project.eia_cd and p_it.eia_cd == project.eia_cd)
                or p_it.project_name == project.name
            ):
                _select_table_row(table_check, r_i)
                self._on_participation_selected(section_key)
                break
        table: QTableWidget = getattr(self, f"table_part_{section_key}")
        # Do not insert an invented participation project when live search is empty.
        return True

    def navigate_to_service(self, label: str, url: str = "") -> bool:
        """Switch to the matching in-app top-level tab and sub-tab for a service label/URL."""
        text = f"{label} {url}".lower()
        if "협의현황" in text or "statuslist" in text:
            self.setCurrentIndex(2)
            self.stat_subtabs.setCurrentIndex(0)
            return True
        if "협의대장" in text or "registerlist" in text or "협의통계" in text:
            self.setCurrentIndex(2)
            self.stat_subtabs.setCurrentIndex(1 if "협의대장" in text or "register" in text else 0)
            return True
        if "법령" in text or "lawlist" in text:
            self.setCurrentIndex(1)
            self.intro_subtabs.setCurrentIndex(1)
            return True
        if "가이드라인" in text or "writelist" in text:
            self.setCurrentIndex(1)
            self.intro_subtabs.setCurrentIndex(2)
            return True
        if "측정망" in text or "자료실" in text or "resourcesite" in text:
            self.setCurrentIndex(1)
            self.intro_subtabs.setCurrentIndex(3)
            return True
        if "제도" in text or "intro.do" in text:
            self.setCurrentIndex(1)
            self.intro_subtabs.setCurrentIndex(0)
            return True
        if "진행현황" in text or "stateeiass" in text or "statesperss" in text:
            self.setCurrentIndex(3)
            self.part_subtabs.setCurrentIndex(0)
            return True
        if "결정내용" in text or "resulteiass" in text or "resultsperss" in text:
            self.setCurrentIndex(3)
            self.part_subtabs.setCurrentIndex(1)
            return True
        if "초안" in text or "choan" in text or "공청회" in text:
            self.setCurrentIndex(3)
            self.part_subtabs.setCurrentIndex(2)
            return True
        if "행정처분" in text or "eia-career" in text:
            self.setCurrentIndex(3)
            self.part_subtabs.setCurrentIndex(3)
            return True
        if "공지사항" in text or "noticelist" in text:
            self.setCurrentIndex(3)
            self.part_subtabs.setCurrentIndex(4)
            return True
        if "q&a" in text or "qnalist" in text:
            self.setCurrentIndex(3)
            self.part_subtabs.setCurrentIndex(5)
            return True
        if "faq" in text or "faqlist" in text:
            self.setCurrentIndex(3)
            self.part_subtabs.setCurrentIndex(6)
            return True
        if "튜토리얼" in text or "menual_part" in text:
            self.setCurrentIndex(3)
            self.part_subtabs.setCurrentIndex(7)
            return True
        if "기후변화" in text or "weatherlist" in text or "사업조회" in text:
            self.setCurrentIndex(0)
            if "기후변화" in text and self._project_jump_callback is not None:
                self._project_jump_callback("", "기후변화영향평가")
            return True
        return False

    # ==================================================================
    # Page-size helpers
    # ==================================================================
    def _get_board_page_size(self, board_type: str) -> int:
        combo_map = {
            "law": getattr(self, "combo_law_page_size", None),
            "write": getattr(self, "combo_guide_page_size", None),
            "notice": getattr(self, "combo_notice_page_size", None),
            "qna": getattr(self, "combo_qna_page_size", None),
        }
        combo = combo_map.get(board_type)
        if combo is None:
            return DEFAULT_PORTAL_PAGE_SIZE
        return _parse_page_size_text(combo.currentText(), DEFAULT_PORTAL_PAGE_SIZE)

    def _get_stat_page_size(self, stat_kind: str) -> int:
        combo = (
            getattr(self, "combo_stat_status_page_size", None)
            if stat_kind == "status"
            else getattr(self, "combo_stat_register_page_size", None)
        )
        if combo is None:
            return DEFAULT_PORTAL_PAGE_SIZE
        return _parse_page_size_text(combo.currentText(), DEFAULT_PORTAL_PAGE_SIZE)

    def _get_part_page_size(self, section_key: str) -> int:
        combo: Optional[QComboBox] = getattr(self, f"combo_part_{section_key}_page_size", None)
        if combo is None:
            return DEFAULT_PORTAL_PAGE_SIZE
        return _parse_page_size_text(combo.currentText(), DEFAULT_PORTAL_PAGE_SIZE)

    # ==================================================================
    # Tab 1: 환경영향평가소개
    #   - 환경영향평가제도안내
    #   - 법령정보
    #   - 작성가이드라인
    #   - 측정망연계
    # ==================================================================
    def _build_intro_tab(self) -> QWidget:
        page = QWidget()
        page.setObjectName("PortalIntroPage")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)

        self.intro_subtabs = QTabWidget(page)
        self.intro_subtabs.setObjectName("PortalSubTabs")
        self.intro_subtabs.addTab(self._build_system_intro_subtab(), "환경영향평가제도안내")
        self.intro_subtabs.addTab(self._build_law_subtab(), "법령정보")
        self.intro_subtabs.addTab(self._build_guideline_subtab(), "작성가이드라인")
        self.intro_subtabs.addTab(self._build_reference_site_subtab(), "측정망연계")
        layout.addWidget(self.intro_subtabs)
        return page

    def _build_system_intro_subtab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        overview_box = QGroupBox("환경평가제도 개요 (근거법률: 환경영향평가법 개정 · 시행일 2021.8.17.)")
        overview_box.setObjectName("PortalDetailGroup")
        ov_layout = QVBoxLayout(overview_box)
        ov_layout.setContentsMargins(12, 10, 12, 8)
        lbl_ov = QLabel(EIA_SYSTEM_OVERVIEW_TEXT)
        lbl_ov.setObjectName("PortalDetailContent")
        lbl_ov.setWordWrap(True)
        ov_layout.addWidget(lbl_ov)
        layout.addWidget(overview_box)

        bar = QFrame()
        bar.setObjectName("PortalSearchBar")
        bar_layout = QHBoxLayout(bar)
        bar_layout.setContentsMargins(10, 6, 10, 6)
        bar_layout.setSpacing(8)
        self.input_system_intro_keyword = QLineEdit()
        self.input_system_intro_keyword.setMinimumWidth(360)
        self.input_system_intro_keyword.setPlaceholderText("17개 환경영향평가 대상사업 분야·규모 검색 (예: 도시개발, 산업입지, 태양력, 풍력, 도로, 철도, 폐기물)")
        btn_search = QPushButton("대상사업 검색")
        btn_search.setObjectName("PortalPrimaryBtn")
        btn_reset = QPushButton("전체 17개 분야 보기")
        bar_layout.addWidget(QLabel("대상사업 분야 검색:"))
        bar_layout.addWidget(self.input_system_intro_keyword, 1)
        bar_layout.addWidget(btn_search)
        bar_layout.addWidget(btn_reset)
        layout.addWidget(bar)

        splitter = QSplitter(Qt.Horizontal, widget)
        self.table_system_intro = QTableWidget(splitter)
        _configure_portal_table(
            self.table_system_intro,
            ["번호", "분야 구분", "법정 대상사업 명칭", "주요 대상사업 및 기준 규모 요약"],
            stretch_col=3,
            col_widths={0: 60, 1: 140, 2: 230},
        )
        detail_group = QGroupBox("선택 분야 환경영향평가 대상사업 상세정보 (법정 세부기준)", splitter)
        detail_group.setObjectName("PortalDetailGroup")
        dg_layout = QVBoxLayout(detail_group)
        scroll, self.lbl_system_intro_detail = _make_scrollable_detail_label()
        dg_layout.addWidget(scroll)
        splitter.addWidget(self.table_system_intro)
        splitter.addWidget(detail_group)
        splitter.setSizes([760, 600])
        layout.addWidget(splitter, 1)

        btn_jump_sector = QPushButton("선택 분야 [사업조회]에서 바로 검색")
        btn_jump_sector.setObjectName("PortalPrimaryBtn")
        bar_layout.addWidget(btn_jump_sector)
        btn_search.clicked.connect(self._filter_system_intro_table)
        self.input_system_intro_keyword.returnPressed.connect(self._filter_system_intro_table)
        btn_reset.clicked.connect(lambda: (self.input_system_intro_keyword.setText(""), self._filter_system_intro_table()))
        btn_jump_sector.clicked.connect(lambda: self._jump_from_system_intro())
        self.table_system_intro.itemSelectionChanged.connect(self._on_system_intro_selected)
        self.table_system_intro.cellClicked.connect(lambda r, _c: (_select_table_row(self.table_system_intro, r), self._on_system_intro_selected()))
        self.table_system_intro.cellDoubleClicked.connect(lambda r, _c: self._jump_from_system_intro(r))
        return widget

    def _build_law_subtab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        bar = QFrame()
        bar.setObjectName("PortalSearchBar")
        grid = QGridLayout(bar)
        grid.setContentsMargins(10, 8, 10, 8)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)

        self.combo_law_cat = QComboBox()
        self.combo_law_cat.setMinimumWidth(100)
        self.combo_law_cat.addItems(["전체", "[사전]", "[영향]"])
        self.combo_law_scope = QComboBox()
        self.combo_law_scope.setMinimumWidth(100)
        self.combo_law_scope.addItems(["제목", "내용", "작성자", "전체"])
        self.combo_law_page_size = _make_page_size_combo(DEFAULT_PORTAL_PAGE_SIZE)
        self.input_law_keyword = QLineEdit()
        self.input_law_keyword.setMinimumWidth(420)
        self.input_law_keyword.setPlaceholderText("법령정보 검색어 입력 (예: 지침, 환경입지컨설팅, 해상풍력, 태양광, 시행령, 기후변화)")
        btn_search = QPushButton("검색")
        btn_search.setObjectName("PortalPrimaryBtn")
        btn_reset = QPushButton("초기화")
        self.lbl_law_count = QLabel("검색결과 : 121건")
        self.lbl_law_count.setObjectName("PortalCountLabel")

        row0 = QHBoxLayout()
        row0.setSpacing(8)
        row0.addWidget(QLabel("구분:"))
        row0.addWidget(self.combo_law_cat)
        row0.addWidget(QLabel("검색기준:"))
        row0.addWidget(self.combo_law_scope)
        row0.addWidget(QLabel("표시개수:"))
        row0.addWidget(self.combo_law_page_size)
        row0.addStretch(1)
        row0.addWidget(self.lbl_law_count)
        grid.addLayout(row0, 0, 0)

        row1 = QHBoxLayout()
        row1.setSpacing(8)
        row1.addWidget(QLabel("검색어:"))
        row1.addWidget(self.input_law_keyword, 1)
        row1.addWidget(btn_search)
        row1.addWidget(btn_reset)
        grid.addLayout(row1, 1, 0)
        layout.addWidget(bar)

        splitter = QSplitter(Qt.Horizontal, widget)
        left_box = QWidget(splitter)
        left_layout = QVBoxLayout(left_box)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(6)
        self.table_law = QTableWidget(left_box)
        _configure_portal_table(
            self.table_law,
            ["번호", "제목", "작성자", "작성일", "파일", "조회수"],
            stretch_col=1,
            col_widths={0: 65, 2: 90, 3: 100, 4: 80, 5: 75},
        )
        left_layout.addWidget(self.table_law, 1)
        left_layout.addWidget(self._build_board_pager("law"))

        right_panel = QGroupBox("법령정보 게시글 본문 및 첨부파일", splitter)
        right_panel.setObjectName("PortalDetailGroup")
        right_layout = QVBoxLayout(right_panel)
        scroll, self.lbl_law_detail = _make_scrollable_detail_label()
        self.table_law_attachments = QTableWidget()
        _configure_portal_table(
            self.table_law_attachments,
            ["선택", "분류", "문서명", "PDF 보기", "다운로드"],
            stretch_col=2,
            col_widths={0: 44, 1: 78, 3: 82, 4: 82},
        )
        self.table_law_attachments.setItemDelegateForColumn(0, CenteredCheckBoxDelegate(self.table_law_attachments))
        self.table_law_attachments.setItemDelegateForColumn(3, TableActionDelegate(self.table_law_attachments))
        self.table_law_attachments.setItemDelegateForColumn(4, TableActionDelegate(self.table_law_attachments))
        self.table_law_attachments.setMaximumHeight(175)
        btn_row = QHBoxLayout()
        self.btn_law_toggle_all = QPushButton("전체 선택/해제")
        self.btn_law_preview_pdf = QPushButton("선택 첨부 PDF 미리보기")
        self.btn_law_download = QPushButton("선택 다운로드")
        self.btn_law_download.setObjectName("PortalPrimaryBtn")
        self.btn_law_download_all = QPushButton("전체 다운로드")
        self.btn_law_download_all.setObjectName("PortalPrimaryBtn")
        btn_row.addWidget(self.btn_law_toggle_all)
        btn_row.addWidget(self.btn_law_preview_pdf)
        btn_row.addWidget(self.btn_law_download)
        btn_row.addWidget(self.btn_law_download_all)
        btn_row.addStretch(1)
        right_layout.addWidget(scroll, 1)
        right_layout.addWidget(QLabel("첨부파일 목록 (PDF 보기 / 다운로드 클릭):"))
        right_layout.addWidget(self.table_law_attachments)
        right_layout.addLayout(btn_row)

        splitter.addWidget(left_box)
        splitter.addWidget(right_panel)
        splitter.setSizes([760, 600])
        layout.addWidget(splitter, 1)

        btn_search.clicked.connect(lambda: self._search_board("law", live=True))
        self.input_law_keyword.returnPressed.connect(lambda: self._search_board("law", live=True))
        self.combo_law_cat.currentIndexChanged.connect(lambda _i: self._search_board("law", live=False))
        self.combo_law_page_size.currentIndexChanged.connect(lambda _i: self._search_board("law", live=False))
        btn_reset.clicked.connect(lambda: (self.combo_law_cat.setCurrentIndex(0), self.input_law_keyword.setText(""), self._search_board("law", live=False)))
        self.table_law.itemSelectionChanged.connect(lambda: self._on_board_row_selected("law"))
        self.table_law.cellClicked.connect(lambda r, _c: (_select_table_row(self.table_law, r), self._on_board_row_selected("law")))
        self.combo_law_scope.currentIndexChanged.connect(lambda _i: self._search_board("law", live=False))
        self.btn_law_toggle_all.clicked.connect(lambda: self._toggle_all_board_attachments("law"))
        self.btn_law_preview_pdf.clicked.connect(lambda: self._handle_board_attachment("law", preview=True))
        self.btn_law_download.clicked.connect(lambda: self._download_board_attachments("law", mode="selected"))
        self.btn_law_download_all.clicked.connect(lambda: self._download_board_attachments("law", mode="all"))
        self.table_law_attachments.cellClicked.connect(lambda r, c: self._on_board_att_cell_clicked("law", r, c))
        self.table_law_attachments.cellDoubleClicked.connect(lambda _r, _c: self._handle_board_attachment("law", preview=True))
        return widget

    def _build_guideline_subtab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        bar = QFrame()
        bar.setObjectName("PortalSearchBar")
        grid = QGridLayout(bar)
        grid.setContentsMargins(10, 8, 10, 8)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)

        self.combo_guide_scope = QComboBox()
        self.combo_guide_scope.setMinimumWidth(100)
        self.combo_guide_scope.addItems(["제목", "내용", "작성자", "전체"])
        self.combo_guide_page_size = _make_page_size_combo(DEFAULT_PORTAL_PAGE_SIZE)
        self.combo_write_page_size = self.combo_guide_page_size
        self.input_guide_keyword = QLineEdit()
        self.input_guide_keyword.setMinimumWidth(420)
        self.input_guide_keyword.setPlaceholderText("작성가이드라인 검색어 입력 (예: 기후변화, 재생에너지, 육해상풍력, 안내서, 사후환경)")
        btn_search = QPushButton("검색")
        btn_search.setObjectName("PortalPrimaryBtn")
        btn_reset = QPushButton("초기화")
        self.lbl_guide_count = QLabel("검색결과 : 39건")
        self.lbl_guide_count.setObjectName("PortalCountLabel")

        row0 = QHBoxLayout()
        row0.setSpacing(8)
        row0.addWidget(QLabel("검색기준:"))
        row0.addWidget(self.combo_guide_scope)
        row0.addWidget(QLabel("표시개수:"))
        row0.addWidget(self.combo_guide_page_size)
        row0.addStretch(1)
        row0.addWidget(self.lbl_guide_count)
        grid.addLayout(row0, 0, 0)

        row1 = QHBoxLayout()
        row1.setSpacing(8)
        row1.addWidget(QLabel("검색어:"))
        row1.addWidget(self.input_guide_keyword, 1)
        row1.addWidget(btn_search)
        row1.addWidget(btn_reset)
        grid.addLayout(row1, 1, 0)
        layout.addWidget(bar)

        splitter = QSplitter(Qt.Horizontal, widget)
        left_box = QWidget(splitter)
        left_layout = QVBoxLayout(left_box)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(6)
        self.table_guide = QTableWidget(left_box)
        _configure_portal_table(
            self.table_guide,
            ["번호", "제목", "작성자", "작성일", "파일", "조회수"],
            stretch_col=1,
            col_widths={0: 65, 2: 90, 3: 100, 4: 80, 5: 75},
        )
        left_layout.addWidget(self.table_guide, 1)
        left_layout.addWidget(self._build_board_pager("write"))

        right_panel = QGroupBox("작성가이드라인 본문 및 첨부파일", splitter)
        right_panel.setObjectName("PortalDetailGroup")
        right_layout = QVBoxLayout(right_panel)
        scroll, self.lbl_guide_detail = _make_scrollable_detail_label()
        self.table_guide_attachments = QTableWidget()
        _configure_portal_table(
            self.table_guide_attachments,
            ["선택", "분류", "문서명", "PDF 보기", "다운로드"],
            stretch_col=2,
            col_widths={0: 44, 1: 78, 3: 82, 4: 82},
        )
        self.table_guide_attachments.setItemDelegateForColumn(0, CenteredCheckBoxDelegate(self.table_guide_attachments))
        self.table_guide_attachments.setItemDelegateForColumn(3, TableActionDelegate(self.table_guide_attachments))
        self.table_guide_attachments.setItemDelegateForColumn(4, TableActionDelegate(self.table_guide_attachments))
        self.table_guide_attachments.setMaximumHeight(175)
        btn_row = QHBoxLayout()
        self.btn_guide_toggle_all = QPushButton("전체 선택/해제")
        self.btn_guide_preview_pdf = QPushButton("선택 첨부 PDF 미리보기")
        self.btn_guide_download = QPushButton("선택 다운로드")
        self.btn_guide_download.setObjectName("PortalPrimaryBtn")
        self.btn_guide_download_all = QPushButton("전체 다운로드")
        self.btn_guide_download_all.setObjectName("PortalPrimaryBtn")
        btn_row.addWidget(self.btn_guide_toggle_all)
        btn_row.addWidget(self.btn_guide_preview_pdf)
        btn_row.addWidget(self.btn_guide_download)
        btn_row.addWidget(self.btn_guide_download_all)
        btn_row.addStretch(1)
        right_layout.addWidget(scroll, 1)
        right_layout.addWidget(QLabel("첨부파일 목록 (PDF 보기 / 다운로드 클릭):"))
        right_layout.addWidget(self.table_guide_attachments)
        right_layout.addLayout(btn_row)

        splitter.addWidget(left_box)
        splitter.addWidget(right_panel)
        splitter.setSizes([760, 600])
        layout.addWidget(splitter, 1)

        btn_search.clicked.connect(lambda: self._search_board("write", live=True))
        self.input_guide_keyword.returnPressed.connect(lambda: self._search_board("write", live=True))
        self.combo_guide_page_size.currentIndexChanged.connect(lambda _i: self._search_board("write", live=False))
        btn_reset.clicked.connect(lambda: (self.input_guide_keyword.setText(""), self._search_board("write", live=False)))
        self.table_guide.itemSelectionChanged.connect(lambda: self._on_board_row_selected("write"))
        self.table_guide.cellClicked.connect(lambda r, _c: (_select_table_row(self.table_guide, r), self._on_board_row_selected("write")))
        self.combo_guide_scope.currentIndexChanged.connect(lambda _i: self._search_board("write", live=False))
        self.btn_guide_toggle_all.clicked.connect(lambda: self._toggle_all_board_attachments("write"))
        self.btn_guide_preview_pdf.clicked.connect(lambda: self._handle_board_attachment("write", preview=True))
        self.btn_guide_download.clicked.connect(lambda: self._download_board_attachments("write", mode="selected"))
        self.btn_guide_download_all.clicked.connect(lambda: self._download_board_attachments("write", mode="all"))
        self.table_guide_attachments.cellClicked.connect(lambda r, c: self._on_board_att_cell_clicked("write", r, c))
        self.table_guide_attachments.cellDoubleClicked.connect(
            lambda _r, _c: self._handle_board_attachment("write", preview=True)
        )
        return widget

    def _build_reference_site_subtab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        bar = QFrame()
        bar.setObjectName("PortalSearchBar")
        bar_layout = QHBoxLayout(bar)
        bar_layout.setContentsMargins(10, 6, 10, 6)
        bar_layout.setSpacing(8)
        self.input_ref_keyword = QLineEdit()
        self.input_ref_keyword.setMinimumWidth(360)
        self.input_ref_keyword.setPlaceholderText("측정망연계 시스템 검색 (예: 국토환경성평가지도, 초록누리, 물환경, 토양지하수, 국가소음, 올바로, 순환자원)")
        btn_search = QPushButton("검색")
        btn_search.setObjectName("PortalPrimaryBtn")
        btn_reset = QPushButton("전체 보기")
        bar_layout.addWidget(QLabel("측정망연계 검색:"))
        bar_layout.addWidget(self.input_ref_keyword, 1)
        bar_layout.addWidget(btn_search)
        bar_layout.addWidget(btn_reset)
        layout.addWidget(bar)

        splitter = QSplitter(Qt.Horizontal, widget)
        self.table_ref_sites = QTableWidget(splitter)
        _configure_portal_table(
            self.table_ref_sites,
            ["번호", "시스템명", "운영기관", "시스템 개요", "연계 주소"],
            stretch_col=3,
            col_widths={0: 60, 1: 220, 2: 180, 4: 185},
        )
        detail_group = QGroupBox("선택 측정망연계 시스템 주요 제공정보", splitter)
        detail_group.setObjectName("PortalDetailGroup")
        dg_layout = QVBoxLayout(detail_group)
        scroll, self.lbl_ref_site_detail = _make_scrollable_detail_label()
        dg_layout.addWidget(scroll)
        splitter.addWidget(self.table_ref_sites)
        splitter.addWidget(detail_group)
        splitter.setSizes([820, 540])
        layout.addWidget(splitter, 1)

        btn_search.clicked.connect(self._filter_ref_sites_table)
        self.input_ref_keyword.returnPressed.connect(self._filter_ref_sites_table)
        btn_reset.clicked.connect(lambda: (self.input_ref_keyword.setText(""), self._filter_ref_sites_table()))
        self.table_ref_sites.itemSelectionChanged.connect(self._on_ref_site_selected)
        self.table_ref_sites.cellClicked.connect(lambda r, _c: (_select_table_row(self.table_ref_sites, r), self._on_ref_site_selected()))
        return widget

    # ==================================================================
    # Tab 2: 협의통계
    #   - 협의현황 조회 (statistic/statusList.do)
    #   - 협의대장 조회 (statistic/registerListPopNew.do)
    # ==================================================================
    def _build_statistics_tab(self) -> QWidget:
        page = QWidget()
        page.setObjectName("PortalStatisticsPage")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)

        self.stat_subtabs = QTabWidget(page)
        self.stat_subtabs.setObjectName("PortalSubTabs")
        self.stat_subtabs.addTab(self._build_stat_status_subtab(), "협의현황 조회")
        self.stat_subtabs.addTab(self._build_stat_register_subtab(), "협의대장 조회")
        layout.addWidget(self.stat_subtabs)
        return page

    def _build_stat_status_subtab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        # 3-Row Spacious Search Form matching https://www.eiass.go.kr/statistic/statusList.do
        bar = QFrame()
        bar.setObjectName("PortalSearchBar")
        grid = QGridLayout(bar)
        grid.setContentsMargins(12, 8, 12, 8)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)

        self.combo_stat_type = QComboBox()
        self.combo_stat_type.setMinimumWidth(140)
        self.combo_stat_type.addItems(["전체", "환경영향평가", "전략환경영향평가", "소규모환경영향평가", "사전환경성검토"])

        self.combo_stat_biz = QComboBox()
        self.combo_stat_biz.setMinimumWidth(190)
        self.combo_stat_biz.addItems([
            "- 사업구분 선택 -",
            "도시의 개발", "산업입지및산업단지의 조성", "에너지개발", "항만건설", "도로의 건설",
            "수자원의 개발", "철도(도시철도 포함)의 건설", "공항 또는 비행장의 건설", "하천의 이용 및 개발",
            "개간 및 공유수면의 매립", "관광단지의 개발", "산지의 개발", "특정지역의 개발",
            "체육시설의 설치", "폐기물처리시설 및 분뇨처리시설의 설치", "국방군사시설의 설치",
            "토석모래자갈광물 등의 채취", "기타",
        ])

        self.combo_stat_stage = QComboBox()
        self.combo_stat_stage.setMinimumWidth(125)
        self.combo_stat_stage.addItems(["선택(전체)", "초안", "평가서", "재협의", "변경협의", "평가서+재협의 통계"])

        self.combo_stat_status = QComboBox()
        self.combo_stat_status.setMinimumWidth(95)
        self.combo_stat_status.addItems(["전체", "완료", "진행", "접수"])

        self.combo_stat_agency = QComboBox()
        self.combo_stat_agency.setMinimumWidth(150)
        self.combo_stat_agency.addItems([
            "전체", "기후에너지환경부", "한강유역환경청", "낙동강유역환경청", "금강유역환경청",
            "영산강유역환경청", "원주지방환경청", "대구지방환경청", "전북지방환경청",
            "강원특별자치도청", "전북특별자치도청", "제주특별자치도청", "전남광주통합특별시청",
        ])

        self.combo_stat_result = QComboBox()
        self.combo_stat_result.setMinimumWidth(115)
        self.combo_stat_result.addItems(["전체", "접수", "협의", "조건부협의", "재검토", "기타(반려)", "기타(취하)", "결과 미입력"])

        self.combo_stat_nrvr = QComboBox()
        self.combo_stat_nrvr.setMinimumWidth(75)
        self.combo_stat_nrvr.addItems(["전체", "유", "무"])

        self.combo_stat_contract = QComboBox()
        self.combo_stat_contract.setMinimumWidth(90)
        self.combo_stat_contract.addItems(["전체", "해당", "해당없음"])

        self.combo_stat_start_year = QComboBox()
        self.combo_stat_end_year = QComboBox()
        years = ["전체"] + [str(y) for y in range(2026, 1981, -1)]
        self.combo_stat_start_year.addItems(years)
        self.combo_stat_end_year.addItems(years)

        self.combo_stat_status_page_size = _make_page_size_combo(DEFAULT_PORTAL_PAGE_SIZE)

        self.input_stat_keyword = QLineEdit()
        self.input_stat_keyword.setMinimumWidth(440)
        self.input_stat_keyword.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.input_stat_keyword.setPlaceholderText("사업명 또는 사업코드 입력 (조회된 사업 더블클릭 시 사업조회 탭으로 이동하여 즉시 자동 검색)")

        btn_query = QPushButton("협의현황 조회")
        btn_query.setObjectName("PortalPrimaryBtn")
        btn_clear = QPushButton("조건비우기")
        btn_jump = QPushButton("선택 사업 사업조회 자동검색")
        btn_to_reg = QPushButton("협의대장 조회로 전환")
        btn_csv = QPushButton("CSV 내보내기")
        self.lbl_stat_summary_badge = QLabel("검색결과 : 0건")
        self.lbl_stat_summary_badge.setObjectName("PortalCountLabel")

        # Row 0: Primary classification filters
        row0 = QHBoxLayout()
        row0.setSpacing(8)
        row0.addWidget(QLabel("평가구분:"))
        row0.addWidget(self.combo_stat_type)
        row0.addWidget(QLabel("사업구분:"))
        row0.addWidget(self.combo_stat_biz)
        row0.addWidget(QLabel("진행구분:"))
        row0.addWidget(self.combo_stat_stage)
        row0.addWidget(QLabel("진행현황:"))
        row0.addWidget(self.combo_stat_status)
        row0.addWidget(QLabel("협의기관:"))
        row0.addWidget(self.combo_stat_agency)
        row0.addStretch(1)
        row0.addWidget(self.lbl_stat_summary_badge)
        grid.addLayout(row0, 0, 0)

        # Row 1: Secondary filters + Year range + Page size selector
        row1 = QHBoxLayout()
        row1.setSpacing(8)
        row1.addWidget(QLabel("협의결과:"))
        row1.addWidget(self.combo_stat_result)
        row1.addWidget(QLabel("생태계보전부담금:"))
        row1.addWidget(self.combo_stat_nrvr)
        row1.addWidget(QLabel("대행계약서:"))
        row1.addWidget(self.combo_stat_contract)
        row1.addWidget(QLabel("기간(년도):"))
        row1.addWidget(self.combo_stat_start_year)
        row1.addWidget(QLabel("~"))
        row1.addWidget(self.combo_stat_end_year)
        row1.addWidget(QLabel("표시개수:"))
        row1.addWidget(self.combo_stat_status_page_size)
        row1.addStretch(1)
        row1.addWidget(btn_to_reg)
        row1.addWidget(btn_csv)
        grid.addLayout(row1, 1, 0)

        # Row 2: Dedicated full-width project name search input + primary actions
        row2 = QHBoxLayout()
        row2.setSpacing(8)
        row2.addWidget(QLabel("사업명 검색:"))
        row2.addWidget(self.input_stat_keyword, 1)
        row2.addWidget(btn_query)
        row2.addWidget(btn_jump)
        row2.addWidget(btn_clear)
        grid.addLayout(row2, 2, 0)
        layout.addWidget(bar)

        # Official statusList.do 6 columns: 번호 | 협의기관 | 사업명 | 접수일 | 완료일 | 진행상태
        self.table_stat_status = QTableWidget(widget)
        _configure_portal_table(
            self.table_stat_status,
            ["번호", "협의기관", "사업명", "접수일", "완료일", "진행상태"],
            stretch_col=2,
            col_widths={0: 70, 1: 165, 3: 115, 4: 115, 5: 120},
        )
        layout.addWidget(self.table_stat_status, 1)
        layout.addWidget(self._build_stat_pager("status"))

        self.lbl_stat_status_breakdown = QLabel("집계 요약: 전체 0건")
        self.lbl_stat_status_breakdown.setObjectName("PortalCountLabel")
        layout.insertWidget(1, self.lbl_stat_status_breakdown)
        btn_query.clicked.connect(lambda: self._run_stat_status_query(live=True, page=1, async_mode=True))
        self.input_stat_keyword.returnPressed.connect(lambda: self._run_stat_status_query(live=True, page=1, async_mode=True))
        self.combo_stat_status_page_size.currentIndexChanged.connect(
            lambda _i: self._change_stat_page("status", 1) if self._stat_searched.get("status") else None
        )
        btn_clear.clicked.connect(self._reset_stat_status_filters)
        btn_jump.clicked.connect(lambda: self._jump_from_stat_status_table())
        btn_to_reg.clicked.connect(self._switch_stat_status_to_register)
        btn_csv.clicked.connect(lambda: self._export_table_csv(self.table_stat_status, "EIASS_협의현황조회.csv"))
        self.table_stat_status.cellClicked.connect(lambda r, _c: _select_table_row(self.table_stat_status, r))
        self.table_stat_status.cellDoubleClicked.connect(lambda r, _c: self._jump_from_stat_status_table(r))
        return widget

    def _build_stat_register_subtab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        # 3-Row Spacious Search Form matching https://www.eiass.go.kr/statistic/registerListPopNew.do
        bar = QFrame()
        bar.setObjectName("PortalSearchBar")
        grid = QGridLayout(bar)
        grid.setContentsMargins(12, 8, 12, 8)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)

        self.combo_reg_type = QComboBox()
        self.combo_reg_type.setMinimumWidth(140)
        self.combo_reg_type.addItems(["전체", "환경영향평가", "전략환경영향평가", "소규모환경영향평가", "사전환경영향평가"])

        self.combo_reg_stage = QComboBox()
        self.combo_reg_stage.setMinimumWidth(110)
        self.combo_reg_stage.addItems(["전체", "초안", "본사업", "재협의", "변경협의", "약식평가"])

        self.combo_reg_status = QComboBox()
        self.combo_reg_status.setMinimumWidth(95)
        self.combo_reg_status.addItems(["전체", "완료", "진행", "접수"])

        self.combo_reg_agency = QComboBox()
        self.combo_reg_agency.setMinimumWidth(150)
        self.combo_reg_agency.addItems([
            "전체", "기후에너지환경부", "한강유역환경청", "낙동강유역환경청", "금강유역환경청",
            "영산강유역환경청", "원주지방환경청", "대구지방환경청", "전북지방환경청",
            "강원특별자치도청", "전북특별자치도청", "전남광주통합특별시청",
        ])

        self.combo_reg_biz = QComboBox()
        self.combo_reg_biz.setMinimumWidth(140)
        self.combo_reg_biz.addItems([
            "전체", "도시개발", "산업단지", "에너지개발", "항만시설", "도로건설", "수자원개발",
            "철도(도시철도)", "공항건설", "하천개발", "개간/매립", "관광단지개발", "산지개발",
            "특정지역개발", "체육시설설치", "폐기물 공공처리", "국방/군사시설", "광물채취", "기타",
        ])

        self.combo_reg_result = QComboBox()
        self.combo_reg_result.setMinimumWidth(115)
        self.combo_reg_result.addItems(["전체", "협의", "조건부협의", "재검토", "반려", "취하", "결과 미등록"])

        self.combo_reg_start_year = QComboBox()
        self.combo_reg_end_year = QComboBox()
        years = ["전체"] + [str(y) for y in range(2026, 1981, -1)]
        self.combo_reg_start_year.addItems(years)
        self.combo_reg_end_year.addItems(years)

        self.combo_stat_register_page_size = _make_page_size_combo(DEFAULT_PORTAL_PAGE_SIZE)

        self.input_reg_keyword = QLineEdit()
        self.input_reg_keyword.setMinimumWidth(340)
        self.input_reg_keyword.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.input_reg_keyword.setPlaceholderText("사업명, 사업코드, 사업위치, 승인기관, 시행자 입력 (더블클릭 시 사업조회 자동검색)")

        self.input_reg_not_kw = QLineEdit()
        self.input_reg_not_kw.setMinimumWidth(170)
        self.input_reg_not_kw.setPlaceholderText("제외 단어(NOT, 콤마 구분)")

        btn_query = QPushButton("조회하기")
        btn_query.setObjectName("PortalPrimaryBtn")
        btn_clear = QPushButton("조건초기화")
        btn_jump = QPushButton("선택 사업 사업조회 자동검색")
        btn_csv = QPushButton("CSV 내보내기")
        self.lbl_reg_count = QLabel("검색결과 : 0건")
        self.lbl_reg_count.setObjectName("PortalCountLabel")

        row0 = QHBoxLayout()
        row0.setSpacing(8)
        row0.addWidget(QLabel("평가서구분:"))
        row0.addWidget(self.combo_reg_type)
        row0.addWidget(QLabel("진행구분:"))
        row0.addWidget(self.combo_reg_stage)
        row0.addWidget(QLabel("진행현황:"))
        row0.addWidget(self.combo_reg_status)
        row0.addWidget(QLabel("협의기관:"))
        row0.addWidget(self.combo_reg_agency)
        row0.addWidget(QLabel("사업구분:"))
        row0.addWidget(self.combo_reg_biz)
        row0.addStretch(1)
        row0.addWidget(self.lbl_reg_count)
        grid.addLayout(row0, 0, 0)

        row1 = QHBoxLayout()
        row1.setSpacing(8)
        row1.addWidget(QLabel("협의결과:"))
        row1.addWidget(self.combo_reg_result)
        row1.addWidget(QLabel("년도:"))
        row1.addWidget(self.combo_reg_start_year)
        row1.addWidget(QLabel("~"))
        row1.addWidget(self.combo_reg_end_year)
        row1.addWidget(QLabel("표시개수:"))
        row1.addWidget(self.combo_stat_register_page_size)
        row1.addWidget(QLabel("제외어:"))
        row1.addWidget(self.input_reg_not_kw)
        row1.addStretch(1)
        row1.addWidget(btn_csv)
        grid.addLayout(row1, 1, 0)

        row2 = QHBoxLayout()
        row2.setSpacing(8)
        row2.addWidget(QLabel("사업명 검색:"))
        row2.addWidget(self.input_reg_keyword, 1)
        row2.addWidget(btn_query)
        row2.addWidget(btn_jump)
        row2.addWidget(btn_clear)
        grid.addLayout(row2, 2, 0)
        layout.addWidget(bar)

        # Official registerListPopNew.do columns
        self.table_stat_register = QTableWidget(widget)
        _configure_portal_table(
            self.table_stat_register,
            [
                "번호", "협의기관", "협의구분", "진행구분", "진행현황", "사업코드",
                "사업구분", "생태계보전부담금", "사업명", "사업위치", "승인기관",
                "사업시행자", "접수일", "최종협의완료일", "협의결과", "공개유무",
            ],
            stretch_col=8,
            col_widths={
                0: 60, 1: 125, 2: 115, 3: 75, 4: 70, 5: 95,
                6: 130, 7: 110, 9: 135, 10: 110, 11: 120, 12: 95, 13: 105, 14: 85, 15: 70,
            },
        )
        layout.addWidget(self.table_stat_register, 1)
        layout.addWidget(self._build_stat_pager("register"))

        self.lbl_stat_register_breakdown = QLabel("집계 요약: 전체 0건")
        self.lbl_stat_register_breakdown.setObjectName("PortalCountLabel")
        layout.insertWidget(1, self.lbl_stat_register_breakdown)
        btn_query.clicked.connect(lambda: self._run_stat_register_query(live=True, page=1, async_mode=True))
        self.input_reg_keyword.returnPressed.connect(lambda: self._run_stat_register_query(live=True, page=1, async_mode=True))
        self.input_reg_not_kw.returnPressed.connect(lambda: self._run_stat_register_query(live=True, page=1, async_mode=True))
        self.combo_stat_register_page_size.currentIndexChanged.connect(
            lambda _i: self._change_stat_page("register", 1) if self._stat_searched.get("register") else None
        )
        btn_clear.clicked.connect(self._reset_stat_register_filters)
        btn_jump.clicked.connect(lambda: self._jump_from_register_table())
        self.table_stat_register.cellClicked.connect(lambda r, _c: _select_table_row(self.table_stat_register, r))
        self.table_stat_register.cellDoubleClicked.connect(lambda r, _c: self._jump_from_register_table(r))
        btn_csv.clicked.connect(lambda: self._export_table_csv(self.table_stat_register, "EIASS_협의대장조회.csv"))
        return widget

    def _build_stat_pager(self, stat_kind: str) -> QFrame:
        pager = QFrame()
        pager.setObjectName("ResultsPagerFrame")
        layout = QHBoxLayout(pager)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(6)
        btn_first = QPushButton("처음")
        btn_prev = QPushButton("이전")
        spin_page = QSpinBox()
        spin_page.setMinimum(1)
        spin_page.setMaximum(9999)
        spin_page.setValue(1)
        btn_go = QPushButton("페이지 이동")
        btn_next = QPushButton("다음")
        btn_last = QPushButton("마지막")
        lbl_info = QLabel("1 / 1 페이지")
        lbl_info.setObjectName("ResultsPageSummary")

        layout.addWidget(btn_first)
        layout.addWidget(btn_prev)
        layout.addWidget(spin_page)
        layout.addWidget(btn_go)
        layout.addWidget(btn_next)
        layout.addWidget(btn_last)
        layout.addStretch(1)
        layout.addWidget(lbl_info)

        setattr(self, f"spin_stat_{stat_kind}_page", spin_page)
        setattr(self, f"lbl_stat_{stat_kind}_page_info", lbl_info)

        btn_first.clicked.connect(lambda: self._change_stat_page(stat_kind, 1))
        btn_prev.clicked.connect(lambda: self._change_stat_page(stat_kind, max(1, self._stat_pages[stat_kind] - 1)))
        btn_go.clicked.connect(lambda: self._change_stat_page(stat_kind, spin_page.value()))
        btn_next.clicked.connect(lambda: self._change_stat_page(stat_kind, self._stat_pages[stat_kind] + 1))
        btn_last.clicked.connect(
            lambda: self._change_stat_page(
                stat_kind,
                max(1, math.ceil(self._stat_totals.get(stat_kind, 20) / self._get_stat_page_size(stat_kind))),
            )
        )
        return pager

    # ==================================================================
    # Tab 3: 국민참여 (사이트맵 구조 + 원문/공람문서 검색·미리보기·다운로드 통합)
    # ==================================================================
    def _build_participation_tab(self) -> QWidget:
        page = QWidget()
        page.setObjectName("PortalParticipationPage")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)

        self.part_subtabs = QTabWidget(page)
        self.part_subtabs.setObjectName("PortalSubTabs")
        self.part_subtabs.addTab(self._build_part_state_subtab(), "협의진행현황")
        self.part_subtabs.addTab(
            self._build_part_notice_public_subtab("result", "평가항목 결정내용 공람"),
            "평가항목 결정내용 공람",
        )
        self.part_subtabs.addTab(
            self._build_part_notice_public_subtab("choan", "평가서 초안 공람"),
            "평가서 초안 공람",
        )
        self.part_subtabs.addTab(self._build_sanction_subtab(), "행정처분현황")
        self.part_subtabs.addTab(self._build_notice_subtab(), "공지사항")
        # Escape '&' as '&&' so Qt renders 'Q&A' instead of 'QA'
        self.part_subtabs.addTab(self._build_qna_subtab(), "Q&&A")
        self.part_subtabs.addTab(self._build_faq_subtab(), "FAQ")
        self.part_subtabs.addTab(self._build_tutorial_subtab(), "튜토리얼")
        # Compatibility alias for support_subtabs references
        self.support_subtabs = self.part_subtabs
        self.part_subtabs.currentChanged.connect(self._on_part_subtab_changed)
        layout.addWidget(self.part_subtabs)
        return page

    def _on_part_subtab_changed(self, sub_idx: int) -> None:
        self._refit_all_portal_tables()
        if sub_idx == 1 and not getattr(self, "_result_live_synced", False):
            self._result_live_synced = True
            self._search_participation("result", live=True, page=1)

    def _build_participation_right_workspace(self, section_key: str, title: str) -> QSplitter:
        """Build the right-hand side-by-side vertical columns for 국민참여 tabs (Left vertical column: 사업개요 | Right vertical column: 원문 문서 목록)."""
        right_splitter = QSplitter(Qt.Horizontal)
        right_splitter.setObjectName(f"PartRightSplitter_{section_key}")
        right_splitter.setChildrenCollapsible(False)

        # Left vertical column: Full-height Project & Public Inspection Overview Group
        overview_group = QGroupBox(f"{title} — 사업개요", right_splitter)
        overview_group.setObjectName("PortalDetailGroup")
        ov_layout = QVBoxLayout(overview_group)
        ov_layout.setContentsMargins(8, 8, 8, 8)
        ov_layout.setSpacing(6)

        overview_table = QTableWidget(overview_group)
        _configure_portal_table(
            overview_table,
            ["항목", "내용"],
            stretch_col=1,
            col_widths={0: 118},
        )
        overview_table.setMinimumHeight(260)
        ov_layout.addWidget(overview_table, 1)

        ov_btn_row = QHBoxLayout()
        ov_btn_row.setSpacing(6)
        btn_map = QPushButton("네이버지도 위치보기")
        btn_jump = QPushButton("사업조회 자동검색")
        btn_jump.setObjectName("PortalPrimaryBtn")
        ov_btn_row.addWidget(btn_map, 1)
        ov_btn_row.addWidget(btn_jump, 1)
        ov_layout.addLayout(ov_btn_row)

        # Hidden summary label preserved for backward test compatibility
        lbl_detail = QLabel("")
        lbl_detail.setObjectName("PortalDetailContent")
        lbl_detail.setWordWrap(True)
        lbl_detail.hide()
        ov_layout.addWidget(lbl_detail)

        # Right vertical column: Full-height Original & Public Inspection Documents Group
        docs_group = QGroupBox("원문 문서 목록 (문서명 검색 · PDF 미리보기 · 다운로드)", right_splitter)
        docs_group.setObjectName("PortalDetailGroup")
        docs_layout = QVBoxLayout(docs_group)
        docs_layout.setContentsMargins(8, 8, 8, 8)
        docs_layout.setSpacing(6)

        doc_stage_filter_bar = DocumentFilterBar(docs_group)
        docs_layout.addWidget(doc_stage_filter_bar)

        doc_filter_row = QHBoxLayout()
        doc_filter_row.setSpacing(6)
        input_doc_filter = QLineEdit()
        input_doc_filter.setPlaceholderText("문서명 검색 (예: 표지, 요약문, 대기질, 수질, 소음, 공고문)")
        btn_doc_filter = QPushButton("검색")
        btn_doc_reset = QPushButton("전체")
        btn_doc_toggle_all = QPushButton("선택/해제")
        lbl_doc_count = QLabel("문서 0건")
        lbl_doc_count.setObjectName("PortalCountLabel")
        doc_filter_row.addWidget(input_doc_filter, 1)
        doc_filter_row.addWidget(btn_doc_filter)
        doc_filter_row.addWidget(btn_doc_reset)
        doc_filter_row.addWidget(btn_doc_toggle_all)
        doc_filter_row.addWidget(lbl_doc_count)
        docs_layout.addLayout(doc_filter_row)

        docs_table = QTableWidget(docs_group)
        _configure_portal_table(
            docs_table,
            ["선택", "분류", "문서명", "PDF 보기", "다운로드"],
            stretch_col=2,
            col_widths={0: 40, 1: 76, 3: 74, 4: 74},
        )
        docs_table.setItemDelegateForColumn(0, CenteredCheckBoxDelegate(docs_table))
        docs_table.setItemDelegateForColumn(3, TableActionDelegate(docs_table))
        docs_table.setItemDelegateForColumn(4, TableActionDelegate(docs_table))
        docs_layout.addWidget(docs_table, 1)

        doc_action_row = QHBoxLayout()
        doc_action_row.setSpacing(6)
        btn_preview_selected = QPushButton("내부 PDF 미리보기")
        btn_dl_selected = QPushButton("선택 다운로드")
        btn_dl_selected.setObjectName("PortalPrimaryBtn")
        btn_dl_all = QPushButton("전체 다운로드")
        btn_dl_all.setObjectName("PortalPrimaryBtn")
        doc_action_row.addWidget(btn_preview_selected, 1)
        doc_action_row.addWidget(btn_dl_selected, 1)
        doc_action_row.addWidget(btn_dl_all, 1)
        docs_layout.addLayout(doc_action_row)

        right_splitter.addWidget(overview_group)
        right_splitter.addWidget(docs_group)
        right_splitter.setStretchFactor(0, 2)
        right_splitter.setStretchFactor(1, 3)
        right_splitter.setSizes([350, 520])

        setattr(self, f"table_part_{section_key}_overview", overview_table)
        setattr(self, f"lbl_part_{section_key}_detail", lbl_detail)
        setattr(self, f"filter_bar_part_{section_key}", doc_stage_filter_bar)
        setattr(self, f"input_part_{section_key}_doc_filter", input_doc_filter)
        setattr(self, f"table_part_{section_key}_docs", docs_table)
        setattr(self, f"lbl_part_{section_key}_doc_count", lbl_doc_count)
        setattr(self, f"btn_part_{section_key}_dl_selected", btn_dl_selected)
        setattr(self, f"btn_part_{section_key}_dl_all", btn_dl_all)
        setattr(self, f"btn_part_{section_key}_preview", btn_preview_selected)

        btn_map.clicked.connect(lambda *_a, sk=section_key: self._open_part_naver_map(sk))
        btn_jump.clicked.connect(lambda *_a, sk=section_key: self._jump_from_participation(sk))
        doc_stage_filter_bar.filter_changed.connect(lambda _f, sk=section_key: self._filter_participation_docs(sk))
        btn_doc_filter.clicked.connect(lambda *_a, sk=section_key: self._filter_participation_docs(sk))
        input_doc_filter.textChanged.connect(lambda _t, sk=section_key: self._filter_participation_docs(sk))
        input_doc_filter.returnPressed.connect(lambda *_a, sk=section_key: self._filter_participation_docs(sk))
        btn_doc_reset.clicked.connect(
            lambda *_a, sk=section_key, fb=doc_stage_filter_bar, inp=input_doc_filter: (
                fb.select_filter(DOC_FILTER_ALL, emit=False),
                inp.setText(""),
                self._filter_participation_docs(sk),
            )
        )
        btn_doc_toggle_all.clicked.connect(lambda *_a, sk=section_key: self._toggle_all_part_docs(sk))
        btn_preview_selected.clicked.connect(lambda *_a, sk=section_key: self._preview_selected_part_doc(sk))
        btn_dl_selected.clicked.connect(lambda *_a, sk=section_key: self._download_part_docs(sk, mode="selected"))
        btn_dl_all.clicked.connect(lambda *_a, sk=section_key: self._download_part_docs(sk, mode="all"))
        docs_table.cellClicked.connect(
            lambda r, c, sk=section_key: self._on_part_doc_cell_clicked(sk, r, c)
        )
        docs_table.cellDoubleClicked.connect(
            lambda r, _c, sk=section_key: self._preview_part_doc_at_row(sk, r)
        )
        return right_splitter

    def _build_part_state_subtab(self) -> QWidget:
        """국민참여 > 협의진행현황 (stateEiassList.do 7,517건 / stateSperssList.do 10,080건 / stateMperssList.do 40,116건)."""
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        bar = QFrame()
        bar.setObjectName("PortalSearchBar")
        grid = QGridLayout(bar)
        grid.setContentsMargins(12, 8, 12, 8)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)

        self.combo_part_state_eval = QComboBox()
        self.combo_part_state_eval.setMinimumWidth(145)
        self.combo_part_state_eval.addItems(["환경영향평가", "전략환경영향평가", "소규모환경영향평가", "사전환경성검토", "전체"])

        self.combo_part_state_major = QComboBox()
        self.combo_part_state_major.setMinimumWidth(130)
        self.combo_part_state_major.addItems([
            "대분류 선택", "초안", "본안", "보완", "협의내용통보", "변경협의본안", "변경협의보완", "변경협의"
        ])

        self.combo_part_state_minor = QComboBox()
        self.combo_part_state_minor.setMinimumWidth(125)
        self.combo_part_state_minor.addItems([
            "소분류 선택", "보완요청", "접수", "검토의뢰", "검토결과접수", "반려", "취하", "검토의견회신"
        ])

        self.combo_part_state_agency = QComboBox()
        self.combo_part_state_agency.setMinimumWidth(145)
        self.combo_part_state_agency.addItems([
            "전체", "기후에너지환경부", "한강유역환경청", "낙동강유역환경청", "금강유역환경청",
            "영산강유역환경청", "원주지방환경청", "대구지방환경청", "전북지방환경청",
            "강원특별자치도청", "전북특별자치도청", "제주특별자치도청",
        ])

        self.combo_part_state_page_size = _make_page_size_combo(DEFAULT_PORTAL_PAGE_SIZE)

        self.input_part_state_kw = QLineEdit()
        self.input_part_state_kw.setMinimumWidth(420)
        self.input_part_state_kw.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.input_part_state_kw.setPlaceholderText("사업명 입력 (예: 보령, 가덕도, 화성진안, 양주, 단양 — 선택 시 우측에서 사업개요 및 원문 즉시 열람)")

        btn_search = QPushButton("검색")
        btn_search.setObjectName("PortalPrimaryBtn")
        btn_reset = QPushButton("초기화")
        btn_jump = QPushButton("사업조회 탭에서 열기")
        self.lbl_part_state_count = QLabel("검색결과 : 0건")
        self.lbl_part_state_count.setObjectName("PortalCountLabel")

        row0 = QHBoxLayout()
        row0.setSpacing(8)
        row0.addWidget(QLabel("평가구분:"))
        row0.addWidget(self.combo_part_state_eval)
        row0.addWidget(QLabel("진행현황(대분류):"))
        row0.addWidget(self.combo_part_state_major)
        row0.addWidget(QLabel("진행현황(소분류):"))
        row0.addWidget(self.combo_part_state_minor)
        row0.addWidget(QLabel("협의기관:"))
        row0.addWidget(self.combo_part_state_agency)
        row0.addWidget(QLabel("표시개수:"))
        row0.addWidget(self.combo_part_state_page_size)
        row0.addStretch(1)
        row0.addWidget(self.lbl_part_state_count)
        grid.addLayout(row0, 0, 0)

        row1 = QHBoxLayout()
        row1.setSpacing(8)
        row1.addWidget(QLabel("사업명 검색:"))
        row1.addWidget(self.input_part_state_kw, 1)
        row1.addWidget(btn_search)
        row1.addWidget(btn_reset)
        row1.addWidget(btn_jump)
        grid.addLayout(row1, 1, 0)
        layout.addWidget(bar)

        splitter = QSplitter(Qt.Horizontal, widget)
        left_box = QWidget(splitter)
        left_layout = QVBoxLayout(left_box)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(6)
        # Exact 5 columns from stateEiassList.do: 번호 | 협의기관 | 사업명 | 현재단계 | 단계변경일
        self.table_part_state = QTableWidget(left_box)
        _configure_portal_table(
            self.table_part_state,
            ["번호", "협의기관", "사업명", "현재단계 (협의진행상태)", "단계변경일 (접수일)"],
            stretch_col=2,
            col_widths={0: 60, 1: 135, 3: 185, 4: 110},
        )
        left_layout.addWidget(self.table_part_state, 1)
        left_layout.addWidget(self._build_part_pager("state"))

        right_workspace = self._build_participation_right_workspace("state", "협의진행현황")
        splitter.addWidget(left_box)
        splitter.addWidget(right_workspace)
        splitter.setSizes([520, 860])
        layout.addWidget(splitter, 1)

        btn_search.clicked.connect(lambda: self._search_participation("state", live=True, page=1))
        self.input_part_state_kw.returnPressed.connect(lambda: self._search_participation("state", live=True, page=1))
        self.combo_part_state_page_size.currentIndexChanged.connect(
            lambda _i: self._change_part_page("state", 1) if self._part_searched.get("state") else None
        )
        btn_reset.clicked.connect(self._reset_part_state_filters)
        btn_jump.clicked.connect(lambda: self._jump_from_participation("state"))
        self.table_part_state.itemSelectionChanged.connect(lambda: self._on_participation_selected("state"))
        self.table_part_state.cellClicked.connect(lambda r, _c: (_select_table_row(self.table_part_state, r), self._on_participation_selected("state")))
        self.table_part_state.cellDoubleClicked.connect(lambda r, _c: self._jump_from_participation("state", r))
        return widget

    def _build_part_notice_public_subtab(self, section_key: str, title: str) -> QWidget:
        """국민참여 > 평가항목 결정내용 공람 (result) / 평가서 초안 공람 (choan) — full overview + original PDF search/download."""
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        bar = QFrame()
        bar.setObjectName("PortalSearchBar")
        grid = QGridLayout(bar)
        grid.setContentsMargins(12, 8, 12, 8)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)

        combo_eval = QComboBox()
        combo_eval.setMinimumWidth(145)
        if section_key == "result":
            combo_eval.addItems(["전략환경영향평가", "환경영향평가"])
            combo_eval.setCurrentText("전략환경영향평가")
        else:
            combo_eval.addItems(["환경영향평가", "전략환경영향평가", "전체"])

        combo_agency = QComboBox()
        combo_agency.setMinimumWidth(150)
        combo_agency.addItems([
            "전체", "기후에너지환경부", "한강유역환경청", "낙동강유역환경청", "금강유역환경청",
            "영산강유역환경청", "원주지방환경청", "대구지방환경청", "전북지방환경청",
            "강원특별자치도청", "전북특별자치도청", "제주특별자치도청",
        ])

        combo_page_size = _make_page_size_combo(DEFAULT_PORTAL_PAGE_SIZE)

        input_kw = QLineEdit()
        input_kw.setMinimumWidth(420)
        input_kw.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        input_kw.setPlaceholderText(f"{title} 사업명 검색 (선택 사업의 공람 원문·초안 보고서 검색, PDF 미리보기 및 일괄 다운로드 지원)")
        btn_search = QPushButton("검색")
        btn_search.setObjectName("PortalPrimaryBtn")
        btn_reset = QPushButton("초기화")
        btn_jump = QPushButton("사업조회 탭에서 열기")
        lbl_count = QLabel("검색결과 : 0건")
        lbl_count.setObjectName("PortalCountLabel")

        row0 = QHBoxLayout()
        row0.setSpacing(8)
        row0.addWidget(QLabel("평가구분:"))
        row0.addWidget(combo_eval)
        row0.addWidget(QLabel("협의기관:"))
        row0.addWidget(combo_agency)
        row0.addWidget(QLabel("표시개수:"))
        row0.addWidget(combo_page_size)
        row0.addStretch(1)
        row0.addWidget(lbl_count)
        grid.addLayout(row0, 0, 0)

        row1 = QHBoxLayout()
        row1.setSpacing(8)
        row1.addWidget(QLabel("사업명 검색:"))
        row1.addWidget(input_kw, 1)
        row1.addWidget(btn_search)
        row1.addWidget(btn_reset)
        row1.addWidget(btn_jump)
        grid.addLayout(row1, 1, 0)
        layout.addWidget(bar)

        splitter = QSplitter(Qt.Horizontal, widget)
        left_box = QWidget(splitter)
        left_layout = QVBoxLayout(left_box)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(6)
        # Official 4 columns: 번호 | 협의기관 | 사업명 | 공람기간
        table = QTableWidget(left_box)
        _configure_portal_table(
            table,
            ["번호", "협의기관", "사업명", "공람기간"],
            stretch_col=2,
            col_widths={0: 60, 1: 140, 3: 175},
        )
        left_layout.addWidget(table, 1)
        left_layout.addWidget(self._build_part_pager(section_key))

        right_workspace = self._build_participation_right_workspace(section_key, title)
        splitter.addWidget(left_box)
        splitter.addWidget(right_workspace)
        splitter.setSizes([520, 860])
        layout.addWidget(splitter, 1)

        setattr(self, f"combo_part_{section_key}_eval", combo_eval)
        setattr(self, f"combo_part_{section_key}_agency", combo_agency)
        setattr(self, f"combo_part_{section_key}_page_size", combo_page_size)
        setattr(self, f"input_part_{section_key}_kw", input_kw)
        setattr(self, f"table_part_{section_key}", table)
        setattr(self, f"lbl_part_{section_key}_count", lbl_count)

        btn_search.clicked.connect(lambda *_a, sk=section_key: self._search_participation(sk, live=True, page=1))
        input_kw.returnPressed.connect(lambda *_a, sk=section_key: self._search_participation(sk, live=True, page=1))
        if section_key == "result":
            combo_eval.currentIndexChanged.connect(lambda _i: self._search_participation("result", live=True, page=1))
            combo_agency.currentIndexChanged.connect(lambda _i: self._search_participation("result", live=True, page=1))
            combo_page_size.currentIndexChanged.connect(lambda _i: self._change_part_page("result", 1))
            btn_reset.clicked.connect(lambda *_a, sk=section_key: self._reset_part_public_filters(sk))
        else:
            combo_page_size.currentIndexChanged.connect(
                lambda _i, sk=section_key: self._change_part_page(sk, 1) if self._part_searched.get(sk) else None
            )
            btn_reset.clicked.connect(lambda *_a, sk=section_key: self._reset_part_public_filters(sk))
        btn_jump.clicked.connect(lambda *_a, sk=section_key: self._jump_from_participation(sk))
        table.itemSelectionChanged.connect(lambda sk=section_key: self._on_participation_selected(sk))
        table.cellClicked.connect(lambda r, _c, sk=section_key, t=table: (_select_table_row(t, r), self._on_participation_selected(sk)))
        table.cellDoubleClicked.connect(lambda r, _c, sk=section_key: self._jump_from_participation(sk, r))
        return widget

    def _build_sanction_subtab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        guide_box = QGroupBox("행정처분현황 법정 처분기준 안내 (환경영향평가법)")
        guide_box.setObjectName("PortalDetailGroup")
        g_layout = QVBoxLayout(guide_box)
        lbl_guide = QLabel(
            "• 「환경영향평가법」 제34조·제36조·제53조·제56조·제58조에 따른 환경영향평가업자 및 사업자의 법정 행정처분·벌칙 기준을 조회합니다."
        )
        lbl_guide.setObjectName("PortalDetailContent")
        lbl_guide.setWordWrap(True)
        g_layout.addWidget(lbl_guide)
        layout.addWidget(guide_box)

        bar = QFrame()
        bar.setObjectName("PortalSearchBar")
        bar_layout = QHBoxLayout(bar)
        bar_layout.setContentsMargins(10, 6, 10, 6)
        bar_layout.setSpacing(8)
        self.input_sanction_kw = QLineEdit()
        self.input_sanction_kw.setMinimumWidth(360)
        self.input_sanction_kw.setPlaceholderText("행정처분 사유, 법조항, 대상구분 검색 (예: 거짓·부실, 사후환경, 사전공사, 등록취소)")
        btn_search = QPushButton("검색")
        btn_search.setObjectName("PortalPrimaryBtn")
        btn_reset = QPushButton("전체 보기")
        bar_layout.addWidget(QLabel("행정처분 기준 검색:"))
        bar_layout.addWidget(self.input_sanction_kw, 1)
        bar_layout.addWidget(btn_search)
        bar_layout.addWidget(btn_reset)
        layout.addWidget(bar)

        self.table_sanction = QTableWidget(widget)
        _configure_portal_table(
            self.table_sanction,
            ["번호", "대상 구분", "위반행위 유형", "근거 법조항 (환경영향평가법)", "1차 처분기준", "2차·가중 처분기준", "관할 기관"],
            stretch_col=2,
            col_widths={0: 60, 1: 135, 3: 195, 4: 185, 5: 195, 6: 145},
        )
        layout.addWidget(self.table_sanction, 1)
        btn_search.clicked.connect(self._filter_sanction_table)
        self.input_sanction_kw.returnPressed.connect(self._filter_sanction_table)
        btn_reset.clicked.connect(lambda: (self.input_sanction_kw.setText(""), self._filter_sanction_table()))
        return widget

    def _build_notice_subtab(self) -> QWidget:
        """국민참여 > 사용자지원 > 공지사항 (noticeList.do — 총 391건, 6 columns)."""
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        bar = QFrame()
        bar.setObjectName("PortalSearchBar")
        grid = QGridLayout(bar)
        grid.setContentsMargins(10, 8, 10, 8)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)

        self.combo_notice_scope = QComboBox()
        self.combo_notice_scope.setMinimumWidth(100)
        self.combo_notice_scope.addItems(["제목", "내용", "작성자", "전체"])
        self.combo_notice_page_size = _make_page_size_combo(DEFAULT_PORTAL_PAGE_SIZE)
        self.input_notice_keyword = QLineEdit()
        self.input_notice_keyword.setMinimumWidth(420)
        self.input_notice_keyword.setPlaceholderText("공지사항 검색어 입력 (예: 대행비용, 장애, 서비스등록, 대행업체, 파일명, 비공개)")
        btn_search = QPushButton("검색")
        btn_search.setObjectName("PortalPrimaryBtn")
        btn_reset = QPushButton("초기화")
        self.lbl_notice_count = QLabel("검색결과 : 391건")
        self.lbl_notice_count.setObjectName("PortalCountLabel")

        row0 = QHBoxLayout()
        row0.setSpacing(8)
        row0.addWidget(QLabel("검색기준:"))
        row0.addWidget(self.combo_notice_scope)
        row0.addWidget(QLabel("표시개수:"))
        row0.addWidget(self.combo_notice_page_size)
        row0.addStretch(1)
        row0.addWidget(self.lbl_notice_count)
        grid.addLayout(row0, 0, 0)

        row1 = QHBoxLayout()
        row1.setSpacing(8)
        row1.addWidget(QLabel("검색어:"))
        row1.addWidget(self.input_notice_keyword, 1)
        row1.addWidget(btn_search)
        row1.addWidget(btn_reset)
        grid.addLayout(row1, 1, 0)
        layout.addWidget(bar)

        splitter = QSplitter(Qt.Horizontal, widget)
        left_box = QWidget(splitter)
        left_layout = QVBoxLayout(left_box)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(6)
        # Official 6 columns: 번호 | 제목 | 작성자 | 작성일 | 파일 | 조회수
        self.table_notice = QTableWidget(left_box)
        _configure_portal_table(
            self.table_notice,
            ["번호", "제목", "작성자", "작성일", "파일", "조회수"],
            stretch_col=1,
            col_widths={0: 65, 2: 90, 3: 100, 4: 80, 5: 75},
        )
        left_layout.addWidget(self.table_notice, 1)
        left_layout.addWidget(self._build_board_pager("notice"))

        right_panel = QGroupBox("공지사항 본문 및 첨부파일", splitter)
        right_panel.setObjectName("PortalDetailGroup")
        right_layout = QVBoxLayout(right_panel)
        scroll, self.lbl_notice_detail = _make_scrollable_detail_label()
        self.table_notice_attachments = QTableWidget()
        _configure_portal_table(
            self.table_notice_attachments,
            ["선택", "분류", "문서명", "PDF 보기", "다운로드"],
            stretch_col=2,
            col_widths={0: 44, 1: 78, 3: 82, 4: 82},
        )
        self.table_notice_attachments.setItemDelegateForColumn(0, CenteredCheckBoxDelegate(self.table_notice_attachments))
        self.table_notice_attachments.setItemDelegateForColumn(3, TableActionDelegate(self.table_notice_attachments))
        self.table_notice_attachments.setItemDelegateForColumn(4, TableActionDelegate(self.table_notice_attachments))
        self.table_notice_attachments.setMaximumHeight(175)
        btn_row = QHBoxLayout()
        self.btn_notice_toggle_all = QPushButton("전체 선택/해제")
        btn_preview = QPushButton("선택 첨부 PDF 미리보기")
        btn_dl = QPushButton("선택 다운로드")
        btn_dl.setObjectName("PortalPrimaryBtn")
        self.btn_notice_download_all = QPushButton("전체 다운로드")
        self.btn_notice_download_all.setObjectName("PortalPrimaryBtn")
        btn_row.addWidget(self.btn_notice_toggle_all)
        btn_row.addWidget(btn_preview)
        btn_row.addWidget(btn_dl)
        btn_row.addWidget(self.btn_notice_download_all)
        btn_row.addStretch(1)
        right_layout.addWidget(scroll, 1)
        right_layout.addWidget(QLabel("첨부파일 목록 (PDF 보기 / 다운로드 클릭):"))
        right_layout.addWidget(self.table_notice_attachments)
        right_layout.addLayout(btn_row)
        splitter.addWidget(left_box)
        splitter.addWidget(right_panel)
        splitter.setSizes([760, 600])
        layout.addWidget(splitter, 1)

        btn_search.clicked.connect(lambda: self._search_board("notice", live=True))
        self.input_notice_keyword.returnPressed.connect(lambda: self._search_board("notice", live=True))
        self.combo_notice_page_size.currentIndexChanged.connect(lambda _i: self._search_board("notice", live=False))
        btn_reset.clicked.connect(lambda: (self.input_notice_keyword.setText(""), self._search_board("notice", live=False)))
        self.table_notice.itemSelectionChanged.connect(lambda: self._on_board_row_selected("notice"))
        self.table_notice.cellClicked.connect(lambda r, _c: (_select_table_row(self.table_notice, r), self._on_board_row_selected("notice")))
        self.combo_notice_scope.currentIndexChanged.connect(lambda _i: self._search_board("notice", live=False))
        self.btn_notice_toggle_all.clicked.connect(lambda: self._toggle_all_board_attachments("notice"))
        btn_preview.clicked.connect(lambda: self._handle_board_attachment("notice", preview=True))
        btn_dl.clicked.connect(lambda: self._download_board_attachments("notice", mode="selected"))
        self.btn_notice_download_all.clicked.connect(lambda: self._download_board_attachments("notice", mode="all"))
        self.table_notice_attachments.cellClicked.connect(lambda r, c: self._on_board_att_cell_clicked("notice", r, c))
        self.table_notice_attachments.cellDoubleClicked.connect(
            lambda _r, _c: self._handle_board_attachment("notice", preview=True)
        )
        return widget

    def _build_qna_subtab(self) -> QWidget:
        """국민참여 > 사용자지원 > Q&A (qnaList.do — 총 443건, 번호 | 말머리 | 제목 | 구분 | 작성일 | 답변여부)."""
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        bar = QFrame()
        bar.setObjectName("PortalSearchBar")
        grid = QGridLayout(bar)
        grid.setContentsMargins(10, 8, 10, 8)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)

        self.combo_qna_cat = QComboBox()
        self.combo_qna_cat.setMinimumWidth(135)
        self.combo_qna_cat.addItems(["전체", "질문", "건의", "차세대 개선 의견"])
        self.combo_qna_scope = QComboBox()
        self.combo_qna_scope.setMinimumWidth(100)
        self.combo_qna_scope.addItems(["제목", "내용", "작성자", "전체"])
        self.combo_qna_page_size = _make_page_size_combo(DEFAULT_PORTAL_PAGE_SIZE)
        self.input_qna_keyword = QLineEdit()
        self.input_qna_keyword.setMinimumWidth(420)
        self.input_qna_keyword.setPlaceholderText("Q&A 검색어 입력 (예: 수원 오목천, 사전환경성검토, 부성3구역, 주민의견, 사후환경)")
        btn_search = QPushButton("검색")
        btn_search.setObjectName("PortalPrimaryBtn")
        btn_reset = QPushButton("초기화")
        self.lbl_qna_count = QLabel("검색결과 : 443건")
        self.lbl_qna_count.setObjectName("PortalCountLabel")

        row0 = QHBoxLayout()
        row0.setSpacing(8)
        row0.addWidget(QLabel("말머리:"))
        row0.addWidget(self.combo_qna_cat)
        row0.addWidget(QLabel("검색기준:"))
        row0.addWidget(self.combo_qna_scope)
        row0.addWidget(QLabel("표시개수:"))
        row0.addWidget(self.combo_qna_page_size)
        row0.addStretch(1)
        row0.addWidget(self.lbl_qna_count)
        grid.addLayout(row0, 0, 0)

        row1 = QHBoxLayout()
        row1.setSpacing(8)
        row1.addWidget(QLabel("검색어:"))
        row1.addWidget(self.input_qna_keyword, 1)
        row1.addWidget(btn_search)
        row1.addWidget(btn_reset)
        grid.addLayout(row1, 1, 0)
        layout.addWidget(bar)

        splitter = QSplitter(Qt.Horizontal, widget)
        left_box = QWidget(splitter)
        left_layout = QVBoxLayout(left_box)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(6)
        # Official 6 columns from qnaList.do: 번호 | 말머리 | 제목 | 구분 | 작성일 | 답변여부
        self.table_qna = QTableWidget(left_box)
        _configure_portal_table(
            self.table_qna,
            ["번호", "말머리", "제목", "구분", "작성일", "답변여부"],
            stretch_col=2,
            col_widths={0: 65, 1: 75, 3: 155, 4: 100, 5: 80},
        )
        left_layout.addWidget(self.table_qna, 1)
        left_layout.addWidget(self._build_board_pager("qna"))

        right_panel = QGroupBox("Q&&A 질문 및 답변 상세", splitter)
        right_panel.setObjectName("PortalDetailGroup")
        right_layout = QVBoxLayout(right_panel)
        scroll, self.lbl_qna_detail = _make_scrollable_detail_label()
        right_layout.addWidget(scroll, 1)
        splitter.addWidget(left_box)
        splitter.addWidget(right_panel)
        splitter.setSizes([820, 540])
        layout.addWidget(splitter, 1)

        btn_search.clicked.connect(lambda: self._search_board("qna", live=True))
        self.input_qna_keyword.returnPressed.connect(lambda: self._search_board("qna", live=True))
        self.combo_qna_cat.currentIndexChanged.connect(lambda _i: self._search_board("qna", live=False))
        self.combo_qna_page_size.currentIndexChanged.connect(lambda _i: self._search_board("qna", live=False))
        btn_reset.clicked.connect(lambda: (self.combo_qna_cat.setCurrentIndex(0), self.input_qna_keyword.setText(""), self._search_board("qna", live=False)))
        self.table_qna.itemSelectionChanged.connect(lambda: self._on_board_row_selected("qna"))
        self.table_qna.cellClicked.connect(lambda r, _c: (_select_table_row(self.table_qna, r), self._on_board_row_selected("qna")))
        self.combo_qna_scope.currentIndexChanged.connect(lambda _i: self._search_board("qna", live=False))
        return widget

    def _build_faq_subtab(self) -> QWidget:
        """국민참여 > 사용자지원 > FAQ (faqList.do — 번호 | 자주 묻는 질문 제목)."""
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        bar = QFrame()
        bar.setObjectName("PortalSearchBar")
        bar_layout = QHBoxLayout(bar)
        bar_layout.setContentsMargins(10, 6, 10, 6)
        bar_layout.setSpacing(8)
        self.combo_faq_cat = QComboBox()
        self.combo_faq_cat.setMinimumWidth(95)
        self.combo_faq_cat.addItems(["전체", "제목", "내용"])
        self.input_faq_keyword = QLineEdit()
        self.input_faq_keyword.setMinimumWidth(360)
        self.input_faq_keyword.setPlaceholderText("FAQ 검색어 입력 (예: 추출정보, 사업등록, 호환성, 초안공람, 도면정보, 회원가입, 미공개, 원문)")
        btn_search = QPushButton("검색")
        btn_search.setObjectName("PortalPrimaryBtn")
        btn_reset = QPushButton("전체 보기")
        self.lbl_faq_count = QLabel("검색결과 : 10건")
        self.lbl_faq_count.setObjectName("PortalCountLabel")
        bar_layout.addWidget(QLabel("검색기준:"))
        bar_layout.addWidget(self.combo_faq_cat)
        bar_layout.addWidget(self.input_faq_keyword, 1)
        bar_layout.addWidget(btn_search)
        bar_layout.addWidget(btn_reset)
        bar_layout.addWidget(self.lbl_faq_count)
        layout.addWidget(bar)

        splitter = QSplitter(Qt.Horizontal, widget)
        self.table_faq = QTableWidget(splitter)
        _configure_portal_table(
            self.table_faq,
            ["번호", "자주 묻는 질문 (Q)"],
            stretch_col=1,
            col_widths={0: 70},
        )
        right_panel = QGroupBox("FAQ 공식 답변 전문 (A)", splitter)
        right_panel.setObjectName("PortalDetailGroup")
        right_layout = QVBoxLayout(right_panel)
        scroll, self.lbl_faq_detail = _make_scrollable_detail_label()
        right_layout.addWidget(scroll, 1)
        splitter.addWidget(self.table_faq)
        splitter.addWidget(right_panel)
        splitter.setSizes([720, 640])
        layout.addWidget(splitter, 1)

        btn_search.clicked.connect(self._filter_faq_table)
        self.combo_faq_cat.currentIndexChanged.connect(lambda _i: self._filter_faq_table())
        self.input_faq_keyword.returnPressed.connect(self._filter_faq_table)
        btn_reset.clicked.connect(lambda: (self.combo_faq_cat.setCurrentIndex(0), self.input_faq_keyword.setText(""), self._filter_faq_table()))
        self.table_faq.itemSelectionChanged.connect(lambda: self._on_board_row_selected("faq"))
        self.table_faq.cellClicked.connect(lambda r, _c: (_select_table_row(self.table_faq, r), self._on_board_row_selected("faq")))
        return widget

    def _build_tutorial_subtab(self) -> QWidget:
        """국민참여 > 사용자지원 > 튜토리얼."""
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        bar = QFrame()
        bar.setObjectName("PortalSearchBar")
        bar_layout = QHBoxLayout(bar)
        bar_layout.setContentsMargins(10, 6, 10, 6)
        bar_layout.setSpacing(8)
        btn_jump_tab = QPushButton("선택 단계 해당 탭으로 바로 이동")
        btn_jump_tab.setObjectName("PortalPrimaryBtn")
        bar_layout.addWidget(QLabel("Sunrise EIASS 단계별 기능 이용 가이드"))
        bar_layout.addStretch(1)
        bar_layout.addWidget(btn_jump_tab)
        layout.addWidget(bar)

        splitter = QSplitter(Qt.Horizontal, widget)
        self.table_tutorial = QTableWidget(splitter)
        _configure_portal_table(
            self.table_tutorial,
            ["번호", "단계", "대상 메뉴 경로", "연계 상단 탭"],
            stretch_col=2,
            col_widths={0: 60, 1: 205, 3: 130},
        )
        detail_group = QGroupBox("단계별 상세 이용 방법", splitter)
        detail_group.setObjectName("PortalDetailGroup")
        dg_layout = QVBoxLayout(detail_group)
        scroll, self.lbl_tutorial_detail = _make_scrollable_detail_label()
        dg_layout.addWidget(scroll)
        splitter.addWidget(self.table_tutorial)
        splitter.addWidget(detail_group)
        splitter.setSizes([680, 680])
        layout.addWidget(splitter, 1)

        self.table_tutorial.itemSelectionChanged.connect(self._on_tutorial_selected)
        self.table_tutorial.cellClicked.connect(lambda r, _c: (_select_table_row(self.table_tutorial, r), self._on_tutorial_selected()))
        self.table_tutorial.cellDoubleClicked.connect(lambda r, _c: self._jump_from_tutorial(r))
        btn_jump_tab.clicked.connect(lambda: self._jump_from_tutorial())
        return widget

    # ------------------------------------------------------------------
    # Pager Builders
    # ------------------------------------------------------------------
    def _build_board_pager(self, board_key: str) -> QFrame:
        pager = QFrame()
        pager.setObjectName("ResultsPagerFrame")
        layout = QHBoxLayout(pager)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(6)
        btn_first = QPushButton("처음")
        btn_prev = QPushButton("이전")
        spin_page = QSpinBox()
        spin_page.setMinimum(1)
        spin_page.setMaximum(999)
        spin_page.setValue(1)
        btn_go = QPushButton("페이지 이동")
        btn_next = QPushButton("다음")
        btn_last = QPushButton("마지막")
        lbl_info = QLabel("1 / 1 페이지")
        lbl_info.setObjectName("ResultsPageSummary")

        layout.addWidget(btn_first)
        layout.addWidget(btn_prev)
        layout.addWidget(spin_page)
        layout.addWidget(btn_go)
        layout.addWidget(btn_next)
        layout.addWidget(btn_last)
        layout.addStretch(1)
        layout.addWidget(lbl_info)

        setattr(self, f"spin_board_{board_key}_page", spin_page)
        setattr(self, f"lbl_board_{board_key}_page_info", lbl_info)

        btn_first.clicked.connect(lambda: self._change_board_page(board_key, 1))
        btn_prev.clicked.connect(lambda: self._change_board_page(board_key, max(1, self._board_pages[board_key] - 1)))
        btn_go.clicked.connect(lambda: self._change_board_page(board_key, spin_page.value()))
        btn_next.clicked.connect(lambda: self._change_board_page(board_key, self._board_pages[board_key] + 1))
        btn_last.clicked.connect(
            lambda: self._change_board_page(
                board_key,
                max(1, math.ceil(self._board_totals.get(board_key, 10) / self._get_board_page_size(board_key))),
            )
        )
        return pager

    def _build_part_pager(self, section_key: str) -> QFrame:
        pager = QFrame()
        pager.setObjectName("ResultsPagerFrame")
        layout = QHBoxLayout(pager)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(6)
        btn_first = QPushButton("처음")
        btn_prev = QPushButton("이전")
        spin_page = QSpinBox()
        spin_page.setMinimum(1)
        spin_page.setMaximum(9999)
        spin_page.setValue(1)
        btn_go = QPushButton("페이지 이동")
        btn_next = QPushButton("다음")
        btn_last = QPushButton("마지막")
        lbl_info = QLabel("1 / 1 페이지")
        lbl_info.setObjectName("ResultsPageSummary")

        layout.addWidget(btn_first)
        layout.addWidget(btn_prev)
        layout.addWidget(spin_page)
        layout.addWidget(btn_go)
        layout.addWidget(btn_next)
        layout.addWidget(btn_last)
        layout.addStretch(1)
        layout.addWidget(lbl_info)

        setattr(self, f"spin_part_{section_key}_page", spin_page)
        setattr(self, f"lbl_part_{section_key}_page_info", lbl_info)

        btn_first.clicked.connect(lambda: self._change_part_page(section_key, 1))
        btn_prev.clicked.connect(lambda: self._change_part_page(section_key, max(1, self._part_pages[section_key] - 1)))
        btn_go.clicked.connect(lambda: self._change_part_page(section_key, spin_page.value()))
        btn_next.clicked.connect(lambda: self._change_part_page(section_key, self._part_pages[section_key] + 1))
        btn_last.clicked.connect(
            lambda: self._change_part_page(
                section_key,
                max(1, math.ceil(self._part_totals.get(section_key, 10) / self._get_part_page_size(section_key))),
            )
        )
        return pager

    # ==================================================================
    # Data Population & Interactive Search Handlers
    # ==================================================================
    def _populate_initial_data(self) -> None:
        self._board_items: Dict[str, List[BoardPostItem]] = {
            "law": [],
            "write": [],
            "notice": [],
            "qna": [],
            "faq": [],
        }
        self._part_items: Dict[str, List[PublicParticipationItem]] = {
            "state": [],
            "result": [],
            "choan": [],
        }
        self._stat_status_records: List[StatisticRecordItem] = []
        self._stat_records: List[StatisticRecordItem] = []

        self._filter_system_intro_table()
        self._search_board("law", live=False)
        self._search_board("write", live=False)
        self._filter_ref_sites_table()
        self._clear_stat_table("status")
        self._clear_stat_table("register")
        self._clear_participation_table("state")
        self._search_participation("result", live=False)
        self._clear_participation_table("choan")
        self._filter_sanction_table()
        self._search_board("notice", live=False)
        self._search_board("qna", live=False)
        self._filter_faq_table()
        self._populate_tutorial_table()

    # --- 1. 환경영향평가제도안내 (17개 대상사업 분야) ---
    def _filter_system_intro_table(self) -> None:
        kw = self.input_system_intro_keyword.text().strip().lower()
        rows = [
            row for row in EIA_17_SECTORS
            if not kw or any(kw in str(col).lower() for col in row)
        ]
        self.table_system_intro.setRowCount(len(rows))
        for r_idx, row in enumerate(rows):
            vals = [str(r_idx + 1), str(row[0]), str(row[1]), str(row[2])]
            for c_idx, val in enumerate(vals):
                item = QTableWidgetItem(val)
                if c_idx == 0:
                    item.setTextAlignment(Qt.AlignCenter)
                item.setData(Qt.UserRole, row)
                self.table_system_intro.setItem(r_idx, c_idx, item)
        _auto_fit_rows(self.table_system_intro)
        if rows:
            _select_table_row(self.table_system_intro, 0)

    def _on_system_intro_selected(self) -> None:
        row = _selected_table_row(self.table_system_intro)
        if row < 0:
            return
        item = self.table_system_intro.item(row, 0)
        data = item.data(Qt.UserRole) if item is not None else None
        if not data:
            return
        self.lbl_system_intro_detail.setText(
            f"[{data[0]} — {data[1]} 상세정보]\n\n"
            f"• 요약 기준: {data[2]}\n"
            f"• 근거 법령: 환경영향평가법 시행령 [별표 3] 환경영향평가 대상사업의 구체적인 종류, 범위 및 협의 요청시기\n\n"
            f"[법정 세부 대상사업 기준]\n{data[3]}"
        )

    # --- 2. 게시판 (법령정보, 작성가이드라인, 공지사항, Q&A, FAQ) ---
    def _change_board_page(self, board_type: str, page: int) -> None:
        self._board_pages[board_type] = max(1, int(page))
        spin: Optional[QSpinBox] = self.__dict__.get(f"spin_board_{board_type}_page")
        if spin is not None:
            spin.setValue(self._board_pages[board_type])
        self._search_board(board_type, live=True, page=self._board_pages[board_type])

    def _search_board(self, board_type: str, live: bool = False, page: int = 1) -> None:
        self._bump_portal_req_id(f"board:{board_type}")
        self._board_pages[board_type] = max(1, int(page))
        kw_map = {
            "law": self.input_law_keyword.text().strip(),
            "write": self.input_guide_keyword.text().strip(),
            "notice": self.input_notice_keyword.text().strip(),
            "qna": self.input_qna_keyword.text().strip(),
        }
        scope_map = {
            "law": self.combo_law_scope.currentText(),
            "write": self.combo_guide_scope.currentText(),
            "notice": self.combo_notice_scope.currentText(),
            "qna": self.combo_qna_scope.currentText(),
        }
        cat_map = {
            "law": self.combo_law_cat.currentText(),
            "qna": self.combo_qna_cat.currentText(),
        }
        keyword = kw_map.get(board_type, "")
        scope_txt = scope_map.get(board_type, "전체")
        search_field = (
            "title" if scope_txt == "제목"
            else "content" if scope_txt == "내용"
            else "author" if scope_txt == "작성자"
            else "all"
        )
        cat_filter = cat_map.get(board_type, "")
        page_size = self._get_board_page_size(board_type)

        items, total = self.portal_service.search_board_posts_with_total(
            board_type,
            keyword=keyword,
            search_field=search_field,
            category_filter=cat_filter,
            page=page,
            fetch_live=False,
            page_size=page_size,
        )
        self._render_board_table(board_type, items, total)

        should_live = bool(live) and not getattr(self, "_initial_populating", False)
        if not should_live:
            return

        self._spawn_portal_worker(
            f"board:{board_type}",
            lambda bt=board_type, kw=keyword, sf=search_field, cf=cat_filter, pg=page, ps=page_size: (
                self.portal_service.search_board_posts_with_total(
                    bt,
                    keyword=kw,
                    search_field=sf,
                    category_filter=cf,
                    page=pg,
                    fetch_live=True,
                    page_size=ps,
                )
            ),
        )

    def _filter_faq_table(self) -> None:
        scope_txt = self.combo_faq_cat.currentText()
        search_field = "title" if scope_txt == "제목" else "content" if scope_txt == "내용" else "all"
        kw = self.input_faq_keyword.text().strip()
        items, total = self.portal_service.search_board_posts_with_total(
            "faq", keyword=kw, search_field=search_field, fetch_live=False, page_size=20
        )
        self._render_board_table("faq", items, total)

    def _render_board_table(self, board_type: str, items: List[BoardPostItem], total_count: Optional[int] = None) -> None:
        self._board_items[board_type] = list(items)
        total = total_count if total_count is not None else len(items)
        self._board_totals[board_type] = total
        table_map = {
            "law": (self.table_law, self.lbl_law_count),
            "write": (self.table_guide, self.lbl_guide_count),
            "notice": (self.table_notice, self.lbl_notice_count),
            "qna": (self.table_qna, self.lbl_qna_count),
            "faq": (self.table_faq, self.lbl_faq_count),
        }
        table, count_label = table_map[board_type]
        count_label.setText(f"검색결과 : {total:,}건")
        page_size = self._get_board_page_size(board_type) if board_type != "faq" else 20
        cur_page = self._board_pages.get(board_type, 1)
        lbl_page_info: Optional[QLabel] = self.__dict__.get(f"lbl_board_{board_type}_page_info")
        if lbl_page_info is not None:
            max_page = max(1, math.ceil(total / page_size))
            lbl_page_info.setText(f"{cur_page} / {max_page:,} 페이지 (총 {total:,}건 · {page_size}개씩)")

        table.setRowCount(len(items))
        for r_idx, post in enumerate(items):
            display_num = str((cur_page - 1) * page_size + r_idx + 1)
            if board_type == "faq":
                values = [display_num, post.title]
            elif board_type == "qna":
                values = [
                    display_num,
                    post.category,
                    post.title,
                    post.summary or "영향평가사업정보",
                    post.date,
                    post.status or "-",
                ]
            else:
                file_label = "첨부파일" if (post.attachments or post.has_attachment) else "-"
                values = [
                    display_num,
                    post.title,
                    post.author,
                    post.date,
                    file_label,
                    post.views or "-",
                ]
            for c_idx, val in enumerate(values):
                cell = QTableWidgetItem(str(val))
                if c_idx == 0:
                    cell.setTextAlignment(Qt.AlignCenter)
                cell.setData(Qt.UserRole, post)
                table.setItem(r_idx, c_idx, cell)
        _auto_fit_rows(table)
        if items:
            target_r = 0
            prev_r = _selected_table_row(table)
            if 0 < prev_r < len(items):
                target_r = prev_r
            _select_table_row(table, target_r)
            self._on_board_row_selected(board_type)

    def _on_board_row_selected(self, board_type: str) -> None:
        table_map = {
            "law": (self.table_law, self.lbl_law_detail, self.table_law_attachments),
            "write": (self.table_guide, self.lbl_guide_detail, self.table_guide_attachments),
            "notice": (self.table_notice, self.lbl_notice_detail, self.table_notice_attachments),
            "qna": (self.table_qna, self.lbl_qna_detail, None),
            "faq": (self.table_faq, self.lbl_faq_detail, None),
        }
        table, detail_label, att_table = table_map[board_type]
        row = _selected_table_row(table)
        if row < 0:
            return
        if row > 0:
            self._bump_portal_req_id(f"board:{board_type}", cancel_worker=False)
        first = table.item(row, 0)
        post: Optional[BoardPostItem] = first.data(Qt.UserRole) if first is not None else None
        if post is None:
            return

        self._render_board_post_detail(board_type, row, post, detail_label, att_table)
        task_key = f"board_detail:{board_type}:{row}"
        if any(w.isRunning() and w.task_kind.startswith(f"{task_key}#") for w in self._active_workers):
            return
        self._bump_portal_req_id(f"board_detail:{board_type}")
        if not getattr(self, "_initial_populating", False) and self.currentIndex() in (1, 3) and board_type in ("law", "write", "notice", "qna") and (not post.content or not any(a.seq.isdigit() for a in post.attachments)):
            self._spawn_portal_worker(
                task_key,
                lambda p=post: self.portal_service.fetch_board_post_detail(p),
            )

    def _render_board_post_detail(
        self,
        board_type: str,
        row: int,
        post: BoardPostItem,
        detail_label: QLabel,
        att_table: Optional[QTableWidget],
    ) -> None:
        if board_type == "faq":
            detail_label.setText(f"Q. {post.title}\n\n[공식 답변 내용]\n{post.answer}")
            return
        if board_type == "qna":
            ans_text = post.answer if post.answer else "답변 준비중이거나 등록된 답변이 없습니다."
            detail_label.setText(
                f"[{post.category}] {post.title}\n"
                f"• 번호: {row + 1}  |  구분: {post.summary or '-'}  |  작성일: {post.date}  |  답변여부: {post.status or '-'}\n\n"
                f"[질문 내용]\n{post.content or post.title}\n\n"
                f"[답변 내용]\n{ans_text}"
            )
            return

        lines = [
            f"{post.title}",
            f"• 번호: {row + 1}  |  작성자: {post.author}  |  작성일: {post.date}  |  조회수: {post.views or '-'}",
            "",
            "[본문 내용]",
            post.content or post.summary or "원문 첨부는 공식 상세 화면에서 확인된 경우에만 표시됩니다.",
        ]
        if post.detail_status:
            lines.extend(["", f"[첨부 확인 상태] {post.detail_status}"])
        elif post.has_attachment and not post.attachments:
            lines.extend(["", "[첨부 확인 상태] 공식 게시글 상세의 파일번호 조회 중..."])
        detail_label.setText("\n".join(lines))

        if att_table is not None:
            atts = list(post.attachments)
            # Listing-only attachment indicators are not evidence of a FILE_SEQ.
            atts = [att for att in atts if str(att.seq).isascii() and str(att.seq).isdecimal()]

            default_cat = "법령정보" if board_type == "law" else "가이드라인" if board_type == "write" else "공지첨부"
            att_table.setRowCount(len(atts))
            for idx, att in enumerate(atts):
                chk = QTableWidgetItem()
                chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
                chk.setCheckState(Qt.Checked)
                chk.setTextAlignment(Qt.AlignCenter)
                chk.setData(Qt.UserRole, (att, post.title, atts))
                att_table.setItem(idx, 0, chk)

                cat_label = att.category if (att.category and att.category not in ("첨부", "전체")) else default_cat
                c1 = QTableWidgetItem(cat_label)
                c1.setTextAlignment(Qt.AlignCenter)
                att_table.setItem(idx, 1, c1)

                c2 = QTableWidgetItem(att.title)
                c2.setToolTip(att.title)
                c2.setData(Qt.UserRole, (att, post.title, atts))
                att_table.setItem(idx, 2, c2)

                c3 = QTableWidgetItem("PDF 보기" if att.ext_guess == ".pdf" else "해당 없음")
                c3.setTextAlignment(Qt.AlignCenter)
                c3.setData(Qt.UserRole, att)
                att_table.setItem(idx, 3, c3)

                c4 = QTableWidgetItem("다운로드")
                c4.setTextAlignment(Qt.AlignCenter)
                c4.setData(Qt.UserRole, att)
                att_table.setItem(idx, 4, c4)
            _auto_fit_rows(att_table)
            if atts:
                _select_table_row(att_table, 0)

    def _toggle_all_board_attachments(self, board_type: str) -> None:
        att_table_map = {
            "law": self.table_law_attachments,
            "write": self.table_guide_attachments,
            "notice": self.table_notice_attachments,
        }
        att_table = att_table_map.get(board_type)
        if att_table is None or att_table.rowCount() == 0:
            return
        any_unchecked = any(
            att_table.item(r, 0) is not None and att_table.item(r, 0).checkState() != Qt.Checked
            for r in range(att_table.rowCount())
        )
        target = Qt.Checked if any_unchecked else Qt.Unchecked
        for r in range(att_table.rowCount()):
            cell = att_table.item(r, 0)
            if cell is not None:
                cell.setCheckState(target)

    def _ensure_board_post_live_attachments(self, board_type: str) -> None:
        table_map = {
            "law": (self.table_law, self.lbl_law_detail, self.table_law_attachments),
            "write": (self.table_guide, self.lbl_guide_detail, self.table_guide_attachments),
            "notice": (self.table_notice, self.lbl_notice_detail, self.table_notice_attachments),
        }
        if board_type not in table_map:
            return
        table, detail_label, att_table = table_map[board_type]
        if att_table is None or att_table.rowCount() == 0:
            return
        first_att_cell = att_table.item(0, 0)
        payload = first_att_cell.data(Qt.UserRole) if first_att_cell is not None else None
        if payload and isinstance(payload, tuple) and len(payload) >= 1 and getattr(payload[0], "seq", "").isdigit():
            return
        b_row = _selected_table_row(table)
        if b_row < 0:
            return
        b_cell = table.item(b_row, 0)
        post: Optional[BoardPostItem] = b_cell.data(Qt.UserRole) if b_cell is not None else None
        if post is None or any(a.seq.isdigit() for a in post.attachments):
            return
        try:
            enriched = self.portal_service.fetch_board_post_detail(post)
            if enriched is not None and any(a.seq.isdigit() for a in enriched.attachments):
                for c_i in range(table.columnCount()):
                    c_cell = table.item(b_row, c_i)
                    if c_cell is not None:
                        c_cell.setData(Qt.UserRole, enriched)
                self._render_board_post_detail(board_type, b_row, enriched, detail_label, att_table)
        except Exception:
            pass

    def _download_board_attachments(self, board_type: str, mode: str = "selected") -> None:
        att_table_map = {
            "law": self.table_law_attachments,
            "write": self.table_guide_attachments,
            "notice": self.table_notice_attachments,
        }
        att_table = att_table_map.get(board_type)
        if att_table is None or att_table.rowCount() == 0:
            QMessageBox.information(self, "첨부파일 안내", "선택한 게시글에 등록된 첨부파일이 없습니다.")
            return
        self._ensure_board_post_live_attachments(board_type)
        targets: List[Attachment] = []
        post_title = ""
        for r in range(att_table.rowCount()):
            cell = att_table.item(r, 0)
            if cell is None:
                continue
            payload = cell.data(Qt.UserRole)
            if not payload:
                continue
            att, p_title, _siblings = payload
            post_title = p_title
            if (mode == "all" or cell.checkState() == Qt.Checked) and str(att.seq).isascii() and str(att.seq).isdecimal():
                targets.append(att)
        if not targets and att_table.currentRow() >= 0:
            cell = att_table.item(att_table.currentRow(), 0)
            if cell is not None and cell.data(Qt.UserRole):
                att, post_title, _siblings = cell.data(Qt.UserRole)
                if str(att.seq).isascii() and str(att.seq).isdecimal():
                    targets.append(att)
        if not targets:
            QMessageBox.information(self, "선택 다운로드", "체크박스로 다운로드할 첨부파일을 선택해 주세요.")
            return
        if self._attachment_download_callback is not None:
            self._attachment_download_callback(targets, post_title)

    def _on_board_att_cell_clicked(self, board_type: str, row: int, column: int) -> None:
        if column == 3:
            self._handle_board_attachment(board_type, preview=True, row=row)
        elif column == 4:
            self._handle_board_attachment(board_type, preview=False, row=row)

    def _handle_board_attachment(self, board_type: str, preview: bool = False, row: Optional[int] = None) -> None:
        att_table_map = {
            "law": self.table_law_attachments,
            "write": self.table_guide_attachments,
            "notice": self.table_notice_attachments,
        }
        att_table = att_table_map.get(board_type)
        if att_table is None or att_table.rowCount() == 0:
            QMessageBox.information(self, "첨부파일 안내", "선택한 게시글에 등록된 첨부파일이 없습니다.")
            return
        self._ensure_board_post_live_attachments(board_type)
        target_row = min(max(0, att_table.currentRow() if row is None else row), max(0, att_table.rowCount() - 1))
        item = att_table.item(target_row, 0)
        payload = item.data(Qt.UserRole) if item is not None else None
        if not payload:
            return
        attachment, post_title, siblings = payload
        if preview and self._attachment_preview_callback is not None:
            # A notice attachment is a different official board workflow;
            # do not pass its FILE_SEQ to a guessed PDF-download URL.
            table_map = {"notice": self.table_notice, "law": self.table_law,
                         "write": self.table_guide}
            posts_table = table_map.get(board_type)
            post = None
            if posts_table is not None and posts_table.currentRow() >= 0:
                post_cell = posts_table.item(posts_table.currentRow(), 0)
                post = post_cell.data(Qt.UserRole) if post_cell is not None else None
            post_source = getattr(post, "source_url", "") or attachment.source_page_url
            post_number = str(getattr(post, "bbs_seq", "") or "")
            form = urllib.parse.urlencode({"BBS_SEQ": post_number, "currentPage": "1"}) if post_number.isascii() and post_number.isdecimal() else ""
            view_action = post_source if "View.do" in post_source else attachment.source_page_url
            docs = [replace(a, official_view_action=view_action, official_view_form=form)
                    for a in siblings]
            chosen = replace(attachment, official_view_action=view_action, official_view_form=form)
            try:
                self._attachment_preview_callback(chosen, post_title, docs)
            except TypeError:
                self._attachment_preview_callback(chosen)
            return
        if not preview and self._attachment_download_callback is not None:
            self._attachment_download_callback([attachment], post_title)
            return

    # --- 3. 측정망연계 (8대 시스템) ---
    def _filter_ref_sites_table(self) -> None:
        kw = self.input_ref_keyword.text().strip().lower()
        rows = [r for r in MONITORING_NETWORK_SYSTEMS if not kw or any(kw in c.lower() for c in r)]
        self.table_ref_sites.setRowCount(len(rows))
        for r_idx, row in enumerate(rows):
            vals = [str(r_idx + 1), row[0], row[1], row[2], row[4]]
            for c_idx, val in enumerate(vals):
                item = QTableWidgetItem(val)
                if c_idx == 0:
                    item.setTextAlignment(Qt.AlignCenter)
                item.setData(Qt.UserRole, row)
                self.table_ref_sites.setItem(r_idx, c_idx, item)
        _auto_fit_rows(self.table_ref_sites)
        if rows:
            _select_table_row(self.table_ref_sites, 0)

    def _on_ref_site_selected(self) -> None:
        row = _selected_table_row(self.table_ref_sites)
        if row < 0:
            return
        item = self.table_ref_sites.item(row, 0)
        data = item.data(Qt.UserRole) if item is not None else None
        if not data:
            return
        self.lbl_ref_site_detail.setText(
            f"[{data[0]} 상세정보]\n\n"
            f"• 운영기관: {data[1]}\n"
            f"• 시스템 주소: {data[4]}\n\n"
            f"[시스템 개요]\n{data[2]}\n\n"
            f"[주요 제공정보]\n{data[3]}"
        )

    # --- 4. 협의통계 (협의현황 조회 / 협의대장 조회) ---
    def _clear_stat_table(self, stat_kind: str) -> None:
        self._bump_portal_req_id(f"stat:{stat_kind}")
        self._stat_searched[stat_kind] = False
        self._stat_pages[stat_kind] = 1
        self._stat_totals[stat_kind] = 0
        self._stat_all_records[stat_kind] = []
        self._stat_cached_summary[stat_kind] = {}
        page_size = self._get_stat_page_size(stat_kind)
        spin: Optional[QSpinBox] = self.__dict__.get(f"spin_stat_{stat_kind}_page")
        if spin is not None:
            spin.blockSignals(True)
            spin.setValue(1)
            spin.blockSignals(False)
        lbl_page_info: Optional[QLabel] = self.__dict__.get(f"lbl_stat_{stat_kind}_page_info")
        if lbl_page_info is not None:
            lbl_page_info.setText(f"1 / 1 페이지 (총 0건 · {page_size}개씩)")
        if stat_kind == "status":
            self._stat_status_records = []
            self.table_stat_status.setRowCount(0)
            self.lbl_stat_summary_badge.setText("검색결과 : 0건 (표시 0건)")
            if hasattr(self, "lbl_stat_status_breakdown"):
                self.lbl_stat_status_breakdown.setText("집계 요약: 검색 조건을 설정한 후 [협의현황 조회] 버튼을 눌러 조회하세요.")
        else:
            self._stat_records = []
            self.table_stat_register.setRowCount(0)
            self.lbl_reg_count.setText("검색결과 : 0건 (표시 0건)")
            if hasattr(self, "lbl_stat_register_breakdown"):
                self.lbl_stat_register_breakdown.setText("집계 요약: 검색 조건을 설정한 후 [조회하기] 버튼을 눌러 조회하세요.")

    def _change_stat_page(self, stat_kind: str, page: int) -> None:
        if not self._stat_searched.get(stat_kind) and not self._stat_all_records.get(stat_kind):
            return
        page_size = self._get_stat_page_size(stat_kind)
        total = max(1, int(self._stat_totals.get(stat_kind, 1)))
        max_page = max(1, math.ceil(total / page_size))
        clamped_page = max(1, min(int(page), max_page))
        self._stat_pages[stat_kind] = clamped_page
        spin: Optional[QSpinBox] = self.__dict__.get(f"spin_stat_{stat_kind}_page")
        if spin is not None:
            spin.blockSignals(True)
            spin.setValue(clamped_page)
            spin.blockSignals(False)

        cached_all = self._stat_all_records.get(stat_kind) or []
        cached_sum = self._stat_cached_summary.get(stat_kind) or {}
        if cached_all:
            start_idx = (clamped_page - 1) * page_size
            page_slice = [
                StatisticRecordItem(
                    number=str(start_idx + i),
                    eval_type=r.eval_type,
                    agency=r.agency,
                    stage_type=r.stage_type,
                    status=r.status,
                    eia_cd=r.eia_cd,
                    business_category=r.business_category,
                    nrvr_status=r.nrvr_status,
                    project_name=r.project_name,
                    location=r.location,
                    approval_agency=r.approval_agency,
                    proponent=r.proponent,
                    apply_date=r.apply_date,
                    complete_date=r.complete_date,
                    consult_result=r.consult_result,
                    open_status=r.open_status,
                    contract_yn=r.contract_yn,
                    revirpt_seq=r.revirpt_seq,
                    view_type=r.view_type,
                )
                for i, r in enumerate(cached_all[start_idx : start_idx + page_size], start=1)
            ]
            if stat_kind == "status":
                self._render_stat_status_table(page_slice, cached_sum)
            else:
                self._render_stat_register_table(page_slice, cached_sum)
            return

        if stat_kind == "status":
            self._run_stat_status_query(live=False, page=clamped_page, async_mode=False)
        else:
            self._run_stat_register_query(live=False, page=clamped_page, async_mode=False)

    def _reset_stat_status_filters(self) -> None:
        for cmb in (
            self.combo_stat_type, self.combo_stat_biz, self.combo_stat_stage,
            self.combo_stat_status, self.combo_stat_agency, self.combo_stat_result,
            self.combo_stat_nrvr, self.combo_stat_contract, self.combo_stat_start_year,
            self.combo_stat_end_year,
        ):
            cmb.blockSignals(True)
            cmb.setCurrentIndex(0)
            cmb.blockSignals(False)
        self.input_stat_keyword.setText("")
        self._clear_stat_table("status")

    def _run_stat_status_query(self, live: bool = True, page: int = 1, async_mode: bool = False) -> None:
        self._bump_portal_req_id("stat:status")
        self._stat_searched["status"] = True
        self._stat_pages["status"] = max(1, int(page))
        spin_st: Optional[QSpinBox] = self.__dict__.get("spin_stat_status_page")
        if spin_st is not None:
            spin_st.blockSignals(True)
            spin_st.setValue(self._stat_pages["status"])
            spin_st.blockSignals(False)
        sy = self.combo_stat_start_year.currentText()
        ey = self.combo_stat_end_year.currentText()
        page_size = self._get_stat_page_size("status")
        eval_type = self.combo_stat_type.currentText()
        biz_cat = self.combo_stat_biz.currentText()
        stage_type = self.combo_stat_stage.currentText()
        status = self.combo_stat_status.currentText()
        agency = self.combo_stat_agency.currentText()
        consult_res = self.combo_stat_result.currentText()
        nrvr_st = self.combo_stat_nrvr.currentText()
        contract_yn = self.combo_stat_contract.currentText()
        kw = self.input_stat_keyword.text().strip()
        cur_page = self._stat_pages["status"]

        should_live = bool(live) and not getattr(self, "_initial_populating", False)
        if not should_live:
            records, summary = self.portal_service.search_statistics_records(
                eval_type=eval_type,
                business_category=biz_cat,
                stage_type=stage_type,
                status=status,
                agency=agency,
                consult_result=consult_res,
                nrvr_status=nrvr_st,
                contract_yn=contract_yn,
                start_year="" if sy == "전체" else sy,
                end_year="" if ey == "전체" else ey,
                keyword=kw,
                page=cur_page,
                fetch_live=False,
                page_size=page_size,
            )
            self._render_stat_status_table(records, summary)
            return

        if not async_mode or not self.isVisible():
            live_recs, live_sum = self.portal_service.search_statistics_records(
                eval_type=eval_type,
                business_category=biz_cat,
                stage_type=stage_type,
                status=status,
                agency=agency,
                consult_result=consult_res,
                nrvr_status=nrvr_st,
                contract_yn=contract_yn,
                start_year="" if sy == "전체" else sy,
                end_year="" if ey == "전체" else ey,
                keyword=kw,
                page=cur_page,
                fetch_live=True,
                page_size=page_size,
            )
            self._render_stat_status_table(live_recs, live_sum)
            return

        if hasattr(self, "lbl_stat_status_breakdown"):
            self.lbl_stat_status_breakdown.setText("집계 요약: EIASS 서버(searchApi)에서 협의현황 실시간 조회 중...")
        self._spawn_portal_worker(
            "stat:status",
            lambda: self.portal_service.search_statistics_records(
                eval_type=eval_type,
                business_category=biz_cat,
                stage_type=stage_type,
                status=status,
                agency=agency,
                consult_result=consult_res,
                nrvr_status=nrvr_st,
                contract_yn=contract_yn,
                start_year="" if sy == "전체" else sy,
                end_year="" if ey == "전체" else ey,
                keyword=kw,
                page=cur_page,
                fetch_live=True,
                page_size=page_size,
            ),
        )

    def _render_stat_status_table(self, records: List[StatisticRecordItem], summary: Dict[str, object]) -> None:
        self._stat_searched["status"] = True
        self._stat_status_records = list(records)
        if "all_records" in summary and isinstance(summary["all_records"], list):
            self._stat_all_records["status"] = list(summary["all_records"])
        self._stat_cached_summary["status"] = dict(summary)
        page_size = self._get_stat_page_size("status")
        cur_page = self._stat_pages["status"]
        raw_tot = summary.get("total", len(records))
        total = int(raw_tot.get("count", len(records)) if isinstance(raw_tot, dict) else raw_tot)
        self._stat_totals["status"] = total
        self.lbl_stat_summary_badge.setText(f"검색결과 : {total:,}건 (표시 {len(records)}건)")
        if hasattr(self, "lbl_stat_status_breakdown"):
            by_t = summary.get("by_type", {}) if isinstance(summary.get("by_type"), dict) else {}
            by_s = summary.get("by_status", {}) if isinstance(summary.get("by_status"), dict) else {}
            t_str = " · ".join(f"{k} {v:,}건" for k, v in by_t.items()) or "해당없음"
            s_str = " · ".join(f"{k} {v:,}건" for k, v in by_s.items()) or "해당없음"
            self.lbl_stat_status_breakdown.setText(f"집계 요약: 총 {total:,}건  |  평가구분별: {t_str}  |  진행상태별: {s_str}")
        lbl_page_info: Optional[QLabel] = self.__dict__.get("lbl_stat_status_page_info")
        if lbl_page_info is not None:
            max_page = max(1, math.ceil(total / page_size))
            lbl_page_info.setText(f"{cur_page} / {max_page:,} 페이지 (총 {total:,}건 · {page_size}개씩)")

        prev_stat_rec = None
        prev_stat_r = _selected_table_row(self.table_stat_status)
        if 0 < prev_stat_r < self.table_stat_status.rowCount():
            c_prev = self.table_stat_status.item(prev_stat_r, 0)
            prev_stat_rec = c_prev.data(Qt.UserRole) if c_prev is not None else None
        self.table_stat_status.setRowCount(len(records))
        for r_idx, rec in enumerate(records):
            display_num = str((cur_page - 1) * page_size + r_idx + 1)
            vals = [
                display_num,
                rec.agency,
                rec.project_name,
                rec.apply_date,
                rec.complete_date,
                f"{rec.stage_type}({rec.status})",
            ]
            for c_idx, val in enumerate(vals):
                cell = QTableWidgetItem(str(val))
                if c_idx == 0:
                    cell.setTextAlignment(Qt.AlignCenter)
                cell.setData(Qt.UserRole, rec)
                self.table_stat_status.setItem(r_idx, c_idx, cell)
        _auto_fit_rows(self.table_stat_status)
        if records:
            target_r = 0
            if isinstance(prev_stat_rec, StatisticRecordItem):
                for idx_r, r_cand in enumerate(records):
                    if (prev_stat_rec.eia_cd and r_cand.eia_cd == prev_stat_rec.eia_cd) or r_cand.project_name == prev_stat_rec.project_name:
                        target_r = idx_r
                        break
            _select_table_row(self.table_stat_status, target_r)

    _SECTOR_TO_BIZ_ID = {
        "1. 도시개발": "CITY_DEVELOPMENT",
        "2. 산업입지": "INDUSTRIAL_COMPLEX",
        "3. 에너지개발": "ENERGY",
        "4. 항만건설": "PORT",
        "5. 도로건설": "ROAD",
        "6. 수자원개발": "WATER_RESOURCES",
        "7. 철도건설": "RAILWAY",
        "8. 공항건설": "AIRPORT",
        "9. 하천개발": "RIVER",
        "10. 개간·매립": "RECLAMATION",
        "11. 관광단지": "TOURISM",
        "12. 산지개발": "FOREST_DEVELOPMENT",
        "13. 특정지역 개발": "REGIONAL_DEVELOPMENT",
        "14. 체육시설": "SPORTS",
        "15. 폐기물·분뇨처리시설": "WASTE",
        "16. 국방·군사시설": "DEFENSE",
        "17. 토석등 채취": "EXTRACTION",
        "도시의 개발": "CITY_DEVELOPMENT",
        "산업입지 및 산업단지의 조성": "INDUSTRIAL_COMPLEX",
        "에너지 개발": "ENERGY",
        "항만의 건설": "PORT",
        "도로의 건설": "ROAD",
        "수자원의 개발": "WATER_RESOURCES",
        "철도(도시철도 포함)의 건설": "RAILWAY",
        "공항의 건설": "AIRPORT",
        "하천의 이용 및 개발": "RIVER",
        "개간 및 공유수면의 매립": "RECLAMATION",
        "관광단지의 개발": "TOURISM",
        "산지의 개발": "FOREST_DEVELOPMENT",
        "특정지역의 개발": "REGIONAL_DEVELOPMENT",
        "체육시설의 설치": "SPORTS",
        "폐기물·분뇨·가축분뇨 처리시설의 설치": "WASTE",
        "국방·군사시설의 설치": "DEFENSE",
        "토석·모래·자갈·광물 등의 채취": "EXTRACTION",
    }

    def _invoke_project_jump(
        self,
        project_name: str,
        eval_type: str,
        eia_cd: str = "",
        business_type_id: str = "",
    ) -> None:
        if self._project_jump_callback is None:
            return
        try:
            self._project_jump_callback(project_name, eval_type, eia_cd, business_type_id)
        except TypeError:
            try:
                self._project_jump_callback(project_name, eval_type, eia_cd)
            except TypeError:
                self._project_jump_callback(project_name, eval_type)

    def _jump_from_system_intro(self, row: int = -1) -> None:
        if isinstance(row, int) and row >= 0:
            _select_table_row(self.table_system_intro, row)
        else:
            row = _selected_table_row(self.table_system_intro)
        if row < 0:
            return
        item = self.table_system_intro.item(row, 0)
        data = item.data(Qt.UserRole) if item is not None else None
        if not data:
            return
        biz_id = self._SECTOR_TO_BIZ_ID.get(str(data[0]), "") or self._SECTOR_TO_BIZ_ID.get(str(data[1]).rstrip("사업"), "")
        self.setCurrentIndex(0)
        self._invoke_project_jump("", "환경영향평가", "", biz_id)

    def _switch_stat_status_to_register(self) -> None:
        selected_rec = None
        sel_r = _selected_table_row(self.table_stat_status)
        if 0 <= sel_r < self.table_stat_status.rowCount():
            c_it = self.table_stat_status.item(sel_r, 0)
            selected_rec = c_it.data(Qt.UserRole) if c_it is not None else None

        for cmb in (
            self.combo_reg_type, self.combo_reg_stage, self.combo_reg_status,
            self.combo_reg_agency, self.combo_reg_biz, self.combo_reg_result,
            self.combo_reg_start_year, self.combo_reg_end_year,
        ):
            cmb.blockSignals(True)
        try:
            ev_txt = self.combo_stat_type.currentText()
            ev_norm = "사전환경영향평가" if ev_txt == "사전환경성검토" else ev_txt
            idx_ev = self.combo_reg_type.findText(ev_norm)
            if idx_ev >= 0:
                self.combo_reg_type.setCurrentIndex(idx_ev)

            stg_txt = self.combo_stat_stage.currentText()
            stg_norm = "본사업" if stg_txt == "평가서" else ("전체" if "선택" in stg_txt or "통계" in stg_txt else stg_txt)
            idx_stg = self.combo_reg_stage.findText(stg_norm)
            if idx_stg >= 0:
                self.combo_reg_stage.setCurrentIndex(idx_stg)

            st_txt = self.combo_stat_status.currentText()
            idx_st = self.combo_reg_status.findText(st_txt)
            if idx_st >= 0:
                self.combo_reg_status.setCurrentIndex(idx_st)

            ag_txt = self.combo_stat_agency.currentText()
            idx_ag = self.combo_reg_agency.findText(ag_txt)
            if idx_ag >= 0:
                self.combo_reg_agency.setCurrentIndex(idx_ag)

            biz_txt = self.combo_stat_biz.currentText()
            _stat_to_reg_biz = {
                "- 사업구분 선택 -": "전체",
                "도시의 개발": "도시개발",
                "산업입지및산업단지의 조성": "산업단지",
                "에너지개발": "에너지개발",
                "항만건설": "항만시설",
                "도로의 건설": "도로건설",
                "수자원의 개발": "수자원개발",
                "철도(도시철도 포함)의 건설": "철도(도시철도)",
                "공항 또는 비행장의 건설": "공항건설",
                "하천의 이용 및 개발": "하천개발",
                "개간 및 공유수면의 매립": "개간/매립",
                "관광단지의 개발": "관광단지개발",
                "산지의 개발": "산지개발",
                "특정지역의 개발": "특정지역개발",
                "체육시설의 설치": "체육시설설치",
                "폐기물처리시설 및 분뇨처리시설의 설치": "폐기물 공공처리",
                "국방군사시설의 설치": "국방/군사시설",
                "토석모래자갈광물 등의 채취": "광물채취",
                "기타": "기타",
            }
            reg_biz_txt = _stat_to_reg_biz.get(biz_txt, biz_txt)
            idx_biz = self.combo_reg_biz.findText(reg_biz_txt)
            if idx_biz >= 0:
                self.combo_reg_biz.setCurrentIndex(idx_biz)

            res_txt = self.combo_stat_result.currentText()
            res_norm = "결과 미등록" if res_txt == "결과 미입력" else res_txt.replace("기타(", "").rstrip(")")
            idx_res = self.combo_reg_result.findText(res_norm)
            if idx_res >= 0:
                self.combo_reg_result.setCurrentIndex(idx_res)

            sy_txt = self.combo_stat_start_year.currentText()
            idx_sy = self.combo_reg_start_year.findText(sy_txt)
            if idx_sy >= 0:
                self.combo_reg_start_year.setCurrentIndex(idx_sy)

            ey_txt = self.combo_stat_end_year.currentText()
            idx_ey = self.combo_reg_end_year.findText(ey_txt)
            if idx_ey >= 0:
                self.combo_reg_end_year.setCurrentIndex(idx_ey)

            self.input_reg_keyword.setText(self.input_stat_keyword.text().strip())
        finally:
            for cmb in (
                self.combo_reg_type, self.combo_reg_stage, self.combo_reg_status,
                self.combo_reg_agency, self.combo_reg_biz, self.combo_reg_result,
                self.combo_reg_start_year, self.combo_reg_end_year,
            ):
                cmb.blockSignals(False)

        self.stat_subtabs.setCurrentIndex(1)
        self._run_stat_register_query(live=True, page=1)
        if isinstance(selected_rec, StatisticRecordItem):
            for r_i in range(self.table_stat_register.rowCount()):
                c_i = self.table_stat_register.item(r_i, 0)
                r_cand = c_i.data(Qt.UserRole) if c_i is not None else None
                if isinstance(r_cand, StatisticRecordItem) and (
                    (selected_rec.eia_cd and r_cand.eia_cd == selected_rec.eia_cd)
                    or r_cand.project_name == selected_rec.project_name
                ):
                    _select_table_row(self.table_stat_register, r_i)
                    break

    def _jump_from_stat_status_table(self, row: int = -1) -> None:
        if isinstance(row, int) and row >= 0:
            _select_table_row(self.table_stat_status, row)
        else:
            row = _selected_table_row(self.table_stat_status)
        if row < 0 and self.table_stat_status.rowCount() > 0:
            row = 0
            _select_table_row(self.table_stat_status, 0)
        if row < 0:
            return
        item = self.table_stat_status.item(row, 0)
        rec: Optional[StatisticRecordItem] = item.data(Qt.UserRole) if item is not None else None
        if rec is None:
            return
        self.setCurrentIndex(0)
        self._invoke_project_jump(rec.project_name, rec.eval_type, rec.eia_cd)

    def _reset_stat_register_filters(self) -> None:
        for cmb in (
            self.combo_reg_type, self.combo_reg_stage, self.combo_reg_status,
            self.combo_reg_agency, self.combo_reg_biz, self.combo_reg_result,
            self.combo_reg_start_year, self.combo_reg_end_year,
        ):
            cmb.blockSignals(True)
            cmb.setCurrentIndex(0)
            cmb.blockSignals(False)
        self.input_reg_keyword.setText("")
        self.input_reg_not_kw.setText("")
        self._clear_stat_table("register")

    def _run_stat_register_query(self, live: bool = True, page: int = 1, async_mode: bool = False) -> None:
        self._bump_portal_req_id("stat:register")
        self._stat_searched["register"] = True
        self._stat_pages["register"] = max(1, int(page))
        spin_rg: Optional[QSpinBox] = self.__dict__.get("spin_stat_register_page")
        if spin_rg is not None:
            spin_rg.blockSignals(True)
            spin_rg.setValue(self._stat_pages["register"])
            spin_rg.blockSignals(False)
        sy = self.combo_reg_start_year.currentText()
        ey = self.combo_reg_end_year.currentText()
        page_size = self._get_stat_page_size("register")
        eval_type = self.combo_reg_type.currentText()
        stage_type = self.combo_reg_stage.currentText()
        status = self.combo_reg_status.currentText()
        agency = self.combo_reg_agency.currentText()
        biz_cat = self.combo_reg_biz.currentText()
        consult_res = self.combo_reg_result.currentText()
        kw = self.input_reg_keyword.text().strip()
        not_kw = self.input_reg_not_kw.text().strip()
        cur_page = self._stat_pages["register"]

        should_live = bool(live) and not getattr(self, "_initial_populating", False)
        if not should_live:
            records, summary = self.portal_service.search_statistics_records(
                eval_type=eval_type,
                stage_type=stage_type,
                status=status,
                agency=agency,
                business_category=biz_cat,
                consult_result=consult_res,
                start_year="" if sy == "전체" else sy,
                end_year="" if ey == "전체" else ey,
                keyword=kw,
                not_keywords=not_kw,
                page=cur_page,
                fetch_live=False,
                page_size=page_size,
            )
            self._render_stat_register_table(records, summary)
            return

        if not async_mode or not self.isVisible():
            live_recs, live_sum = self.portal_service.search_statistics_records(
                eval_type=eval_type,
                stage_type=stage_type,
                status=status,
                agency=agency,
                business_category=biz_cat,
                consult_result=consult_res,
                start_year="" if sy == "전체" else sy,
                end_year="" if ey == "전체" else ey,
                keyword=kw,
                not_keywords=not_kw,
                page=cur_page,
                fetch_live=True,
                page_size=page_size,
            )
            self._render_stat_register_table(live_recs, live_sum)
            return

        if hasattr(self, "lbl_stat_register_breakdown"):
            self.lbl_stat_register_breakdown.setText("집계 요약: EIASS 서버(searchApi)에서 협의대장 실시간 조회 중...")
        self._spawn_portal_worker(
            "stat:register",
            lambda: self.portal_service.search_statistics_records(
                eval_type=eval_type,
                stage_type=stage_type,
                status=status,
                agency=agency,
                business_category=biz_cat,
                consult_result=consult_res,
                start_year="" if sy == "전체" else sy,
                end_year="" if ey == "전체" else ey,
                keyword=kw,
                not_keywords=not_kw,
                page=cur_page,
                fetch_live=True,
                page_size=page_size,
            ),
        )

    def _render_stat_register_table(self, records: List[StatisticRecordItem], summary: Dict[str, object]) -> None:
        self._stat_searched["register"] = True
        self._stat_records = list(records)
        if "all_records" in summary and isinstance(summary["all_records"], list):
            self._stat_all_records["register"] = list(summary["all_records"])
        self._stat_cached_summary["register"] = dict(summary)
        page_size = self._get_stat_page_size("register")
        cur_page = self._stat_pages["register"]
        raw_tot = summary.get("total", len(records))
        total = int(raw_tot.get("count", len(records)) if isinstance(raw_tot, dict) else raw_tot)
        self._stat_totals["register"] = total
        self.lbl_reg_count.setText(f"검색결과 : {total:,}건 (표시 {len(records)}건)")
        if hasattr(self, "lbl_stat_register_breakdown"):
            by_t = summary.get("by_type", {}) if isinstance(summary.get("by_type"), dict) else {}
            by_s = summary.get("by_status", {}) if isinstance(summary.get("by_status"), dict) else {}
            t_str = " · ".join(f"{k} {v:,}건" for k, v in by_t.items()) or "해당없음"
            s_str = " · ".join(f"{k} {v:,}건" for k, v in by_s.items()) or "해당없음"
            self.lbl_stat_register_breakdown.setText(f"집계 요약: 총 {total:,}건  |  평가구분별: {t_str}  |  진행상태별: {s_str}")
        lbl_page_info: Optional[QLabel] = self.__dict__.get("lbl_stat_register_page_info")
        if lbl_page_info is not None:
            max_page = max(1, math.ceil(total / page_size))
            lbl_page_info.setText(f"{cur_page} / {max_page:,} 페이지 (총 {total:,}건 · {page_size}개씩)")

        prev_reg_rec = None
        prev_reg_r = _selected_table_row(self.table_stat_register)
        if 0 < prev_reg_r < self.table_stat_register.rowCount():
            c_prev = self.table_stat_register.item(prev_reg_r, 0)
            prev_reg_rec = c_prev.data(Qt.UserRole) if c_prev is not None else None
        self.table_stat_register.setRowCount(len(records))
        for r_idx, rec in enumerate(records):
            display_num = str((cur_page - 1) * page_size + r_idx + 1)
            vals = [
                display_num, rec.agency, rec.eval_type, rec.stage_type, rec.status,
                rec.eia_cd, rec.business_category, rec.nrvr_status, rec.project_name,
                rec.location, rec.approval_agency, rec.proponent, rec.apply_date,
                rec.complete_date, rec.consult_result, rec.open_status,
            ]
            for c_idx, val in enumerate(vals):
                item = QTableWidgetItem(str(val))
                if c_idx == 0:
                    item.setTextAlignment(Qt.AlignCenter)
                item.setData(Qt.UserRole, rec)
                self.table_stat_register.setItem(r_idx, c_idx, item)
        _auto_fit_rows(self.table_stat_register)
        if records:
            target_r = 0
            if isinstance(prev_reg_rec, StatisticRecordItem):
                for idx_r, r_cand in enumerate(records):
                    if (prev_reg_rec.eia_cd and r_cand.eia_cd == prev_reg_rec.eia_cd) or r_cand.project_name == prev_reg_rec.project_name:
                        target_r = idx_r
                        break
            _select_table_row(self.table_stat_register, target_r)

    def _jump_from_register_table(self, row: int = -1) -> None:
        if isinstance(row, int) and row >= 0:
            _select_table_row(self.table_stat_register, row)
        else:
            row = _selected_table_row(self.table_stat_register)
        if row < 0 and self.table_stat_register.rowCount() > 0:
            row = 0
            _select_table_row(self.table_stat_register, 0)
        if row < 0:
            return
        item = self.table_stat_register.item(row, 0)
        rec: Optional[StatisticRecordItem] = item.data(Qt.UserRole) if item is not None else None
        if rec is None:
            return
        self.setCurrentIndex(0)
        self._invoke_project_jump(rec.project_name, rec.eval_type, rec.eia_cd)

    # --- 5. 국민참여 (협의진행현황 / 평가항목 결정내용 공람 / 평가서 초안 공람) ---
    def _clear_participation_table(self, section_key: str) -> None:
        self._bump_portal_req_id(f"part:{section_key}")
        self._bump_portal_req_id(f"part_detail:{section_key}")
        self._part_searched[section_key] = False
        self._part_pages[section_key] = 1
        self._part_totals[section_key] = 0
        self._part_items[section_key] = []
        self._part_selected_item[section_key] = None
        self._part_filtered_attachments[section_key] = []
        page_size = self._get_part_page_size(section_key)
        spin: Optional[QSpinBox] = self.__dict__.get(f"spin_part_{section_key}_page")
        if spin is not None:
            spin.blockSignals(True)
            spin.setValue(1)
            spin.blockSignals(False)
        lbl_page_info: Optional[QLabel] = self.__dict__.get(f"lbl_part_{section_key}_page_info")
        if lbl_page_info is not None:
            lbl_page_info.setText(f"1 / 1 페이지 (총 0건 · {page_size}개씩)")
        table: QTableWidget = getattr(self, f"table_part_{section_key}")
        lbl_count: QLabel = getattr(self, f"lbl_part_{section_key}_count")
        overview_table: QTableWidget = getattr(self, f"table_part_{section_key}_overview")
        docs_table: QTableWidget = getattr(self, f"table_part_{section_key}_docs")
        lbl_doc_count: QLabel = getattr(self, f"lbl_part_{section_key}_doc_count")
        lbl_detail: QLabel = getattr(self, f"lbl_part_{section_key}_detail")
        table.setRowCount(0)
        overview_table.setRowCount(0)
        docs_table.setRowCount(0)
        lbl_count.setText("검색결과 : 0건")
        lbl_doc_count.setText("문서 0건")
        lbl_detail.setText("검색 버튼을 눌러 사업을 조회하세요.")

    def _reset_part_state_filters(self) -> None:
        for cmb in (
            self.combo_part_state_eval, self.combo_part_state_major,
            self.combo_part_state_minor, self.combo_part_state_agency,
        ):
            cmb.blockSignals(True)
            cmb.setCurrentIndex(0)
            cmb.blockSignals(False)
        self.input_part_state_kw.setText("")
        self._clear_participation_table("state")

    def _reset_part_public_filters(self, section_key: str) -> None:
        combo_eval: QComboBox = getattr(self, f"combo_part_{section_key}_eval")
        combo_agency: QComboBox = getattr(self, f"combo_part_{section_key}_agency")
        input_kw: QLineEdit = getattr(self, f"input_part_{section_key}_kw")
        combo_eval.blockSignals(True)
        combo_agency.blockSignals(True)
        combo_eval.setCurrentIndex(0)
        combo_agency.setCurrentIndex(0)
        combo_eval.blockSignals(False)
        combo_agency.blockSignals(False)
        input_kw.setText("")
        if section_key == "result":
            self._search_participation("result", live=True, page=1)
        else:
            self._clear_participation_table(section_key)

    def _change_part_page(self, section_key: str, page: int) -> None:
        if section_key != "result" and not self._part_searched.get(section_key):
            return
        page_size = self._get_part_page_size(section_key)
        total = max(1, int(self._part_totals.get(section_key, 1)))
        max_page = max(1, math.ceil(total / page_size))
        clamped_page = max(1, min(int(page), max_page))
        self._part_pages[section_key] = clamped_page
        spin: Optional[QSpinBox] = self.__dict__.get(f"spin_part_{section_key}_page")
        if spin is not None:
            spin.blockSignals(True)
            spin.setValue(clamped_page)
            spin.blockSignals(False)
        self._search_participation(section_key, live=True, page=clamped_page)

    def _search_participation(self, section_key: str, live: bool = True, page: int = 1) -> None:
        self._bump_portal_req_id(f"part:{section_key}")
        self._part_searched[section_key] = True
        self._part_pages[section_key] = max(1, int(page))
        spin: Optional[QSpinBox] = self.__dict__.get(f"spin_part_{section_key}_page")
        if spin is not None:
            spin.blockSignals(True)
            spin.setValue(self._part_pages[section_key])
            spin.blockSignals(False)
        combo_eval: QComboBox = getattr(self, f"combo_part_{section_key}_eval")
        combo_agency: QComboBox = getattr(self, f"combo_part_{section_key}_agency")
        input_kw: QLineEdit = getattr(self, f"input_part_{section_key}_kw")
        eval_type = combo_eval.currentText()
        agency = combo_agency.currentText()
        keyword = input_kw.text().strip()
        major_stage = self.combo_part_state_major.currentText() if section_key == "state" else ""
        minor_stage = self.combo_part_state_minor.currentText() if section_key == "state" else ""
        page_size = self._get_part_page_size(section_key)

        should_live = bool(live) and not getattr(self, "_initial_populating", False)
        if not should_live:
            items, total = self.portal_service.search_public_participation_with_total(
                section_key,
                eval_type=eval_type,
                agency=agency,
                major_stage=major_stage,
                minor_stage=minor_stage,
                keyword=keyword,
                page=page,
                fetch_live=False,
                page_size=page_size,
            )
            self._render_participation_table(section_key, items, total)
            return

        if not self.isVisible():
            live_items, live_total = self.portal_service.search_public_participation_with_total(
                section_key,
                eval_type=eval_type,
                agency=agency,
                major_stage=major_stage,
                minor_stage=minor_stage,
                keyword=keyword,
                page=page,
                fetch_live=True,
                page_size=page_size,
            )
            self._render_participation_table(section_key, live_items, live_total)
            return

        lbl_count: Optional[QLabel] = getattr(self, f"lbl_part_{section_key}_count", None)
        if lbl_count is not None:
            lbl_count.setText("검색결과 : 조회 중...")
        self._spawn_portal_worker(
            f"part:{section_key}",
            lambda sk=section_key, et=eval_type, ag=agency, mj=major_stage, mn=minor_stage, kw=keyword, pg=page, ps=page_size: (
                self.portal_service.search_public_participation_with_total(
                    sk,
                    eval_type=et,
                    agency=ag,
                    major_stage=mj,
                    minor_stage=mn,
                    keyword=kw,
                    page=pg,
                    fetch_live=True,
                    page_size=ps,
                )
            ),
        )

    def _render_participation_table(
        self,
        section_key: str,
        items: List[PublicParticipationItem],
        total_count: Optional[int] = None,
    ) -> None:
        self._part_searched[section_key] = True
        self._part_items[section_key] = list(items)
        total = total_count if total_count is not None else len(items)
        self._part_totals[section_key] = total
        table: QTableWidget = getattr(self, f"table_part_{section_key}")
        lbl_count: QLabel = getattr(self, f"lbl_part_{section_key}_count")
        lbl_count.setText(f"검색결과 : {total:,}건")
        page_size = self._get_part_page_size(section_key)
        cur_page = self._part_pages.get(section_key, 1)
        lbl_page_info: Optional[QLabel] = self.__dict__.get(f"lbl_part_{section_key}_page_info")
        if lbl_page_info is not None:
            max_page = max(1, math.ceil(total / page_size))
            lbl_page_info.setText(f"{cur_page} / {max_page:,} 페이지 (총 {total:,}건 · {page_size}개씩)")

        prev_part_item = None
        prev_part_r = _selected_table_row(table)
        if 0 < prev_part_r < table.rowCount():
            c_prev = table.item(prev_part_r, 0)
            prev_part_item = c_prev.data(Qt.UserRole) if c_prev is not None else None
        table.setRowCount(len(items))
        for r_idx, item in enumerate(items):
            display_num = str((cur_page - 1) * page_size + r_idx + 1)
            if section_key == "state":
                vals = [display_num, item.agency, item.project_name, item.stage_or_period, item.change_date]
            else:
                vals = [display_num, item.agency, item.project_name, item.stage_or_period]
            for c_idx, val in enumerate(vals):
                cell = QTableWidgetItem(str(val))
                if c_idx == 0:
                    cell.setTextAlignment(Qt.AlignCenter)
                cell.setData(Qt.UserRole, item)
                table.setItem(r_idx, c_idx, cell)
        _auto_fit_rows(table)
        if items:
            target_r = 0
            if isinstance(prev_part_item, PublicParticipationItem):
                for idx_r, it_cand in enumerate(items):
                    if (prev_part_item.eia_cd and it_cand.eia_cd == prev_part_item.eia_cd) or it_cand.project_name == prev_part_item.project_name:
                        target_r = idx_r
                        break
            _select_table_row(table, target_r)
            self._on_participation_selected(section_key)
        else:
            overview_table: QTableWidget = getattr(self, f"table_part_{section_key}_overview")
            docs_table: QTableWidget = getattr(self, f"table_part_{section_key}_docs")
            lbl_doc_count: QLabel = getattr(self, f"lbl_part_{section_key}_doc_count")
            overview_table.setRowCount(0)
            docs_table.setRowCount(0)
            lbl_doc_count.setText("문서 0건")
            self._part_selected_item[section_key] = None
            self._part_filtered_attachments[section_key] = []

    def _on_participation_selected(self, section_key: str) -> None:
        table: QTableWidget = getattr(self, f"table_part_{section_key}")
        row = _selected_table_row(table)
        if row < 0:
            return
        if row > 0:
            self._bump_portal_req_id(f"part:{section_key}", cancel_worker=False)
        cell = table.item(row, 0)
        item: Optional[PublicParticipationItem] = cell.data(Qt.UserRole) if cell is not None else None
        if item is None:
            return

        self._render_participation_item_detail(section_key, row, item)
        task_key = f"part_detail:{section_key}:{row}"
        if any(w.isRunning() and w.task_kind.startswith(f"{task_key}#") for w in self._active_workers):
            return
        self._bump_portal_req_id(f"part_detail:{section_key}")
        if (
            not getattr(self, "_initial_populating", False)
            and (item.details or {}).get("_live_enriched") != "Y"
        ):
            self._spawn_portal_worker(
                task_key,
                lambda it=item: self.portal_service.fetch_participation_detail(it),
            )

    def _render_participation_item_detail(self, section_key: str, row: int, item: PublicParticipationItem) -> None:
        from dataclasses import replace as _dc_replace
        lbl_detail: QLabel = getattr(self, f"lbl_part_{section_key}_detail")
        overview_table: QTableWidget = getattr(self, f"table_part_{section_key}_overview")

        cached_pair = (SHARED_DETAIL_CACHE.get(item.eia_cd) if item.eia_cd else None) or (SHARED_DETAIL_CACHE.get(item.project_name) if item.project_name else None)
        raw_details = dict(item.details) if item.details else {}
        if cached_pair and cached_pair[0]:
            c_det = cached_pair[0].details if isinstance(cached_pair[0], ProjectDetail) else dict(cached_pair[0])
            for k, v in c_det.items():
                if v and v != "-" and not raw_details.get(k):
                    raw_details[k] = v
        details = build_default_participation_details(_dc_replace(item, details=raw_details))
        if "_live_enriched" in raw_details:
            details["_live_enriched"] = raw_details["_live_enriched"]
        if "_view_url" in raw_details:
            details["_view_url"] = raw_details["_view_url"]
        if "_view_params" in raw_details:
            details["_view_params"] = raw_details["_view_params"]
        if "_js_args" in raw_details:
            details["_js_args"] = raw_details["_js_args"]
        if "_attachment_status" in raw_details:
            details["_attachment_status"] = raw_details["_attachment_status"]

        # Cached metadata is not a verified EIASS attachment. Only numeric
        # FILE_SEQ values discovered in live HTML qualify for document actions.
        source_atts = tuple(item.attachments or ())
        if not source_atts and cached_pair and cached_pair[1]:
            source_atts = tuple(cached_pair[1])
        atts = tuple(source_atts) if (item.details or {}).get("_live_enriched") == "Y" else tuple(
            a for a in source_atts if str(a.seq).isascii() and str(a.seq).isdecimal()
        )
        visible_details = {k: v for k, v in details.items() if not k.startswith("_")}

        enriched_item = PublicParticipationItem(
            section_key=item.section_key,
            number=item.number,
            eval_type=item.eval_type,
            agency=item.agency,
            project_name=item.project_name,
            stage_or_period=item.stage_or_period,
            change_date=item.change_date,
            eia_cd=item.eia_cd,
            revirpt_seq=item.revirpt_seq,
            view_type=item.view_type,
            source_url=item.source_url,
            business_category=item.business_category,
            approval_agency=item.approval_agency,
            proponent=item.proponent,
            location=item.location,
            hearing_schedule=item.hearing_schedule,
            details=details,
            attachments=atts,
        )
        self._part_selected_item[section_key] = enriched_item

        stage_label = "현재단계 (협의진행상태)" if section_key == "state" else "공람기간"
        date_label = "단계변경일 (접수일)" if section_key == "state" else "공람 시작일"
        lbl_detail.setText(
            f"[{enriched_item.eval_type}] {enriched_item.project_name}\n\n"
            f"• 번호: {row + 1}  |  사업코드: {enriched_item.eia_cd or '-'}\n"
            f"• 협의기관: {enriched_item.agency}  |  사업구분: {enriched_item.business_category or '-'}\n"
            f"• 승인기관: {enriched_item.approval_agency or '-'}  |  사업시행자: {enriched_item.proponent or '-'}\n"
            f"• 사업위치: {enriched_item.location or '-'}\n"
            f"• {stage_label}: {enriched_item.stage_or_period}\n"
            f"• {date_label}: {enriched_item.change_date}\n"
            f"• 등록 원문/공람문서: {len(atts)}건"
            + (f"\n• 확인 상태: {details['_attachment_status']}" if details.get("_attachment_status") else "\n• 확인 상태: 공식 상세 원문 확인 중")
        )

        detail_rows = [(k, v) for k, v in details.items() if not k.startswith('_')]
        if details.get("_attachment_status"):
            detail_rows.insert(0, ("원문 연결상태", details["_attachment_status"]))
        overview_table.setRowCount(len(detail_rows))
        for r_idx, (k, v) in enumerate(detail_rows):
            k_item = QTableWidgetItem(str(k))
            v_item = QTableWidgetItem(str(v))
            overview_table.setItem(r_idx, 0, k_item)
            overview_table.setItem(r_idx, 1, v_item)
        _auto_fit_rows(overview_table)

        filter_bar: Optional[DocumentFilterBar] = self.__dict__.get(f"filter_bar_part_{section_key}")
        if filter_bar is not None:
            cats = [self._classify_part_attachment(section_key, a) for a in atts]
            filter_bar.set_options(cats, selected=DOC_FILTER_ALL)
        self._filter_participation_docs(section_key)

    def _classify_part_attachment(self, section_key: str, att: Attachment) -> str:
        from ...controllers.pdf import PdfViewerController
        cat = PdfViewerController._classify_sidebar_attachment(att)
        if cat and cat != "머리말 없음":
            return cat
        if section_key == "choan":
            return "환경영향평가서"
        if section_key == "result":
            return "결정내용 파일"
        return "본안"

    def _filter_participation_docs(self, section_key: str) -> None:
        item = self._part_selected_item.get(section_key)
        docs_table: QTableWidget = getattr(self, f"table_part_{section_key}_docs")
        lbl_doc_count: QLabel = getattr(self, f"lbl_part_{section_key}_doc_count")
        input_filter: QLineEdit = getattr(self, f"input_part_{section_key}_doc_filter")
        filter_bar: Optional[DocumentFilterBar] = self.__dict__.get(f"filter_bar_part_{section_key}")
        if item is None:
            docs_table.setRowCount(0)
            lbl_doc_count.setText("문서 0건")
            self._part_filtered_attachments[section_key] = []
            return

        stage_filter = filter_bar.selected_filter() if filter_bar is not None else DOC_FILTER_ALL
        kw = input_filter.text().strip().lower()
        terms = [t.strip() for t in kw.replace(",", " ").split() if t.strip()]
        filtered = [
            att for att in item.attachments
            if (
                stage_filter in (DOC_FILTER_ALL, "")
                or self._classify_part_attachment(section_key, att) == stage_filter
                or att.category == stage_filter
            )
            and (not terms or any(term in att.title.lower() for term in terms))
        ]
        self._part_filtered_attachments[section_key] = filtered
        lbl_doc_count.setText(f"문서 {len(filtered)}건 (전체 {len(item.attachments)}건)")

        docs_table.setRowCount(len(filtered))
        for r_idx, att in enumerate(filtered):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            chk.setCheckState(Qt.Checked)
            chk.setTextAlignment(Qt.AlignCenter)
            chk.setData(Qt.UserRole, att)
            docs_table.setItem(r_idx, 0, chk)

            cat_item = QTableWidgetItem(self._classify_part_attachment(section_key, att))
            cat_item.setTextAlignment(Qt.AlignCenter)
            docs_table.setItem(r_idx, 1, cat_item)

            title_item = QTableWidgetItem(att.title)
            title_item.setToolTip(att.title)
            title_item.setData(Qt.UserRole, att)
            docs_table.setItem(r_idx, 2, title_item)

            can_download = str(att.seq).isascii() and str(att.seq).isdecimal()
            prev_item = QTableWidgetItem(
                "PDF 보기" if can_download and att.ext_guess in ("", ".pdf")
                else "원문 확인 필요" if not can_download else "해당 없음"
            )
            prev_item.setTextAlignment(Qt.AlignCenter)
            prev_item.setData(Qt.UserRole, att)
            docs_table.setItem(r_idx, 3, prev_item)

            dl_item = QTableWidgetItem("다운로드" if can_download else "원문 확인 필요")
            dl_item.setTextAlignment(Qt.AlignCenter)
            dl_item.setData(Qt.UserRole, att)
            docs_table.setItem(r_idx, 4, dl_item)

        _auto_fit_rows(docs_table)
        if filtered:
            _select_table_row(docs_table, 0)

    def _on_part_doc_cell_clicked(self, section_key: str, row: int, column: int) -> None:
        if column == 3:
            self._preview_part_doc_at_row(section_key, row)
        elif column == 4:
            self._download_part_doc_at_row(section_key, row)

    def _toggle_all_part_docs(self, section_key: str) -> None:
        docs_table: QTableWidget = getattr(self, f"table_part_{section_key}_docs")
        if docs_table.rowCount() == 0:
            return
        any_unchecked = any(
            docs_table.item(r, 0) is not None and docs_table.item(r, 0).checkState() != Qt.Checked
            for r in range(docs_table.rowCount())
        )
        target = Qt.Checked if any_unchecked else Qt.Unchecked
        for r in range(docs_table.rowCount()):
            cell = docs_table.item(r, 0)
            if cell is not None:
                cell.setCheckState(target)

    def _ensure_part_item_live_attachments(self, section_key: str) -> Optional[PublicParticipationItem]:
        item = self._part_selected_item.get(section_key)
        if item is None:
            return None
        if any(a.seq.isdigit() for a in item.attachments) or (item.details or {}).get("_live_enriched") == "Y":
            return item
        try:
            enriched = self.portal_service.fetch_participation_detail(item)
            if enriched is not None and (
                any(a.seq.isdigit() for a in enriched.attachments)
                or (enriched.details or {}).get("_attachment_status")
            ):
                table: QTableWidget = getattr(self, f"table_part_{section_key}")
                p_row = _selected_table_row(table)
                if 0 <= p_row < table.rowCount():
                    for c_i in range(table.columnCount()):
                        c_cell = table.item(p_row, c_i)
                        if c_cell is not None:
                            c_cell.setData(Qt.UserRole, enriched)
                self._render_participation_item_detail(section_key, max(0, p_row), enriched)
                return enriched
        except Exception:
            pass
        return item

    def _preview_part_doc_at_row(self, section_key: str, row: int) -> None:
        docs_table: QTableWidget = getattr(self, f"table_part_{section_key}_docs")
        item = self._ensure_part_item_live_attachments(section_key)
        if item is None or docs_table.rowCount() == 0:
            return
        row = min(max(0, row), docs_table.rowCount() - 1)
        cell = docs_table.item(row, 0)
        att: Optional[Attachment] = cell.data(Qt.UserRole) if cell is not None else None
        if att is None:
            return
        if not str(att.seq).isascii() or not str(att.seq).isdecimal():
            QMessageBox.information(self, "원문 확인 필요", "실제 EIASS 파일번호가 없는 문서명입니다. 공식 홈페이지에서 원문 열람 가능 여부를 확인해 주세요.")
            return
        if self._attachment_preview_callback is not None:
            # Each official document uses the *same* validated view form as its
            # public-participation business. Keep the entire sibling list so
            # page navigation/document switching stays within Sunrise.
            details = item.details or {}
            view_action = (details.get("_official_detail_url") or details.get("_view_url")
                           or att.source_page_url or item.source_url)
            view_form = details.get("_official_detail_post") or details.get("_view_params", "")
            siblings = [replace(a, official_view_action=view_action, official_view_form=view_form)
                        for a in item.attachments]
            selected = replace(att, official_view_action=view_action, official_view_form=view_form)
            try:
                self._attachment_preview_callback(selected, item.project_name, siblings)
            except TypeError:
                self._attachment_preview_callback(selected)

    def _preview_selected_part_doc(self, section_key: str) -> None:
        docs_table: QTableWidget = getattr(self, f"table_part_{section_key}_docs")
        row = max(0, docs_table.currentRow())
        self._preview_part_doc_at_row(section_key, row)

    def _download_part_doc_at_row(self, section_key: str, row: int) -> None:
        docs_table: QTableWidget = getattr(self, f"table_part_{section_key}_docs")
        item = self._ensure_part_item_live_attachments(section_key)
        if item is None or docs_table.rowCount() == 0:
            return
        row = min(max(0, row), docs_table.rowCount() - 1)
        cell = docs_table.item(row, 0)
        att: Optional[Attachment] = cell.data(Qt.UserRole) if cell is not None else None
        if att is None:
            return
        if not str(att.seq).isascii() or not str(att.seq).isdecimal():
            QMessageBox.information(self, "원문 확인 필요", "실제 EIASS 파일번호가 없는 문서는 다운로드할 수 없습니다.")
            return
        if self._attachment_download_callback is not None:
            self._attachment_download_callback([att], item.project_name)

    def _download_part_docs(self, section_key: str, mode: str = "selected") -> None:
        docs_table: QTableWidget = getattr(self, f"table_part_{section_key}_docs")
        item = self._ensure_part_item_live_attachments(section_key)
        if item is None or docs_table.rowCount() == 0:
            QMessageBox.information(self, "문서 다운로드", "다운로드할 공람/원문 문서가 없습니다.")
            return
        targets: List[Attachment] = []
        for r in range(docs_table.rowCount()):
            cell = docs_table.item(r, 0)
            if cell is None:
                continue
            att: Optional[Attachment] = cell.data(Qt.UserRole)
            if att is None:
                continue
            if (mode == "all" or cell.checkState() == Qt.Checked) and str(att.seq).isascii() and str(att.seq).isdecimal():
                targets.append(att)
        if not targets and docs_table.currentRow() >= 0:
            cur_cell = docs_table.item(docs_table.currentRow(), 0)
            if cur_cell is not None and cur_cell.data(Qt.UserRole) is not None:
                att = cur_cell.data(Qt.UserRole)
                targets.append(att)
        if not targets:
            QMessageBox.information(self, "선택 다운로드", "체크박스로 다운로드할 문서를 선택해 주세요.")
            return
        if self._attachment_download_callback is not None:
            self._attachment_download_callback(targets, item.project_name)

    def _open_part_naver_map(self, section_key: str) -> None:
        item = self._part_selected_item.get(section_key)
        if item is None:
            return
        addr = clean_naver_map_address(item.location or item.project_name)
        webbrowser.open(naver_map_search_url(addr or item.project_name))

    def _jump_from_participation(self, section_key: str, row: int = -1) -> None:
        table: QTableWidget = getattr(self, f"table_part_{section_key}")
        if isinstance(row, int) and row >= 0:
            _select_table_row(table, row)
        else:
            row = _selected_table_row(table)
        if row < 0 and table.rowCount() > 0:
            row = 0
            _select_table_row(table, 0)
        if row < 0:
            return
        cell = table.item(row, 0)
        item: Optional[PublicParticipationItem] = cell.data(Qt.UserRole) if cell is not None else None
        sel_item = self._part_selected_item.get(section_key)
        if item is None:
            item = sel_item
        elif sel_item is not None and sel_item.project_name == item.project_name and sel_item.eia_cd:
            item = sel_item
        if item is None:
            return
        raw_cd = (item.eia_cd or "").strip()
        valid_cd = raw_cd if (raw_cd and self.portal_service._STD_PREFIX_RE.match(raw_cd.upper())) else ""
        self.setCurrentIndex(0)
        self._invoke_project_jump(item.project_name, item.eval_type, valid_cd)

    # --- 6. 행정처분현황 ---
    _SANCTION_ROWS = [
        ("환경영향평가업자", "거짓으로 환경영향평가서등을 작성한 경우", "법 제56조제1항제2호 / 제58조", "등록취소 또는 영업정지 6개월", "등록취소", "유역·지방환경청"),
        ("환경영향평가업자", "부실하게 환경영향평가서등을 작성한 경우", "법 제53조제5항제2호 / 제58조", "영업정지 3개월", "영업정지 6개월", "유역·지방환경청"),
        ("사업자", "협의 절차를 거치지 아니하고 공사를 시행(사전공사)한 경우", "법 제34조 / 제37조 / 제74조", "공사중지 명령 · 원상복구 명령", "5년 이하 징역 또는 5천만원 이하 벌금", "관할 유역·지방환경청"),
        ("사업자", "사후환경영향조사 결과를 통보하지 아니하거나 허위 통보한 경우", "법 제36조 / 제76조", "과태료 1,000만원 이하", "이행조치 명령", "관할 유역·지방환경청"),
        ("환경영향평가업자", "다른 사람에게 등록증을 대여하거나 하도급 제한을 위반한 경우", "법 제56조제1항 / 제58조", "영업정지 6개월 또는 등록취소", "등록취소", "유역·지방환경청"),
    ]

    def _filter_sanction_table(self) -> None:
        kw = self.input_sanction_kw.text().strip().lower()
        rows = [r for r in self._SANCTION_ROWS if not kw or any(kw in c.lower() for c in r)]
        self.table_sanction.setRowCount(len(rows))
        for r_idx, row in enumerate(rows):
            num_item = QTableWidgetItem(str(r_idx + 1))
            num_item.setTextAlignment(Qt.AlignCenter)
            self.table_sanction.setItem(r_idx, 0, num_item)
            for c_idx, val in enumerate(row):
                self.table_sanction.setItem(r_idx, c_idx + 1, QTableWidgetItem(val))
        _auto_fit_rows(self.table_sanction)

    # --- 7. 튜토리얼 ---
    def _populate_tutorial_table(self) -> None:
        self.table_tutorial.setRowCount(len(OFFICIAL_TUTORIAL_STEPS))
        for r_idx, row in enumerate(OFFICIAL_TUTORIAL_STEPS):
            vals = [str(r_idx + 1), row[0], row[1], row[3]]
            for c_idx, val in enumerate(vals):
                cell = QTableWidgetItem(val)
                if c_idx == 0:
                    cell.setTextAlignment(Qt.AlignCenter)
                cell.setData(Qt.UserRole, row)
                self.table_tutorial.setItem(r_idx, c_idx, cell)
        _auto_fit_rows(self.table_tutorial)
        if OFFICIAL_TUTORIAL_STEPS:
            _select_table_row(self.table_tutorial, 0)

    def _on_tutorial_selected(self) -> None:
        row = _selected_table_row(self.table_tutorial)
        if row < 0:
            return
        item = self.table_tutorial.item(row, 0)
        data = item.data(Qt.UserRole) if item is not None else None
        if not data:
            return
        self.lbl_tutorial_detail.setText(
            f"[{data[0]}]\n"
            f"• 메뉴 경로: {data[1]}\n\n"
            f"[상세 이용 절차]\n{data[2]}"
        )

    def _jump_from_tutorial(self, row: int = -1) -> None:
        if isinstance(row, int) and row >= 0:
            _select_table_row(self.table_tutorial, row)
        else:
            row = _selected_table_row(self.table_tutorial)
        if row < 0:
            return
        item = self.table_tutorial.item(row, 0)
        data = item.data(Qt.UserRole) if item is not None else None
        if not data:
            return
        menu_path = str(data[1])
        target_tab = str(data[3])
        if not self.navigate_to_service(menu_path):
            for idx, title in enumerate(self.TOP_TAB_TITLES):
                if target_tab in title:
                    self.setCurrentIndex(idx)
                    break

    # --- Worker completion & CSV export ---
    def _bump_portal_req_id(self, task_key: str, *, cancel_worker: bool = True) -> int:
        base_key = task_key.split(":", 2)[:2]
        req_scope = ":".join(base_key)
        next_id = self._portal_req_ids.get(req_scope, 0) + 1
        self._portal_req_ids[req_scope] = next_id
        if cancel_worker:
            self._worker_req_ids[req_scope] = next_id
        return next_id

    def _spawn_portal_worker(self, task_key: str, fn: Callable[[], object]) -> None:
        self._active_workers = [w for w in self._active_workers if w.isRunning()]
        next_id = self._bump_portal_req_id(task_key, cancel_worker=True)
        worker = _PortalFetchWorker(f"{task_key}#req={next_id}", fn, self)
        worker.finished_items.connect(self._on_worker_finished)
        self._active_workers.append(worker)
        worker.start()

    def _on_worker_finished(self, task_kind: str, result: object, error: str) -> None:
        self._active_workers = [w for w in self._active_workers if w.isRunning()]
        if "#req=" in task_kind:
            task_kind, req_str = task_kind.rsplit("#req=", 1)
            req_scope = ":".join(task_kind.split(":", 2)[:2])
            expected_id = self._worker_req_ids.get(req_scope, self._portal_req_ids.get(req_scope, int(req_str)))
            if int(req_str) != expected_id:
                return
        if error or result is None:
            if task_kind.startswith("part:"):
                sk = task_kind.split(":", 1)[1]
                lbl_c = getattr(self, f"lbl_part_{sk}_count", None)
                if lbl_c is not None:
                    lbl_c.setText("EIASS 조회 실패 · 네트워크 또는 사이트 응답 확인 필요")
            elif task_kind.startswith("board:"):
                board_type = task_kind.split(":", 1)[1]
                label_map = {"notice": "lbl_notice_count", "law": "lbl_law_count", "write": "lbl_guide_count"}
                label = getattr(self, label_map.get(board_type, ""), None)
                if label is not None:
                    label.setText("EIASS 게시판 조회 실패")
            elif task_kind.startswith("board_detail:"):
                board_type = task_kind.split(":", 2)[1]
                label_name = {"law": "lbl_law_detail", "write": "lbl_guide_detail", "notice": "lbl_notice_detail"}.get(board_type)
                label = getattr(self, label_name, None) if label_name else None
                if label is not None:
                    label.setText(label.text() + "\n\n[첨부 확인 상태] 상세 요청 실패 · 네트워크와 게시글 식별번호 확인 필요")
            elif task_kind.startswith("part_detail:"):
                section_key = task_kind.split(":", 2)[1]
                detail_table = getattr(self, f"table_part_{section_key}_overview", None)
                if detail_table is not None:
                    row = detail_table.rowCount()
                    detail_table.insertRow(row)
                    detail_table.setItem(row, 0, QTableWidgetItem("원문 연결상태"))
                    detail_table.setItem(row, 1, QTableWidgetItem("상세 요청 실패 · 네트워크와 게시글 식별값 확인 필요"))
            return
        if task_kind.startswith("board:") and isinstance(result, tuple) and len(result) == 2:
            board_type = task_kind.split(":", 1)[1]
            items, total = result
            self._render_board_table(board_type, items, total)
        elif task_kind.startswith("part:") and isinstance(result, tuple) and len(result) == 2:
            section_key = task_kind.split(":", 1)[1]
            items, total = result
            self._render_participation_table(section_key, items, total)
        elif task_kind == "stat:status" and isinstance(result, tuple) and len(result) == 2:
            records, summary = result
            self._render_stat_status_table(records, summary)
        elif task_kind == "stat:register" and isinstance(result, tuple) and len(result) == 2:
            records, summary = result
            self._render_stat_register_table(records, summary)
        elif task_kind.startswith("part_detail:") and isinstance(result, PublicParticipationItem):
            _, section_key, row_str = task_kind.split(":", 2)
            row = int(row_str)
            table: QTableWidget = getattr(self, f"table_part_{section_key}")
            if 0 <= row < table.rowCount():
                cell = table.item(row, 0)
                existing_item = cell.data(Qt.UserRole) if cell is not None else None
                from ...utils import normalize_space as _norm_sp
                if isinstance(existing_item, PublicParticipationItem) and (
                    _norm_sp(existing_item.project_name) == _norm_sp(result.project_name)
                    or (existing_item.eia_cd and existing_item.eia_cd == result.eia_cd)
                ):
                    for c_i in range(table.columnCount()):
                        c_cell = table.item(row, c_i)
                        if c_cell is not None:
                            c_cell.setData(Qt.UserRole, result)
                    if _selected_table_row(table) == row:
                        self._render_participation_item_detail(section_key, row, result)
        elif task_kind.startswith("board_detail:") and isinstance(result, BoardPostItem):
            _, board_type, row_str = task_kind.split(":", 2)
            row = int(row_str)
            table_map = {
                "law": (self.table_law, self.lbl_law_detail, self.table_law_attachments),
                "write": (self.table_guide, self.lbl_guide_detail, self.table_guide_attachments),
                "notice": (self.table_notice, self.lbl_notice_detail, self.table_notice_attachments),
                "qna": (self.table_qna, self.lbl_qna_detail, None),
            }
            if board_type in table_map:
                table, detail_label, att_table = table_map[board_type]
                if 0 <= row < table.rowCount():
                    cell = table.item(row, 0)
                    existing_post = cell.data(Qt.UserRole) if cell is not None else None
                    if isinstance(existing_post, BoardPostItem) and existing_post.title == result.title:
                        for c_i in range(table.columnCount()):
                            c_cell = table.item(row, c_i)
                            if c_cell is not None:
                                c_cell.setData(Qt.UserRole, result)
                        if _selected_table_row(table) == row:
                            self._render_board_post_detail(board_type, row, result, detail_label, att_table)

    def _export_table_csv(self, table: QTableWidget, default_name: str) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            "CSV 파일로 저장",
            str(Path.home() / default_name),
            "CSV Files (*.csv)",
        )
        if not path:
            return
        headers = [
            table.horizontalHeaderItem(c).text() if table.horizontalHeaderItem(c) else f"Col{c}"
            for c in range(table.columnCount())
        ]
        with open(path, "w", encoding="utf-8-sig", newline="") as fp:
            writer = csv.writer(fp)
            writer.writerow(headers)
            for r in range(table.rowCount()):
                row_vals = [
                    table.item(r, c).text() if table.item(r, c) is not None else ""
                    for c in range(table.columnCount())
                ]
                writer.writerow(row_vals)
        QMessageBox.information(self, "CSV 저장 완료", f"CSV 파일을 저장했습니다.\n{path}")
