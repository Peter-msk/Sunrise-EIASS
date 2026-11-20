# -*- coding: utf-8 -*-
"""사업별 파일명 일치 원문 선택 대화상자."""
from __future__ import annotations

from collections import OrderedDict
from typing import List, Sequence, Tuple

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QHeaderView,
    QSizePolicy,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...models import Attachment, Project
from ...utils import classify_original_attachment, decode_filename_text
from ..theme import APP_STYLESHEET


BatchDownloadCandidate = Tuple[Project, Attachment, str]


class BatchDownloadSelectionDialog(QDialog):
    """Show filename matches grouped by project before starting downloads."""

    ITEM_KIND_ROLE = Qt.UserRole + 1
    ITEM_DATA_ROLE = Qt.UserRole + 2
    PROJECT_KIND = "project"
    DOCUMENT_KIND = "document"

    def __init__(
        self,
        parent: QWidget | None,
        candidates: Sequence[BatchDownloadCandidate],
        keywords: Sequence[str],
    ) -> None:
        super().__init__(parent)
        self.setObjectName("BatchDownloadSelectionDialog")
        self.setStyleSheet(APP_STYLESHEET)
        self.setWindowTitle("파일명 일치 원문 선택")
        self.setModal(True)
        self.setMinimumSize(980, 600)
        self.resize(1160, 720)
        self._syncing_checks = False
        self._leaf_items: List[QTreeWidgetItem] = []
        self._project_items: List[QTreeWidgetItem] = []
        self._build_ui(candidates, keywords)

    def _build_ui(
        self,
        candidates: Sequence[BatchDownloadCandidate],
        keywords: Sequence[str],
    ) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        hint = QLabel(
            "입력한 단어가 파일명에 포함된 원문을 사업별로 확인했습니다. "
            "다운로드할 사업과 문서를 선택한 뒤 ‘선택 다운로드’를 누르세요."
        )
        hint.setObjectName("BatchDownloadHint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        keyword_text = ", ".join(str(keyword).strip() for keyword in keywords if str(keyword).strip())
        keyword_label = QLabel(f"파일명 검색어: {keyword_text or '-'}")
        keyword_label.setObjectName("BatchDownloadKeywordLabel")
        keyword_label.setWordWrap(True)
        layout.addWidget(keyword_label)

        action_row = QHBoxLayout()
        action_row.setContentsMargins(0, 0, 0, 0)
        action_row.setSpacing(8)
        self.btn_select_all = QPushButton("전체 문서 선택")
        self.btn_select_all.setObjectName("BatchDownloadSelectAllBtn")
        self.btn_clear_all = QPushButton("전체 해제")
        self.btn_clear_all.setObjectName("BatchDownloadClearBtn")
        self.btn_select_all.clicked.connect(lambda: self._set_all(Qt.Checked))
        self.btn_clear_all.clicked.connect(lambda: self._set_all(Qt.Unchecked))
        action_row.addWidget(self.btn_select_all)
        action_row.addWidget(self.btn_clear_all)
        action_row.addStretch(1)
        self.summary_label = QLabel()
        self.summary_label.setObjectName("BatchDownloadSummary")
        self.summary_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.summary_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        action_row.addWidget(self.summary_label, stretch=1)
        layout.addLayout(action_row)

        self.tree = QTreeWidget()
        self.tree.setObjectName("BatchDownloadSelectionTree")
        self.tree.setColumnCount(5)
        self.tree.setHeaderLabels(["선택", "사업 / 원문", "문서 단계", "파일명", "일치 단어"])
        self.tree.setAlternatingRowColors(True)
        self.tree.setRootIsDecorated(True)
        self.tree.setIndentation(22)
        self.tree.setUniformRowHeights(False)
        self.tree.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tree.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tree.setSortingEnabled(False)
        header = self.tree.header()
        header.setMinimumSectionSize(44)
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        header.setSectionResizeMode(1, QHeaderView.Interactive)
        header.setSectionResizeMode(2, QHeaderView.Fixed)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        header.setSectionResizeMode(4, QHeaderView.Fixed)
        self.tree.setColumnWidth(0, 52)
        self.tree.setColumnWidth(1, 310)
        self.tree.setColumnWidth(2, 112)
        self.tree.setColumnWidth(4, 110)
        self.tree.itemChanged.connect(self._on_item_changed)
        self._populate_tree(candidates)
        layout.addWidget(self.tree, stretch=1)

        self.button_box = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.btn_download = self.button_box.addButton(
            "선택 다운로드", QDialogButtonBox.AcceptRole
        )
        self.btn_download.setObjectName("BatchDownloadAcceptBtn")
        self.button_box.rejected.connect(self.reject)
        self.button_box.accepted.connect(self._accept_selection)
        layout.addWidget(self.button_box)
        self._update_summary()

    def _populate_tree(self, candidates: Sequence[BatchDownloadCandidate]) -> None:
        grouped: "OrderedDict[str, tuple[Project, list[tuple[Attachment, str]]]]" = OrderedDict()
        for project, attachment, keyword in candidates:
            entry = grouped.setdefault(project.key, (project, []))
            entry[1].append((attachment, keyword))

        self.tree.setUpdatesEnabled(False)
        self.tree.blockSignals(True)
        try:
            for project, documents in grouped.values():
                project_item = QTreeWidgetItem(self.tree)
                project_item.setText(1, project.name or project.key)
                project_item.setText(2, f"{len(documents)}건")
                project_item.setText(3, "사업 단위로 선택")
                project_item.setCheckState(0, Qt.Checked)
                project_item.setFlags(
                    Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable
                )
                project_item.setData(0, self.ITEM_KIND_ROLE, self.PROJECT_KIND)
                project_item.setData(0, self.ITEM_DATA_ROLE, project)
                project_item.setToolTip(1, project.name or project.key)
                self._project_items.append(project_item)

                for attachment, keyword in documents:
                    title = decode_filename_text(attachment.title) or attachment.title or "원문"
                    stage = classify_original_attachment(attachment) or "기타"
                    document_item = QTreeWidgetItem(project_item)
                    document_item.setText(1, "원문")
                    document_item.setText(2, stage)
                    document_item.setText(3, title)
                    document_item.setText(4, keyword)
                    document_item.setCheckState(0, Qt.Checked)
                    document_item.setFlags(
                        Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable
                    )
                    document_item.setData(0, self.ITEM_KIND_ROLE, self.DOCUMENT_KIND)
                    document_item.setData(0, self.ITEM_DATA_ROLE, (project, attachment, keyword))
                    document_item.setToolTip(3, title)
                    self._leaf_items.append(document_item)
                project_item.setExpanded(True)
        finally:
            self.tree.blockSignals(False)
            self.tree.setUpdatesEnabled(True)

    def _iter_children(self, project_item: QTreeWidgetItem):
        for index in range(project_item.childCount()):
            yield project_item.child(index)

    def _set_all(self, state: Qt.CheckState) -> None:
        self._syncing_checks = True
        self.tree.blockSignals(True)
        try:
            for project_item in self._project_items:
                project_item.setCheckState(0, state)
                for child in self._iter_children(project_item):
                    child.setCheckState(0, state)
        finally:
            self.tree.blockSignals(False)
            self._syncing_checks = False
        self._update_summary()

    def _on_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if column != 0 or self._syncing_checks:
            return
        self._syncing_checks = True
        self.tree.blockSignals(True)
        try:
            if item.parent() is None:
                state = item.checkState(0)
                if state == Qt.PartiallyChecked:
                    state = Qt.Checked
                for child in self._iter_children(item):
                    child.setCheckState(0, state)
            else:
                parent = item.parent()
                states = [child.checkState(0) for child in self._iter_children(parent)]
                if states and all(state == Qt.Checked for state in states):
                    parent.setCheckState(0, Qt.Checked)
                elif states and all(state == Qt.Unchecked for state in states):
                    parent.setCheckState(0, Qt.Unchecked)
                else:
                    parent.setCheckState(0, Qt.PartiallyChecked)
        finally:
            self.tree.blockSignals(False)
            self._syncing_checks = False
        self._update_summary()

    def _update_summary(self) -> None:
        selected = sum(item.checkState(0) == Qt.Checked for item in self._leaf_items)
        project_selected = sum(
            any(child.checkState(0) == Qt.Checked for child in self._iter_children(item))
            for item in self._project_items
        )
        self.summary_label.setText(
            f"선택 {selected}/{len(self._leaf_items)}건 · 사업 {project_selected}/{len(self._project_items)}개"
        )

    def selected_candidates(self) -> List[BatchDownloadCandidate]:
        selected: List[BatchDownloadCandidate] = []
        for item in self._leaf_items:
            if item.checkState(0) != Qt.Checked:
                continue
            data = item.data(0, self.ITEM_DATA_ROLE)
            if isinstance(data, tuple) and len(data) == 3:
                selected.append(data)
        return selected

    def _accept_selection(self) -> None:
        if not self.selected_candidates():
            self.summary_label.setText("선택된 문서가 없습니다.")
            self.tree.setFocus()
            return
        self.accept()


__all__ = ["BatchDownloadCandidate", "BatchDownloadSelectionDialog"]
