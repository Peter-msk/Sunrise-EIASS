# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import QApplication, QDialog, QMessageBox

from ..constants import (
    APP_NAME,
    APP_VERSION,
    OFFICIAL_RELEASE_EXE_NAME,
    RELEASE_PAGE_URL,
    UPDATE_STAGING_DIR,
)
from ..services.sunrise_update import SunriseNotice, UpdateManifest, is_newer_version
from ..ui.widgets import UpdateAvailableDialog
from ..workers import SunriseMetadataWorker, SunriseUpdateDownloadWorker
from .base import WindowController


class SunriseUpdateController(WindowController):
    """Sunrise single-EXE notice and user-approved update flow."""

    def __init__(self, context):
        super().__init__(context)
        self.metadata_worker = None
        self.download_worker = None
        self.manifest: UpdateManifest | None = None
        self.notice: SunriseNotice | None = None
        self._manual_check = False
        self._control_update_policy = "allow"
        self._control_required_now = False
        self._update_helper_started = False
        self._update_transaction_dir: Path | None = None
        self._newer_version_session = False

    @property
    def _update_button(self):
        return self.ctx.views.search.act_update

    @property
    def _notice_button(self):
        return self.ctx.views.search.act_notice

    def _set_update_state(self, text: str) -> None:
        self.ctx.views.status.lbl_update_state.setText(text)

    def _dialog_parent(self):
        window = self.ctx.window
        return window if window.isVisible() else None

    def apply_control_policy(self, update_policy: str, required_now: bool = False) -> None:
        policy = str(update_policy or "allow").strip().lower()
        self._control_update_policy = policy if policy in {"allow", "block", "required"} else "allow"
        self._control_required_now = bool(required_now)
        blocked = self._control_update_policy == "block"
        self._update_button.setEnabled(not blocked)
        if blocked:
            self._update_button.setToolTip("Sunrise Control 중앙 정책에 따라 업데이트 기능이 비활성화되었습니다.")
        else:
            self._update_button.setToolTip("")

    def startup_check(self, force_required: bool = False) -> None:
        if self._control_update_policy == "block":
            self._set_update_state("중앙 정책에 따라 업데이트 확인이 비활성화되었습니다.")
            return
        self._control_required_now = self._control_required_now or bool(force_required)
        self._start_metadata_check(manual=False)

    def check_now(self) -> None:
        if self._control_update_policy == "block":
            QMessageBox.information(self._dialog_parent(), "업데이트 확인", "중앙 정책에 따라 업데이트 기능이 비활성화되어 있습니다.")
            return
        self._start_metadata_check(manual=True)

    def _start_metadata_check(self, manual: bool) -> None:
        if self.metadata_worker and self.metadata_worker.isRunning():
            if manual:
                QMessageBox.information(self._dialog_parent(), "업데이트 확인", "이미 확인 중입니다.")
            return
        self._manual_check = manual
        self._update_button.setEnabled(False)
        self._set_update_state("공지·업데이트 확인 중...")
        self.metadata_worker = self.ctx.track_worker(SunriseMetadataWorker())
        self.metadata_worker.finished_ok.connect(self._on_metadata)
        self.metadata_worker.failed.connect(self._on_metadata_failed)
        self.metadata_worker.finished.connect(self._enable_update_button)
        self.metadata_worker.start()

    def _on_metadata(self, manifest, notice) -> None:
        self.manifest = manifest if isinstance(manifest, UpdateManifest) else None
        self.notice = notice if isinstance(notice, SunriseNotice) else None
        self._refresh_notice_badge()
        if self.manifest and is_newer_version(self.manifest.latest_version):
            self._newer_version_session = True
            self._set_update_state(f"새 버전 v{self.manifest.latest_version}을 사용할 수 있습니다.")
            self._prompt_update(self.manifest)
            return

        self._set_update_state(f"현재 최신 버전 v{APP_VERSION}")
        if self._control_required_now:
            minimum = ""
            try:
                minimum = str(getattr(self.ctx.controllers.require_control().last_decision, "minimum_version", "") or "")
            except Exception:
                minimum = ""
            QMessageBox.critical(
                self._dialog_parent(),
                "필수 업데이트 확인 실패",
                "현재 버전은 중앙 정책의 최소 지원 버전보다 낮지만 적용 가능한 새 업데이트를 확인하지 못했습니다."
                + (f"\n\n최소 지원 버전: v{minimum}" if minimum else "")
                + "\n\n프로그램을 종료합니다.",
            )
            self.exit_application()
            return
        if self._manual_check:
            QMessageBox.information(self._dialog_parent(), "업데이트 확인", f"{APP_NAME} v{APP_VERSION}은 최신 버전입니다.")
        self._show_notice_if_needed()

    def _on_metadata_failed(self, message: str) -> None:
        if self._control_required_now:
            self._set_update_state("필수 업데이트 확인 실패")
            QMessageBox.critical(
                self._dialog_parent(),
                "필수 업데이트 확인 실패",
                "중앙 정책에서 업데이트가 필요하지만 업데이트 서버에 연결하지 못했습니다.\n\n"
                + message
                + "\n\n프로그램을 종료합니다.",
            )
            self.exit_application()
            return
        self._set_update_state("업데이트 서버 연결 실패 · 프로그램 기능은 정상 사용 가능")
        if self._manual_check:
            QMessageBox.warning(
                self._dialog_parent(),
                "업데이트 확인 실패",
                "공지·업데이트 서버에 연결하지 못했습니다. 프로그램은 정상적으로 계속 사용할 수 있습니다.\n\n" + message,
            )

    def _refresh_notice_badge(self) -> None:
        notice = self.notice
        last_seen = str(self.ctx.settings.value("lastSeenNoticeId", ""))
        has_new = bool(notice and notice.notice_id != last_seen)
        self._notice_button.setText("공지사항  N" if has_new else "공지사항")
        manage_button = self.ctx.views.search.btn_manage
        manage_button.setText("관리 N" if has_new else "관리")
        manage_button.setProperty("hasNewNotice", has_new)
        manage_button.style().unpolish(manage_button)
        manage_button.style().polish(manage_button)

    def show_notice(self) -> None:
        if self.notice is None:
            self._start_metadata_check(manual=True)
            return
        self._display_notice(self.notice)

    def _show_notice_if_needed(self) -> None:
        notice = self.notice
        if notice is None:
            return
        last_seen = str(self.ctx.settings.value("lastSeenNoticeId", ""))
        if notice.show_once and notice.notice_id == last_seen:
            return
        self._display_notice(notice)

    def _display_notice(self, notice: SunriseNotice) -> None:
        detail = notice.body or "공지 본문이 없습니다."
        if notice.date:
            detail = f"게시일: {notice.date}\n\n{detail}"
        QMessageBox.information(self._dialog_parent(), notice.title, detail)
        self.ctx.settings.setValue("lastSeenNoticeId", notice.notice_id)
        self._refresh_notice_badge()

    def _prompt_update(self, manifest: UpdateManifest) -> None:
        # Mandatory choice contract: once a newer version is detected, there is
        # no "later" path. Accepting uses the existing updater; closing/rejecting
        # the modal exits the application. This applies to startup and manual checks.
        dialog = UpdateAvailableDialog(
            latest_version=manifest.latest_version,
            release_date=manifest.release_date,
            release_notes=manifest.release_notes,
            is_critical=manifest.is_critical,
            parent=self._dialog_parent(),
        )
        if dialog.exec_() == QDialog.Accepted:
            self.download_and_apply(manifest)
            return
        self.exit_application()

    def exit_application(self) -> None:
        try:
            setattr(self.ctx.window, "_sunrise_forced_exit", True)
        except Exception:
            pass
        QTimer.singleShot(0, self.ctx.window.close)
        app = QApplication.instance()
        if app is not None:
            QTimer.singleShot(50, app.quit)

    def download_and_apply(self, manifest: UpdateManifest) -> None:
        if not is_newer_version(manifest.latest_version):
            self._set_update_state(f"현재 최신 버전 v{APP_VERSION}")
            self._newer_version_session = False
            return
        if self.download_worker and self.download_worker.isRunning():
            QMessageBox.information(self._dialog_parent(), "업데이트 대기", "이미 업데이트 다운로드가 진행 중입니다.")
            return
        running = [
            worker
            for worker in self.ctx.window.worker_registry.running_workers()
            if worker is not self.metadata_worker
        ]
        if running:
            QMessageBox.warning(
                self._dialog_parent(),
                "업데이트를 위해 종료",
                "검색·PDF·다운로드 등 진행 중인 작업 때문에 즉시 교체할 수 없습니다.\n\n"
                "현재 버전 사용을 계속하지 않고 프로그램을 종료합니다. 다시 실행한 뒤 업데이트를 진행해 주세요.",
            )
            self.exit_application()
            return
        if not bool(getattr(sys, "frozen", False)):
            QMessageBox.information(
                self._dialog_parent(),
                "개발 실행환경",
                "소스 실행 상태에서는 자기 교체를 수행하지 않습니다. 공식 릴리즈 페이지를 엽니다.",
            )
            import webbrowser
            webbrowser.open(RELEASE_PAGE_URL)
            self.exit_application()
            return
        UPDATE_STAGING_DIR.mkdir(parents=True, exist_ok=True)
        transaction_id = uuid.uuid4().hex[:12]
        transaction_dir = UPDATE_STAGING_DIR / f"tx_{manifest.latest_version}_{transaction_id}"
        transaction_dir.mkdir(parents=True, exist_ok=False)
        self._update_transaction_dir = transaction_dir
        destination = transaction_dir / OFFICIAL_RELEASE_EXE_NAME
        self._update_button.setEnabled(False)
        self._set_update_state("업데이트 다운로드 중...")
        self.download_worker = self.ctx.track_worker(SunriseUpdateDownloadWorker(manifest, destination))
        self.download_worker.progress.connect(self._on_download_progress)
        self.download_worker._sunrise_manifest = manifest
        self.download_worker.finished_ok.connect(self._launch_downloaded_helper)
        self.download_worker.failed.connect(self._on_download_failed)
        self.download_worker.finished.connect(self._enable_update_button)
        self.download_worker.finished.connect(self._finish_update_shutdown)
        self.download_worker.start()

    def _enable_update_button(self) -> None:
        self._update_button.setEnabled(self._control_update_policy != "block")

    def _launch_downloaded_helper(self, path: str) -> None:
        manifest = getattr(self.sender(), "_sunrise_manifest", None)
        if isinstance(manifest, UpdateManifest):
            self._launch_helper(path, manifest)

    def _on_download_progress(self, done: int, total: int) -> None:
        if total > 0:
            percent = max(0, min(100, int(done / total * 100)))
            self._set_update_state(f"업데이트 다운로드 {percent}%")
        else:
            self._set_update_state(f"업데이트 다운로드 {done // 1024 // 1024}MB")

    def _on_download_failed(self, message: str) -> None:
        self._set_update_state("업데이트 실패")
        transaction_dir = self._update_transaction_dir
        if transaction_dir is not None:
            try:
                # Remove only the transaction directory created by this
                # controller.  A failed update must never touch current data.
                staging_root = UPDATE_STAGING_DIR.resolve()
                if transaction_dir.resolve().parent == staging_root:
                    shutil.rmtree(transaction_dir)
            except OSError:
                pass
            self._update_transaction_dir = None
        QMessageBox.critical(self._dialog_parent(), "업데이트 실패", message)
        if self._control_required_now or self._newer_version_session:
            self.exit_application()

    def _launch_helper(self, path: str, manifest: UpdateManifest) -> None:
        candidate = Path(path)
        target = Path(sys.executable).resolve()
        command = [
            str(candidate),
            "--sunrise-update-helper",
            "--target", str(target),
            "--pid", str(os.getpid()),
            "--sha256", manifest.sha256,
        ]
        try:
            subprocess.Popen(command, cwd=str(target.parent), close_fds=True)
        except Exception as exc:
            self._on_download_failed(f"업데이트 교체 프로세스를 시작하지 못했습니다: {exc}")
            return
        self._update_helper_started = True
        QMessageBox.information(
            self._dialog_parent(),
            "업데이트 준비 완료",
            "검증된 새 실행파일을 준비했습니다. 프로그램을 종료한 뒤 자동 교체하고 다시 실행합니다.",
        )

    def _finish_update_shutdown(self) -> None:
        if not self._update_helper_started:
            return
        try:
            setattr(self.ctx.window, "_sunrise_forced_exit", True)
            self.ctx.window.close()
        finally:
            app = QApplication.instance()
            if app is not None:
                QTimer.singleShot(0, app.quit)
