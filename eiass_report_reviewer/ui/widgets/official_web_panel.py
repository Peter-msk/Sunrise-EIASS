# -*- coding: utf-8 -*-
"""Official PDF-only display in Sunrise's existing document viewer.

The EIASS listing is loaded off-screen only to establish a same-origin page.
The *observed* official goPdf POST is then submitted from that page. Never
show the EIASS homepage/listing as if it were a PDF preview.
"""
from __future__ import annotations

from PyQt5.QtCore import QUrl, pyqtSignal
from PyQt5.QtWidgets import QLabel, QPushButton, QStackedWidget, QVBoxLayout, QWidget

from ...services.embedded_view_route import OfficialDocumentRoute, submit_official_pdf_post_script


class OfficialBrowserPanel(QWidget):
    status_changed = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        from PyQt5.QtWebEngineWidgets import QWebEngineSettings, QWebEngineView
        self._stage = "idle"
        self._route: OfficialDocumentRoute | None = None
        self._generation = 0
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.lbl_state = QLabel("공식 PDF 원문을 준비하고 있습니다.")
        self.lbl_state.setWordWrap(True)
        layout.addWidget(self.lbl_state)
        self.btn_reload = QPushButton("선택한 PDF 다시 불러오기")
        layout.addWidget(self.btn_reload)
        self.pages = QStackedWidget(self)
        layout.addWidget(self.pages, 1)
        self._placeholder = QLabel("EIASS PDF 원문을 여는 중입니다.\n공식 홈페이지 화면은 PDF로 표시하지 않습니다.")
        self._placeholder.setWordWrap(True)
        self.pages.addWidget(self._placeholder)
        owner = self

        class PDFOnlyWebView(QWebEngineView):
            def createWindow(self, _window_type):
                # Official fpdf2 target is '_self' in this viewer. If the
                # provider opens another window, keep it inside the same pane.
                return owner._web

        self._web = PDFOnlyWebView(self.pages)
        settings = self._web.settings()
        settings.setAttribute(QWebEngineSettings.JavascriptEnabled, True)
        settings.setAttribute(QWebEngineSettings.JavascriptCanOpenWindows, True)
        if hasattr(QWebEngineSettings, "PdfViewerEnabled"):
            settings.setAttribute(QWebEngineSettings.PdfViewerEnabled, True)
        self.pages.addWidget(self._web)
        self.pages.setCurrentWidget(self._placeholder)
        self._web.loadFinished.connect(self._load_finished)
        self.btn_reload.clicked.connect(self._retry)

    def _status(self, message: str) -> None:
        self.lbl_state.setText(message)
        self.status_changed.emit(message)

    def open_route(self, route: OfficialDocumentRoute) -> None:
        self._generation += 1
        self._route = route
        self.pages.setCurrentWidget(self._placeholder)
        script = submit_official_pdf_post_script(route)
        if not script:
            self._stage = "failed"
            self._status("공식 EIASS 파일 링크가 확인되지 않아 PDF 열람을 중단했습니다.")
            return
        self._stage = "warming"
        self._status(f"공식 PDF 원문 준비: {route.filename}")
        self._web.setUrl(QUrl(route.listing_url))

    def _retry(self):
        if self._route is not None:
            self.open_route(self._route)

    def _load_finished(self, ok: bool) -> None:
        route = self._route
        if route is None or self._stage not in {"warming", "viewer-pending"}:
            return
        current = self._web.url()
        if not ok or current.scheme() != "https" or current.host() != "www.eiass.go.kr":
            self._stage = "failed"
            self._status("EIASS 공식 PDF 요청 실패. 원문을 표시하지 않았습니다.")
            self.pages.setCurrentWidget(self._placeholder)
            return
        if self._stage == "warming":
            self._stage = "viewer-pending"
            script = submit_official_pdf_post_script(route)
            generation = self._generation
            self._web.page().runJavaScript(script, lambda result: self._after_submit(generation, result))
            return
        # Never mislabel the site's home page as a PDF. view.do wraps the
        # provider's StreamDocs iframe; its content is not a native PDF byte
        # stream and may still report a server-side 500 during real use.
        if current.path() in ("/common/pdf/view.do",) or current.path().startswith("/streamdocs/view/"):
            self._stage = "viewer-loaded"
            self.pages.setCurrentWidget(self._web)
            self._status("EIASS 공식 PDF 뷰어 응답 수신 · 문서 표시 여부는 화면에서 확인하세요.")
        else:
            self._stage = "failed"
            self.pages.setCurrentWidget(self._placeholder)
            self._status("EIASS가 PDF 뷰어가 아닌 페이지를 반환해 표시를 중단했습니다.")

    def _after_submit(self, generation: int, result) -> None:
        if generation != self._generation:
            return
        if result != "submitted":
            self._stage = "failed"
            self.pages.setCurrentWidget(self._placeholder)
            self._status("EIASS 공식 PDF POST 요청을 제출하지 못했습니다.")
        else:
            self._status("공식 PDF 열람 요청을 전송했습니다. 문서 뷰어 응답을 확인 중입니다.")
