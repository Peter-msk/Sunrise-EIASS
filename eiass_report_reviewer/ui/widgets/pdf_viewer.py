# -*- coding: utf-8 -*-
from __future__ import annotations

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QPixmap
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

# GUI-contract stubs used by the existing offline test suite do not implement
# QStackedWidget. Real PyQt5 always does; the fallback is only for those stubs.
try:
    from PyQt5.QtWidgets import QStackedWidget
except ImportError:  # pragma: no cover - offline Qt contract shim
    QStackedWidget = QWidget

from ...pdf_scroll_policy import classify_pdf_wheel_action
from ...resources import official_icon_path
from .document_filter_bar import DocumentFilterBar


class PdfPageScrollArea(QScrollArea):
    """PDF reader wheel behavior compatible with common desktop viewers.

    * Ctrl+wheel changes zoom.
    * When the rendered page is larger than the viewport, normal wheel input
      scrolls inside the current page first.
    * Only another wheel movement at the top/bottom boundary requests the
      previous/next page or fixed spread.
    * Page-fit content has no meaningful inner scroll range, so wheel input
      changes pages immediately.
    """

    page_wheel = pyqtSignal(int)
    zoom_wheel = pyqtSignal(int)

    WHEEL_STEP = 120
    SCROLL_RANGE_EPSILON = 4

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._page_wheel_accumulator = 0
        self._zoom_wheel_accumulator = 0

    def _take_steps(self, attribute: str, delta: int) -> int:
        accumulated = int(getattr(self, attribute, 0)) + int(delta)
        if abs(accumulated) < self.WHEEL_STEP:
            setattr(self, attribute, accumulated)
            return 0
        steps = int(accumulated / self.WHEEL_STEP)
        setattr(self, attribute, accumulated - steps * self.WHEEL_STEP)
        return steps

    def reset_wheel_accumulators(self) -> None:
        self._page_wheel_accumulator = 0
        self._zoom_wheel_accumulator = 0

    @classmethod
    def classify_wheel_action(
        cls,
        delta: int,
        modifiers,
        minimum: int,
        maximum: int,
        value: int,
    ) -> str:
        return classify_pdf_wheel_action(
            delta,
            ctrl_pressed=bool(modifiers & Qt.ControlModifier),
            shift_pressed=bool(modifiers & Qt.ShiftModifier),
            minimum=minimum,
            maximum=maximum,
            value=value,
            epsilon=cls.SCROLL_RANGE_EPSILON,
        )

    def wheelEvent(self, event) -> None:  # noqa: N802 - Qt API naming
        delta = int(event.angleDelta().y())
        if delta == 0:
            super().wheelEvent(event)
            return

        modifiers = event.modifiers()
        vertical = self.verticalScrollBar()
        action = self.classify_wheel_action(
            delta,
            modifiers,
            vertical.minimum(),
            vertical.maximum(),
            vertical.value(),
        )
        if action == "zoom":
            steps = self._take_steps("_zoom_wheel_accumulator", delta)
            if steps:
                self.zoom_wheel.emit(steps)
            event.accept()
            return
        if action in {"native", "scroll"}:
            # Let Qt move the enlarged page naturally. The page changes only on
            # a later wheel event after the scrollbar has actually reached an edge.
            self._page_wheel_accumulator = 0
            super().wheelEvent(event)
            return

        steps = self._take_steps("_page_wheel_accumulator", delta)
        if steps:
            self.page_wheel.emit(steps)
        event.accept()


class PdfViewerWidget(QGroupBox):
    """Left controls/document list and right PDF preview page."""

    # The reader is a document-first window.  A compact, fixed control rail
    # keeps every action visible while returning useful width to the PDF page.
    # Historical release markers: SIDEBAR_WIDTH = 360 and SIDEBAR_WIDTH = 344;
    # the current rail is narrower after the control-height pass.
    SIDEBAR_WIDTH = 326

    def __init__(self, parent: QWidget | None = None):
        super().__init__("원문 PDF 뷰어", parent)
        self.setObjectName("PdfViewer")
        self.setMinimumWidth(860)
        self._build_ui()

    @staticmethod
    def _button(text: str, minimum_width: int = 74) -> QPushButton:
        button = QPushButton(text)
        button.setObjectName("PdfControlButton")
        # Keep the control rail compact while leaving enough vertical room for
        # Korean glyphs and the bold selected state.
        button.setMinimumHeight(24)
        button.setMinimumWidth(minimum_width)
        button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        return button

    @staticmethod
    def _row() -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        return row

    def _build_ui(self) -> None:
        layout = QHBoxLayout(self)
        layout.setContentsMargins(7, 8, 7, 7)
        layout.setSpacing(8)

        sidebar = QFrame()
        sidebar.setObjectName("PdfSidebar")
        sidebar.setFixedWidth(self.SIDEBAR_WIDTH)
        sidebar.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
        sidebar_layout = QVBoxLayout(sidebar)
        sidebar_layout.setContentsMargins(0, 0, 0, 0)
        sidebar_layout.setSpacing(5)

        document_group = QGroupBox("원문 목록")
        document_group.setObjectName("PdfDocumentListGroup")
        document_layout = QVBoxLayout(document_group)
        document_layout.setContentsMargins(7, 9, 7, 7)
        document_layout.setSpacing(4)

        self.lbl_current_doc = QLabel("현재 사업의 다른 원문도 바로 선택할 수 있습니다.")
        self.lbl_current_doc.setWordWrap(True)
        self.lbl_current_doc.setObjectName("PdfCurrentDocument")
        document_layout.addWidget(self.lbl_current_doc)

        self.filter_bar = DocumentFilterBar(document_group)
        self.filter_bar.setToolTip("초안·본안·보완 등 원문 분류 탭으로 목록을 좁힙니다.")
        self.filter_bar.setMinimumHeight(36)
        document_layout.addWidget(self.filter_bar, 0, Qt.AlignTop)

        self.doc_list_table = QTableWidget()
        self.doc_list_table.setObjectName("PdfDocumentTable")
        self.doc_list_table.setColumnCount(2)
        self.doc_list_table.setHorizontalHeaderLabels(["분류", "문서명"])
        document_header = self.doc_list_table.horizontalHeader()
        document_header.setSectionResizeMode(0, QHeaderView.Fixed)
        document_header.setSectionResizeMode(1, QHeaderView.Stretch)
        self.doc_list_table.setColumnWidth(0, 88)
        self.doc_list_table.setAlternatingRowColors(True)
        self.doc_list_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.doc_list_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.doc_list_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.doc_list_table.setWordWrap(False)
        self.doc_list_table.setTextElideMode(Qt.ElideRight)
        self.doc_list_table.verticalHeader().setVisible(False)
        self.doc_list_table.verticalHeader().setDefaultSectionSize(28)
        self.doc_list_table.setToolTip("행을 선택하면 해당 원문 PDF로 즉시 전환합니다.")
        document_layout.addWidget(self.doc_list_table, stretch=1)
        sidebar_layout.addWidget(document_group, stretch=1)

        control_group = QGroupBox("보기 제어")
        control_group.setObjectName("PdfControlGroup")
        control_layout = QVBoxLayout(control_group)
        control_layout.setContentsMargins(7, 9, 7, 7)
        control_layout.setSpacing(4)

        page_row = self._row()
        page_row.addWidget(QLabel("페이지"))
        self.btn_prev_page = self._button("이전", 50)
        self.btn_prev_page.setEnabled(False)
        self.spin_pdf_page = QSpinBox()
        self.spin_pdf_page.setRange(1, 1)
        self.spin_pdf_page.setEnabled(False)
        self.spin_pdf_page.setFixedWidth(52)
        self.lbl_page_info = QLabel("/ 0")
        self.lbl_page_info.setAlignment(Qt.AlignCenter)
        self.lbl_page_info.setMinimumWidth(32)
        self.btn_next_page = self._button("다음", 50)
        self.btn_next_page.setEnabled(False)
        for widget in (
            self.btn_prev_page,
            self.spin_pdf_page,
            self.lbl_page_info,
            self.btn_next_page,
        ):
            page_row.addWidget(widget)
        control_layout.addLayout(page_row)

        mode_row = self._row()
        mode_row.addWidget(QLabel("모아보기"))
        self.combo_spread_mode = QComboBox()
        self.combo_spread_mode.addItem("한쪽 보기", 1)
        self.combo_spread_mode.addItem("두쪽 모아보기", 2)
        self.combo_spread_mode.setToolTip(
            "두쪽 모아보기는 1·2쪽, 3·4쪽, 5·6쪽 순서로 이동합니다."
        )
        mode_row.addWidget(self.combo_spread_mode, stretch=1)
        self.btn_fit_page = self._button("페이지 맞춤", 82)
        # Previous release marker: self.btn_fit_page = self._button("페이지 맞춤", 94)
        mode_row.addWidget(self.btn_fit_page)
        control_layout.addLayout(mode_row)

        zoom_row = self._row()
        self.btn_zoom_out = self._button("축소")
        self.lbl_zoom = QLabel("페이지 맞춤")
        self.lbl_zoom.setAlignment(Qt.AlignCenter)
        self.lbl_zoom.setMinimumWidth(68)
        self.lbl_zoom.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.btn_zoom_in = self._button("확대")
        zoom_row.addWidget(self.btn_zoom_out)
        zoom_row.addWidget(self.lbl_zoom, stretch=1)
        zoom_row.addWidget(self.btn_zoom_in)
        control_layout.addLayout(zoom_row)

        fit_row = self._row()
        self.btn_fit_width = self._button("폭 맞춤")
        self.btn_rotate = self._button("90도 회전", 82)
        # Previous release marker: self.btn_rotate = self._button("90도 회전", 94)
        fit_row.addWidget(self.btn_fit_width)
        fit_row.addWidget(self.btn_rotate)
        control_layout.addLayout(fit_row)

        wheel_hint = QLabel("마우스 휠: 페이지 내부 스크롤 후 이전·다음  |  Ctrl+휠: 확대·축소")
        wheel_hint.setObjectName("PdfWheelHint")
        wheel_hint.setWordWrap(True)
        control_layout.addWidget(wheel_hint)

        search_group = QGroupBox("본문 검색")
        search_group.setObjectName("PdfSearchGroup")
        search_layout = QVBoxLayout(search_group)
        search_layout.setContentsMargins(7, 10, 7, 7)
        search_layout.setSpacing(4)

        search_input_row = self._row()
        self.pdf_search_input = QLineEdit()
        self.pdf_search_input.setPlaceholderText("현재 PDF 전체에서 검색할 단어 입력")
        self.pdf_search_input.setClearButtonEnabled(True)
        self.btn_pdf_search = self._button("검색")
        search_input_row.addWidget(self.pdf_search_input, stretch=1)
        search_input_row.addWidget(self.btn_pdf_search)
        search_layout.addLayout(search_input_row)

        search_result_row = self._row()
        self.btn_pdf_search_prev = self._button("이전 결과", 72)
        self.btn_pdf_search_prev.setEnabled(False)
        self.lbl_pdf_search = QLabel("검색 결과 없음")
        self.lbl_pdf_search.setAlignment(Qt.AlignCenter)
        self.lbl_pdf_search.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.lbl_pdf_search.setToolTip("PDF 본문검색 결과")
        self.btn_pdf_search_next = self._button("다음 결과", 72)
        self.btn_pdf_search_next.setEnabled(False)
        search_result_row.addWidget(self.btn_pdf_search_prev)
        search_result_row.addWidget(self.lbl_pdf_search, stretch=1)
        search_result_row.addWidget(self.btn_pdf_search_next)
        search_layout.addLayout(search_result_row)

        control_layout.addWidget(search_group)
        sidebar_layout.addWidget(control_group)

        preview_frame = QFrame()
        preview_frame.setObjectName("PdfPreviewPane")
        preview_layout = QVBoxLayout(preview_frame)
        preview_layout.setContentsMargins(0, 0, 0, 0)
        preview_layout.setSpacing(6)

        self.lbl_preview_title = QLabel("미리보기 페이지")
        self.lbl_preview_title.setObjectName("PdfPreviewTitle")
        preview_layout.addWidget(self.lbl_preview_title)

        self.pdf_scroll = PdfPageScrollArea()
        self.pdf_scroll.setObjectName("PdfScrollArea")
        self.pdf_scroll.setWidgetResizable(True)
        self.pdf_scroll.setAlignment(Qt.AlignCenter)
        self.pdf_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.pdf_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)

        self.pdf_container = QWidget()
        self.pdf_container.setObjectName("PdfContainer")
        self.pdf_container.setMinimumSize(0, 0)
        pdf_container_layout = QVBoxLayout(self.pdf_container)
        pdf_container_layout.setContentsMargins(8, 8, 8, 8)
        pdf_container_layout.setAlignment(Qt.AlignCenter)

        self.pdf_logo_label = QLabel()
        self.pdf_logo_label.setAlignment(Qt.AlignCenter)
        icon_path = official_icon_path()
        if icon_path.is_file():
            logo = QPixmap(str(icon_path))
            self.pdf_logo_label.setPixmap(
                logo.scaled(
                    96,
                    96,
                    getattr(Qt, "KeepAspectRatio", 1),
                    getattr(Qt, "SmoothTransformation", 0),
                )
            )
        self.pdf_content = QLabel()
        self.pdf_content.setObjectName("PdfContent")
        self.pdf_content.setAlignment(Qt.AlignCenter)
        self.pdf_content.setMinimumSize(0, 0)
        pdf_container_layout.addWidget(self.pdf_logo_label)
        pdf_container_layout.addWidget(self.pdf_content)
        self.pdf_scroll.setWidget(self.pdf_container)
        self.preview_stack = QStackedWidget(preview_frame)
        self.preview_stack.addWidget(self.pdf_scroll)
        preview_layout.addWidget(self.preview_stack, stretch=1)
        self.official_browser = None
        layout.addWidget(sidebar)
        layout.addWidget(preview_frame, stretch=1)

    def show_embedded_browser(self, route) -> bool:
        """Display official StreamDocs in the SAME document pane/sidebar."""
        if self.official_browser is None:
            try:
                from .official_web_panel import OfficialBrowserPanel
                self.official_browser = OfficialBrowserPanel(self.preview_stack)
                self.preview_stack.addWidget(self.official_browser)
            except (ImportError, RuntimeError) as exc:
                self.lbl_preview_title.setText(f"공식 웹 뷰어를 실행할 수 없습니다: {exc}")
                return False
        self.preview_stack.setCurrentWidget(self.official_browser)
        self.official_browser.open_route(route)
        self.lbl_preview_title.setText(f"EIASS 공식 원문 열람 · {route.filename}")
        return True

    def show_native_pdf(self) -> None:
        self.preview_stack.setCurrentWidget(self.pdf_scroll)
