# -*- coding: utf-8 -*-
from __future__ import annotations

from typing import Iterable

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QDialog, QDialogButtonBox, QFormLayout, QFrame, QLabel, QPushButton,
    QVBoxLayout, QWidget,
)

from ...constants import APP_VERSION

from ...resources import official_icon
from ..theme import APP_STYLESHEET


class UpdateAvailableDialog(QDialog):
    """User-approved update prompt matching the Sunrise EIASS final UI."""

    def __init__(
        self,
        latest_version: str,
        release_date: str = "",
        release_notes: Iterable[str] = (),
        is_critical: bool = False,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("UpdateAvailableDialog")
        self.setStyleSheet(APP_STYLESHEET)
        self.setWindowTitle("업데이트 확인")
        icon = official_icon()
        if not icon.isNull():
            self.setWindowIcon(icon)
        self.setModal(True)
        self.setMinimumWidth(430)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)

        form = QFormLayout()
        form.setSpacing(8)
        form.addRow("현재 버전:", QLabel(APP_VERSION))
        form.addRow("최신 버전:", QLabel(latest_version))
        status = QLabel("새로운 버전을 사용할 수 있습니다.")
        status.setObjectName("UpdateAvailableState")
        form.addRow("상태:", status)
        if release_date:
            form.addRow("배포일:", QLabel(release_date))
        layout.addLayout(form)

        divider = QFrame()
        divider.setFrameShape(QFrame.HLine)
        layout.addWidget(divider)

        notes = [str(item).strip() for item in release_notes if str(item).strip()]
        if not notes:
            notes = ["검색·원문 조회 안정성 개선", "사용자 인터페이스 및 업데이트 기능 개선"]
        if is_critical:
            notes.insert(0, "중요 업데이트: 가능한 한 빠른 적용을 권장합니다.")
        note_label = QLabel("<b>변경 사항</b><br>" + "<br>".join(f"• {item}" for item in notes[:8]))
        note_label.setWordWrap(True)
        note_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(note_label)

        security = QLabel(
            "다운로드 후 파일명·크기·MZ 헤더·SHA-256을 검증한 뒤 단일 실행파일을 교체합니다.\n"
            "새 버전이 확인된 상태에서는 업데이트를 진행해야 합니다. 이 창을 닫으면 프로그램이 종료됩니다."
        )
        security.setObjectName("UpdateSecurityNote")
        security.setWordWrap(True)
        layout.addWidget(security)

        buttons = QDialogButtonBox()
        self.btn_download = QPushButton("업데이트 진행")
        self.btn_download.setObjectName("UpdateDownloadBtn")
        buttons.addButton(self.btn_download, QDialogButtonBox.AcceptRole)
        self.btn_download.clicked.connect(self.accept)
        layout.addWidget(buttons)
