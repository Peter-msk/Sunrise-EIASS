# -*- coding: utf-8 -*-
from __future__ import annotations

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QWidget

from ...constants import APP_VERSION


class AppStatusBar(QFrame):
    """Application readiness, update state and version footer."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("AppStatusBar")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 6, 12, 6)
        layout.setSpacing(10)

        self.lbl_system_state = QLabel("●  시스템이 준비되었습니다.")
        self.lbl_system_state.setObjectName("SystemState")
        self.lbl_update_state = QLabel("공지·업데이트 확인 대기")
        self.lbl_update_state.setObjectName("UpdateState")
        self.lbl_update_state.setAlignment(Qt.AlignHCenter)
        self.lbl_version = QLabel(f"v{APP_VERSION}")
        self.lbl_version.setObjectName("StatusVersion")

        layout.addWidget(self.lbl_system_state)
        layout.addWidget(self.lbl_update_state, stretch=1)
        layout.addWidget(self.lbl_version)
