# -*- coding: utf-8 -*-
from __future__ import annotations

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QPixmap
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QWidget

from ...constants import APP_NAME, APP_PUBLISHER, APP_VERSION
from ...resources import official_icon_path


class AppHeader(QFrame):
    """Compact Sunrise product identity header using the official icon."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("AppHeader")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 6, 14, 6)
        layout.setSpacing(9)

        self.lbl_icon = QLabel()
        self.lbl_icon.setObjectName("AppIcon")
        self.lbl_icon.setFixedSize(38, 38)
        self.lbl_icon.setAlignment(Qt.AlignCenter)
        icon_path = official_icon_path()
        if icon_path.is_file():
            pixmap = QPixmap(str(icon_path))
            self.lbl_icon.setPixmap(
                pixmap.scaled(
                    34,
                    34,
                    getattr(Qt, "KeepAspectRatio", 1),
                    getattr(Qt, "SmoothTransformation", 0),
                )
            )

        self.lbl_title = QLabel(f"<b>{APP_NAME}</b>")
        self.lbl_title.setObjectName("AppTitle")
        self.lbl_subtitle = QLabel("환경영향평가 사업·원문 통합 조회")
        self.lbl_subtitle.setObjectName("AppSubtitle")
        self.lbl_publisher = QLabel(APP_PUBLISHER)
        self.lbl_publisher.setObjectName("AppPublisher")
        self.lbl_version = QLabel(f"v{APP_VERSION}")
        self.lbl_version.setObjectName("AppVersion")

        layout.addWidget(self.lbl_icon)
        layout.addWidget(self.lbl_title)
        layout.addWidget(self.lbl_subtitle)
        layout.addStretch(1)
        layout.addWidget(self.lbl_publisher)
        layout.addWidget(self.lbl_version)
