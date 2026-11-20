# -*- coding: utf-8 -*-
from __future__ import annotations

from collections import OrderedDict
from typing import Dict

from PyQt5.QtCore import Qt
try:
    from PyQt5.QtCore import QEvent, QTimer
except ImportError:  # Lightweight UI contract stubs may omit QEvent/QTimer.
    QEvent = None
    QTimer = None
from PyQt5.QtWidgets import (
    QAbstractItemView, QComboBox, QFrame, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QPushButton, QSizePolicy, QSpinBox, QStyledItemDelegate, QStyleOptionViewItem,
    QTabBar, QTabWidget, QTableWidget, QVBoxLayout, QWidget,
)

from ...constants import TAB_NAMES
from ..theme import theme_color
from ..delegates import CenteredCheckBoxDelegate


class NaturalProjectNameDelegate(QStyledItemDelegate):
    """Render the complete project name with natural, non-elided wrapping.

    The source text is never modified with manual line breaks.  Qt wraps it at
    the current column width, so narrowing or widening the splitter naturally
    changes the line break position.  The row height is calculated from the
    complete text instead of clipping it to a fixed two-line area.
    """

    ROW_HEIGHT = 48
    HORIZONTAL_PADDING = 10
    VERTICAL_PADDING = 8
    DOCUMENT_CACHE_LIMIT = 256

    def __init__(self, parent=None):
        super().__init__(parent)
        self._document_cache = OrderedDict()

    def _document_for(self, text: str, width: int, font, color_name: str = ""):
        from PyQt5.QtGui import QColor, QTextCharFormat, QTextCursor, QTextDocument, QTextOption

        try:
            font_key = font.toString()
        except Exception:
            font_key = str(font)
        key = (text, max(1, int(width)), font_key, color_name)
        document = self._document_cache.pop(key, None)
        if document is None:
            document = QTextDocument()
            document.setUndoRedoEnabled(False)
            document.setDefaultFont(font)
            text_option = QTextOption()
            text_option.setWrapMode(QTextOption.WrapAnywhere)
            document.setDefaultTextOption(text_option)
            document.setTextWidth(float(key[1]))
            document.setPlainText(text)
            if color_name:
                text_format = QTextCharFormat()
                text_format.setFont(font)
                text_format.setForeground(QColor(color_name))
                cursor = QTextCursor(document)
                cursor.select(QTextCursor.Document)
                cursor.mergeCharFormat(text_format)
        self._document_cache[key] = document
        while len(self._document_cache) > self.DOCUMENT_CACHE_LIMIT:
            self._document_cache.popitem(last=False)
        return document

    def paint(self, painter, option, index) -> None:
        from PyQt5.QtCore import QRectF
        from PyQt5.QtGui import QColor
        from PyQt5.QtWidgets import QApplication, QStyle

        wrapped = QStyleOptionViewItem(option)
        self.initStyleOption(wrapped, index)
        wrapped.features |= QStyleOptionViewItem.WrapText
        wrapped.displayAlignment = Qt.AlignLeft | Qt.AlignVCenter
        wrapped.textElideMode = Qt.ElideNone
        text = str(index.data(Qt.DisplayRole) or "")
        # Draw the native cell background/selection first, then render the
        # project name with QTextDocument.  Native item-view styles may only
        # wrap at whitespace, which would still clip a long name containing no
        # spaces even when textElideMode is disabled.
        wrapped.text = ""
        style = option.widget.style() if option.widget is not None else QApplication.style()
        style.drawControl(QStyle.CE_ItemViewItem, wrapped, painter, option.widget)
        if not text:
            return

        text_width = max(1, option.rect.width() - self.HORIZONTAL_PADDING)
        # The production theme uses a pale-blue selected-row background. Qt's
        # highlightedText() is often white on Windows, which made long Korean
        # project names appear to disappear in the selected row.
        text_color = (
            QColor(theme_color("navy"))
            if wrapped.state & QStyle.State_Selected
            else wrapped.palette.text().color()
        )
        document = self._document_for(text, text_width, wrapped.font, text_color.name())

        text_rect = option.rect.adjusted(
            self.HORIZONTAL_PADDING // 2,
            self.VERTICAL_PADDING // 2,
            -(self.HORIZONTAL_PADDING // 2),
            -(self.VERTICAL_PADDING // 2),
        )
        document_height = document.size().height()
        top = text_rect.top() + max(0.0, (text_rect.height() - document_height) / 2.0)
        painter.save()
        painter.setClipRect(option.rect)
        painter.translate(text_rect.left(), top)
        document.drawContents(
            painter,
            QRectF(0.0, 0.0, float(text_rect.width()), document_height),
        )
        painter.restore()

    def sizeHint(self, option, index):
        base = super().sizeHint(option, index)
        text = str(index.data(Qt.DisplayRole) or "")
        if not text:
            return base
        width = option.rect.width()
        if width <= 0 and option.widget is not None:
            width = option.widget.columnWidth(index.column())
        width = max(1, width - self.HORIZONTAL_PADDING)
        document = self._document_for(text, width, option.font)
        height = max(
            self.ROW_HEIGHT,
            int(round(document.size().height())) + self.VERTICAL_PADDING,
        )
        if hasattr(base, "setHeight"):
            base.setHeight(height)
        return base


class ProjectResultTable(QTableWidget):
    """Result table that reflows project-name rows when the window is resized."""

    ROW_RESIZE_DELAY_MS = 100

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows_need_resize = False
        self._last_name_column_width = -1
        self._last_viewport_height = -1
        self._row_resize_timer = None
        if QTimer is not None:
            self._row_resize_timer = QTimer(self)
            self._row_resize_timer.setSingleShot(True)
            self._row_resize_timer.timeout.connect(self._resize_rows_to_contents)

    def schedule_row_resize(self, *, immediate: bool = False) -> None:
        if not self.rowCount():
            return
        self._rows_need_resize = True
        if immediate or self._row_resize_timer is None:
            self._resize_rows_to_contents()
        else:
            # Partial search batches and splitter drag events are coalesced into
            # one layout pass instead of recalculating every visible row each time.
            self._row_resize_timer.start(self.ROW_RESIZE_DELAY_MS)

    def _resize_rows_to_contents(self) -> None:
        if not self._rows_need_resize or not self.rowCount():
            return
        self._rows_need_resize = False
        self.resizeRowsToContents()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        width = self.columnWidth(1) if self.columnCount() > 1 else 0
        vh_h = self.viewport().height() if self.viewport() is not None and hasattr(self.viewport(), "height") else 0
        if width != self._last_name_column_width or vh_h != self._last_viewport_height:
            self._last_name_column_width = width
            self._last_viewport_height = vh_h
            self.schedule_row_resize()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self.rowCount() or not self.viewport().isVisible():
            return
        try:
            from PyQt5.QtGui import QColor, QPainter
        except ImportError:
            return
        painter = QPainter(self.viewport())
        painter.setPen(QColor(theme_color("text_soft")))
        painter.drawText(
            self.viewport().rect(),
            Qt.AlignCenter,
            "검색 조건을 설정한 뒤 ‘검색 실행’을 누르세요.\n검색 결과는 평가구분별 탭으로 정리됩니다.",
        )
        painter.end()



class SteppingResultTabBar(QTabBar):
    """Make the overflow arrows change the active result tab in one click.

    Qt's native QTabBar scroll buttons normally move the tab strip by a small
    pixel distance without changing the current tab. For the EIASS result list
    those arrows are navigation controls: one click must select the previous or
    next open result tab.
    """

    _LEFT_BUTTON = "ScrollLeftButton"
    _RIGHT_BUTTON = "ScrollRightButton"

    def __init__(self, parent=None):
        super().__init__(parent)
        self._bound_scrollers: set[int] = set()
        if QTimer is not None:
            QTimer.singleShot(0, self._bind_scroll_buttons)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._bind_scroll_buttons()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._bind_scroll_buttons()

    def _bind_scroll_buttons(self) -> None:
        try:
            buttons = self.findChildren(QWidget)
        except (AttributeError, TypeError):
            return
        for button in buttons:
            if button.objectName() not in (self._LEFT_BUTTON, self._RIGHT_BUTTON):
                continue
            marker = id(button)
            if marker in self._bound_scrollers:
                continue
            button.installEventFilter(self)
            button.setAutoRepeat(False)
            self._bound_scrollers.add(marker)

    def eventFilter(self, watched, event) -> bool:
        if QEvent is not None and watched.objectName() in (self._LEFT_BUTTON, self._RIGHT_BUTTON):
            event_type = event.type()
            if event_type == QEvent.MouseButtonPress:
                # Consume the native pixel-scroll action.
                return True
            if event_type == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
                step = -1 if watched.objectName() == self._LEFT_BUTTON else 1
                current = self.currentIndex()
                if current < 0 and self.count():
                    current = 0
                target = max(0, min(self.count() - 1, current + step))
                if 0 <= target < self.count() and target != current:
                    self.setCurrentIndex(target)
                return True
        return super().eventFilter(watched, event)


class ProjectResultsPanel(QWidget):
    """Wide result list optimized for long Korean project names."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("ProjectResultsPanel")
        self.setMinimumWidth(500)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.tab_tables: Dict[str, QTableWidget] = {}
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        # The panel owns one continuous structural shell.  Inner command and
        # pager surfaces are separators, not competing outer cards.
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)

        header_frame = QWidget(self)
        header_frame.setObjectName("ResultsHeaderFrame")
        header_layout = QVBoxLayout(header_frame)
        header_layout.setContentsMargins(2, 2, 2, 3)
        header_layout.setSpacing(3)

        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        self.title_label = QLabel("<b>검색 결과</b>")
        self.title_label.setObjectName("PanelTitle")
        self.status_label = QLabel("총 <b>0</b>건 · 검색 대기")
        self.status_label.setObjectName("ResultsStatusProxy")
        self.status_label.setMinimumWidth(0)
        self.status_label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.status_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        title_row.addWidget(self.title_label)
        # Search progress is displayed in the left search summary.  Keep this
        # proxy for controller/test compatibility, but do not spend header
        # height on a volatile sentence in the central work surface.
        self.status_label.hide()
        title_row.addStretch(1)
        header_layout.addLayout(title_row)
        # The central surface should begin with the actual result tabs.  The
        # result count/progress is owned by the left status board, so the
        # duplicate central heading only consumed vertical space and competed
        # with the table's first useful row.
        header_frame.hide()

        self.tabs = QTabWidget()
        self.tabs.setObjectName("ResultTabs")
        self.tabs.setTabBar(SteppingResultTabBar(self.tabs))
        self.tabs.setTabsClosable(True)
        self.tabs.setUsesScrollButtons(True)
        self.tabs.setMovable(False)
        self.tabs.setElideMode(Qt.ElideNone)
        self.tabs.tabBar().setExpanding(False)
        self.tabs.tabBar().setMinimumHeight(36)
        self.tabs.tabBar().setDrawBase(False)
        for tab_name in TAB_NAMES:
            self.tab_tables[tab_name] = self._create_result_table(tab_name)
        self.empty_state = QLabel(
            "검색 조건을 설정한 뒤 검색을 실행하세요.\n"
            "결과는 평가구분별 탭으로 정리되고, 선택한 사업의 원문은 우측에서 바로 확인할 수 있습니다."
        )
        self.empty_state.setObjectName("ResultsEmptyState")
        self.empty_state.setAlignment(Qt.AlignCenter)
        self.empty_state.setWordWrap(True)
        self.show_empty_state()
        layout.addWidget(self.tabs, stretch=1)

        pager_frame = QFrame(self)
        pager_frame.setObjectName("ResultsPagerFrame")
        pager = QHBoxLayout(pager_frame)
        pager.setContentsMargins(4, 3, 4, 3)
        pager.setSpacing(4)
        self.lbl_result_page = QLabel("1 / 1 페이지")
        self.lbl_result_page.setObjectName("ResultsPageSummary")
        self.btn_result_prev = QPushButton("◀")
        self.btn_result_prev.setFixedWidth(30)
        self.btn_result_prev.setMinimumHeight(24)
        self.btn_result_prev.setToolTip("이전 목록")
        self.spin_result_page = QSpinBox()
        self.spin_result_page.setRange(1, 1)
        self.spin_result_page.setFixedWidth(58)
        self.btn_result_next = QPushButton("▶")
        self.btn_result_next.setFixedWidth(30)
        self.btn_result_next.setMinimumHeight(24)
        self.btn_result_next.setToolTip("다음 목록")
        self.combo_result_page_size = QComboBox()
        self.combo_result_page_size.setObjectName("ResultPageSizeCombo")
        self.combo_result_page_size.addItems(["10개", "20개", "30개", "40개", "50개"])
        self.combo_result_page_size.setCurrentIndex(4)
        self.combo_result_page_size.setFixedWidth(72)
        self.combo_result_page_size.setToolTip("한 페이지에 표시할 사업 개수 (10개 / 20개 / 30개 / 40개 / 50개)")
        pager.addWidget(self.lbl_result_page)
        pager.addStretch(1)
        pager.addWidget(QLabel("표시개수"))
        pager.addWidget(self.combo_result_page_size)
        pager.addWidget(self.btn_result_prev)
        pager.addWidget(QLabel("페이지"))
        pager.addWidget(self.spin_result_page)
        pager.addWidget(self.btn_result_next)
        layout.addWidget(pager_frame)

        batch_group = QGroupBox()
        batch_group.setObjectName("ResultsBatchDownloadGroup")
        batch_layout = QVBoxLayout(batch_group)
        batch_layout.setContentsMargins(6, 5, 6, 5)
        batch_layout.setSpacing(4)

        batch_title = QLabel("다중 사업 원문 다운로드")
        batch_title.setObjectName("BatchDownloadTitle")
        batch_title.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        batch_layout.addWidget(batch_title)

        keyword_row = QHBoxLayout()
        keyword_row.setContentsMargins(0, 0, 0, 0)
        keyword_row.setSpacing(5)
        keyword_label = QLabel("파일명 키워드")
        keyword_label.setObjectName("BatchKeywordLabel")
        keyword_label.setMinimumWidth(78)
        keyword_label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.input_batch_keywords = QLineEdit()
        self.input_batch_keywords.setPlaceholderText("파일명 포함 단어 입력: 대기질, 수질, 소음")
        self.input_batch_keywords.setMinimumWidth(120)
        self.input_batch_keywords.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        keyword_row.addWidget(keyword_label)
        keyword_row.addWidget(self.input_batch_keywords, stretch=1)
        batch_layout.addLayout(keyword_row)

        action_row = QHBoxLayout()
        action_row.setContentsMargins(0, 0, 0, 0)
        action_row.setSpacing(5)
        self.btn_batch_download = QPushButton("파일명 일치 원문 다운로드")
        self.btn_review_package = QPushButton("검토자료 패키지")
        self.btn_batch_download.setObjectName("DlAllBtn")
        self.btn_review_package.setObjectName("ResultsOptionBtn")
        self.btn_batch_download.setToolTip(
            "체크한 사업의 원문 파일명을 검사한 뒤 사업별로 다운로드할 문서를 선택합니다."
        )
        self.btn_review_package.setToolTip("체크한 사업의 원문을 단계별 표준 폴더로 직접 다운로드합니다.")
        # Restore the released command widths.  The compact adjustment made
        # these labels collide with the filename field at the bottom of the
        # result surface.
        self.btn_batch_download.setMinimumWidth(158)
        self.btn_batch_download.setMinimumHeight(28)
        self.btn_review_package.setMinimumWidth(116)
        self.btn_review_package.setMinimumHeight(28)
        for button in (self.btn_batch_download, self.btn_review_package):
            button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        action_row.addWidget(self.btn_batch_download, stretch=1)
        action_row.addWidget(self.btn_review_package, stretch=1)
        batch_layout.addLayout(action_row)
        layout.addWidget(batch_group)

    def show_empty_state(self) -> None:
        """Present a useful first screen when no result-type tab is open."""
        index = self.tabs.indexOf(self.empty_state)
        if index is None or index < 0:
            self.tabs.addTab(self.empty_state, "검색 안내")
        self.tabs.setTabsClosable(False)
        self.tabs.setCurrentWidget(self.empty_state)

    def prepare_result_tabs(self) -> None:
        """Remove the first-screen placeholder before result tabs are added."""
        index = self.tabs.indexOf(self.empty_state)
        if index is not None and index >= 0:
            self.tabs.removeTab(index)
        self.tabs.setTabsClosable(True)

    def _create_result_table(self, tab_name: str) -> QTableWidget:
        table = ProjectResultTable()
        table.setObjectName("ResultTable")
        table.setColumnCount(5)
        date_header = "조사년도" if "사후" in tab_name else "접수일자"
        table.setHorizontalHeaderLabels(['선택', '사업명', '협의기관', date_header, '진행상태'])
        header = table.horizontalHeader()
        header.setMinimumSectionSize(38)
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        for column in (2, 3, 4):
            header.setSectionResizeMode(column, QHeaderView.Fixed)

        # Fixed fields are deliberately lean so the only wrapping column —
        # the project name — receives enough width at the released default
        # window.  At the minimum window Qt exposes horizontal scrolling
        # rather than collapsing any business-critical column to zero.
        table.setColumnWidth(0, 44)
        table.setColumnWidth(2, 124)
        table.setColumnWidth(3, 96 if "사후" not in tab_name else 88)
        table.setColumnWidth(4, 110)
        table.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll_mode = getattr(QAbstractItemView, "ScrollPerPixel", None)
        if scroll_mode is not None:
            table.setVerticalScrollMode(scroll_mode)
            table.setHorizontalScrollMode(scroll_mode)
        table.setWordWrap(True)
        table.setTextElideMode(Qt.ElideRight)
        table.setItemDelegateForColumn(0, CenteredCheckBoxDelegate(table))
        table.setItemDelegateForColumn(1, NaturalProjectNameDelegate(table))
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(NaturalProjectNameDelegate.ROW_HEIGHT)
        table.setAlternatingRowColors(True)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setToolTip("사업명 열은 창 너비에 맞춰 자동으로 확장됩니다. 사업명은 말줄임 없이 열 너비에 맞춰 줄바꿈되고, 필요한 만큼 행 높이가 자동으로 늘어납니다.")
        return table
