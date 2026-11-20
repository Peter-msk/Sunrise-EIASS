# -*- coding: utf-8 -*-
from __future__ import annotations

from typing import Iterable

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QSizePolicy, QTabBar, QWidget

from ...constants import DOC_FILTER_ALL


class NaturalDocumentTabBar(QTabBar):
    """Single-row document-stage tabs with natural text width and scroll arrows."""

    # Historical release marker: TAB_HEIGHT = 44.  The current 36px strip
    # leaves room for labels while avoiding oversized control rows.
    TAB_HEIGHT = 36

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("DocumentStageTabs")
        self.setShape(QTabBar.RoundedNorth)
        self.setExpanding(False)
        self.setMovable(False)
        self.setDrawBase(True)
        self.setUsesScrollButtons(True)
        self.setElideMode(Qt.ElideNone)
        self.setFocusPolicy(Qt.NoFocus)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFixedHeight(self.TAB_HEIGHT)

    def tabSizeHint(self, index: int):  # noqa: N802 - Qt API naming
        base = super().tabSizeHint(index)
        text = self.tabText(index)
        metrics = self.fontMetrics()
        if hasattr(metrics, "horizontalAdvance"):
            text_width = metrics.horizontalAdvance(text)
        else:  # pragma: no cover - legacy Qt fallback
            text_width = metrics.width(text)
        # Keep every label fully inside its own tab. Overflow is handled by
        # QTabBar's native left/right scroll buttons, never by text elision.
        # Keep a generous readable label envelope; the native scroller below
        # handles overflow without changing the tab row height.
        width = max(74, text_width + 30)
        base.setWidth(width)
        base.setHeight(max(base.height(), self.TAB_HEIGHT))
        return base


class DocumentFilterBar(QFrame):
    """Reusable document-stage tab strip for the main list and PDF viewer.

    The previous scroll-area/button implementation could collapse its viewport
    when the horizontal scrollbar appeared. This QTabBar implementation keeps
    the tabs visible in one fixed row, gives each label its natural width, and
    uses native scroll arrows when a project has many consultation stages.
    """

    filter_changed = pyqtSignal(str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("DocumentFilterBar")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFixedHeight(NaturalDocumentTabBar.TAB_HEIGHT)
        self._values: list[str] = []

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.tabs = NaturalDocumentTabBar(self)
        self.tabs.currentChanged.connect(self._on_current_changed)
        layout.addWidget(self.tabs)

        self.set_options([])

    @staticmethod
    def _normalize_categories(categories: Iterable[str]) -> list[str]:
        normalized: list[str] = []
        seen: set[str] = set()
        for raw in categories:
            value = str(raw or "").strip()
            if not value or value == DOC_FILTER_ALL or value in seen:
                continue
            seen.add(value)
            normalized.append(value)
        return normalized

    def set_options(self, categories: Iterable[str], selected: str = DOC_FILTER_ALL) -> None:
        normalized = self._normalize_categories(categories)
        values = [DOC_FILTER_ALL, *normalized]
        desired = selected if selected in values else DOC_FILTER_ALL

        # Detail refreshes can arrive repeatedly for the same project. Keep
        # the tab widgets intact when the category contract did not change;
        # changing only the selected filter must not trigger remove/add/layout
        # work for every tab.
        if values == self._values:
            self.select_filter(desired, emit=False)
            return

        self._values = values

        self.tabs.blockSignals(True)
        try:
            while self.tabs.count():
                self.tabs.removeTab(0)
            for value in self._values:
                index = self.tabs.addTab(value)
                tooltip = "모든 원문 표시" if value == DOC_FILTER_ALL else f"{value} 원문만 표시"
                self.tabs.setTabToolTip(index, tooltip)
            self.tabs.setCurrentIndex(self._values.index(desired))
        finally:
            self.tabs.blockSignals(False)

    def _on_current_changed(self, index: int) -> None:
        if 0 <= index < len(self._values):
            self.filter_changed.emit(self._values[index])

    def selected_filter(self) -> str:
        index = self.tabs.currentIndex()
        if 0 <= index < len(self._values):
            return self._values[index]
        return DOC_FILTER_ALL

    def select_filter(self, value: str, emit: bool = False) -> None:
        target = value if value in self._values else DOC_FILTER_ALL
        index = self._values.index(target)
        previous = self.tabs.currentIndex()
        if emit:
            self.tabs.setCurrentIndex(index)
            if previous == index:
                # setCurrentIndex does not emit when the requested tab is
                # already current, so explicit callers still receive a signal.
                self.filter_changed.emit(target)
            return
        self.tabs.blockSignals(True)
        try:
            self.tabs.setCurrentIndex(index)
        finally:
            self.tabs.blockSignals(False)
