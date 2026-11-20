# -*- coding: utf-8 -*-
from __future__ import annotations
from datetime import datetime
from pathlib import Path
from typing import List, Tuple
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QDialog, QFileDialog, QMessageBox
from ..constants import DOC_FILTER_ALL
from ..models import Attachment, DownloadResult, Project
from ..utils import (
    detect_original_document_stage, normalize_attachment_keyword_text, open_folder_path,
    sanitize_filename,
)
from ..workers import BatchGatherWorker, DownloadWorker, ReviewPackageGatherWorker
from ..services.download import DownloadIndex
from ..services.review_package import ReviewPackageService
from ..ui.widgets.batch_download_dialog import BatchDownloadSelectionDialog
from .base import WindowController

class DownloadController(WindowController):

    def __init__(self, context):
        super().__init__(context)
        self.last_failed_attachments = []
        self.current_download_targets = []
        self.batch_gather_worker = None
        self.download_worker = None
        self.download_pending_tasks = []
        self.download_resume_folder = None
        self.download_index = DownloadIndex()
        self.review_package_service = ReviewPackageService()
        self.review_gather_worker = None
        self.active_review_package_root: Path | None = None
        self.download_resume_reuse_existing = True
        self.current_download_tasks: List[Tuple[Attachment, Path, str]] = []
        self.last_failed_tasks: List[Tuple[Attachment, Path, str]] = []
        self.last_failed_log_folder: Path | None = None
        self._preserve_failure_state = False
        self.active_review_package_results: List[DownloadResult] = []
        self._download_paused = False

    def reset_for_new_search(self) -> None:
        """Reset idle download UI without interrupting an active transfer."""
        if self.download_worker and self.download_worker.isRunning():
            return
        self._set_download_controls(False)
        if self.download_pending_tasks:
            self.ctx.views.documents.lbl_progress_status.setText(
                f"▶ 이전 다운로드 재개 가능 · 대기 {len(self.download_pending_tasks)}건"
            )
        elif self.active_review_package_root is not None and self.last_failed_tasks:
            self.ctx.views.documents.lbl_progress_status.setText(
                f"▶ 검토자료 패키지 실패 문서 재시도 가능 · {len(self.last_failed_tasks)}건"
            )
        else:
            self.ctx.views.documents.lbl_progress_status.setText("▶ 대기 중")
            self.ctx.views.documents.progress_bar.setValue(0)

    def _block_new_download(self, title: str = "다운로드") -> bool:
        if self.download_pending_tasks:
            QMessageBox.information(
                self.ctx.window,
                title,
                f"중지된 다운로드 {len(self.download_pending_tasks)}건이 남아 있습니다.\n"
                "먼저 ‘다운로드 재개’를 완료한 뒤 새 다운로드를 시작해 주세요.",
            )
            return True
        if self.active_review_package_root is not None:
            QMessageBox.information(
                self.ctx.window,
                title,
                "검토자료 패키지의 실패 문서가 남아 있습니다.\n"
                "먼저 ‘실패 재시도’를 완료해 패키지 무결성 기록을 마무리해 주세요.",
            )
            return True
        return False

    def _update_failed_tasks(
        self,
        failed_now: List[Tuple[Attachment, Path, str]],
        results: List[DownloadResult],
        preserve_existing: bool,
    ) -> None:
        if not preserve_existing:
            self.last_failed_tasks = list(failed_now)
        else:
            successful_sequences = {result.seq for result in results if result.ok}
            self.last_failed_tasks = [
                task for task in self.last_failed_tasks
                if task[0].seq not in successful_sequences
            ]
            existing_sequences = {task[0].seq for task in self.last_failed_tasks}
            for task in failed_now:
                if task[0].seq not in existing_sequences:
                    self.last_failed_tasks.append(task)
                    existing_sequences.add(task[0].seq)
        self.last_failed_attachments = [task[0] for task in self.last_failed_tasks]

    def set_download_path(self) -> None:
        folder = QFileDialog.getExistingDirectory(self.ctx.window, '다운로드 폴더 선택', str(self.ctx.state.download_path))
        if folder:
            self.ctx.state.download_path = Path(folder)
            self.ctx.settings.setValue('downloadPath', str(self.ctx.state.download_path))
            self.ctx.views.documents.lbl_path.setText(f'저장경로: {self.ctx.state.download_path}')

    def filter_documents(self, filter_text: str = "") -> None:
        filter_text = (filter_text or self.ctx.views.documents.filter_bar.selected_filter()).strip()
        for row in range(self.ctx.views.documents.doc_table.rowCount()):
            category_item = self.ctx.views.documents.doc_table.item(row, 1)
            title_item = self.ctx.views.documents.doc_table.item(row, 2)
            category = category_item.text().strip() if category_item else ''
            title = title_item.text().strip() if title_item else ''
            title_headword = detect_original_document_stage(title)
            if filter_text == DOC_FILTER_ALL or category == filter_text or title_headword == filter_text:
                self.ctx.views.documents.doc_table.setRowHidden(row, False)
            else:
                self.ctx.views.documents.doc_table.setRowHidden(row, True)
        visible_count = sum((1 for r in range(self.ctx.views.documents.doc_table.rowCount()) if not self.ctx.views.documents.doc_table.isRowHidden(r)))
        self.ctx.views.documents.lbl_progress_status.setText(f'▶ 표시 중인 원문 문서 {visible_count}건')

    def toggle_all_checkboxes(self) -> None:
        total_rows = self.ctx.views.documents.doc_table.rowCount()
        if total_rows == 0:
            return
        visible_rows = [r for r in range(total_rows) if not self.ctx.views.documents.doc_table.isRowHidden(r)]
        if not visible_rows:
            return
        all_checked = all((self.ctx.views.documents.doc_table.item(r, 0).checkState() == Qt.Checked for r in visible_rows if self.ctx.views.documents.doc_table.item(r, 0)))
        new_state = Qt.Unchecked if all_checked else Qt.Checked
        for r in visible_rows:
            item = self.ctx.views.documents.doc_table.item(r, 0)
            if item:
                item.setCheckState(new_state)

    def _set_download_controls(self, active: bool, *, controllable: bool = True) -> None:
        continuation_locked = bool(self.download_pending_tasks) or self.active_review_package_root is not None
        self.ctx.views.documents.btn_dl_selected.setEnabled(not active and not continuation_locked)
        self.ctx.views.documents.btn_dl_all.setEnabled(not active and not continuation_locked)
        self.ctx.views.results.btn_batch_download.setEnabled(not active and not continuation_locked)
        self.ctx.views.results.btn_review_package.setEnabled(not active and not continuation_locked)

        pause_resume = self.ctx.views.documents.btn_pause_resume
        stop_retry = self.ctx.views.documents.btn_stop_retry
        if active:
            pause_resume.setText("재개" if self._download_paused else "일시정지")
            pause_resume.setEnabled(bool(controllable))
            pause_resume.setToolTip("다운로드를 재개합니다." if self._download_paused else "진행 중인 다운로드를 일시정지합니다.")
            stop_retry.setText("중지")
            stop_retry.setEnabled(bool(controllable))
            stop_retry.setToolTip("진행 중인 다운로드를 중지하고 남은 항목은 재개 대기로 보존합니다.")
        else:
            self._download_paused = False
            if self.download_pending_tasks:
                pause_resume.setText("재개")
                pause_resume.setEnabled(True)
                pause_resume.setToolTip("중지된 다운로드의 남은 항목을 이어서 처리합니다.")
            else:
                pause_resume.setText("일시정지")
                pause_resume.setEnabled(False)
                pause_resume.setToolTip("다운로드 진행 중 사용할 수 있습니다.")
            if self.last_failed_tasks and not self.download_pending_tasks:
                stop_retry.setText("실패 재시도")
                stop_retry.setEnabled(True)
                stop_retry.setToolTip("직전 다운로드에서 실패한 문서만 다시 시도합니다.")
            else:
                stop_retry.setText("중지")
                stop_retry.setEnabled(False)
                stop_retry.setToolTip("다운로드 진행 중 사용할 수 있습니다.")

        table = self.ctx.views.documents.doc_table
        for row in range(table.rowCount()):
            action_item = table.item(row, 4)
            if action_item is not None:
                action_item.setFlags(
                    Qt.ItemIsEnabled | Qt.ItemIsSelectable
                    if not active and not continuation_locked
                    else Qt.NoItemFlags
                )

    def _restore_download_buttons(self) -> None:
        self._set_download_controls(False)

    def _start_download_worker(
        self,
        tasks: List[Tuple[Attachment, Path, str]],
        log_folder: Path,
        *,
        reuse_existing: bool = True,
        preserve_failure_state: bool = False,
    ) -> None:
        if not tasks:
            return
        self.download_pending_tasks = []
        self._download_paused = False
        self.download_resume_folder = log_folder
        self.last_failed_log_folder = log_folder
        self.download_resume_reuse_existing = bool(reuse_existing)
        self.current_download_tasks = list(tasks)
        self._preserve_failure_state = bool(preserve_failure_state)
        if not self._preserve_failure_state:
            self.last_failed_tasks = []
            self.last_failed_attachments = []
        self.ctx.views.documents.progress_bar.setValue(0)
        self._set_download_controls(True)
        self.download_worker = self.ctx.track_worker(DownloadWorker(
            tasks,
            log_folder,
            self.ctx.make_config(),
            download_index=self.download_index,
            reuse_existing=reuse_existing,
        ))
        self.download_worker.progress.connect(self.on_download_progress)
        self.download_worker.state_changed.connect(self.on_download_state_changed)
        self.download_worker.finished_all.connect(self.on_download_finished)
        self.download_worker.failed.connect(self.on_download_failed)
        self.download_worker.start()

    def pause_download(self) -> None:
        if self.download_worker and self.download_worker.isRunning():
            self.download_worker.pause_download()
            self._download_paused = True
            self.ctx.views.documents.btn_pause_resume.setText("재개")
            self.ctx.views.documents.btn_pause_resume.setEnabled(True)
            self.ctx.views.documents.lbl_progress_status.setText('▶ 다운로드 일시중지됨')

    def on_download_progress(self, done: int, total: int, message: str) -> None:
        self.ctx.views.documents.progress_bar.setValue(
            int(done / total * 100) if total else 0
        )
        self.ctx.views.documents.lbl_progress_status.setText(f'▶ {message}')

    def resume_download(self) -> None:
        if self.download_worker and self.download_worker.isRunning():
            self.download_worker.resume_download()
            self._download_paused = False
            self.ctx.views.documents.btn_pause_resume.setText("일시정지")
            self.ctx.views.documents.btn_pause_resume.setEnabled(True)
            self.ctx.views.documents.lbl_progress_status.setText('▶ 다운로드 재개')
            return
        if self.download_pending_tasks and self.download_resume_folder:
            pending = list(self.download_pending_tasks)
            self.download_pending_tasks = []
            self._start_download_worker(
                pending,
                self.download_resume_folder,
                reuse_existing=self.download_resume_reuse_existing,
                preserve_failure_state=True,
            )

    def stop_download(self) -> None:
        if self.download_worker and self.download_worker.isRunning():
            self.download_worker.stop_download()
            self.ctx.views.documents.btn_stop_retry.setText("중지 중...")
            self.ctx.views.documents.btn_stop_retry.setEnabled(False)
            self.ctx.views.documents.btn_pause_resume.setEnabled(False)
            self.ctx.views.documents.lbl_progress_status.setText('▶ 다운로드 중지 처리 중...')

    def toggle_pause_resume(self) -> None:
        """Use one visible control for pause, in-worker resume, and stopped-job resume."""
        if self.download_worker and self.download_worker.isRunning():
            if self._download_paused:
                self.resume_download()
            else:
                self.pause_download()
            return
        if self.download_pending_tasks:
            self.resume_download()

    def stop_or_retry_download(self) -> None:
        """Use the secondary action as stop while active, retry when idle after failure."""
        if self.download_worker and self.download_worker.isRunning():
            self.stop_download()
            return
        if self.last_failed_tasks and not self.download_pending_tasks:
            self.run_download(mode="retry_failed")

    def on_download_state_changed(self, state: str) -> None:
        if state == 'paused':
            self._download_paused = True
            self.ctx.views.documents.btn_pause_resume.setText("재개")
            self.ctx.views.documents.lbl_progress_status.setText('▶ 다운로드 일시중지됨')
        elif state == 'running':
            self._download_paused = False
            self.ctx.views.documents.btn_pause_resume.setText("일시정지")
            self.ctx.views.documents.lbl_progress_status.setText('▶ 다운로드 재개됨')
        elif state == 'stopping':
            self.ctx.views.documents.lbl_progress_status.setText('▶ 다운로드 중지 처리 중...')

    def run_review_package(self) -> None:
        if self.review_gather_worker and self.review_gather_worker.isRunning():
            QMessageBox.information(self.ctx.window, "검토자료 패키지", "검토자료 원문 확인이 이미 진행 중입니다.")
            return
        if self.download_worker and self.download_worker.isRunning():
            QMessageBox.information(self.ctx.window, "검토자료 패키지", "이미 다운로드가 진행 중입니다.")
            return
        if self._block_new_download("검토자료 패키지"):
            return
        projects = [
            project for project in self.ctx.state.search_results
            if project.key in self.ctx.state.checked_project_keys
        ]
        if not projects:
            QMessageBox.information(self.ctx.window, "검토자료 패키지", "패키지로 만들 사업을 검색목록에서 체크해 주세요.")
            return
        self._set_download_controls(True, controllable=False)
        self.ctx.views.documents.progress_bar.setValue(0)
        self.review_gather_worker = self.ctx.track_worker(ReviewPackageGatherWorker(
            projects, self.ctx.make_config(), detail_cache=self.ctx.state.detail_cache
        ))
        self.review_gather_worker.progress.connect(
            lambda done, total, message: (
                self.ctx.views.documents.progress_bar.setValue(int(done / total * 100) if total else 0),
                self.ctx.views.documents.lbl_progress_status.setText(f"▶ {message}"),
            )
        )
        self.review_gather_worker.finished_gathering.connect(self.on_review_package_gathered)
        self.review_gather_worker.failed.connect(self.on_gather_failed)
        self.review_gather_worker.start()

    def on_review_package_gathered(self, resolved_rows) -> None:
        failures = list(getattr(self.review_gather_worker, "scan_failures", []))
        resolved = {}
        projects = []
        for project, detail, attachments in resolved_rows:
            projects.append(project)
            resolved[project.key] = (detail, list(attachments))
            self.ctx.state.detail_cache[project.key] = (detail, list(attachments))
        if not projects:
            self._restore_download_buttons()
            QMessageBox.warning(
                self.ctx.window, "검토자료 패키지",
                "선택한 사업의 상세 원문정보를 확인하지 못했습니다.",
            )
            return
        try:
            plan = self.review_package_service.create_plan(
                self.ctx.state.download_path, projects, resolved
            )
        except OSError as exc:
            self.active_review_package_root = None
            self._restore_download_buttons()
            QMessageBox.critical(
                self.ctx.window,
                "검토자료 패키지 생성 실패",
                f"패키지 폴더 또는 안내 파일을 만들지 못했습니다. 저장 경로와 파일 권한을 확인해 주세요.\n\n{exc}",
            )
            return
        if failures:
            preview = "\n".join(f"- {project.name}: {message}" for project, message in failures[:5])
            QMessageBox.warning(
                self.ctx.window, "검토자료 패키지 일부 누락",
                f"상세조회 실패 {len(failures)}건을 제외하고 패키지를 생성합니다.\n\n{preview}",
            )
        if not plan.tasks:
            self._restore_download_buttons()
            QMessageBox.information(
                self.ctx.window, "검토자료 패키지",
                f"사업정보 파일은 생성했지만 다운로드 가능한 원문이 없습니다.\n\n{plan.root}",
            )
            return
        self.active_review_package_root = plan.root
        self.active_review_package_results = []
        self.current_download_targets = [task[0] for task in plan.tasks]
        self.ctx.views.documents.lbl_progress_status.setText(
            f"▶ 검토자료 패키지 원문 {plan.attachment_count}건 다운로드 시작"
        )
        # 패키지는 자체 파일을 가져야 하므로 다른 위치의 기존 파일을 복사하지 않는다.
        self._start_download_worker(plan.tasks, plan.root, reuse_existing=False)

    def run_batch_download(self) -> None:
        if self.batch_gather_worker and self.batch_gather_worker.isRunning():
            QMessageBox.information(self.ctx.window, '알림', '파일명 다중수집 스캔이 이미 진행 중입니다.')
            return
        if self.download_worker and self.download_worker.isRunning():
            QMessageBox.information(self.ctx.window, '알림', '이미 문서 다운로드가 진행 중입니다.')
            return
        if self._block_new_download('알림'):
            return
        keywords_str = self.ctx.views.results.input_batch_keywords.text()
        if not keywords_str.strip():
            QMessageBox.information(self.ctx.window, '알림', '파일명에 포함될 단어를 쉼표로 구분하여 하나 이상 입력해 주세요. (예: 대기질, 수질)')
            return
        keywords: List[str] = []
        seen_keywords: set[str] = set()
        for raw_keyword in keywords_str.split(','):
            keyword = raw_keyword.strip()
            normalized = normalize_attachment_keyword_text(keyword)
            if not keyword or not normalized or normalized in seen_keywords:
                continue
            seen_keywords.add(normalized)
            keywords.append(keyword)
        if not keywords:
            QMessageBox.information(
                self.ctx.window,
                '알림',
                '파일명에서 찾을 수 있는 한글·영문·숫자 단어를 하나 이상 입력해 주세요.',
            )
            return
        checked_projects = [project for project in self.ctx.state.search_results if project.key in self.ctx.state.checked_project_keys]
        if not checked_projects:
            QMessageBox.information(self.ctx.window, '알림', '왼쪽 검색 결과에서 수집할 사업을 하나 이상 체크(☑)해 주세요.')
            return
        self._set_download_controls(True, controllable=False)
        self.ctx.views.documents.progress_bar.setValue(0)
        self.batch_gather_worker = self.ctx.track_worker(
            BatchGatherWorker(
                checked_projects,
                keywords,
                self.ctx.make_config(),
                detail_cache=self.ctx.state.detail_cache,
            )
        )
        self.batch_gather_worker.progress.connect(self.on_download_progress)
        self.batch_gather_worker.finished_gathering.connect(self.on_batch_gathered)
        self.batch_gather_worker.failed.connect(self.on_gather_failed)
        self.batch_gather_worker.start()

    def on_batch_gathered(self, gathered_data: List[Tuple[Project, Attachment, str]]) -> None:
        scan_failures = list(getattr(self.batch_gather_worker, "scan_failures", []))
        if not gathered_data:
            self._restore_download_buttons()
            if scan_failures:
                preview = "\n".join(
                    f"- {project.name}: {message}"
                    for project, message in scan_failures[:5]
                )
                QMessageBox.warning(
                    self.ctx.window,
                    "항목별 수집 일부 실패",
                    f"상세조회에 실패한 사업이 {len(scan_failures)}건 있어 "
                    f"항목 문서를 완전히 확인하지 못했습니다.\n\n{preview}",
                )
            else:
                scanned = int(getattr(self.batch_gather_worker, "scanned_attachment_count", 0))
                probes = int(getattr(self.batch_gather_worker, "remote_filename_probe_count", 0))
                QMessageBox.information(
                    self.ctx.window,
                    '파일명 다중수집 결과',
                    '체크된 사업의 원문 파일명을 검사했지만 입력 단어가 포함된 문서를 찾지 못했습니다.\n\n'
                    f'검사한 원문: {scanned}건\n'
                    f'원격 파일명 확인: {probes}건\n\n'
                    '검색어는 쉼표로 구분하며, 문서 분류명이 아니라 실제 파일명에 포함되어야 합니다.',
                )
            return
        if scan_failures:
            preview = "\n".join(
                f"- {project.name}: {message}"
                for project, message in scan_failures[:5]
            )
            QMessageBox.warning(
                self.ctx.window,
                "항목별 수집 일부 누락",
                f"수집은 계속하지만 상세조회에 실패한 사업이 {len(scan_failures)}건 있습니다.\n\n{preview}",
            )

        selection_dialog = BatchDownloadSelectionDialog(
            self.ctx.window,
            gathered_data,
            getattr(self.batch_gather_worker, "keywords", ()),
        )
        if selection_dialog.exec_() != QDialog.Accepted:
            self._restore_download_buttons()
            self.ctx.views.documents.lbl_progress_status.setText("▶ 파일명 일치 원문 선택을 취소했습니다.")
            return

        selected_data = selection_dialog.selected_candidates()
        if not selected_data:
            self._restore_download_buttons()
            self.ctx.views.documents.lbl_progress_status.setText("▶ 선택된 파일이 없어 다운로드하지 않았습니다.")
            return

        timestamp = datetime.now().strftime('%Y%m%d_%H%M')
        base_save_dir = self.ctx.state.download_path / f'파일명_다중수집_{timestamp}'
        tasks: List[Tuple[Attachment, Path, str]] = []
        self.current_download_targets = []
        for project, attachment, keyword in selected_data:
            target_folder = base_save_dir / sanitize_filename(keyword)
            tasks.append((attachment, target_folder, project.name))
            self.current_download_targets.append(attachment)
        self.ctx.views.documents.lbl_progress_status.setText(
            f"▶ 선택 원문 {len(tasks)}건 확인 · 다운로드 시작"
        )
        self._start_download_worker(tasks, base_save_dir)

    def download_portal_attachments(self, attachments: List[Attachment], folder_title: str = "EIASS_국민참여_원문") -> None:
        if not attachments:
            QMessageBox.information(self.ctx.window, "알림", "다운로드할 문서가 없습니다.")
            return
        if self.download_worker and self.download_worker.isRunning():
            QMessageBox.information(self.ctx.window, "알림", "이미 다운로드가 진행 중입니다.")
            return
        if self._block_new_download("알림"):
            return
        safe_name = sanitize_filename(folder_title or "EIASS_국민참여_원문", 120)
        save_folder = self.ctx.state.download_path / safe_name
        self.current_download_targets = list(attachments)
        tasks = [(att, save_folder, "") for att in attachments]
        self._start_download_worker(tasks, save_folder)

    def run_single_download(self, attachment: Attachment) -> None:
        if not isinstance(attachment, Attachment):
            return
        if self.download_worker and self.download_worker.isRunning():
            QMessageBox.information(self.ctx.window, '알림', '이미 다운로드가 진행 중입니다.')
            return
        if self._block_new_download('알림'):
            return
        project = self.ctx.state.current_project
        if project is None:
            QMessageBox.information(self.ctx.window, '알림', '먼저 검색 결과에서 사업을 선택해 주세요.')
            return
        safe_name = sanitize_filename(project.name, 120)
        save_folder = self.ctx.state.download_path / safe_name
        self.current_download_targets = [attachment]
        self._start_download_worker([(attachment, save_folder, '')], save_folder)

    def run_download(self, mode: str) -> None:
        if self.download_worker and self.download_worker.isRunning():
            QMessageBox.information(self.ctx.window, '알림', '이미 다운로드가 진행 중입니다.')
            return
        if mode == 'retry_failed':
            if self.download_pending_tasks:
                self._block_new_download('알림')
                return
            tasks = list(self.last_failed_tasks)
            if not tasks:
                QMessageBox.information(self.ctx.window, '알림', '재시도할 실패 문서가 없습니다.')
                return
            log_folder = self.last_failed_log_folder or self.download_resume_folder
            if log_folder is None:
                QMessageBox.information(self.ctx.window, '알림', '재시도할 저장경로를 확인하지 못했습니다.')
                return
            self.current_download_targets = [task[0] for task in tasks]
            self._start_download_worker(
                tasks,
                log_folder,
                preserve_failure_state=self.active_review_package_root is not None,
            )
            return
        if self._block_new_download('알림'):
            return
        if not self.ctx.state.current_project:
            QMessageBox.information(self.ctx.window, '알림', '먼저 검색 결과에서 사업을 선택해 주세요.')
            return
        targets: List[Attachment] = []
        for row in range(self.ctx.views.documents.doc_table.rowCount()):
            if self.ctx.views.documents.doc_table.isRowHidden(row):
                continue
            item = self.ctx.views.documents.doc_table.item(row, 0)
            if not item:
                continue
            if mode == 'selected' and item.checkState() != Qt.Checked:
                continue
            data = item.data(Qt.UserRole)
            if isinstance(data, Attachment):
                targets.append(data)
        if not targets:
            QMessageBox.information(self.ctx.window, '알림', '현재 필터 조건에서 다운로드할 문서가 없습니다.')
            return
        safe_name = sanitize_filename(self.ctx.state.current_project.name, 120)
        save_folder = self.ctx.state.download_path / safe_name
        self.current_download_targets = list(targets)
        tasks = [(attachment, save_folder, '') for attachment in targets]
        self._start_download_worker(tasks, save_folder)

    def on_download_failed(self, message: str) -> None:
        failed_tasks = list(self.current_download_tasks)
        if self._preserve_failure_state:
            for task in failed_tasks:
                if task not in self.last_failed_tasks:
                    self.last_failed_tasks.append(task)
        else:
            self.last_failed_tasks = failed_tasks
        self.last_failed_attachments = [task[0] for task in self.last_failed_tasks]
        if self.download_resume_folder is not None:
            self.last_failed_log_folder = self.download_resume_folder
        self._preserve_failure_state = False
        self._restore_download_buttons()
        self.ctx.views.documents.lbl_progress_status.setText('▶ 다운로드 실패')
        QMessageBox.critical(self.ctx.window, '다운로드 오류', message)

    def on_gather_failed(self, message: str) -> None:
        """Handle collection errors without reusing stale download tasks."""
        self._restore_download_buttons()
        self.ctx.views.documents.lbl_progress_status.setText('▶ 원문 수집 실패')
        QMessageBox.critical(self.ctx.window, '원문 수집 오류', message)

    def on_download_finished(self, summary: dict) -> None:
        results = summary.get('results', [])
        failed_sequences = {result.seq for result in results if not result.ok}
        failed_now = [
            task for task in self.current_download_tasks
            if task[0].seq in failed_sequences
        ]
        self._update_failed_tasks(failed_now, results, self._preserve_failure_state)
        self._preserve_failure_state = False
        self.download_pending_tasks = list(summary.get('pending_tasks', []))
        folder = summary.get('folder', '')
        if folder:
            self.download_resume_folder = Path(folder)
            self.last_failed_log_folder = Path(folder)
        if self.active_review_package_root is not None:
            self.active_review_package_results.extend(results)
        if summary.get('stopped'):
            self._restore_download_buttons()
            self.ctx.views.documents.progress_bar.setValue(0)
            self.ctx.views.documents.lbl_progress_status.setText(f"▶ 다운로드 중지됨 · 완료 {summary.get('success_count', 0)}건 · 재개 대기 {len(self.download_pending_tasks)}건")
            QMessageBox.information(self.ctx.window, '다운로드 중지', f"다운로드를 중지했습니다.\n완료: {summary.get('success_count', 0)}건\n재개 가능: {len(self.download_pending_tasks)}건")
            return
        self.download_pending_tasks = []
        self.ctx.views.documents.progress_bar.setValue(100)
        reused = int(summary.get('reused_count', 0))
        self.ctx.views.documents.lbl_progress_status.setText(
            f"▶ 완료: 성공 {summary.get('success_count', 0)}건 / 기존파일 {reused}건 / "
            f"실패 {summary.get('fail_count', 0)}건 · 무결성 기록 완료"
        )
        integrity_error = None
        package_requires_retry = False
        if self.active_review_package_root is not None:
            package_root = self.active_review_package_root
            try:
                self.review_package_service.finalize_integrity(
                    package_root, self.active_review_package_results
                )
            except OSError as exc:
                integrity_error = exc
            folder = str(package_root)
            if self.last_failed_tasks:
                package_requires_retry = True
            else:
                self.active_review_package_root = None
                self.active_review_package_results = []
        self._restore_download_buttons()
        new_downloads = max(0, int(summary.get('success_count', 0)) - reused)
        integrity_note = (
            '검토자료 패키지의 무결성 파일을 기록하지 못했습니다. 저장 경로와 파일 권한을 확인해 주세요.'
            if integrity_error is not None else
            '각 파일의 SHA-256과 처리상태를 download_log.csv에 기록했습니다.'
        )
        if package_requires_retry:
            integrity_note = (
                f'검토자료 패키지 무결성 기록을 갱신했습니다. 실패 문서 '
                f'{len(self.last_failed_tasks)}건은 ‘실패 재시도’로 이어서 처리할 수 있습니다.'
                if integrity_error is None else
                '검토자료 패키지의 무결성 파일을 기록하지 못했습니다. 저장 경로와 파일 권한을 확인해 주세요.'
            )
        message = (
            f'저장위치:\n{folder}\n\n'
            f'신규 다운로드 {new_downloads}건, 기존파일 재사용 {reused}건입니다.\n'
            f'{integrity_note}'
        )
        show_message = QMessageBox.warning if integrity_error is not None else QMessageBox.information
        show_message(
            self.ctx.window, '다운로드 완료',
            message,
        )
        if folder:
            open_folder_path(folder)
