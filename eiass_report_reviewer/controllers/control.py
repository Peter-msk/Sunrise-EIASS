# -*- coding: utf-8 -*-
from __future__ import annotations

from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import QMessageBox

from ..constants import APP_NAME
from ..logging_config import LOGGER
from ..services.sunrise_control import ControlDecision
from ..workers import SunriseControlWorker
from .base import WindowController


class SunriseControlController(WindowController):
    """Resolve central policy only; product updater remains the sole update owner."""

    def __init__(self, context):
        super().__init__(context)
        self.worker = None
        self.last_decision: ControlDecision | None = None

    def startup_check(self) -> None:
        if self.worker and self.worker.isRunning():
            return
        self.ctx.views.status.lbl_update_state.setText("Sunrise Control 확인 중...")
        self.worker = self.ctx.track_worker(SunriseControlWorker())
        self.worker.finished_ok.connect(self._apply_decision)
        self.worker.start()

    def _show_business_ui(self) -> None:
        window = self.ctx.window
        if not window.isVisible():
            window.show()
            window.raise_()
            window.activateWindow()

    def _apply_decision(self, decision) -> None:
        update_controller = self.ctx.controllers.require_update()
        if not isinstance(decision, ControlDecision):
            LOGGER.warning("Ignoring invalid Sunrise Control decision: %r", decision)
            self._show_business_ui()
            update_controller.startup_check()
            return

        self.last_decision = decision
        LOGGER.info(
            "Sunrise Control: source=%s revision=%s operation=%s update=%s required_now=%s",
            decision.source, decision.control_revision, decision.operation,
            decision.update, decision.update_required_now,
        )
        update_controller.apply_control_policy(decision.update, decision.update_required_now)

        if decision.operation != "allow":
            if decision.update_required_now:
                # Recovery path: do not expose normal business UI; existing updater owns the update.
                update_controller.startup_check(force_required=True)
                return
            self._show_operation_block(decision)
            return

        # Control admission is complete. From here the product behaves as it did
        # before Control: show the normal UI, then run or skip the existing updater.
        self._show_business_ui()
        if decision.update == "block":
            self.ctx.views.status.lbl_update_state.setText(
                "중앙 정책에 따라 업데이트 확인이 비활성화되었습니다."
            )
            return
        update_controller.startup_check(force_required=decision.update_required_now)

    def _show_operation_block(self, decision: ControlDecision) -> None:
        if decision.operation == "maintenance":
            title = "시스템 점검"
            default_message = "현재 시스템 점검 중입니다.\n잠시 후 다시 실행해 주세요."
        else:
            title = "사용 중지 안내"
            default_message = "현재 이 프로그램의 사용이 일시 중지되었습니다.\n공지 또는 업데이트 안내를 확인해 주세요."
        QMessageBox.information(
            None, title, f"{APP_NAME}\n\n{decision.message or default_message}"
        )
        QTimer.singleShot(0, self.ctx.controllers.require_update().exit_application)
