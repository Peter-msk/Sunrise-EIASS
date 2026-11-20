# -*- coding: utf-8 -*-
from __future__ import annotations

from dataclasses import asdict

from PyQt5.QtWidgets import QMessageBox

from ..logging_config import LOGGER
from ..storage_paths import LOCAL_DATA_ROOT, SETTINGS_FILE
from ..services.diagnostic_bundle import create_diagnostic_bundle
from .base import WindowController


class SupportController(WindowController):
    """Create a redacted support bundle without collecting report contents."""

    def open_external_service(self, label: str, url: str) -> None:
        import webbrowser
        portal_tabs = getattr(self.ctx.window, "portal_tabs", None)
        switched = False
        if portal_tabs is not None and hasattr(portal_tabs, "navigate_to_service"):
            switched = bool(portal_tabs.navigate_to_service(label, url))
        if not switched and url:
            webbrowser.open(str(url))
        if switched:
            self.ctx.views.search.set_search_status(f"▶ EIASS 상단 탭 이동 및 연계 열기: {label}")
        elif url:
            self.ctx.views.search.set_search_status(f"▶ EIASS 연계 서비스 열기: {label}")

    def open_group_directory(self, kind: str) -> None:
        """Open the actual per-product folder via the native file manager."""
        from PyQt5.QtCore import QUrl
        from PyQt5.QtGui import QDesktopServices
        path = LOCAL_DATA_ROOT if kind == "data" else SETTINGS_FILE.parent if kind == "settings" else None
        if path is None:
            raise ValueError("Unknown EIASS directory kind")
        try:
            path.mkdir(parents=True, exist_ok=True)
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
                raise OSError("탐색기를 열 수 없습니다.")
        except OSError as exc:
            LOGGER.exception("Sunrise Group 폴더 열기 실패")
            QMessageBox.warning(self.ctx.window, "폴더 열기 실패", f"폴더를 열지 못했습니다.\n{path}\n\n{exc}")

    def create_diagnostic_bundle(self) -> None:
        try:
            snapshots = [asdict(item) for item in self.ctx.worker_registry.snapshots()]
            output = create_diagnostic_bundle(
                self.ctx.state.download_path,
                worker_snapshots=snapshots,
                extra_summary={
                    "search_result_count": len(self.ctx.state.search_results),
                    "checked_project_count": len(self.ctx.state.checked_project_keys),
                    "download_folder": "<USER_SELECTED_FOLDER>",
                },
            )
            QMessageBox.information(
                self.ctx.window,
                "진단자료 생성 완료",
                "개인 경로를 마스킹한 진단 ZIP을 생성했습니다.\n\n"
                f"저장 위치:\n{output}",
            )
        except Exception as exc:
            LOGGER.exception("진단자료 생성 실패")
            QMessageBox.critical(
                self.ctx.window,
                "진단자료 생성 실패",
                f"진단자료를 생성하지 못했습니다.\n\n{exc}",
            )
