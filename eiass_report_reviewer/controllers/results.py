# -*- coding: utf-8 -*-
from __future__ import annotations
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import List, Optional
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication, QGridLayout, QLabel, QMessageBox, QTableWidget, QTableWidgetItem, QWidget
from ..models import Attachment, Project, ProjectDetail
from ..progress_status import detail_project_status_text
from ..project_status import actual_original_state, classify_project_stage
from ..utils import (
    classify_original_attachment,
    clean_agency_display,
    clean_naver_map_address,
    decode_filename_text,
    extract_road_endpoint_addresses,
    extract_map_addresses_from_details,
    naver_map_search_url,
    normalize_space,
    original_document_stage_sort_key,
)
from ..constants import BASE_URL, EIASS_EXTERNAL_SERVICE_URLS, PUBLIC_DECISION_URLS, PUBLIC_DRAFT_URLS, PUBLIC_PROGRESS_URLS
from ..services.detail import DetailFetchService
from ..services.detail_cache import SHARED_DETAIL_CACHE
from ..services.original_status_verifier import OriginalStatusVerificationService
from ..services.result_export import export_projects_csv
from ..services.project_library import ProjectLibraryService
from ..services.recent_projects import RecentProjectsService
from .base import WindowController

class ResultsController(WindowController):

    def __init__(self, context):
        super().__init__(context)
        self._detail_request_id = 0
        self._detail_pending_key: str | None = None
        self.detail_service = DetailFetchService(max_workers=2, parent=context.window)
        self.detail_service.finished_ok.connect(self._on_detail_finished_request)
        self.detail_service.failed.connect(self._on_detail_failed_request)
        self.original_verifier = OriginalStatusVerificationService(max_workers=2, parent=context.window)
        self.original_verifier.verified.connect(self._on_original_verified)
        self.original_verifier.failed.connect(self._on_original_verification_failed)
        self.original_verifier.batch_finished.connect(self._on_original_batch_finished)
        self._verification_generation = 0
        self.original_verifier.activate_generation(self._verification_generation)
        self._original_pending_keys: set[str] = set()
        self._original_scope_keys: set[str] = set()
        self._visible_rows_by_project_key: dict[str, tuple[QTableWidget, int]] = {}
        self.project_library = ProjectLibraryService()
        self.recent_projects = RecentProjectsService()
        self._my_projects_dialog = None

    def reset_for_new_search(self) -> None:
        """Invalidate detail/original checks belonging to the previous result set."""
        self._detail_request_id += 1
        self._detail_pending_key = None
        self._verification_generation += 1
        self.original_verifier.activate_generation(self._verification_generation)
        self._original_pending_keys.clear()
        self._original_scope_keys.clear()
        self._visible_rows_by_project_key.clear()

    def close_tab(self, index: int) -> None:
        if index < 0:
            return
        widget = self.ctx.views.results.tabs.widget(index)
        if widget is not None:
            self._visible_rows_by_project_key = {
                key: value
                for key, value in self._visible_rows_by_project_key.items()
                if value[0] is not widget
            }
        self.ctx.views.results.tabs.removeTab(index)
        self._refresh_result_pager()
        if self.ctx.views.results.tabs.count() == 0:
            self.ctx.views.results.show_empty_state()
            self.ctx.views.search.set_search_status(
                '▶ 열린 결과 탭이 없습니다. 다시 조회하면 결과가 생성됩니다.'
            )
            self.ctx.views.results.status_label.setText(
                '▶ 열린 결과 탭이 없습니다. 다시 조회하면 결과가 생성됩니다.'
            )

    def _current_result_type(self) -> Optional[str]:
        widget = self.ctx.views.results.tabs.currentWidget()
        for type_name, table in self.ctx.views.results.tab_tables.items():
            if table is widget:
                return type_name
        return None

    def _result_total_pages(self, type_name: str) -> int:
        return self.ctx.result_pages.total_pages(type_name)

    @staticmethod
    def _table_project_keys(table: QTableWidget) -> List[str]:
        keys: List[str] = []
        for row in range(table.rowCount()):
            item = table.item(row, 1)
            project = item.data(Qt.UserRole) if item else None
            if isinstance(project, Project):
                keys.append(project.key)
        return keys

    def _reindex_visible_table(self, table: QTableWidget) -> None:
        """Keep status/detail updates O(1) for the currently rendered page."""
        self._visible_rows_by_project_key = {
            key: value
            for key, value in self._visible_rows_by_project_key.items()
            if value[0] is not table
        }
        for row in range(table.rowCount()):
            item = table.item(row, 1)
            project = item.data(Qt.UserRole) if item else None
            if isinstance(project, Project):
                self._visible_rows_by_project_key[project.key] = (table, row)

    def _visible_project_row(self, project: Project) -> tuple[QTableWidget, int] | None:
        cached = self._visible_rows_by_project_key.get(project.key)
        if cached is not None:
            table, row = cached
            if 0 <= row < table.rowCount():
                item = table.item(row, 1)
                row_project = item.data(Qt.UserRole) if item else None
                if isinstance(row_project, Project) and row_project.key == project.key:
                    return cached

        # The fallback also repairs a stale index after a tab/page mutation.
        for table in self.ctx.views.results.tab_tables.values():
            for row in range(table.rowCount()):
                item = table.item(row, 1)
                row_project = item.data(Qt.UserRole) if item else None
                if isinstance(row_project, Project) and row_project.key == project.key:
                    self._visible_rows_by_project_key[project.key] = (table, row)
                    return table, row
        return None

    def _render_result_page(self, type_name: str) -> None:
        table = self.ctx.views.results.tab_tables[type_name]
        self.ctx.result_pages.set_page(type_name, self.ctx.result_pages.current_page(type_name))
        projects = self.ctx.result_pages.page_items(type_name)
        page_offset = (self.ctx.result_pages.current_page(type_name) - 1) * self.ctx.result_pages.page_size
        desired_keys = [project.key for project in projects]
        existing_keys = self._table_project_keys(table)
        selected_key = (
            self.ctx.state.current_project.key
            if isinstance(self.ctx.state.current_project, Project)
            else None
        )
        if existing_keys == desired_keys:
            rows_need_resize = False
            displayed_projects = []
            for row in range(table.rowCount()):
                item = table.item(row, 1)
                displayed = item.data(Qt.UserRole) if item else None
                displayed_projects.append(displayed)
            if any(
                not isinstance(displayed, Project) or displayed != project
                for displayed, project in zip(displayed_projects, projects)
            ):
                table.blockSignals(True)
                table.setUpdatesEnabled(False)
                try:
                    for row, project in enumerate(projects):
                        self._set_project_row(table, row, project, page_offset + row + 1)
                    if selected_key and selected_key in desired_keys:
                        sel_row = desired_keys.index(selected_key)
                        if hasattr(table, "clearSelection"):
                            table.clearSelection()
                        if hasattr(table, "setCurrentCell"):
                            table.setCurrentCell(sel_row, 1)
                        table.selectRow(sel_row)
                finally:
                    table.setUpdatesEnabled(True)
                    table.blockSignals(False)
                rows_need_resize = True
                self._reindex_visible_table(table)
            elif not all(
                self._visible_rows_by_project_key.get(k) == (table, r)
                for r, k in enumerate(existing_keys)
            ):
                self._reindex_visible_table(table)
            if rows_need_resize:
                self._autosize_result_tables(table)
            self._schedule_original_verification(projects)
            return

        rows_need_resize = True
        delta_append_start = -1
        table.blockSignals(True)
        table.setUpdatesEnabled(False)
        try:
            # When a server page adds rows to the visible first UI page, append
            # only the delta. Otherwise rebuild the current 50-row page once.
            if existing_keys and desired_keys[:len(existing_keys)] == existing_keys:
                start = len(existing_keys)
                delta_append_start = start
                table.setRowCount(len(projects))
                for row in range(start, len(projects)):
                    self._set_project_row(table, row, projects[row], page_offset + row + 1)
            else:
                table.clearContents()
                table.setRowCount(len(projects))
                for row, project in enumerate(projects):
                    self._set_project_row(table, row, project, page_offset + row + 1)
            if selected_key and selected_key in desired_keys:
                sel_row = desired_keys.index(selected_key)
                if hasattr(table, "clearSelection"):
                    table.clearSelection()
                if hasattr(table, "setCurrentCell"):
                    table.setCurrentCell(sel_row, 1)
                table.selectRow(sel_row)
        finally:
            table.setUpdatesEnabled(True)
            table.blockSignals(False)
        if delta_append_start >= 0:
            for row in range(delta_append_start, len(projects)):
                self._visible_rows_by_project_key[projects[row].key] = (table, row)
        else:
            self._reindex_visible_table(table)
        if rows_need_resize:
            self._autosize_result_tables(table)
        self._schedule_original_verification(projects)

    def _refresh_result_pager(self) -> None:
        type_name = self._current_result_type()
        if not type_name:
            self.ctx.views.results.spin_result_page.blockSignals(True)
            self.ctx.views.results.spin_result_page.setRange(1, 1)
            self.ctx.views.results.spin_result_page.setValue(1)
            self.ctx.views.results.spin_result_page.blockSignals(False)
            self.ctx.views.results.lbl_result_page.setText('1 / 1 페이지')
            self.ctx.views.results.btn_result_prev.setEnabled(False)
            self.ctx.views.results.btn_result_next.setEnabled(False)
            return
        total_pages = self._result_total_pages(type_name)
        page = self.ctx.result_pages.current_page(type_name)
        self.ctx.views.results.spin_result_page.blockSignals(True)
        self.ctx.views.results.spin_result_page.setRange(1, total_pages)
        self.ctx.views.results.spin_result_page.setValue(page)
        self.ctx.views.results.spin_result_page.blockSignals(False)
        total_count = self.ctx.result_pages.total_count(type_name)
        self.ctx.views.results.lbl_result_page.setText(f'{page} / {total_pages} 페이지 · 총 {total_count:,}건')
        self.ctx.views.results.btn_result_prev.setEnabled(page > 1)
        self.ctx.views.results.btn_result_next.setEnabled(page < total_pages)

    def on_result_tab_changed(self, _index: int) -> None:
        self._refresh_result_pager()
        cur_type = self._current_result_type()
        if (
            self.ctx.state.current_project is not None
            and cur_type
            and self.ctx.state.current_project.type != cur_type
        ):
            active_table = self.ctx.views.results.tabs.currentWidget()
            if (
                active_table is not None
                and hasattr(active_table, "rowCount")
                and active_table.rowCount() > 0
            ):
                cur_row = active_table.currentRow() if hasattr(active_table, "currentRow") else -1
                if cur_row < 0 or cur_row >= active_table.rowCount():
                    if hasattr(active_table, "clearSelection"):
                        active_table.clearSelection()
                    if hasattr(active_table, "setCurrentCell"):
                        active_table.setCurrentCell(0, 1)
                    active_table.selectRow(0)
                self.on_project_selected(active_table)

    def on_result_page_size_changed(self, _index: int = 0) -> None:
        combo = getattr(self.ctx.views.results, "combo_result_page_size", None)
        if combo is None:
            return
        digits = "".join(ch for ch in str(combo.currentText() or "") if ch.isdigit())
        new_size = int(digits) if digits.isdigit() and int(digits) in (10, 20, 30, 40, 50) else 50
        self.ctx.result_pages.page_size = new_size
        type_name = self._current_result_type()
        if not type_name:
            return
        self.ctx.result_pages.set_page(type_name, 1)
        self._render_result_page(type_name)
        self._refresh_result_pager()

    def on_result_page_changed(self, page: int) -> None:
        type_name = self._current_result_type()
        if not type_name:
            return
        self.ctx.result_pages.set_page(type_name, page)
        self._render_result_page(type_name)
        self._refresh_result_pager()

    def show_result_prev_page(self) -> None:
        type_name = self._current_result_type()
        if type_name and self.ctx.result_pages.current_page(type_name) > 1:
            self.ctx.views.results.spin_result_page.setValue(self.ctx.result_pages.current_page(type_name) - 1)

    def show_result_next_page(self) -> None:
        type_name = self._current_result_type()
        if not type_name:
            return
        current = self.ctx.result_pages.current_page(type_name)
        if current < self._result_total_pages(type_name):
            self.ctx.views.results.spin_result_page.setValue(current + 1)

    def _autosize_result_tables(self, table: QTableWidget | None = None) -> None:
        """열 너비는 고정 정책을 유지하고, 사업명 행 높이만 내용에 맞춘다."""
        if table is not None and table.rowCount():
            schedule = getattr(table, "schedule_row_resize", None)
            if callable(schedule):
                schedule()
            else:
                table.resizeRowsToContents()

    def _set_project_row(self, table: QTableWidget, row: int, project: Project, display_number: int | None = None) -> None:
        # v4.6.1 removes the visual sequence/original-state columns so the
        # project name owns the reclaimed horizontal space. ``display_number``
        # remains in the private signature only to keep pagination callers small.
        chk = QTableWidgetItem()
        chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
        chk.setCheckState(Qt.Checked if project.key in self.ctx.state.checked_project_keys else Qt.Unchecked)
        chk.setTextAlignment(Qt.AlignCenter)
        chk.setData(Qt.UserRole, project)
        table.setItem(row, 0, chk)

        name_item = QTableWidgetItem(project.name)
        name_item.setData(Qt.UserRole, project)
        name_item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        name_item.setToolTip("\n".join(part for part in (
            project.name,
            f"EIASS 진행현황: {project.status}" if project.status else "EIASS 진행현황: 미표시",
            f"협의완료일: {project.completion_date}" if getattr(project, "completion_date", "") and project.completion_date != "-" else "",
            f"기후변화영향평가: {project.climate_eia}" if getattr(project, "climate_eia", "") and project.climate_eia != "-" else "",
            f"공청회 일정: {project.hearing_schedule}" if getattr(project, "hearing_schedule", "") and project.hearing_schedule != "-" else "",
        ) if part))
        table.setItem(row, 1, name_item)

        agency_display = clean_agency_display(project.agency)
        agency_item = QTableWidgetItem(agency_display)
        agency_item.setData(Qt.UserRole, project)
        agency_item.setTextAlignment(Qt.AlignCenter)
        agency_item.setToolTip(agency_display if agency_display == project.agency else project.agency)
        table.setItem(row, 2, agency_item)

        date_item = QTableWidgetItem(project.date)
        date_item.setData(Qt.UserRole, project)
        date_item.setTextAlignment(Qt.AlignCenter)
        date_item.setToolTip(project.date)
        table.setItem(row, 3, date_item)

        raw_status_item = QTableWidgetItem(project.status or "미표시")
        raw_status_item.setData(Qt.UserRole, project)
        raw_status_item.setTextAlignment(Qt.AlignCenter)
        raw_status_item.setToolTip(project.status or "EIASS 검색목록에 진행현황이 표시되지 않았습니다.")
        table.setItem(row, 4, raw_status_item)

    def _schedule_original_verification(
        self, projects: List[Project], *, force_after_search: bool = False
    ) -> None:
        search_controller = self.ctx.controllers.search
        worker = getattr(search_controller, "search_worker", None)
        if not force_after_search and worker is not None and worker.isRunning():
            # 상세조건 검색과 원문 확인이 같은 EIASS 요청 슬롯을 경쟁하지 않게 한다.
            return
        scope_keys = {project.key for project in projects}
        # A page switch invalidates callbacks for the previous visible page.
        # A growing first page (progressive search results) is kept in the same
        # scope so already-running checks are not needlessly duplicated.
        if self._original_scope_keys and not self._original_scope_keys.issubset(scope_keys):
            self._verification_generation += 1
            self.original_verifier.activate_generation(self._verification_generation)
            self._original_pending_keys.clear()
        self._original_scope_keys = scope_keys
        pending: List[Project] = []
        for project in projects:
            if project.key in self.ctx.state.original_state_cache:
                continue
            cached = self.ctx.state.detail_cache.get(project.key)
            if cached is not None:
                c_det, _c_atts = cached
                c_name = c_det.details.get("사 업 명") or c_det.details.get("사업명") or ""
                if c_name and project.name and c_name != project.name:
                    cached = None
            if cached is None:
                shared = SHARED_DETAIL_CACHE.get(project)
                if shared is not None:
                    cached = (shared[0], list(shared[1]))
                    self.ctx.state.detail_cache[project.key] = cached
            if cached is not None:
                detail, attachments = cached
                self._update_project_original_state(project, detail, list(attachments))
                continue
            if project.key in self._original_pending_keys:
                continue
            self._original_pending_keys.add(project.key)
            pending.append(project)
        if not pending:
            return
        generation = self._verification_generation
        submitted = self.original_verifier.submit_many(generation, pending, self.ctx.make_config())
        if submitted:
            self.ctx.views.search.set_search_status(
                f"원문 상태: … 확인 중 {submitted}건  /  ○  /  ×"
            )

    def schedule_visible_original_verification(self) -> None:
        """검색 종료 후 현재 보이는 한 페이지의 원문 상태만 확인한다."""
        type_name = self._current_result_type()
        if type_name:
            self._schedule_original_verification(
                self.ctx.result_pages.page_items(type_name),
                force_after_search=True,
            )

    def _on_original_verified(
        self,
        generation: int,
        project: Project,
        detail: ProjectDetail,
        attachments: List[Attachment],
    ) -> None:
        if generation != self._verification_generation:
            return
        self._original_pending_keys.discard(project.key)
        self.ctx.state.detail_cache[project.key] = (detail, list(attachments))
        self._update_project_original_state(project, detail, attachments)
        if (
            self.ctx.state.current_project is not None
            and self.ctx.state.current_project.key == project.key
            and (not self.ctx.state.current_project.name or self.ctx.state.current_project.name == project.name)
            and self.ctx.state.current_detail is None
        ):
            self._detail_request_id += 1
            self._detail_pending_key = None
            self.on_detail_finished(project, detail, list(attachments))

    def _on_original_verification_failed(
        self, generation: int, project: Project, message: str
    ) -> None:
        if generation != self._verification_generation:
            return
        self._original_pending_keys.discard(project.key)
        self._mark_project_original_state_unresolved(project, message)

    def _on_original_batch_finished(self, generation: int, success: int, failed: int) -> None:
        if generation != self._verification_generation:
            return
        if failed:
            self.ctx.views.search.set_search_status(
                f"원문 상태: … 미확정 {failed}건  /  ○ 확인 {success}건  /  ×"
            )
        else:
            self.ctx.views.search.set_search_status(
                "원문 상태: … 확인 전  /  ○  /  ×"
            )

    def export_results(self, scope: str) -> None:
        if scope == "current":
            type_name = self._current_result_type()
            projects = list(self.ctx.result_pages.items_by_type.get(type_name or "", []))
            label = type_name or "현재탭"
        else:
            projects = list(self.ctx.state.search_results)
            label = "전체"
        if not projects:
            QMessageBox.information(self.ctx.window, "검색결과 내보내기", "내보낼 검색결과가 없습니다.")
            return
        from PyQt5.QtWidgets import QFileDialog
        default_name = f"Sunrise_EIASS_{label}_{datetime.now().strftime('%Y%m%d_%H%M')}.csv"
        default_path = self.ctx.state.download_path / default_name
        filename, _selected = QFileDialog.getSaveFileName(
            self.ctx.window,
            "검색결과 CSV 저장",
            str(default_path),
            "CSV 파일 (*.csv)",
        )
        if not filename:
            return
        try:
            output = export_projects_csv(Path(filename), projects, self.ctx.state.original_state_cache)
        except (OSError, ValueError) as exc:
            QMessageBox.critical(
                self.ctx.window,
                "검색결과 내보내기 실패",
                f"CSV 파일을 저장하지 못했습니다. 저장 경로와 파일 권한을 확인해 주세요.\n\n{exc}",
            )
            return
        QMessageBox.information(
            self.ctx.window,
            "검색결과 내보내기 완료",
            f"Excel 호환 UTF-8 CSV {len(projects):,}건을 저장했습니다.\n\n{output}",
        )

    def _checked_projects(self) -> List[Project]:
        return [
            project for project in self.ctx.state.search_results
            if project.key in self.ctx.state.checked_project_keys
        ]

    def save_checked_projects_to_library(self) -> None:
        """Compatibility entry point: checked projects are now favorites."""
        self.add_checked_projects_to_favorites()

    def add_checked_projects_to_favorites(self) -> None:
        projects = self._checked_projects()
        if not projects:
            QMessageBox.information(self.ctx.window, "즐겨찾기", "즐겨찾기에 추가할 사업을 검색목록에서 체크해 주세요.")
            return
        try:
            entries = self.project_library.save_projects(projects, "즐겨찾기")
        except OSError as exc:
            QMessageBox.critical(
                self.ctx.window,
                "즐겨찾기 저장 실패",
                f"즐겨찾기를 저장하지 못했습니다. 파일 권한과 디스크 공간을 확인해 주세요.\n\n{exc}",
            )
            return
        self._refresh_favorite_button()
        self._refresh_my_projects_dialog()
        QMessageBox.information(
            self.ctx.window, "즐겨찾기",
            f"체크한 사업 {len(projects):,}건을 즐겨찾기에 추가했습니다.\n"
            f"현재 즐겨찾기: {len(entries):,}건",
        )

    def toggle_current_favorite(self) -> None:
        project = self.ctx.state.current_project
        if not isinstance(project, Project):
            return
        self._toggle_favorite(project)

    def _toggle_favorite(self, project: Project) -> None:
        try:
            if self.project_library.contains(project):
                self.project_library.remove_keys([project.key])
            else:
                self.project_library.save_projects([project], "즐겨찾기")
        except OSError as exc:
            QMessageBox.critical(
                self.ctx.window,
                "즐겨찾기 변경 실패",
                f"즐겨찾기를 변경하지 못했습니다. 파일 권한과 디스크 공간을 확인해 주세요.\n\n{exc}",
            )
            return
        self._refresh_favorite_button()
        self._refresh_my_projects_dialog()

    def _refresh_favorite_button(self) -> None:
        project = self.ctx.state.current_project
        button = self.ctx.views.detail.btn_favorite
        if not isinstance(project, Project):
            button.setEnabled(False)
            button.setText("즐겨찾기 추가")
            return
        favorite = self.project_library.contains(project)
        button.setEnabled(True)
        button.setText("즐겨찾기 해제" if favorite else "즐겨찾기 추가")

    def _refresh_my_projects_dialog(self) -> None:
        dialog = self._my_projects_dialog
        if dialog is None:
            return
        try:
            dialog.set_entries(self.project_library.load(), self.recent_projects.load())
        except RuntimeError:
            self._my_projects_dialog = None

    def show_my_projects(self) -> None:
        from ..ui.widgets.my_projects_dialog import MyProjectsDialog

        dialog = self._my_projects_dialog
        if dialog is None:
            dialog = MyProjectsDialog(self.ctx.window)
            dialog.project_open_requested.connect(self._open_project_from_my_projects)
            dialog.favorite_toggle_requested.connect(self._toggle_favorite)
            dialog.export_favorites_requested.connect(self.export_project_library)
            dialog.clear_recent_requested.connect(self.clear_recent_projects)
            dialog.finished.connect(lambda _result: setattr(self, "_my_projects_dialog", None))
            self._my_projects_dialog = dialog
        dialog.set_entries(self.project_library.load(), self.recent_projects.load())
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _open_project_from_my_projects(self, project: Project) -> None:
        self.open_project(project)

    def clear_recent_projects(self) -> None:
        if not self.recent_projects.load():
            return
        reply = QMessageBox.question(
            self.ctx.window,
            "최근 검색사업",
            "최근 검색사업 목록을 모두 비우시겠습니까?\n즐겨찾기는 삭제되지 않습니다.",
            QMessageBox.Yes | QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        try:
            self.recent_projects.clear()
        except OSError as exc:
            QMessageBox.critical(
                self.ctx.window,
                "최근 검색사업 삭제 실패",
                f"최근 목록을 저장하지 못했습니다. 파일 권한과 디스크 공간을 확인해 주세요.\n\n{exc}",
            )
            return
        self._refresh_my_projects_dialog()

    def export_project_library(self) -> None:
        entries = self.project_library.load()
        if not entries:
            QMessageBox.information(self.ctx.window, "즐겨찾기", "내보낼 즐겨찾기 사업이 없습니다.")
            return
        from PyQt5.QtWidgets import QFileDialog
        default_path = self.ctx.state.download_path / (
            f"Sunrise_EIASS_즐겨찾기_{datetime.now().strftime('%Y%m%d_%H%M')}.csv"
        )
        filename, _selected = QFileDialog.getSaveFileName(
            self.ctx.window, "즐겨찾기 CSV 저장", str(default_path), "CSV 파일 (*.csv)"
        )
        if not filename:
            return
        try:
            output = self.project_library.export_csv(Path(filename))
        except OSError as exc:
            QMessageBox.critical(
                self.ctx.window,
                "즐겨찾기 내보내기 실패",
                f"즐겨찾기 CSV를 저장하지 못했습니다. 저장 경로와 파일 권한을 확인해 주세요.\n\n{exc}",
            )
            return
        QMessageBox.information(
            self.ctx.window, "즐겨찾기",
            f"즐겨찾기 사업 {len(entries):,}건을 저장했습니다.\n\n{output}",
        )

    def add_project_to_table(self, table: QTableWidget, project: Project) -> None:
        row = table.rowCount()
        table.setRowCount(row + 1)
        self._set_project_row(table, row, project, row + 1)

    def on_project_check_changed(self, table: QTableWidget, item: QTableWidgetItem) -> None:
        if item.column() != 0:
            return
        project_item = table.item(item.row(), 1)
        project = project_item.data(Qt.UserRole) if project_item else None
        if not isinstance(project, Project):
            return
        if item.checkState() == Qt.Checked:
            self.ctx.state.checked_project_keys.add(project.key)
        else:
            self.ctx.state.checked_project_keys.discard(project.key)

    def on_project_clicked(self, table: QTableWidget, row: int = -1, column: int = -1) -> None:
        if row >= 0:
            table.blockSignals(True)
            try:
                if hasattr(table, "clearSelection"):
                    table.clearSelection()
                if hasattr(table, "setCurrentCell"):
                    table.setCurrentCell(row, max(1, column) if column >= 0 else 1)
                table.selectRow(row)
            finally:
                table.blockSignals(False)
            project_item = (
                table.item(row, 1)
                or (table.item(row, column) if column >= 0 else None)
                or table.item(row, 0)
            )
            project = project_item.data(Qt.UserRole) if project_item is not None else None
            if isinstance(project, Project):
                self.open_project(project)
                return
        self.on_project_selected(table)

    def _show_project_snapshot(self, project: Project) -> None:
        """Show list-derived overview immediately while the full detail page loads."""
        panel = self.ctx.views.detail
        panel.setUpdatesEnabled(False)
        try:
            panel.clear_detail_rows()
            panel.lbl_project_name.setText(project.name or "사업명 미상")
            classification = classify_project_stage(project.status, project.type)
            rows = [
                ("사업명", project.name or "-"),
                ("협의기관", clean_agency_display(project.agency) or "-"),
                ("목록 표시일", project.date or "-"),
                ("EIASS 진행현황", project.status or "확인 중"),
                ("진행단계 분류", classification.stage_label),
                ("원문 상태", self.ctx.state.original_state_cache.get(project.key, (classification.original_state, ""))[0]),
            ]
            for key, value in rows:
                label = QLabel(value)
                label.setTextInteractionFlags(Qt.TextSelectableByMouse)
                label.setWordWrap(True)
                label.setMinimumWidth(0)
                panel.detail_form.addRow(f"<b>{key} :</b>", label)
        finally:
            panel.setUpdatesEnabled(True)
        self._refresh_detail_geometry()

    def _refresh_detail_geometry(self) -> None:
        """Keep the overview content-driven and give documents the remainder."""
        detail = self.ctx.views.detail
        refresh = getattr(detail, "refresh_content_geometry", None)
        if callable(refresh):
            refresh()
        reflow = getattr(self.ctx.window, "reflow_right_panel", None)
        if callable(reflow):
            reflow()

    def _update_project_original_state(
        self, project: Project, detail: ProjectDetail, attachments: List[Attachment]
    ) -> None:
        """Cache original-document state and refresh visible agency/status metadata."""
        state_text, reason = actual_original_state(len(attachments), detail.availability_message)
        self.ctx.state.original_state_cache[project.key] = (state_text, reason)
        detail_agency = clean_agency_display(detail.details.get("협의기관", ""))
        detail_type_code = (
            "A" if project.view_type == "after" else
            "E" if project.view_type == "eia" else
            "P" if project.type == "사전환경성검토" else
            "M" if project.type == "소규모환경영향평가" else "S"
        )
        resolved_status = detail_project_status_text(detail, detail_type_code)
        target = self._visible_project_row(project)
        if target is None:
            return
        table, row = target
        raw_status_item = table.item(row, 4)
        if raw_status_item is None:
            raw_status_item = QTableWidgetItem()
            table.setItem(row, 4, raw_status_item)
        raw_status_item.setText(resolved_status or project.status or "미표시")
        raw_status_item.setToolTip(resolved_status or project.status or "상세정보에서도 진행현황을 확인하지 못했습니다.")
        raw_status_item.setTextAlignment(Qt.AlignCenter)
        if detail_agency and detail_agency != "-":
            agency_item = table.item(row, 2)
            if agency_item is None:
                agency_item = QTableWidgetItem()
                table.setItem(row, 2, agency_item)
            agency_item.setText(detail_agency)
            agency_item.setToolTip(detail_agency)
            agency_item.setTextAlignment(Qt.AlignCenter)
        detail_date = detail.details.get("접 수 일") or detail.details.get("조사년도") or ""
        if detail_date and detail_date != "-":
            date_item = table.item(row, 3)
            if date_item is not None and date_item.text() in {"", "-"}:
                date_item.setText(detail_date)
                date_item.setToolTip(detail_date)

    def _mark_project_original_state_unresolved(self, project: Project, message: str) -> None:
        """No list cell is mutated because v4.6.1 hides original-state from results."""
        return

    def on_project_selected(self, table: QTableWidget) -> None:
        items = table.selectedItems() if hasattr(table, "selectedItems") else []
        cur_row = table.currentRow() if hasattr(table, "currentRow") else -1
        if 0 <= cur_row < table.rowCount() and (not items or any(it.row() == cur_row for it in items)):
            row = cur_row
        elif items:
            row = items[-1].row()
        else:
            row = cur_row
        if row < 0:
            return
        project_item = table.item(row, 1) or table.item(row, 0)
        if project_item is None:
            return
        project = project_item.data(Qt.UserRole)
        if not isinstance(project, Project):
            return
        self.open_project(project)

    def open_project(self, project: Project) -> None:
        """Open one project from results, favorites, or recent history."""
        if (
            self._detail_pending_key == project.key
            and self.ctx.state.current_project is not None
            and self.ctx.state.current_project.key == project.key
            and self.ctx.state.current_project.name == project.name
        ):
            self.ctx.views.documents.lbl_progress_status.setText(
                '▶ 같은 사업의 상세정보를 이미 조회 중입니다.'
            )
            return
        try:
            self.recent_projects.record(project)
        except OSError:
            pass
        previous_project = self.ctx.state.current_project
        if (
            previous_project is None
            or previous_project.key != project.key
            or previous_project.name != project.name
        ):
            self.ctx.controllers.require_pdf().clean_pdf_cache()
            self.ctx.state.current_detail = None
            self.ctx.state.current_attachments.clear()
        self.ctx.views.detail.btn_map_search.setEnabled(False)
        if hasattr(self.ctx.views.detail, "btn_open_eiass"):
            self.ctx.views.detail.btn_open_eiass.setEnabled(True)
        self.ctx.state.current_project = project
        self._refresh_favorite_button()
        self._refresh_my_projects_dialog()
        self._detail_request_id += 1
        request_id = self._detail_request_id

        cache_lookup_key = project.key
        cached = self.ctx.state.detail_cache.get(cache_lookup_key)
        if cached is not None:
            cached_detail, _cached_atts = cached
            cached_name = cached_detail.details.get("사 업 명") or cached_detail.details.get("사업명") or ""
            if cached_name and project.name and cached_name != project.name:
                cached = None
        if cached is None:
            shared = SHARED_DETAIL_CACHE.get(project)
            if shared is not None:
                cached = (shared[0], list(shared[1]))
                self.ctx.state.detail_cache[cache_lookup_key] = cached
        if cached is not None:
            self._detail_pending_key = None
            detail, attachments = cached
            self.on_detail_finished(project, detail, list(attachments))
            self.ctx.views.documents.lbl_progress_status.setText(
                f"▶ 캐시에서 상세정보·첨부문서 {len(attachments)}건 즉시 로드"
            )
            return
        self.ctx.views.documents.doc_table.setRowCount(0)
        self.ctx.views.documents.filter_bar.set_options([])
        self.ctx.views.documents.availability_frame.hide()
        self.ctx.views.documents.lbl_availability.hide()
        self.ctx.views.documents.btn_open_progress.hide()
        if hasattr(self.ctx.views.documents, "btn_open_public_decision"):
            self.ctx.views.documents.btn_open_public_decision.hide()
        self.ctx.views.documents.btn_open_public_draft.hide()
        if hasattr(self.ctx.views.documents, "btn_open_hearing"):
            self.ctx.views.documents.btn_open_hearing.hide()
        self._show_project_snapshot(project)
        status_suffix = f" ({project.status})" if project.status else ""
        self.ctx.views.documents.lbl_progress_status.setText(f'▶ 상세정보·원문 목록 조회 중{status_suffix}')
        self._detail_pending_key = project.key
        self.detail_service.submit(request_id, project, self.ctx.make_config())

    def _on_detail_finished_request(
        self,
        request_id: int,
        project: Project,
        detail: ProjectDetail,
        attachments: List[Attachment],
    ) -> None:
        if request_id != self._detail_request_id:
            return
        self._detail_pending_key = None
        self.on_detail_finished(project, detail, attachments)

    def _on_detail_failed_request(self, request_id: int, project: Project, message: str) -> None:
        if request_id != self._detail_request_id:
            return
        self._detail_pending_key = None
        self.on_detail_failed(project, message)

    @staticmethod
    def _detail_value_widget(key: str, value: str) -> QWidget | QLabel:
        """Create an aligned detail widget, with endpoint rows for road locations."""
        normalized_key = normalize_space(key)
        normalized_value = normalize_space(value)
        if "사업위치" in normalized_key:
            start_address, end_address = extract_road_endpoint_addresses(normalized_value)
            if start_address and end_address:
                container = QWidget()
                grid = QGridLayout(container)
                grid.setContentsMargins(0, 0, 0, 0)
                grid.setHorizontalSpacing(8)
                grid.setVerticalSpacing(4)
                for row, (label_text, address) in enumerate((
                    ("시점", clean_naver_map_address(start_address) or start_address),
                    ("종점", clean_naver_map_address(end_address) or end_address),
                )):
                    head = QLabel(f"<b>{label_text} :</b>")
                    head.setAlignment(Qt.AlignRight | Qt.AlignTop)
                    head.setMinimumWidth(42)
                    body = QLabel(address)
                    body.setTextInteractionFlags(Qt.TextSelectableByMouse)
                    body.setWordWrap(True)
                    body.setMinimumWidth(0)
                    grid.addWidget(head, row, 0, alignment=Qt.AlignTop)
                    grid.addWidget(body, row, 1)
                grid.setColumnStretch(1, 1)
                return container

        label = QLabel(value)
        label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        label.setWordWrap(True)
        label.setMinimumWidth(0)
        return label

    def on_detail_finished(self, project: Project, detail: ProjectDetail, attachments: List[Attachment]) -> None:
        if (
            not self.ctx.state.current_project
            or project.key != self.ctx.state.current_project.key
            or (project.name and self.ctx.state.current_project.name and project.name != self.ctx.state.current_project.name)
        ):
            return
        self.ctx.state.current_detail = detail
        self.ctx.state.detail_cache[project.key] = (detail, list(attachments))
        self._update_project_original_state(project, detail, attachments)
        detail_panel = self.ctx.views.detail
        detail_panel.lbl_project_name.setText(project.name or "사업명 미상")
        detail_panel.setUpdatesEnabled(False)
        try:
            detail_panel.clear_detail_rows()
            for key, value in detail.details.items():
                detail_panel.detail_form.addRow(
                    f'<b>{key} :</b>',
                    self._detail_value_widget(str(key), str(value)),
                )
        finally:
            detail_panel.setUpdatesEnabled(True)

        documents = self.ctx.views.documents
        self.ctx.views.detail.btn_map_search.setEnabled(bool(self._extract_map_addresses(detail.details)))
        if hasattr(self.ctx.views.detail, "btn_open_eiass"):
            self.ctx.views.detail.btn_open_eiass.setEnabled(True)
        availability = detail.availability_message or ""
        public_links = dict(detail.public_links or {})
        status_compact = normalize_space(project.status or "").replace(" ", "")
        is_draft_or_ongoing = any(
            tok in status_compact for tok in ("초안", "진행", "접수", "검토중", "검토의뢰", "보완")
        ) and not any(tok in status_compact for tok in ("본협의(완료)", "변경협의(완료)", "승인완료"))
        if is_draft_or_ongoing and not public_links:
            if PUBLIC_PROGRESS_URLS.get(project.type):
                public_links["협의진행현황"] = PUBLIC_PROGRESS_URLS[project.type]
            if PUBLIC_DECISION_URLS.get(project.type):
                public_links["결정내용 공개"] = PUBLIC_DECISION_URLS[project.type]
            if PUBLIC_DRAFT_URLS.get(project.type):
                public_links["평가서 초안 공람"] = PUBLIC_DRAFT_URLS[project.type]
        show_public_nav = bool(public_links and (not attachments or is_draft_or_ongoing))
        documents.lbl_availability.setText(availability)
        documents.lbl_availability.setVisible(bool(availability) and not attachments)
        documents.btn_open_progress.setVisible(show_public_nav and "협의진행현황" in public_links)
        if hasattr(documents, "btn_open_public_decision"):
            documents.btn_open_public_decision.setVisible(show_public_nav and "결정내용 공개" in public_links)
        documents.btn_open_public_draft.setVisible(show_public_nav and "평가서 초안 공람" in public_links)
        if hasattr(documents, "btn_open_hearing"):
            documents.btn_open_hearing.hide()
        documents.availability_frame.setVisible((bool(availability) and not attachments) or show_public_nav)
        self.populate_attachments(attachments)
        if attachments:
            documents.lbl_progress_status.setText(f'▶ 첨부문서 {len(attachments)}건 로드 완료')
        elif availability:
            documents.lbl_progress_status.setText('▶ 사업개요 조회 완료 · 첨부문서 없음')
        else:
            documents.lbl_progress_status.setText('▶ 사업개요 조회 완료 · 첨부문서 0건')
        self._refresh_detail_geometry()

    @staticmethod
    def _extract_map_addresses(details: dict) -> list[tuple[str, str]]:
        return extract_map_addresses_from_details(details)

    def open_naver_map(self) -> None:
        detail = self.ctx.state.current_detail
        if not detail:
            QMessageBox.information(self.ctx.window, "알림", "사업을 먼저 선택해 주세요.")
            return

        addresses = self._extract_map_addresses(detail.details)
        if not addresses:
            QMessageBox.information(self.ctx.window, "알림", "네이버지도에서 검색할 수 있는 사업위치 주소가 없습니다.")
            return

        opened: list[str] = []
        for label, address in addresses[:2]:
            query = clean_naver_map_address(address)
            if not query:
                continue
            webbrowser.open_new_tab(naver_map_search_url(query))
            opened.append(label)

        if opened:
            self.ctx.views.documents.lbl_progress_status.setText(
                f"▶ 네이버지도에서 {'·'.join(opened)} 위치를 열었습니다."
            )
        else:
            QMessageBox.information(self.ctx.window, "알림", "유효한 사업위치 주소를 확인하지 못했습니다.")

    def populate_attachments(self, attachments: List[Attachment]) -> None:
        self.ctx.state.current_attachments = list(attachments)
        documents = self.ctx.views.documents
        table = documents.doc_table
        table.blockSignals(True)
        table.setUpdatesEnabled(False)
        try:
            table.clearSelection()
            table.setRowCount(len(attachments))

            if not attachments:
                documents.filter_bar.set_options([])
                return

            prefixes = set()
            for row, attachment in enumerate(attachments):
                # 최초 제공 원본의 머리말 분류 규칙을 그대로 사용한다.
                display_category = classify_original_attachment(attachment)
                display_title = decode_filename_text(attachment.title) or attachment.title
                chk_item = QTableWidgetItem()
                chk_item.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
                chk_item.setCheckState(Qt.Unchecked)
                chk_item.setTextAlignment(Qt.AlignCenter)
                chk_item.setData(Qt.UserRole, attachment)
                table.setItem(row, 0, chk_item)

                category_item = QTableWidgetItem(display_category)
                category_item.setTextAlignment(Qt.AlignCenter)
                table.setItem(row, 1, category_item)

                title_item = QTableWidgetItem(display_title)
                title_item.setToolTip(display_title)
                table.setItem(row, 2, title_item)
                preview_item = QTableWidgetItem('PDF 보기' if attachment.preview_guess else '미지원')
                preview_item.setData(Qt.UserRole, attachment)
                preview_item.setTextAlignment(Qt.AlignCenter)
                preview_item.setFlags(
                    Qt.ItemIsEnabled | Qt.ItemIsSelectable
                    if attachment.preview_guess
                    else Qt.NoItemFlags
                )
                preview_item.setToolTip(
                    '큰 팝업창에서 PDF를 미리봅니다.'
                    if attachment.preview_guess
                    else 'PDF로 확인되지 않은 문서는 미리보기를 지원하지 않습니다.'
                )
                table.setItem(row, 3, preview_item)

                download_item = QTableWidgetItem("다운로드")
                download_item.setData(Qt.UserRole, attachment)
                download_item.setTextAlignment(Qt.AlignCenter)
                download_item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                download_item.setToolTip("이 원문 한 건을 현재 저장경로에 다운로드합니다.")
                table.setItem(row, 4, download_item)
                if display_category:
                    prefixes.add(display_category)

            documents.filter_bar.set_options(
                sorted(prefixes, key=original_document_stage_sort_key)
            )
        finally:
            table.setUpdatesEnabled(True)
            table.blockSignals(False)

    def _collect_table_attachments(self) -> List[Attachment]:
        table = self.ctx.views.documents.doc_table
        collected: List[Attachment] = []
        for r in range(table.rowCount()):
            cell = table.item(r, 0) or table.item(r, 3) or table.item(r, 4)
            att = cell.data(Qt.UserRole) if cell is not None else None
            if isinstance(att, Attachment):
                collected.append(att)
        return collected

    def on_document_action(self, row: int, column: int) -> None:
        if column not in (3, 4):
            return
        item = self.ctx.views.documents.doc_table.item(row, column)
        attachment = item.data(Qt.UserRole) if item else None
        if not isinstance(attachment, Attachment):
            return
        if column == 3 and attachment.preview_guess:
            siblings = list(self.ctx.state.current_attachments or []) or self._collect_table_attachments()
            project_title = (
                self.ctx.state.current_project.name
                if isinstance(self.ctx.state.current_project, Project)
                else ""
            )
            self.ctx.controllers.require_pdf().open_attachment(
                attachment,
                project_title=project_title,
                sibling_attachments=siblings if siblings else None,
            )
        elif column == 4:
            self.ctx.controllers.require_download().run_single_download(attachment)


    def _open_public_link(self, link_name: str) -> None:
        detail = self.ctx.state.current_detail
        project = self.ctx.state.current_project
        if project is None:
            return
        portal_tabs = getattr(self.ctx.window, "portal_tabs", None)
        section_map = {
            "협의진행현황": "state",
            "결정내용 공개": "result",
            "평가서 초안 공람": "choan",
        }
        section_key = section_map.get(link_name, "state")
        if portal_tabs is not None and hasattr(portal_tabs, "open_participation_for_project"):
            portal_tabs.open_participation_for_project(section_key, project)
            self.ctx.views.documents.lbl_progress_status.setText(
                f"▶ [국민참여 > {link_name}] 탭에서 '{project.name}' 사업을 연계 조회했습니다."
            )
            return
        url = detail.public_links.get(link_name, "") if detail is not None else ""
        if not url:
            QMessageBox.information(self.ctx.window, "EIASS 안내", "이 평가유형에는 해당 공개 메뉴가 없습니다.")
            return
        QApplication.clipboard().setText(project.name)
        webbrowser.open(url)
        self.ctx.views.documents.lbl_progress_status.setText(
            f"▶ '{project.name}' 사업명을 클립보드에 복사했습니다."
        )

    def open_public_progress(self) -> None:
        self._open_public_link("협의진행현황")

    def open_public_decision(self) -> None:
        self._open_public_link("결정내용 공개")

    def open_public_draft(self) -> None:
        self._open_public_link("평가서 초안 공람")

    def open_public_hearing(self) -> None:
        self._open_public_link("평가서 초안 공람")

    def open_eiass_detail_page(self) -> None:
        project = self.ctx.state.current_project
        detail = self.ctx.state.current_detail
        if project is None:
            QMessageBox.information(self.ctx.window, "알림", "사업을 먼저 선택해 주세요.")
            return
        url = ""
        if detail is not None and getattr(detail, "source_url", ""):
            url = detail.source_url
        if not url and getattr(project, "source_url", ""):
            url = project.source_url
        if not url:
            from ..client import EIASSClient
            url = EIASSClient._detail_url(project)
        webbrowser.open(url)
        self.ctx.views.documents.lbl_progress_status.setText(
            f"▶ EIASS 원문 상세페이지를 브라우저에서 열었습니다: {project.name}"
        )

    def shutdown(self) -> None:
        self.detail_service.shutdown()
        self.original_verifier.shutdown()

    def on_detail_failed(self, project: Project, message: str) -> None:
        self._mark_project_original_state_unresolved(project, message)
        if self.ctx.state.current_project and project.key == self.ctx.state.current_project.key:
            self.ctx.state.current_detail = None
            self.ctx.state.current_attachments.clear()
            self.ctx.views.detail.btn_map_search.setEnabled(False)
            documents = self.ctx.views.documents
            documents.doc_table.setRowCount(0)
            documents.filter_bar.set_options([])
            documents.availability_frame.hide()
            documents.lbl_progress_status.setText('▶ 상세정보 조회 실패 · 원문 상태 미확정')
            self.ctx.controllers.require_pdf().update_preview_status(f'오류가 발생했습니다.\n{message}')
            QMessageBox.critical(self.ctx.window, '오류', message)
