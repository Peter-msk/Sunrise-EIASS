# -*- coding: utf-8 -*-
from __future__ import annotations

from typing import Iterable

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...models import Project
from ...services.project_library import ProjectLibraryEntry
from ...services.recent_projects import RecentProjectEntry


class MyProjectsDialog(QDialog):
    """Local-only project shortcut dialog for favorites and recent projects."""

    project_open_requested = pyqtSignal(object)
    favorite_toggle_requested = pyqtSignal(object)
    export_favorites_requested = pyqtSignal()
    clear_recent_requested = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("MyProjectsDialog")
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.setWindowTitle("내 사업")
        self.resize(900, 560)
        self.setMinimumSize(720, 420)
        self._favorite_keys: set[str] = set()
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        title = QLabel("즐겨찾기와 최근 검색사업")
        title.setObjectName("MyProjectsTitle")
        note = QLabel(
            "즐겨찾기는 업데이트 후에도 유지되며, 최근 검색사업은 사용자가 실제로 선택해 열어본 사업을 최신순으로 최대 50건 보관합니다."
        )
        note.setObjectName("MyProjectsNote")
        note.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(note)

        self.tabs = QTabWidget(self)
        self.tabs.setObjectName("MyProjectsTabs")
        self.favorite_table = self._make_table("FavoriteProjectsTable")
        self.recent_table = self._make_table("RecentProjectsTable")
        self.tabs.addTab(self.favorite_table, "즐겨찾기")
        self.tabs.addTab(self.recent_table, "최근 검색사업")
        self.tabs.currentChanged.connect(self._sync_actions)
        layout.addWidget(self.tabs, stretch=1)

        actions = QHBoxLayout()
        actions.setSpacing(6)
        self.btn_open = QPushButton("선택 사업 열기")
        self.btn_open.setObjectName("MyProjectsPrimaryBtn")
        self.btn_favorite_toggle = QPushButton("즐겨찾기 해제")
        self.btn_favorite_toggle.setObjectName("MyProjectsOptionBtn")
        self.btn_export = QPushButton("즐겨찾기 CSV")
        self.btn_export.setObjectName("MyProjectsOptionBtn")
        self.btn_clear_recent = QPushButton("최근목록 비우기")
        self.btn_clear_recent.setObjectName("MyProjectsOptionBtn")
        self.btn_close = QPushButton("닫기")
        self.btn_close.setObjectName("MyProjectsOptionBtn")
        for button in (
            self.btn_open,
            self.btn_favorite_toggle,
            self.btn_export,
            self.btn_clear_recent,
            self.btn_close,
        ):
            button.setMinimumHeight(30)
        actions.addWidget(self.btn_open)
        actions.addWidget(self.btn_favorite_toggle)
        actions.addWidget(self.btn_export)
        actions.addWidget(self.btn_clear_recent)
        actions.addStretch(1)
        actions.addWidget(self.btn_close)
        layout.addLayout(actions)

        self.btn_open.clicked.connect(self._emit_open)
        self.btn_favorite_toggle.clicked.connect(self._emit_favorite_toggle)
        self.btn_export.clicked.connect(self.export_favorites_requested.emit)
        self.btn_clear_recent.clicked.connect(self.clear_recent_requested.emit)
        self.btn_close.clicked.connect(self.close)
        self.favorite_table.cellDoubleClicked.connect(lambda *_: self._emit_open())
        self.recent_table.cellDoubleClicked.connect(lambda *_: self._emit_open())
        self.favorite_table.itemSelectionChanged.connect(self._sync_actions)
        self.recent_table.itemSelectionChanged.connect(self._sync_actions)
        self._sync_actions()

    @staticmethod
    def _make_table(object_name: str) -> QTableWidget:
        table = QTableWidget()
        table.setObjectName(object_name)
        table.setColumnCount(5)
        table.setHorizontalHeaderLabels(["사업명", "평가구분", "협의기관", "접수일·조사년도", "진행상태"])
        table.setSelectionBehavior(QTableWidget.SelectRows)
        table.setSelectionMode(QTableWidget.SingleSelection)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.setAlternatingRowColors(True)
        table.verticalHeader().setVisible(False)
        header = table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for column in range(1, 5):
            header.setSectionResizeMode(column, QHeaderView.ResizeToContents)
        return table

    @staticmethod
    def _fill_table(table: QTableWidget, projects: Iterable[Project]) -> None:
        values = list(projects)
        table.setRowCount(len(values))
        for row, project in enumerate(values):
            fields = (project.name, project.type, project.agency, project.date, project.status)
            for column, text in enumerate(fields):
                item = QTableWidgetItem(str(text or "-"))
                if column == 0:
                    item.setData(Qt.UserRole, project)
                    item.setToolTip(project.name or "사업명 미상")
                else:
                    item.setToolTip(str(text or "-"))
                table.setItem(row, column, item)
        if values:
            table.selectRow(0)

    def set_entries(
        self,
        favorites: Iterable[ProjectLibraryEntry],
        recent: Iterable[RecentProjectEntry],
    ) -> None:
        favorite_entries = list(favorites)
        recent_entries = list(recent)
        self._favorite_keys = {entry.key for entry in favorite_entries}
        self._fill_table(self.favorite_table, (entry.to_project() for entry in favorite_entries))
        self._fill_table(self.recent_table, (entry.to_project() for entry in recent_entries))
        self.setWindowTitle(
            f"내 사업 · 즐겨찾기 {self.favorite_table.rowCount():,}건 · 최근 {self.recent_table.rowCount():,}건"
        )
        self._sync_actions()

    def _current_table(self) -> QTableWidget:
        return self.favorite_table if self.tabs.currentIndex() == 0 else self.recent_table

    def selected_project(self) -> Project | None:
        table = self._current_table()
        row = table.currentRow()
        if row < 0:
            return None
        item = table.item(row, 0)
        project = item.data(Qt.UserRole) if item is not None else None
        return project if isinstance(project, Project) else None

    def _sync_actions(self) -> None:
        favorite_tab = self.tabs.currentIndex() == 0
        project = self.selected_project()
        is_favorite = bool(project and project.key in self._favorite_keys)
        self.btn_favorite_toggle.setText(
            "즐겨찾기 해제" if favorite_tab or is_favorite else "즐겨찾기 추가"
        )
        self.btn_export.setVisible(favorite_tab)
        self.btn_clear_recent.setVisible(not favorite_tab)
        has_rows = self._current_table().rowCount() > 0
        self.btn_open.setEnabled(has_rows)
        self.btn_favorite_toggle.setEnabled(has_rows)

    def _emit_open(self) -> None:
        project = self.selected_project()
        if project is not None:
            self.project_open_requested.emit(project)

    def _emit_favorite_toggle(self) -> None:
        project = self.selected_project()
        if project is not None:
            self.favorite_toggle_requested.emit(project)
