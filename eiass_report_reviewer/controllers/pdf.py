# -*- coding: utf-8 -*-
from __future__ import annotations

from collections import OrderedDict
from dataclasses import replace
from pathlib import Path
from typing import List, Optional, Tuple

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QImage, QPixmap
from PyQt5.QtWidgets import QMessageBox, QTableWidgetItem

from ..constants import DOC_FILTER_ALL, DOC_FILTER_NONE
from ..models import Attachment
from ..services.embedded_view_route import route_for_attachment
from ..ui.widgets import PdfPreviewDialog
from ..utils import (
    classify_original_attachment,
    decode_filename_text,
    original_document_stage_sort_key,
)
from ..workers import PDFTextSearchWorker, PreviewWorker
from .base import WindowController


class PdfViewerController(WindowController):
    """Asynchronous PDF preview, spread navigation and document switching."""

    MAX_RENDER_CACHE = 32
    MAX_SEARCH_CACHE = 32

    def __init__(self, context):
        super().__init__(context)
        self.dialog: Optional[PdfPreviewDialog] = None
        self.viewer = None
        self.preview_worker = None
        self.pdf_search_worker = None
        self.current_pdf_path: Optional[Path] = None
        self.current_pdf_attachment: Optional[Attachment] = None
        self.current_pdf_page = 0
        self.current_pdf_total = 0
        self.pdf_fit_mode = "page"
        self.pdf_zoom_percent = 100
        self.pdf_rotation = 0
        self.pdf_spread_pages = 1
        self.pdf_search_term = ""
        self.pdf_search_pages: List[int] = []
        self.pdf_search_index = -1
        self.pdf_search_total_hits = 0
        self._pdf_render_request_id = 0
        self._pdf_search_request_id = 0
        self._render_cache: "OrderedDict[Tuple[object, ...], Tuple[bytes, int, int]]" = OrderedDict()
        self._pdf_search_cache: "OrderedDict[Tuple[str, str], Tuple[List[int], int]]" = OrderedDict()
        self._sidebar_attachments: List[Attachment] = []
        self._current_project_title: str = ""
        self._syncing_sidebar_selection = False
        self._sidebar_attachment_signature: tuple[tuple[str, str, str], ...] | None = None
        self._last_sidebar_filter: str | None = None
        self._pending_render_key: Tuple[object, ...] | None = None
        self._pending_scroll_anchor: str | None = None
        self._pending_scroll_ratios: tuple[float, float] | None = None
        self._official_route = None

    def _ensure_dialog(self) -> PdfPreviewDialog:
        if self.dialog is None:
            self.dialog = PdfPreviewDialog(self.ctx.window)
            self.viewer = self.dialog.viewer
            self._wire_dialog()
            self.dialog.closing.connect(self._on_dialog_closing)
        return self.dialog

    def _wire_dialog(self) -> None:
        viewer = self.viewer
        if viewer is None:
            return
        viewer.btn_prev_page.clicked.connect(self.show_prev_page)
        viewer.spin_pdf_page.valueChanged.connect(self.go_to_pdf_page)
        viewer.btn_next_page.clicked.connect(self.show_next_page)
        viewer.btn_zoom_out.clicked.connect(lambda: self.change_pdf_zoom(-10))
        viewer.btn_zoom_in.clicked.connect(lambda: self.change_pdf_zoom(10))
        viewer.btn_fit_width.clicked.connect(self.fit_pdf_width)
        viewer.btn_fit_page.clicked.connect(self.fit_pdf_page)
        viewer.btn_rotate.clicked.connect(self.rotate_pdf)
        viewer.combo_spread_mode.currentIndexChanged.connect(self.change_spread_mode)
        viewer.pdf_scroll.page_wheel.connect(self.handle_page_wheel)
        viewer.pdf_scroll.zoom_wheel.connect(self.handle_zoom_wheel)
        viewer.pdf_search_input.returnPressed.connect(self.search_pdf_text)
        viewer.pdf_search_input.textChanged.connect(self.on_pdf_search_text_changed)
        viewer.btn_pdf_search.clicked.connect(self.search_pdf_text)
        viewer.btn_pdf_search_prev.clicked.connect(self.show_prev_pdf_search_result)
        viewer.btn_pdf_search_next.clicked.connect(self.show_next_pdf_search_result)
        viewer.filter_bar.filter_changed.connect(self.filter_sidebar_documents)
        viewer.doc_list_table.itemSelectionChanged.connect(self.open_selected_sidebar_attachment)
        if hasattr(viewer.doc_list_table, "cellClicked"):
            viewer.doc_list_table.cellClicked.connect(lambda r, _c: self.open_selected_sidebar_attachment(r))

    @staticmethod
    def _classify_sidebar_attachment(attachment: Attachment) -> str:
        cat = (attachment.category or "").strip()
        if cat in {
            "결정내용 파일", "결정내용파일",
            "전략환경영향평가서", "환경영향평가서",
            "기후환경영향평가서", "기후변화영향평가서",
        }:
            if cat == "결정내용파일":
                return "결정내용 파일"
            if cat == "기후변화영향평가서":
                return "기후환경영향평가서"
            return cat
        stage = classify_original_attachment(attachment)
        if stage and stage != DOC_FILTER_NONE:
            return stage
        title = (attachment.title or "").strip()
        if cat and cat not in ("전체", "첨부", DOC_FILTER_NONE):
            _cat_map = {
                "공고문": "공람공고문",
                "결정공고": "결정내용공람",
                "심의결과": "결정내용공람",
                "항목결정서": "결정내용공람",
                "의견서식": "주민의견",
                "의견제출서": "주민의견",
                "부록": "부록/도면",
                "본안/초안": "본안",
                "법령정보": "법령·지침",
            }
            return _cat_map.get(cat, cat)
        if "공고" in title or "결정" in title:
            return "결정내용공람" if "결정" in title else "공람공고문"
        if "평가준비서" in title:
            return "평가준비서"
        if "의견" in title or "주민" in title:
            return "주민의견"
        if "부록" in title or "도면" in title:
            return "부록/도면"
        if "지침" in title or "법령" in title or "고시" in title or "예규" in title:
            return "법령·지침"
        if "안내서" in title or "매뉴얼" in title or "가이드라인" in title:
            return "가이드라인"
        return stage or DOC_FILTER_NONE

    def _resolve_sidebar_attachments(
        self,
        attachment: Attachment,
        sibling_attachments: Optional[List[Attachment]] = None,
    ) -> List[Attachment]:
        """Resolve full document list for the PDF sidebar without mutating state.current_attachments."""
        if sibling_attachments is not None and len(sibling_attachments) > 0:
            items = list(sibling_attachments)
            if all(item.seq != attachment.seq for item in items):
                items.append(attachment)
            return items

        state_attachments = list(self.ctx.state.current_attachments or [])
        if state_attachments and any(item.seq == attachment.seq for item in state_attachments):
            return state_attachments

        if self._sidebar_attachments and any(
            item.seq == attachment.seq for item in self._sidebar_attachments
        ):
            return list(self._sidebar_attachments)

        if state_attachments:
            items = list(state_attachments)
            if all(item.seq != attachment.seq for item in items):
                items.append(attachment)
            return items

        return [attachment]

    def open_attachment(
        self,
        attachment: Attachment,
        project_title: str = "",
        sibling_attachments: Optional[List[Attachment]] = None,
        *,
        from_sidebar: bool = False,
    ) -> None:
        if not isinstance(attachment, Attachment):
            return
        if not str(attachment.seq).isascii() or not str(attachment.seq).isdecimal():
            QMessageBox.information(self.ctx.window, "PDF 미리보기", "실제 EIASS 원문 파일번호가 확인되지 않았습니다.")
            return
        if (attachment.ext_guess or "").lower() not in ("", ".pdf"):
            QMessageBox.information(self.ctx.window, "PDF 미리보기", "PDF가 아닌 첨부파일은 원본 다운로드로 확인해 주세요.")
            return
        if not attachment.preview_guess:
            # An unknown filename may still be a PDF. The worker verifies
            # actual PDF bytes, never generating substitute content.
            attachment = replace(attachment, preview_guess=True)


        if project_title:
            self._current_project_title = project_title.strip()
        elif not from_sidebar:
            cur_proj = getattr(self.ctx.state, "current_project", None)
            self._current_project_title = (cur_proj.name if cur_proj is not None else "").strip()

        dialog = self._ensure_dialog()
        same_document = (
            self.current_pdf_attachment is not None
            and self.current_pdf_attachment.seq == attachment.seq
            and self.current_pdf_path is not None
        )
        selected_category = DOC_FILTER_ALL
        if not same_document and self.viewer is not None:
            # Switching the file invalidates the PDF cache, but it must not
            # erase the user's current document-stage filter. The cache reset
            # clears the sidebar widgets, so carry the selection across it.
            selected_category = self.viewer.filter_bar.selected_filter() or DOC_FILTER_ALL
        if not from_sidebar:
            portal_tabs = getattr(self.ctx.window, "portal_tabs", None)
            on_main_search_tab = portal_tabs is None or portal_tabs.currentIndex() == 0
            docs_view = getattr(self.ctx.views, "documents", None)
            if on_main_search_tab and docs_view is not None and hasattr(docs_view, "filter_bar"):
                main_filter = docs_view.filter_bar.selected_filter() or DOC_FILTER_ALL
            elif portal_tabs is not None and portal_tabs.currentIndex() == 3 and hasattr(portal_tabs, "part_subtabs"):
                sub_idx = portal_tabs.part_subtabs.currentIndex()
                sk = {0: "state", 1: "result", 2: "choan"}.get(sub_idx, "")
                part_fb = getattr(portal_tabs, f"filter_bar_part_{sk}", None) if sk else None
                main_filter = (part_fb.selected_filter() if part_fb is not None else DOC_FILTER_ALL) or DOC_FILTER_ALL
            else:
                main_filter = DOC_FILTER_ALL
            att_category = self._classify_sidebar_attachment(attachment)
            if main_filter != DOC_FILTER_ALL and att_category == main_filter:
                selected_category = main_filter
            else:
                selected_category = DOC_FILTER_ALL

        if not same_document:
            self.clean_pdf_cache(reset_view=True)
            self.pdf_fit_mode = "page"
            self.pdf_zoom_percent = 100
            self.pdf_rotation = 0
            self.current_pdf_attachment = attachment

        self._sidebar_attachments = self._resolve_sidebar_attachments(attachment, sibling_attachments)
        self._populate_sidebar_attachments(
            attachment.seq,
            selected_category=None if same_document else selected_category,
        )
        safe_title = (decode_filename_text(attachment.title) or attachment.title or "PDF").strip()
        header_doc_title = f"[{self._current_project_title}] {safe_title}" if self._current_project_title else safe_title
        dialog.set_document_title(header_doc_title)
        self._official_route = route_for_attachment(attachment)
        if self.viewer is not None:
            self.viewer.lbl_current_doc.setText(f"현재 열람 중: {header_doc_title}")
            self.viewer.lbl_preview_title.setText(f"미리보기 페이지 · {safe_title}")

        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        # All sections share the proven 사업조회 native PDF worker by default.
        # The official web-renderer remains internal/disabled; never render an
        # EIASS listing page in place of the selected PDF.
        self.try_original_pdf()

    def _populate_sidebar_attachments(
        self,
        selected_seq: str | None = None,
        selected_category: str | None = None,
    ) -> None:
        if self.viewer is None:
            return

        table = self.viewer.doc_list_table
        filter_bar = self.viewer.filter_bar
        attachments = list(self._sidebar_attachments or self.ctx.state.current_attachments or [])
        selected_category = selected_category or filter_bar.selected_filter() or DOC_FILTER_ALL
        signature = tuple(
            (
                str(attachment.seq),
                self._classify_sidebar_attachment(attachment),
                decode_filename_text(attachment.title) or attachment.title,
            )
            for attachment in attachments
        )

        if signature == self._sidebar_attachment_signature and table.rowCount() == len(attachments):
            self._apply_sidebar_filter(selected_category)
            self._select_sidebar_attachment(selected_seq)
            return

        categories: set[str] = set()

        self._syncing_sidebar_selection = True
        table.blockSignals(True)
        table.setUpdatesEnabled(False)
        try:
            self._sidebar_attachment_signature = signature
            self._last_sidebar_filter = None
            table.clearSelection()
            table.setRowCount(len(attachments))
            selected_row = -1
            for row, attachment in enumerate(attachments):
                category = self._classify_sidebar_attachment(attachment)
                title = decode_filename_text(attachment.title) or attachment.title
                categories.add(category)

                category_item = QTableWidgetItem(category)
                category_item.setTextAlignment(Qt.AlignCenter)
                category_item.setData(Qt.UserRole, attachment)
                title_item = QTableWidgetItem(title)
                title_item.setToolTip(title)
                title_item.setData(Qt.UserRole, attachment)
                table.setItem(row, 0, category_item)
                table.setItem(row, 1, title_item)
                if attachment.seq == selected_seq:
                    selected_row = row

            ordered_categories = [
                category
                for category in sorted(categories, key=original_document_stage_sort_key)
                if category
            ]
            filter_bar.set_options(ordered_categories, selected_category)
            self._apply_sidebar_filter(filter_bar.selected_filter())
            if selected_row >= 0 and table.isRowHidden(selected_row):
                filter_bar.set_options(ordered_categories, DOC_FILTER_ALL)
                self._apply_sidebar_filter(DOC_FILTER_ALL)
            if selected_row >= 0 and not table.isRowHidden(selected_row):
                if hasattr(table, "setCurrentCell"):
                    table.setCurrentCell(selected_row, 1)
                table.selectRow(selected_row)
                table.scrollToItem(table.item(selected_row, 1))
        finally:
            table.setUpdatesEnabled(True)
            table.blockSignals(False)
            self._syncing_sidebar_selection = False

    def _select_sidebar_attachment(self, selected_seq: str | None) -> None:
        if self.viewer is None or not selected_seq:
            return
        table = self.viewer.doc_list_table
        for row in range(table.rowCount()):
            item = table.item(row, 1) or table.item(row, 0)
            attachment = item.data(Qt.UserRole) if item is not None else None
            if not isinstance(attachment, Attachment) or attachment.seq != selected_seq:
                continue
            if table.isRowHidden(row):
                self._apply_sidebar_filter(DOC_FILTER_ALL)
            if not table.isRowHidden(row):
                self._syncing_sidebar_selection = True
                try:
                    if hasattr(table, "setCurrentCell"):
                        table.setCurrentCell(row, 1)
                    table.selectRow(row)
                    table.scrollToItem(table.item(row, 1))
                finally:
                    self._syncing_sidebar_selection = False
            return

    def _apply_sidebar_filter(self, category: str) -> None:
        if self.viewer is None:
            return
        category = category or DOC_FILTER_ALL
        if category == self._last_sidebar_filter:
            return
        self._last_sidebar_filter = category
        table = self.viewer.doc_list_table
        show_all = not category or category == DOC_FILTER_ALL
        for row in range(table.rowCount()):
            category_item = table.item(row, 0)
            row_category = category_item.text() if category_item else ""
            table.setRowHidden(row, not show_all and row_category != category)

    def filter_sidebar_documents(self, category: str = "") -> None:
        if self.viewer is None or self._syncing_sidebar_selection:
            return
        table = self.viewer.doc_list_table
        self._apply_sidebar_filter(category or self.viewer.filter_bar.selected_filter())
        current_row = table.currentRow()
        if current_row >= 0 and table.isRowHidden(current_row):
            self._syncing_sidebar_selection = True
            try:
                table.clearSelection()
            finally:
                self._syncing_sidebar_selection = False

    def open_selected_sidebar_attachment(self, row: int = -1) -> None:
        if self.viewer is None or self._syncing_sidebar_selection:
            return
        table = self.viewer.doc_list_table
        if not isinstance(row, int) or row < 0:
            selected_items = table.selectedItems() if hasattr(table, "selectedItems") else []
            cur_row = table.currentRow() if hasattr(table, "currentRow") else -1
            if 0 <= cur_row < table.rowCount() and (not selected_items or any(it.row() == cur_row for it in selected_items)):
                row = cur_row
            elif selected_items:
                row = selected_items[-1].row()
            else:
                row = cur_row
        if row < 0 or row >= table.rowCount() or table.isRowHidden(row):
            return
        item = table.item(row, 1) or table.item(row, 0)
        attachment = item.data(Qt.UserRole) if item is not None else None
        if not isinstance(attachment, Attachment):
            return
        if self.current_pdf_attachment is not None and attachment.seq == self.current_pdf_attachment.seq:
            return
        self.open_attachment(
            attachment,
            project_title=self._current_project_title,
            sibling_attachments=list(self._sidebar_attachments) if self._sidebar_attachments else None,
            from_sidebar=True,
        )

    def _on_dialog_closing(self) -> None:
        for worker in (self.preview_worker, self.pdf_search_worker):
            if worker and worker.isRunning() and hasattr(worker, "request_cancel"):
                worker.request_cancel()
        self._pdf_render_request_id += 1
        self._pending_render_key = None
        self._reset_pdf_search_state()

    def update_preview_status(self, message: str = "", is_pdf_mode: bool = False) -> None:
        if self.viewer is None:
            return
        if is_pdf_mode:
            self.viewer.pdf_logo_label.hide()
            self.viewer.pdf_content.setText("")
            return
        self.viewer.pdf_content.setPixmap(QPixmap())
        self.viewer.pdf_content.setMinimumSize(0, 0)
        self.viewer.pdf_content.setMaximumSize(16777215, 16777215)
        self.viewer.pdf_container.setMinimumSize(0, 0)
        self.viewer.pdf_content.setText(message)
        self.viewer.pdf_logo_label.setVisible(bool(message))
        self.viewer.pdf_content.show()

    def _set_search_status(self, text: str, tooltip: str = "") -> None:
        if self.viewer is None:
            return
        self.viewer.lbl_pdf_search.setText(text)
        self.viewer.lbl_pdf_search.setToolTip(tooltip or text)

    def _reset_pdf_search_state(self) -> None:
        """Cancel and invalidate every outstanding text-search result."""
        if self.pdf_search_worker and self.pdf_search_worker.isRunning() and hasattr(
            self.pdf_search_worker, "request_cancel"
        ):
            self.pdf_search_worker.request_cancel()
        self._pdf_search_request_id += 1
        self.pdf_search_term = ""
        self.pdf_search_pages = []
        self.pdf_search_index = -1
        self.pdf_search_total_hits = 0
        if self.viewer is None:
            return
        self.viewer.pdf_search_input.clear()
        self.viewer.btn_pdf_search.setEnabled(True)
        self.viewer.btn_pdf_search_prev.setEnabled(False)
        self.viewer.btn_pdf_search_next.setEnabled(False)
        self._set_search_status("검색 결과 없음")

    def _refresh_pdf_controls(self) -> None:
        if self.viewer is None:
            return
        loaded = bool(self.current_pdf_attachment and self.current_pdf_total > 0)
        self.viewer.btn_prev_page.setEnabled(loaded and self.current_pdf_page > 0)
        self.viewer.btn_next_page.setEnabled(
            loaded and self.current_pdf_page + self.pdf_spread_pages < self.current_pdf_total
        )
        self.viewer.spin_pdf_page.setEnabled(loaded)
        self.viewer.btn_zoom_out.setEnabled(
            loaded and (self.pdf_fit_mode != "zoom" or self.pdf_zoom_percent > 20)
        )
        self.viewer.btn_zoom_in.setEnabled(
            loaded and (self.pdf_fit_mode != "zoom" or self.pdf_zoom_percent < 600)
        )
        self.viewer.btn_fit_page.setEnabled(loaded)
        self.viewer.btn_fit_width.setEnabled(loaded)
        self.viewer.btn_rotate.setEnabled(loaded)

    def clean_pdf_cache(self, reset_view: bool = True) -> None:
        for worker in (self.preview_worker, self.pdf_search_worker):
            if worker and worker.isRunning() and hasattr(worker, "request_cancel"):
                worker.request_cancel()
        self._pdf_render_request_id += 1
        self._pending_render_key = None
        self._reset_pdf_search_state()
        self.ctx.pdf_cache.clear()
        self._render_cache.clear()
        self._pdf_search_cache.clear()
        self.current_pdf_path = None
        self.current_pdf_attachment = None
        self.current_pdf_page = 0
        self.current_pdf_total = 0
        self._sidebar_attachment_signature = None
        self._last_sidebar_filter = None
        self._pending_scroll_anchor = None
        self._pending_scroll_ratios = None
        if self.viewer is None or not reset_view:
            return

        self._syncing_sidebar_selection = True
        self.viewer.doc_list_table.blockSignals(True)
        self.viewer.doc_list_table.setUpdatesEnabled(False)
        try:
            self.viewer.doc_list_table.clearSelection()
            self.viewer.doc_list_table.setRowCount(0)
            self.viewer.filter_bar.set_options([])
            self.viewer.lbl_current_doc.setText("현재 사업의 다른 원문도 바로 선택할 수 있습니다.")
            self.viewer.lbl_preview_title.setText("미리보기 페이지")
            if self.dialog is not None:
                self.dialog.set_document_title("PDF 미리보기")
        finally:
            self.viewer.doc_list_table.setUpdatesEnabled(True)
            self.viewer.doc_list_table.blockSignals(False)
            self._syncing_sidebar_selection = False

        self.viewer.spin_pdf_page.blockSignals(True)
        self.viewer.spin_pdf_page.setRange(1, 1)
        self.viewer.spin_pdf_page.setValue(1)
        self.viewer.spin_pdf_page.setEnabled(False)
        self.viewer.spin_pdf_page.blockSignals(False)
        self.viewer.lbl_page_info.setText("/ 0")
        self.viewer.lbl_zoom.setText("페이지 맞춤")
        self.viewer.btn_prev_page.setEnabled(False)
        self.viewer.btn_next_page.setEnabled(False)
        self.viewer.btn_pdf_search_prev.setEnabled(False)
        self.viewer.btn_pdf_search_next.setEnabled(False)
        self.viewer.btn_pdf_search.setEnabled(True)
        self._refresh_pdf_controls()

    def _capture_scroll_ratios(self) -> tuple[float, float]:
        if self.viewer is None:
            return (0.5, 0.5)
        horizontal = self.viewer.pdf_scroll.horizontalScrollBar()
        vertical = self.viewer.pdf_scroll.verticalScrollBar()

        def ratio(bar) -> float:
            span = bar.maximum() - bar.minimum()
            return 0.5 if span <= 0 else (bar.value() - bar.minimum()) / span

        return ratio(horizontal), ratio(vertical)

    @staticmethod
    def _set_scrollbar_ratio(bar, ratio: float) -> None:
        span = bar.maximum() - bar.minimum()
        if span <= 0:
            bar.setValue(bar.minimum())
            return
        safe_ratio = max(0.0, min(1.0, float(ratio)))
        bar.setValue(bar.minimum() + round(span * safe_ratio))

    def _restore_pending_scroll_state(self) -> None:
        if self.viewer is None:
            return
        horizontal = self.viewer.pdf_scroll.horizontalScrollBar()
        vertical = self.viewer.pdf_scroll.verticalScrollBar()
        if self._pending_scroll_ratios is not None:
            horizontal_ratio, vertical_ratio = self._pending_scroll_ratios
            self._set_scrollbar_ratio(horizontal, horizontal_ratio)
            self._set_scrollbar_ratio(vertical, vertical_ratio)
        elif self._pending_scroll_anchor == "bottom":
            vertical.setValue(vertical.maximum())
        elif self._pending_scroll_anchor == "top":
            vertical.setValue(vertical.minimum())
        self._pending_scroll_ratios = None
        self._pending_scroll_anchor = None
        self.viewer.pdf_scroll.reset_wheel_accumulators()

    def _normalize_page(self, page_num: int, total_pages: int | None = None) -> int:
        total = self.current_pdf_total if total_pages is None else max(0, int(total_pages))
        safe_page = max(0, int(page_num))
        if total > 0:
            safe_page = min(safe_page, total - 1)
        if self.pdf_spread_pages == 2:
            safe_page -= safe_page % 2
        return safe_page

    def _render_key(
        self,
        attachment: Attachment,
        page_num: int,
        target_width: int,
        target_height: int,
    ) -> Tuple[object, ...]:
        return (
            attachment.seq,
            int(page_num),
            int(self.pdf_spread_pages),
            self.pdf_fit_mode,
            int(self.pdf_zoom_percent),
            int(self.pdf_rotation),
            self.pdf_search_term,
            int(target_width),
            int(target_height),
        )

    def _cache_render(self, key: Tuple[object, ...], value: Tuple[bytes, int, int]) -> None:
        self._render_cache[key] = value
        self._render_cache.move_to_end(key)
        while len(self._render_cache) > self.MAX_RENDER_CACHE:
            self._render_cache.popitem(last=False)

    def load_pdf_page(
        self,
        attachment: Optional[Attachment] = None,
        page_num: Optional[int] = None,
    ) -> None:
        attachment = attachment or self.current_pdf_attachment
        if not attachment or self.viewer is None:
            return
        self.current_pdf_attachment = attachment
        requested_page = self.current_pdf_page if page_num is None else int(page_num)
        target_page = self._normalize_page(requested_page)
        if target_page != self.current_pdf_page and self._pending_scroll_anchor is None:
            self._pending_scroll_anchor = "top"
            self._pending_scroll_ratios = None
        target_width = max(220, self.viewer.pdf_scroll.viewport().width() - 24)
        target_height = max(220, self.viewer.pdf_scroll.viewport().height() - 24)
        render_key = self._render_key(attachment, target_page, target_width, target_height)

        cached = self._render_cache.get(render_key)
        if cached is not None and self.current_pdf_path is not None:
            if self.preview_worker and self.preview_worker.isRunning():
                if hasattr(self.preview_worker, "request_cancel"):
                    self.preview_worker.request_cancel()
                self._pdf_render_request_id += 1
                self._pending_render_key = None
            self._render_cache.move_to_end(render_key)
            png_bytes, total_pages, current_spread_hits = cached
            self._apply_preview(png_bytes, target_page, total_pages, current_spread_hits)
            return

        if (
            self.preview_worker
            and self.preview_worker.isRunning()
            and self._pending_render_key == render_key
        ):
            return

        if self.preview_worker and self.preview_worker.isRunning() and hasattr(
            self.preview_worker, "request_cancel"
        ):
            self.preview_worker.request_cancel()

        self.update_preview_status("PDF 미리보기를 불러오는 중입니다...")
        self._pdf_render_request_id += 1
        request_id = self._pdf_render_request_id
        self._pending_render_key = render_key
        self.preview_worker = self.ctx.track_worker(
            PreviewWorker(
                attachment,
                self.ctx.make_config(),
                target_width,
                target_height,
                target_page,
                self.current_pdf_path,
                fit_mode=self.pdf_fit_mode,
                zoom_percent=self.pdf_zoom_percent,
                rotation=self.pdf_rotation,
                search_term=self.pdf_search_term,
                spread_pages=self.pdf_spread_pages,
            )
        )
        self.preview_worker._sunrise_request_id = request_id
        self.preview_worker._sunrise_render_key = render_key
        self.preview_worker.finished_ok.connect(self._on_preview_finished_signal)
        self.preview_worker.failed.connect(self._on_preview_failed_signal)
        self.preview_worker.start()

    def _on_preview_finished_signal(
        self, seq: str, png: bytes, path: str, page: int, total: int, hits: int
    ) -> None:
        source = self.sender()
        self.on_preview_finished(
            int(getattr(source, "_sunrise_request_id", -1)),
            getattr(source, "_sunrise_render_key", ()),
            seq,
            png,
            path,
            page,
            total,
            hits,
        )

    def _on_preview_failed_signal(self, seq: str, message: str) -> None:
        source = self.sender()
        self.on_preview_failed(
            int(getattr(source, "_sunrise_request_id", -1)), seq, message
        )

    def _spread_label(self, curr_page: int, total_pages: int) -> str:
        first = curr_page + 1
        if self.pdf_spread_pages == 2 and curr_page + 1 < total_pages:
            return f"{first}-{curr_page + 2} / {total_pages}"
        return f"{first} / {total_pages}"

    def _apply_preview(
        self,
        png_bytes: bytes,
        curr_page: int,
        total_pages: int,
        current_spread_hits: int,
    ) -> None:
        if self.viewer is None:
            return
        self.current_pdf_page = self._normalize_page(curr_page, total_pages)
        self.current_pdf_total = total_pages

        self.viewer.spin_pdf_page.blockSignals(True)
        self.viewer.spin_pdf_page.setRange(1, max(1, total_pages))
        self.viewer.spin_pdf_page.setValue(self.current_pdf_page + 1)
        self.viewer.spin_pdf_page.setEnabled(total_pages > 0)
        self.viewer.spin_pdf_page.blockSignals(False)
        self.viewer.lbl_page_info.setText(self._spread_label(self.current_pdf_page, total_pages))

        zoom_label = (
            "폭 맞춤"
            if self.pdf_fit_mode == "width"
            else "페이지 맞춤"
            if self.pdf_fit_mode == "page"
            else f"{self.pdf_zoom_percent}%"
        )
        self.viewer.lbl_zoom.setText(zoom_label)
        self._refresh_pdf_controls()

        if self.pdf_search_term:
            visible_pages = set(
                range(
                    self.current_pdf_page,
                    min(total_pages, self.current_pdf_page + self.pdf_spread_pages),
                )
            )
            matching = [page for page in self.pdf_search_pages if page in visible_pages]
            position = self.pdf_search_pages.index(matching[0]) + 1 if matching else 0
            short = (
                f"{self.pdf_search_total_hits}건 · {position}/{len(self.pdf_search_pages)}쪽"
                f" · 현재 {current_spread_hits}건"
            )
            full = (
                f"전체 {self.pdf_search_total_hits}건 · 일치 페이지 "
                f"{position}/{len(self.pdf_search_pages)} · 현재 모아보기 {current_spread_hits}건"
            )
            self._set_search_status(short, full)

        image = QImage()
        if image.loadFromData(png_bytes, "PNG"):
            self.update_preview_status(is_pdf_mode=True)
            pixmap = QPixmap.fromImage(image)
            self.viewer.pdf_content.setPixmap(pixmap)
            self.viewer.pdf_content.setFixedSize(pixmap.size())
            self.viewer.pdf_container.setMinimumSize(
                pixmap.width() + 16,
                pixmap.height() + 16,
            )
            self.viewer.pdf_content.show()
            from PyQt5.QtCore import QTimer
            QTimer.singleShot(0, self._restore_pending_scroll_state)

    def on_preview_finished(
        self,
        request_id: int,
        render_key: Tuple[object, ...],
        seq: str,
        png_bytes: bytes,
        temp_path: str,
        curr_page: int,
        total_pages: int,
        current_spread_hits: int,
    ) -> None:
        if request_id != self._pdf_render_request_id:
            self.ctx.pdf_cache.discard(temp_path)
            return
        if self.current_pdf_attachment and seq != self.current_pdf_attachment.seq:
            self.ctx.pdf_cache.discard(temp_path)
            return
        self._pending_render_key = None
        self.current_pdf_path = Path(self.ctx.pdf_cache.adopt(temp_path))
        self._cache_render(render_key, (png_bytes, total_pages, current_spread_hits))
        self._apply_preview(png_bytes, curr_page, total_pages, current_spread_hits)

    def open_in_app_official_view(self) -> bool:
        """Select the official EIASS web renderer, keeping the PDF sidebar."""
        if self.viewer is None or self._official_route is None:
            return False
        if not self.viewer.show_embedded_browser(self._official_route):
            return False
        self.current_pdf_total = 0
        self._refresh_pdf_controls()
        self.viewer.pdf_search_input.setEnabled(False)
        self.viewer.btn_pdf_search.setEnabled(False)
        return True

    def try_original_pdf(self) -> None:
        """Explicitly attempt the original-byte renderer; never fabricate PDF."""
        if self.viewer is None or self.current_pdf_attachment is None:
            return
        if hasattr(self.viewer, "show_native_pdf"):
            self.viewer.show_native_pdf()
        self.viewer.pdf_search_input.setEnabled(True)
        self.viewer.btn_pdf_search.setEnabled(True)
        self.load_pdf_page(self.current_pdf_attachment, self.current_pdf_page)

    def on_preview_failed(self, request_id: int, seq: str, message: str) -> None:
        if request_id != self._pdf_render_request_id:
            return
        if self.current_pdf_attachment and seq != self.current_pdf_attachment.seq:
            return
        self._pending_render_key = None
        # A failed native PDF is a failed preview, not permission to substitute
        # an unrelated EIASS website. Preserve the real server/format error.
        msg = f"내부 PDF 미리보기 불가\n{message}"
        self.update_preview_status(msg)
        # Do not replace a failed native PDF with the EIASS homepage.
        # Official PDF POST viewing is a separate user-selectable action.

    def go_to_pdf_page(self, page_number: int) -> None:
        if not self.current_pdf_attachment or self.current_pdf_total <= 0:
            return
        page_index = self._normalize_page(page_number - 1)
        if page_index != self.current_pdf_page:
            self.load_pdf_page(self.current_pdf_attachment, page_index)
        elif self.viewer is not None and self.viewer.spin_pdf_page.value() != page_index + 1:
            self.viewer.spin_pdf_page.blockSignals(True)
            self.viewer.spin_pdf_page.setValue(page_index + 1)
            self.viewer.spin_pdf_page.blockSignals(False)

    def show_prev_page(self) -> None:
        if not self.current_pdf_attachment:
            return
        target = max(0, self.current_pdf_page - self.pdf_spread_pages)
        if target != self.current_pdf_page:
            self.load_pdf_page(self.current_pdf_attachment, target)

    def show_next_page(self) -> None:
        if not self.current_pdf_attachment or self.current_pdf_total <= 0:
            return
        target = self.current_pdf_page + self.pdf_spread_pages
        if target < self.current_pdf_total:
            self.load_pdf_page(self.current_pdf_attachment, target)

    def handle_page_wheel(self, steps: int) -> None:
        if not self.current_pdf_attachment or steps == 0:
            return
        # Wheel up (positive) moves backward; wheel down moves forward.
        target = self.current_pdf_page - int(steps) * self.pdf_spread_pages
        target = self._normalize_page(max(0, min(target, max(0, self.current_pdf_total - 1))))
        if target != self.current_pdf_page:
            # Entering the previous page from its bottom mirrors continuous PDF
            # readers; entering the next page starts at its top.
            self._pending_scroll_anchor = "bottom" if steps > 0 else "top"
            self._pending_scroll_ratios = None
            self.load_pdf_page(self.current_pdf_attachment, target)

    def handle_zoom_wheel(self, steps: int) -> None:
        if steps:
            self.change_pdf_zoom(int(steps) * 10)

    def change_spread_mode(self) -> None:
        if self.viewer is None:
            return
        spread_pages = int(self.viewer.combo_spread_mode.currentData() or 1)
        self.pdf_spread_pages = 2 if spread_pages == 2 else 1
        self.pdf_fit_mode = "page"
        self.current_pdf_page = self._normalize_page(self.current_pdf_page)
        if self.current_pdf_attachment:
            self.load_pdf_page(self.current_pdf_attachment, self.current_pdf_page)

    def change_pdf_zoom(self, delta: int) -> None:
        if not self.current_pdf_attachment:
            return
        previous_zoom = self.pdf_zoom_percent
        next_zoom = max(20, min(600, previous_zoom + int(delta)))
        if next_zoom == previous_zoom and self.pdf_fit_mode == "zoom":
            return
        self._pending_scroll_ratios = self._capture_scroll_ratios()
        self._pending_scroll_anchor = None
        self.pdf_fit_mode = "zoom"
        self.pdf_zoom_percent = next_zoom
        self.load_pdf_page()

    def fit_pdf_width(self) -> None:
        if not self.current_pdf_attachment:
            return
        self._pending_scroll_anchor = "top"
        self._pending_scroll_ratios = None
        self.pdf_fit_mode = "width"
        self.load_pdf_page()

    def fit_pdf_page(self) -> None:
        if not self.current_pdf_attachment:
            return
        self._pending_scroll_anchor = "top"
        self._pending_scroll_ratios = None
        self.pdf_fit_mode = "page"
        self.load_pdf_page()

    def rotate_pdf(self) -> None:
        if not self.current_pdf_attachment:
            return
        self.pdf_rotation = (self.pdf_rotation + 90) % 360
        self.load_pdf_page()

    def search_pdf_text(self) -> None:
        if self.viewer is None:
            return
        term = self.viewer.pdf_search_input.text().strip()
        if not self.current_pdf_path or not self.current_pdf_attachment:
            QMessageBox.information(self.ctx.window, "PDF 검색", "먼저 PDF 문서를 선택해 주세요.")
            return
        if not term:
            self._reset_pdf_search_state()
            self.load_pdf_page()
            return

        # Repeated Enter/Search on the same active search term advances to the next hit page.
        if (
            term == self.pdf_search_term
            and self.pdf_search_pages
            and not (self.pdf_search_worker and self.pdf_search_worker.isRunning())
        ):
            self.show_next_pdf_search_result()
            return

        if self.pdf_search_worker and self.pdf_search_worker.isRunning() and hasattr(
            self.pdf_search_worker, "request_cancel"
        ):
            self.pdf_search_worker.request_cancel()

        self.pdf_search_term = term
        cache_key = (str(self.current_pdf_attachment.seq), term)
        cached_search = self._pdf_search_cache.get(cache_key)
        if cached_search is not None:
            self._pdf_search_cache.move_to_end(cache_key)
            self._pdf_search_request_id += 1
            pages, total_hits = cached_search
            self.on_pdf_search_finished(
                self._pdf_search_request_id,
                self.current_pdf_attachment.seq,
                list(pages),
                total_hits,
            )
            return

        self._set_search_status("검색 중...")
        self.viewer.btn_pdf_search.setEnabled(False)
        self._pdf_search_request_id += 1
        request_id = self._pdf_search_request_id
        self.pdf_search_worker = self.ctx.track_worker(
            PDFTextSearchWorker(self.current_pdf_attachment.seq, str(self.current_pdf_path), term)
        )
        self.pdf_search_worker._sunrise_request_id = request_id
        self.pdf_search_worker._sunrise_search_term = term
        self.pdf_search_worker.finished_ok.connect(self._on_pdf_search_finished_signal)
        self.pdf_search_worker.failed.connect(self._on_pdf_search_failed_signal)
        self.pdf_search_worker.start()

    def _on_pdf_search_finished_signal(
        self, seq: str, pages: List[int], total_hits: int
    ) -> None:
        self.on_pdf_search_finished(
            int(getattr(self.sender(), "_sunrise_request_id", -1)),
            seq,
            pages,
            total_hits,
        )

    def _on_pdf_search_failed_signal(self, seq: str, message: str) -> None:
        self.on_pdf_search_failed(
            int(getattr(self.sender(), "_sunrise_request_id", -1)), seq, message
        )

    def on_pdf_search_text_changed(self, text: str) -> None:
        """Make the line-edit clear button remove the active search immediately."""
        if text.strip() or not self.pdf_search_term:
            return
        self._reset_pdf_search_state()
        if self.current_pdf_path and self.current_pdf_attachment:
            self.load_pdf_page()

    def on_pdf_search_finished(
        self,
        request_id: int,
        seq: str,
        pages: List[int],
        total_hits: int,
    ) -> None:
        if self.viewer is None:
            return
        if request_id != self._pdf_search_request_id:
            return
        if not self.current_pdf_attachment or seq != self.current_pdf_attachment.seq:
            return
        if self.pdf_search_term:
            cache_key = (str(seq), self.pdf_search_term)
            self._pdf_search_cache[cache_key] = (list(pages), int(total_hits))
            self._pdf_search_cache.move_to_end(cache_key)
            while len(self._pdf_search_cache) > self.MAX_SEARCH_CACHE:
                self._pdf_search_cache.popitem(last=False)
        self.viewer.btn_pdf_search.setEnabled(True)
        self.pdf_search_pages = list(pages)
        self.pdf_search_total_hits = total_hits
        self.pdf_search_index = 0 if pages else -1
        enabled = bool(pages)
        self.viewer.btn_pdf_search_prev.setEnabled(enabled and len(pages) > 1)
        self.viewer.btn_pdf_search_next.setEnabled(enabled and len(pages) > 1)
        if not pages:
            self._set_search_status("검색 결과 0건")
            self.load_pdf_page()
            return
        self._set_search_status(
            f"{total_hits}건 · 1/{len(pages)}페이지",
            f"전체 {total_hits}건 · 일치 페이지 1/{len(pages)}",
        )
        self.load_pdf_page(self.current_pdf_attachment, pages[0])

    def on_pdf_search_failed(self, request_id: int, seq: str, message: str) -> None:
        if self.viewer is None:
            return
        if request_id != self._pdf_search_request_id:
            return
        if self.current_pdf_attachment and seq != self.current_pdf_attachment.seq:
            return
        self.viewer.btn_pdf_search.setEnabled(True)
        self._set_search_status("검색 오류", message)
        QMessageBox.critical(self.ctx.window, "PDF 검색 오류", message)

    def _show_pdf_search_result(self, index: int) -> None:
        if not self.pdf_search_pages or not self.current_pdf_attachment:
            return
        self.pdf_search_index = index % len(self.pdf_search_pages)
        target_page = self.pdf_search_pages[self.pdf_search_index]
        self._set_search_status(
            f"{self.pdf_search_total_hits}건 · {self.pdf_search_index + 1}/{len(self.pdf_search_pages)}페이지",
            f"전체 {self.pdf_search_total_hits}건 · 일치 페이지 "
            f"{self.pdf_search_index + 1}/{len(self.pdf_search_pages)}",
        )
        self.load_pdf_page(self.current_pdf_attachment, target_page)

    def show_prev_pdf_search_result(self) -> None:
        if self.pdf_search_pages:
            self._show_pdf_search_result(self.pdf_search_index - 1)

    def show_next_pdf_search_result(self) -> None:
        if self.pdf_search_pages:
            self._show_pdf_search_result(self.pdf_search_index + 1)

    def shutdown(self) -> None:
        self.clean_pdf_cache(reset_view=False)
        if self.dialog is not None:
            self.dialog.close()
            self.dialog = None
            self.viewer = None
