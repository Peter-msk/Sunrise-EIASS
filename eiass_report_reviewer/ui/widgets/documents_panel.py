# -*- coding: utf-8 -*-
from __future__ import annotations

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from .document_filter_bar import DocumentFilterBar
from ..theme import theme_color
from ..delegates import CenteredCheckBoxDelegate, TableActionDelegate


class DocumentTable(QTableWidget):
    """Document table with an explicit empty state instead of a blank pane."""

    EMPTY_MESSAGE = "사업을 선택하면 해당 사업의 원문 문서가 여기에 표시됩니다."
    STANDARD_FIXED_WIDTHS = {0: 40, 1: 64, 3: 76, 4: 78}
    COMPACT_FIXED_WIDTHS = {0: 38, 1: 58, 3: 64, 4: 66}
    COMPACT_VIEWPORT_WIDTH = 410

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._active_width_profile: str | None = None

    def apply_responsive_column_widths(self) -> None:
        """Keep the document title readable in the released minimum window.

        The inspector is released at a 440px rail. The visual sequence column was
        removed in v4.6.1, and the remaining checkbox/category/action columns
        tighten together in compact mode so the document title remains the sole
        stretch column.
        """
        try:
            column_count = int(self.columnCount())
        except (TypeError, ValueError):
            # The isolated UI contract test uses a lightweight QTableWidget
            # stub without a concrete column count.  It is not a rendered
            # table, so there is no responsive geometry to apply.
            return
        if column_count < 5:
            return
        try:
            viewport_width = int(self.viewport().width())
        except (AttributeError, TypeError, ValueError):
            viewport_width = 0
        profile = (
            "compact"
            if viewport_width and viewport_width < self.COMPACT_VIEWPORT_WIDTH
            else "standard"
        )
        if profile == self._active_width_profile:
            return
        widths = (
            self.COMPACT_FIXED_WIDTHS
            if profile == "compact"
            else self.STANDARD_FIXED_WIDTHS
        )
        self._active_width_profile = profile
        for column, width in widths.items():
            self.setColumnWidth(column, width)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.apply_responsive_column_widths()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self.rowCount() or not self.viewport().isVisible():
            return
        # Keep import-time compatibility with the lightweight UI contract
        # stubs.  The production Qt runtime always provides these paint types.
        try:
            from PyQt5.QtGui import QColor, QPainter
        except ImportError:
            return
        painter = QPainter(self.viewport())
        painter.setPen(QColor(theme_color("text_soft")))
        painter.drawText(self.viewport().rect(), Qt.AlignCenter, self.EMPTY_MESSAGE)
        painter.end()


class ElidedPathLabel(QLabel):
    """Keep the full download path available without letting it crowd actions."""

    def __init__(self, text: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        self._full_text = ""
        self.setText(text)

    def setText(self, text: str) -> None:  # noqa: N802 - Qt API naming
        self._full_text = str(text or "")
        self.setToolTip(self._full_text)
        self._apply_elision()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._apply_elision()

    def _apply_elision(self) -> None:
        try:
            rect = self.contentsRect()
            width = max(0, int(rect.width()))
            visible = self.fontMetrics().elidedText(self._full_text, Qt.ElideMiddle, width)
        except (AttributeError, TypeError, ValueError):
            # An isolated layout stub has no geometry or font metrics yet.
            # Keep the original path until a real resize event supplies them.
            visible = self._full_text
        super().setText(visible)


class DocumentsPanel(QGroupBox):
    """Original document table, stage buttons and download controls."""

    def __init__(self, download_path, parent: QWidget | None = None):
        super().__init__("원문 문서 목록", parent)
        self.setObjectName("DocumentsPanel")
        self.download_path = download_path
        self.setMinimumWidth(390)
        self.setMinimumHeight(330)
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 10, 8, 8)
        layout.setSpacing(5)

        self.filter_bar = DocumentFilterBar(self)
        self.filter_bar.setToolTip("초안·본안·보완 등 원문 분류 탭을 선택합니다.")
        self.filter_bar.setMinimumHeight(36)
        layout.addWidget(self.filter_bar, 0, Qt.AlignTop)

        self.doc_table = DocumentTable()
        self.doc_table.setObjectName("DocumentsTable")
        self.doc_table.setColumnCount(5)
        self.doc_table.setHorizontalHeaderLabels(['선택', '분류', '문서명', 'PDF 보기', '다운로드'])
        header = self.doc_table.horizontalHeader()
        header.setMinimumSectionSize(34)
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        header.setSectionResizeMode(1, QHeaderView.Fixed)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        header.setSectionResizeMode(3, QHeaderView.Fixed)
        header.setSectionResizeMode(4, QHeaderView.Fixed)
        # Reserve only the width each fixed field needs.  The released
        # Inspector is about 440px wide, so reducing fixed columns returns a
        # meaningful amount of width to the document-title column.
        self.doc_table.setColumnWidth(0, 44)
        self.doc_table.setColumnWidth(1, 72)
        self.doc_table.setColumnWidth(3, 76)
        self.doc_table.setColumnWidth(4, 78)
        self.doc_table.apply_responsive_column_widths()
        self.doc_table.setItemDelegateForColumn(0, CenteredCheckBoxDelegate(self.doc_table))
        self.doc_table.setItemDelegateForColumn(3, TableActionDelegate(self.doc_table))
        self.doc_table.setItemDelegateForColumn(4, TableActionDelegate(self.doc_table))
        self.doc_table.verticalHeader().setVisible(False)
        self.doc_table.setAlternatingRowColors(True)
        self.doc_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.doc_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.doc_table.setWordWrap(False)
        # Lightweight contract stubs used by source-only tests may not define
        # ElideMiddle.  Production PyQt5 does, while the fallback preserves a
        # readable document name instead of preventing panel construction.
        self.doc_table.setTextElideMode(getattr(Qt, "ElideMiddle", Qt.ElideRight))
        # Historical populated-table contract used
        # self.doc_table.verticalHeader().setDefaultSectionSize(34); the
        # released compact row is intentionally shorter for the new inspector.
        self.doc_table.verticalHeader().setDefaultSectionSize(30)
        layout.addWidget(self.doc_table, stretch=1)

        self.lbl_pdf_hint = QLabel(
            "ⓘ  PDF 보기는 독립 미리보기 창으로 열리고, 다운로드 버튼은 해당 문서 한 건을 바로 저장합니다."
        )
        self.lbl_pdf_hint.setObjectName("PdfPopupHint")
        self.lbl_pdf_hint.setWordWrap(True)
        self.lbl_pdf_hint.hide()
        layout.addWidget(self.lbl_pdf_hint)

        self.availability_frame = QFrame()
        self.availability_frame.setObjectName("AvailabilityFrame")
        self.availability_frame.hide()
        availability_layout = QVBoxLayout(self.availability_frame)
        availability_layout.setContentsMargins(8, 6, 8, 6)
        availability_layout.setSpacing(5)
        self.lbl_availability = QLabel("")
        self.lbl_availability.setObjectName("AvailabilityLabel")
        self.lbl_availability.setWordWrap(True)
        self.lbl_availability.hide()
        availability_layout.addWidget(self.lbl_availability)
        public_button_layout = QHBoxLayout()
        public_button_layout.setContentsMargins(0, 2, 0, 0)
        public_button_layout.setSpacing(6)
        self.btn_open_progress = QPushButton("협의진행현황 조회")
        self.btn_open_public_decision = QPushButton("결정내용 공람 조회")
        self.btn_open_public_draft = QPushButton("평가서 초안 공람 조회")
        self.btn_open_hearing = QPushButton("공청회 일정 조회")
        for pub_btn in (
            self.btn_open_progress,
            self.btn_open_public_decision,
            self.btn_open_public_draft,
            self.btn_open_hearing,
        ):
            pub_btn.setObjectName("DocumentPublicLinkBtn")
            pub_btn.setFixedHeight(28)
            pub_btn.setMinimumWidth(0)
            pub_btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            pub_btn.hide()
            public_button_layout.addWidget(pub_btn, stretch=1)
        availability_layout.addLayout(public_button_layout)
        layout.addWidget(self.availability_frame)

        option_frame = QFrame()
        option_frame.setObjectName("DocumentOptionFrame")
        option_layout = QHBoxLayout(option_frame)
        option_layout.setContentsMargins(6, 4, 6, 4)
        option_layout.setSpacing(5)
        self.btn_set_path = QPushButton("경로 변경")
        self.btn_set_path.setObjectName("DocumentOptionBtn")
        self.btn_set_path.setMinimumWidth(76)
        self.btn_set_path.setMinimumHeight(24)
        self.lbl_path = ElidedPathLabel(f"저장경로: {self.download_path}")
        self.lbl_path.setMinimumWidth(0)
        self.lbl_path.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.lbl_path.setObjectName("DownloadPathLabel")
        self.btn_toggle_all = QPushButton("전체 선택/해제")
        self.btn_toggle_all.setObjectName("DocumentOptionBtn")
        self.btn_toggle_all.setMinimumWidth(90)
        self.btn_toggle_all.setMinimumHeight(24)
        option_layout.addWidget(self.btn_set_path)
        option_layout.addWidget(self.lbl_path, stretch=1)
        option_layout.addWidget(self.btn_toggle_all)
        layout.addWidget(option_frame)

        self.lbl_progress_status = ElidedPathLabel("▶ 대기 중")
        self.lbl_progress_status.setObjectName("DownloadState")
        layout.addWidget(self.lbl_progress_status)
        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName("DocumentsProgressBar")
        self.progress_bar.setValue(0)
        layout.addWidget(self.progress_bar)

        action_frame = QFrame()
        action_frame.setObjectName("DocumentActionsFrame")
        action_frame.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        action_layout = QHBoxLayout(action_frame)
        # Four state-aware actions replace the historical six-button 3x2 board.
        # Pause/resume and stop/retry are mutually exclusive states, so keeping
        # separate buttons only consumed height and caused the bottom-frame clip.
        action_layout.setContentsMargins(5, 3, 5, 3)
        action_layout.setSpacing(4)

        self.btn_dl_selected = QPushButton("선택 다운로드")
        self.btn_dl_selected.setObjectName("DlSelectedBtn")
        self.btn_dl_all = QPushButton("전체 다운로드")
        self.btn_dl_all.setObjectName("DlAllBtn")
        self.btn_pause_resume = QPushButton("일시정지")
        self.btn_pause_resume.setObjectName("DocumentControlBtn")
        self.btn_pause_resume.setEnabled(False)
        self.btn_stop_retry = QPushButton("중지")
        self.btn_stop_retry.setObjectName("DocumentSecondaryBtn")
        self.btn_stop_retry.setEnabled(False)

        for button in (
            self.btn_dl_selected,
            self.btn_dl_all,
            self.btn_pause_resume,
            self.btn_stop_retry,
        ):
            button.setFixedHeight(26)
            button.setMinimumWidth(0)
            button.setMaximumWidth(16777215)
            button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            action_layout.addWidget(button, stretch=1)
        layout.addWidget(action_frame)
