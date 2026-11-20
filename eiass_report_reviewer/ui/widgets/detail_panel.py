# -*- coding: utf-8 -*-
from __future__ import annotations

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)


class ProjectDetailPanel(QGroupBox):
    """Current project overview shown above the original document list."""

    # The v4.5.4 reference screen keeps the overview readable before the
    # document list begins. This floor is enough for the list-derived
    # snapshot and common detail rows; the inner scroll area still handles
    # unusually long project metadata without ever growing past MAX_CONTENT_HEIGHT.
    MIN_CONTENT_HEIGHT = 300
    MAX_CONTENT_HEIGHT = 315

    def __init__(self, parent: QWidget | None = None):
        super().__init__("사업개요", parent)
        self.setObjectName("ProjectDetailPanel")
        self.setMinimumWidth(390)
        self.setMinimumHeight(255)
        self.setMaximumHeight(self.MAX_CONTENT_HEIGHT)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 7)
        layout.setSpacing(4)
        form_widget = QWidget()
        form_widget.setObjectName("DetailFormBody")
        form_widget.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        self.lbl_project_name = QLabel("사업을 선택하면 사업명이 표시됩니다.")
        self.lbl_project_name.setObjectName("SelectedProjectName")
        self.lbl_project_name.setWordWrap(True)
        self.lbl_project_name.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_project_name.setMinimumWidth(0)
        layout.addWidget(self.lbl_project_name)
        self.detail_form = QFormLayout(form_widget)
        self.detail_form.setContentsMargins(0, 4, 0, 2)
        self.detail_form.setHorizontalSpacing(12)
        self.detail_form.setVerticalSpacing(3)
        self.detail_form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.lbl_waiting = QLabel("사업을 선택하면 상세 정보가 표시됩니다.")
        self.lbl_waiting.setObjectName("DetailWaitingLabel")
        self.detail_form.addRow(self.lbl_waiting)

        self.detail_scroll = QScrollArea(self)
        self.detail_scroll.setObjectName("DetailFormScroll")
        self.detail_scroll.setWidgetResizable(True)
        self.detail_scroll.setFrameShape(QFrame.NoFrame)
        self.detail_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.detail_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self._detail_form_body = form_widget
        self.detail_scroll.setWidget(form_widget)
        self.detail_scroll.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        layout.addWidget(self.detail_scroll, stretch=1)

        action_row = QHBoxLayout()
        action_row.setContentsMargins(0, 2, 0, 0)
        action_row.setSpacing(6)
        self.btn_favorite = QPushButton("즐겨찾기 추가")
        self.btn_favorite.setObjectName("FavoriteProjectBtn")
        self.btn_favorite.setCursor(Qt.PointingHandCursor)
        self.btn_favorite.setMinimumHeight(26)
        self.btn_favorite.setEnabled(False)
        self.btn_favorite.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.btn_favorite.setToolTip("현재 선택한 사업을 내 사업 즐겨찾기에 추가하거나 해제합니다.")

        self.btn_map_search = QPushButton("네이버지도에서 사업위치 보기")
        self.btn_map_search.setObjectName("NaverMapBtn")
        self.btn_map_search.setCursor(Qt.PointingHandCursor)
        self.btn_map_search.setMinimumHeight(26)
        self.btn_map_search.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.btn_map_search.setToolTip("도로사업의 시점·종점 주소는 각각 네이버지도 검색으로 엽니다.")

        # Hidden compatibility stub so no external EIASS web button is shown
        self.btn_open_eiass = QPushButton("EIASS 원문 상세페이지 열기 (웹·GIS)")
        self.btn_open_eiass.setObjectName("EiassDetailWebBtn")
        self.btn_open_eiass.hide()

        action_row.addWidget(self.btn_favorite, stretch=1)
        action_row.addWidget(self.btn_map_search, stretch=1)
        layout.addLayout(action_row)

    def natural_content_height(self) -> int:
        """Compute bounded content height so 사업개요 stops growing once rows are shown."""
        try:
            body_height = int(self.detail_form.sizeHint().height())
            name_height = int(self.lbl_project_name.sizeHint().height())
            btn_height = max(
                int(self.btn_favorite.sizeHint().height()),
                int(self.btn_map_search.sizeHint().height()),
                28,
            )
            natural = 18 + name_height + body_height + btn_height + 16
            return min(self.MAX_CONTENT_HEIGHT, max(255, natural))
        except Exception:
            return self.MIN_CONTENT_HEIGHT

    def refresh_content_geometry(self) -> None:
        """Recalculate this card's natural height after detail rows change."""
        self._detail_form_body.adjustSize()
        self.detail_form.activate()
        self.detail_scroll.updateGeometry()
        self.updateGeometry()

    def sizeHint(self):  # noqa: N802 - Qt API naming
        """Prefer bounded content height so 원문 문서 목록 receives all extra vertical space."""
        base = super().sizeHint()
        target_h = self.natural_content_height()
        try:
            return base.__class__(base.width(), target_h)
        except Exception:
            return base

    def clear_detail_rows(self) -> None:
        """Delete all row-owned widgets before a new snapshot/detail is shown."""
        while self.detail_form.count():
            item = self.detail_form.takeAt(self.detail_form.count() - 1)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

    def reset_details(self, waiting_text: str = "사업을 선택하면 상세 정보가 표시됩니다.") -> None:
        self.clear_detail_rows()
        self.lbl_waiting = QLabel(waiting_text, self)
        self.lbl_waiting.setObjectName("DetailWaitingLabel")
        self.detail_form.addRow(self.lbl_waiting)
        self.refresh_content_geometry()
