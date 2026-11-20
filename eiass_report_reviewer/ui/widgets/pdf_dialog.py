# -*- coding: utf-8 -*-
from __future__ import annotations

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import QDialog, QVBoxLayout, QWidget

from ...resources import official_icon
from ..theme import APP_STYLESHEET
from .pdf_viewer import PdfViewerWidget


class PdfPreviewDialog(QDialog):
    """Large, independent PDF preview window opened from the document table."""

    closing = pyqtSignal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("PdfPreviewDialog")
        self.setStyleSheet(APP_STYLESHEET)
        self.setWindowTitle("Sunrise EIASS · PDF 미리보기")
        icon = official_icon()
        if not icon.isNull():
            self.setWindowIcon(icon)
        self.setWindowFlags(
            self.windowFlags()
            | Qt.WindowMinMaxButtonsHint
            | Qt.WindowSystemMenuHint
        )
        self.setAttribute(Qt.WA_DeleteOnClose, False)
        self.setMinimumSize(980, 660)
        self.resize(1140, 760)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        self.viewer = PdfViewerWidget(self)
        self.viewer.setMinimumWidth(0)
        layout.addWidget(self.viewer)

    def set_document_title(self, title: str) -> None:
        safe = (title or "PDF").strip()
        self.setWindowTitle(f"Sunrise EIASS · PDF 미리보기 · {safe}")

    def closeEvent(self, event) -> None:
        self.closing.emit()
        super().closeEvent(event)
