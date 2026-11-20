# -*- coding: utf-8 -*-
from __future__ import annotations

from typing import List, Optional

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QButtonGroup, QMessageBox, QRadioButton

from ..constants import (
    CLIMATE_EIA_OPTIONS, OPEN_FL_OPTIONS, ORG_OPTIONS, PERIOD_BASIS_OPTIONS,
    SEARCH_MODE_OPTIONS, SEARCH_SCOPE_OPTIONS, TAB_NAMES, WNCH_OPTIONS_EIA,
    WNCH_OPTIONS_PER,
)
from ..models import Project, SearchOptions
from ..progress_status import (
    AFTER_STATUS_ALL, status_label_for_options,
    status_options_for_type_code, status_values_for_selection,
)
from ..search_filters import (
    business_type_label, canonical_business_options_for_type_filter,
    canonical_business_type_from_api_code, label_for_code, primary_type_code,
    year_range_bounds,
)
from ..services.search_diagnostics import write_search_diagnostic
from ..services.search_presets import SearchPreset, load_presets, save_presets
from ..ui_helpers import combo_add_options, combo_set_data
from ..utils import normalize_project_search_text, normalize_space
from ..workers import SearchWorker
from .base import WindowController


class SearchController(WindowController):
    """검색 조건과 검색결과의 점진적 표시를 관리한다.

    진행현황을 좌측 패널에서 선택한다. 일반 평가의 완료는 본안 협의완료와
    변경협의 완료만 의미하고, 초안 완료를 포함한 나머지 단계는 진행중으로
    분류한다. 사후환경영향조사는 EIASS 입력현황 4단계를 그대로 사용한다.
    """

    def __init__(self, context):
        super().__init__(context)
        self.status_group = None
        self.status_value_by_id = {}
        self._last_general_status = ""
        self._last_after_status = AFTER_STATUS_ALL
        self._updating_filter_ui = False
        self._last_search_options_signature = None
        self._last_options_tooltip_text = ""
        self.search_worker = None
        self._search_request_id = 0
        self._partial_seen: set[str] = set()
        self._last_search_warning = ""
        self._last_diagnostic_path = None
        self._presets = load_presets(self.ctx.settings)
        self.refresh_preset_combo()

    def _set_search_status(self, text: str) -> None:
        """Publish search state in the left panel and retain the proxy value."""
        self.ctx.views.search.set_search_status(text)
        # ResultsPanel keeps this hidden compatibility label for older
        # controllers and diagnostics; it is no longer part of the central
        # header layout.
        self.ctx.views.results.status_label.setText(text)

    def refresh_preset_combo(self, selected_name: str = "") -> None:
        combo = self.ctx.views.search.combo_preset
        combo.blockSignals(True)
        try:
            combo.clear()
            combo.addItem("저장된 조건 선택", None)
            for preset in self._presets:
                combo.addItem(preset.name, preset.to_dict())
            if selected_name:
                index = combo.findText(selected_name)
                if index >= 0:
                    combo.setCurrentIndex(index)
        finally:
            combo.blockSignals(False)

    def save_current_preset(self) -> None:
        from PyQt5.QtWidgets import QInputDialog
        self._sync_search_options_from_ui()
        name, accepted = QInputDialog.getText(
            self.ctx.window,
            "검색 프리셋 저장",
            "프리셋 이름을 입력하세요:",
        )
        name = normalize_space(name)
        if not accepted or not name:
            return
        existing = next((preset for preset in self._presets if preset.name.casefold() == name.casefold()), None)
        if existing is not None:
            reply = QMessageBox.question(
                self.ctx.window,
                "프리셋 덮어쓰기",
                f"'{existing.name}' 프리셋을 현재 조건으로 바꾸시겠습니까?",
                QMessageBox.Yes | QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                return
            self._presets = [preset for preset in self._presets if preset.name.casefold() != name.casefold()]
        self._presets.append(
            SearchPreset(
                name=name,
                keyword=self.ctx.views.search.keyword_input.text(),
                type_filter=self.ctx.views.search.combo_search_type.currentText(),
                max_pages=self.ctx.views.search.spin_max_pages.value(),
                options=self.ctx.state.search_options,
            )
        )
        self._presets = save_presets(self.ctx.settings, self._presets)
        self.refresh_preset_combo(name)
        self._set_search_status(f"▶ 검색 프리셋 저장: {name}")

    def delete_selected_preset(self) -> None:
        data = self.ctx.views.search.combo_preset.currentData()
        if not isinstance(data, dict):
            QMessageBox.information(self.ctx.window, "검색 프리셋", "삭제할 프리셋을 먼저 선택해 주세요.")
            return
        preset = SearchPreset.from_dict(data)
        self._presets = [item for item in self._presets if item.name.casefold() != preset.name.casefold()]
        self._presets = save_presets(self.ctx.settings, self._presets)
        self.refresh_preset_combo()
        self._set_search_status(f"▶ 검색 프리셋 삭제: {preset.name}")

    def apply_selected_preset(self, index: int) -> None:
        if index <= 0:
            return
        data = self.ctx.views.search.combo_preset.itemData(index)
        if not isinstance(data, dict):
            return
        preset = SearchPreset.from_dict(data)
        self._updating_filter_ui = True
        try:
            type_index = self.ctx.views.search.combo_search_type.findText(preset.type_filter)
            self.ctx.views.search.combo_search_type.blockSignals(True)
            if type_index >= 0:
                self.ctx.views.search.combo_search_type.setCurrentIndex(type_index)
            self.ctx.views.search.combo_search_type.blockSignals(False)
            self.ctx.views.search.keyword_input.setText(preset.keyword)
            self.ctx.views.search.spin_max_pages.setValue(preset.max_pages)
            self.ctx.state.search_options = preset.options
            if primary_type_code(preset.type_filter) == "A":
                self._last_after_status = preset.options.approv_fls or AFTER_STATUS_ALL
            else:
                self._last_general_status = preset.options.complete_fl
        finally:
            self._updating_filter_ui = False
        self._refresh_inline_filter_controls()
        self._set_search_status(f"▶ 검색 프리셋 적용: {preset.name}")

    def _set_result_count(self, value) -> None:
        if isinstance(value, int):
            text = f"검색 결과: <b>{value:,}건</b>"
        else:
            text = f"검색 결과: <b>{value}</b>"
        self.ctx.views.search.lbl_result_count.setText(text)

    def _adapt_options_to_current_type(self) -> None:
        type_filter = self.ctx.views.search.combo_search_type.currentText()
        type_code = primary_type_code(type_filter)
        current = self.ctx.state.search_options
        valid_biz_values = {value for _, value in canonical_business_options_for_type_filter(type_filter)}
        business_type_id = current.business_type_id or canonical_business_type_from_api_code(
            type_filter, current.biz_gubun_cd
        )
        if business_type_id not in valid_biz_values:
            business_type_id = ""

        if type_code == "A":
            selected_status = self._last_after_status or AFTER_STATUS_ALL
        else:
            selected_status = self._last_general_status
        complete_fl, approv_fls = status_values_for_selection(type_code, selected_status)

        valid_wnch_options = (
            WNCH_OPTIONS_EIA if type_code in {"", "E", "S", "P"}
            else WNCH_OPTIONS_PER if type_code == "M"
            else [("전체 단계", "")]
        )
        valid_wnch_values = {val for _, val in valid_wnch_options}
        wnch_fl = current.wnch_fl if current.wnch_fl in valid_wnch_values else ""
        climate_eia_fl = (current.climate_eia_fl or current.climate_fl) if type_code in {"", "S", "E"} else ""
        if type_filter == "기후변화영향평가" and not climate_eia_fl:
            climate_eia_fl = "Y"
        period_basis = "apply" if type_code == "A" else (current.period_basis or "apply")

        self.ctx.state.search_options = SearchOptions(
            complete_fl=complete_fl,
            approv_fls=approv_fls,
            organ_cd=current.organ_cd,
            nrvr_fl="",
            business_type_id=business_type_id,
            biz_gubun_cd="",
            open_fl=current.open_fl,
            wnch_fl=wnch_fl,
            climate_eia_fl=climate_eia_fl,
            period_basis=period_basis,
            search_mode=current.search_mode,
            search_scope=current.search_scope,
            exclude_keywords=current.exclude_keywords,
            start_year=current.start_year,
            end_year=current.end_year,
        )

    def _clear_layout_widgets(self, layout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

    def _set_status_radio_options(self, options, selected_value: str) -> None:
        self._clear_layout_widgets(self.ctx.views.search.status_radio_layout)
        if self.status_group is not None:
            self.status_group.deleteLater()
        self.status_group = QButtonGroup(self.ctx.window)
        self.status_group.setExclusive(True)
        self.status_value_by_id = {}
        columns = 3 if len(options) <= 3 else 2
        for idx, (label, value) in enumerate(options):
            radio = QRadioButton(label, self.ctx.views.search.status_radio_widget)
            if value == "완료":
                radio.setToolTip("본안 협의완료와 변경협의 완료만 검색합니다.")
            elif value == "진행중":
                radio.setToolTip("초안 완료를 포함하여 본안·변경협의 완료 이외의 모든 단계를 검색합니다.")
            else:
                radio.setToolTip(f"EIASS 진행현황 조건: {label}")
            self.status_group.addButton(radio, idx)
            self.status_value_by_id[idx] = value
            self.ctx.views.search.status_radio_layout.addWidget(
                radio, idx // columns, idx % columns
            )
            if value == selected_value:
                radio.setChecked(True)
        if self.status_group.checkedId() < 0 and self.status_group.buttons():
            self.status_group.buttons()[0].setChecked(True)
        self.status_group.buttonClicked.connect(self._sync_search_options_from_ui)

    def _refresh_inline_filter_controls(self) -> None:
        self._updating_filter_ui = True
        try:
            self._adapt_options_to_current_type()
            type_filter = self.ctx.views.search.combo_search_type.currentText()
            type_code = primary_type_code(type_filter)

            if type_code == "A":
                self.ctx.views.search.status_title_label.setText("<b>입력현황</b>")
                selected_status = self.ctx.state.search_options.approv_fls or AFTER_STATUS_ALL
            else:
                self.ctx.views.search.status_title_label.setText("<b>진행현황</b>")
                selected_status = self.ctx.state.search_options.complete_fl
            self._set_status_radio_options(
                status_options_for_type_code(type_code), selected_status
            )
            self.ctx.views.search.status_title_label.show()
            self.ctx.views.search.status_radio_widget.show()

            self.ctx.views.search.combo_organ.blockSignals(True)
            combo_set_data(self.ctx.views.search.combo_organ, self.ctx.state.search_options.organ_cd)
            self.ctx.views.search.combo_organ.blockSignals(False)

            # searchApi의 생태계보전부담금 조건은 응답 계약을 재현 검증할 수 없어 숨긴다.
            self.ctx.views.search.combo_nrvr.blockSignals(True)
            combo_set_data(self.ctx.views.search.combo_nrvr, "")
            self.ctx.views.search.combo_nrvr.hide()
            self.ctx.views.search.label_nrvr.hide()
            self.ctx.views.search.combo_nrvr.blockSignals(False)

            self.ctx.views.search.combo_biz.blockSignals(True)
            biz_options = canonical_business_options_for_type_filter(type_filter)
            combo_add_options(self.ctx.views.search.combo_biz, biz_options)
            combo_set_data(self.ctx.views.search.combo_biz, self.ctx.state.search_options.business_type_id)
            biz_enabled = type_code != "A" and len(biz_options) > 1
            self.ctx.views.search.combo_biz.setEnabled(biz_enabled)
            self.ctx.views.search.label_biz.setEnabled(biz_enabled)
            self.ctx.views.search.combo_biz.blockSignals(False)

            self.ctx.views.search.combo_search_mode.blockSignals(True)
            combo_set_data(self.ctx.views.search.combo_search_mode, self.ctx.state.search_options.search_mode)
            self.ctx.views.search.combo_search_mode.blockSignals(False)

            self.ctx.views.search.combo_search_scope.blockSignals(True)
            combo_set_data(self.ctx.views.search.combo_search_scope, self.ctx.state.search_options.search_scope)
            self.ctx.views.search.combo_search_scope.blockSignals(False)

            self.ctx.views.search.exclude_input.blockSignals(True)
            self.ctx.views.search.exclude_input.setText(self.ctx.state.search_options.exclude_keywords)
            self.ctx.views.search.exclude_input.blockSignals(False)

            if hasattr(self.ctx.views.search, "combo_open_fl"):
                self.ctx.views.search.combo_open_fl.blockSignals(True)
                combo_set_data(self.ctx.views.search.combo_open_fl, self.ctx.state.search_options.open_fl)
                self.ctx.views.search.combo_open_fl.blockSignals(False)

            if hasattr(self.ctx.views.search, "combo_wnch"):
                self.ctx.views.search.combo_wnch.blockSignals(True)
                wnch_opts = (
                    WNCH_OPTIONS_EIA if type_code in {"", "E", "S", "P"}
                    else WNCH_OPTIONS_PER if type_code == "M"
                    else [("전체 단계", "")]
                )
                combo_add_options(self.ctx.views.search.combo_wnch, wnch_opts)
                combo_set_data(self.ctx.views.search.combo_wnch, self.ctx.state.search_options.wnch_fl)
                wnch_enabled = type_code in {"", "E", "S", "M", "P"}
                self.ctx.views.search.combo_wnch.setEnabled(wnch_enabled)
                if hasattr(self.ctx.views.search, "label_wnch"):
                    self.ctx.views.search.label_wnch.setEnabled(wnch_enabled)
                self.ctx.views.search.combo_wnch.blockSignals(False)

            if hasattr(self.ctx.views.search, "combo_climate_eia"):
                self.ctx.views.search.combo_climate_eia.blockSignals(True)
                combo_set_data(self.ctx.views.search.combo_climate_eia, self.ctx.state.search_options.climate_eia_fl)
                climate_enabled = type_code in {"", "S", "E"}
                self.ctx.views.search.combo_climate_eia.setEnabled(climate_enabled)
                if hasattr(self.ctx.views.search, "label_climate_eia"):
                    self.ctx.views.search.label_climate_eia.setEnabled(climate_enabled)
                self.ctx.views.search.combo_climate_eia.blockSignals(False)

            if hasattr(self.ctx.views.search, "combo_period_basis"):
                self.ctx.views.search.combo_period_basis.blockSignals(True)
                combo_set_data(self.ctx.views.search.combo_period_basis, self.ctx.state.search_options.period_basis)
                basis_enabled = type_code != "A"
                self.ctx.views.search.combo_period_basis.setEnabled(basis_enabled)
                if hasattr(self.ctx.views.search, "label_period_basis"):
                    self.ctx.views.search.label_period_basis.setEnabled(basis_enabled)
                self.ctx.views.search.combo_period_basis.blockSignals(False)

            self.ctx.views.search.set_period(
                self.ctx.state.search_options.start_year,
                self.ctx.state.search_options.end_year,
            )
        finally:
            self._updating_filter_ui = False
        self._sync_search_options_from_ui()

    def _checked_status_value(self) -> str:
        if self.status_group is None:
            return ""
        return self.status_value_by_id.get(self.status_group.checkedId(), "")

    def _sync_search_options_from_ui(self, *args) -> None:
        if self._updating_filter_ui:
            return
        type_filter = self.ctx.views.search.combo_search_type.currentText()
        type_code = primary_type_code(type_filter)
        organ_cd = self.ctx.views.search.combo_organ.currentData() or ""
        search_mode = self.ctx.views.search.combo_search_mode.currentData() or "contains"
        search_scope = self.ctx.views.search.combo_search_scope.currentData() or "all_fields"
        exclude_keywords = self.ctx.views.search.exclude_input.text().strip()
        nrvr_fl = ""
        business_type_id = (
            self.ctx.views.search.combo_biz.currentData() or ""
            if self.ctx.views.search.combo_biz.isEnabled()
            else ""
        )
        open_fl = (
            self.ctx.views.search.combo_open_fl.currentData() or ""
            if hasattr(self.ctx.views.search, "combo_open_fl")
            else ""
        )
        wnch_fl = (
            self.ctx.views.search.combo_wnch.currentData() or ""
            if hasattr(self.ctx.views.search, "combo_wnch") and self.ctx.views.search.combo_wnch.isEnabled()
            else ""
        )
        climate_eia_fl = (
            self.ctx.views.search.combo_climate_eia.currentData() or ""
            if hasattr(self.ctx.views.search, "combo_climate_eia") and self.ctx.views.search.combo_climate_eia.isEnabled()
            else ""
        )
        period_basis = (
            self.ctx.views.search.combo_period_basis.currentData() or "apply"
            if hasattr(self.ctx.views.search, "combo_period_basis") and self.ctx.views.search.combo_period_basis.isEnabled()
            else "apply"
        )
        if type_code == "A":
            nrvr_fl = ""
            business_type_id = ""
            wnch_fl = ""
            climate_eia_fl = ""
            period_basis = "apply"

        selected_status = self._checked_status_value()
        complete_fl, approv_fls = status_values_for_selection(type_code, selected_status)
        if type_code == "A":
            self._last_after_status = approv_fls
        else:
            self._last_general_status = complete_fl

        start_year, end_year = self.ctx.views.search.selected_period()
        lower = year_range_bounds(start_year, start=True)
        upper = year_range_bounds(end_year, start=False)
        if lower is not None and upper is not None and lower > upper:
            start_year, end_year = end_year, start_year
            self.ctx.views.search.set_period(start_year, end_year)

        signature = (
            type_filter,
            complete_fl,
            approv_fls,
            organ_cd,
            nrvr_fl,
            business_type_id,
            open_fl,
            wnch_fl,
            climate_eia_fl,
            period_basis,
            search_mode,
            search_scope,
            exclude_keywords,
            start_year,
            end_year,
        )
        if signature == self._last_search_options_signature:
            return
        self._last_search_options_signature = signature
        self.ctx.state.search_options = SearchOptions(
            complete_fl=complete_fl,
            approv_fls=approv_fls,
            organ_cd=organ_cd,
            nrvr_fl=nrvr_fl,
            business_type_id=business_type_id,
            biz_gubun_cd="",
            open_fl=open_fl,
            wnch_fl=wnch_fl,
            climate_eia_fl=climate_eia_fl,
            period_basis=period_basis,
            search_mode=search_mode,
            search_scope=search_scope,
            exclude_keywords=exclude_keywords,
            start_year=start_year,
            end_year=end_year,
        )
        self.update_search_options_tooltip()

    def on_search_type_changed(self) -> None:
        self._refresh_inline_filter_controls()

    def reset_inline_search_filters(self) -> None:
        was_running = bool(self.search_worker and self.search_worker.isRunning())
        self._search_request_id += 1
        if was_running:
            self.search_worker.request_cancel()
            self.ctx.views.search.btn_search.setText("중지 중...")
            self.ctx.views.search.btn_search.setEnabled(False)
        self._last_general_status = ""
        self._last_after_status = AFTER_STATUS_ALL
        self._last_search_options_signature = None
        self._last_options_tooltip_text = ""
        self.ctx.state.search_options = SearchOptions()
        self.ctx.state.jump_target_name = ""
        self.ctx.state.jump_target_eia_cd = ""
        self._updating_filter_ui = True
        try:
            self.ctx.views.search.combo_preset.setCurrentIndex(0)
            self.ctx.views.search.combo_search_type.setCurrentIndex(0)
            self.ctx.views.search.keyword_input.clear()
            self.ctx.views.search.exclude_input.clear()
            self.ctx.views.search.spin_max_pages.setValue(5)
        finally:
            self._updating_filter_ui = False
        self._refresh_inline_filter_controls()
        self._set_result_count(0)
        if was_running:
            self._set_search_status(
                f"▶ 검색 중지 요청됨 · 검색조건 초기화: {self.search_options_summary()}"
            )
        else:
            self._restore_search_button()
            self._set_search_status(f"▶ 검색 조건 초기화: {self.search_options_summary()}")

    def open_search_options_dialog(self) -> None:
        self._refresh_inline_filter_controls()
        QMessageBox.information(self.ctx.window, "상세검색", "상세검색 조건은 좌측 검색 패널에서 직접 선택하면 됩니다.")

    def search_options_summary(self) -> str:
        type_filter = self.ctx.views.search.combo_search_type.currentText()
        type_code = primary_type_code(type_filter)
        organ_label = label_for_code(ORG_OPTIONS, self.ctx.state.search_options.organ_cd)
        status_label = status_label_for_options(type_code, self.ctx.state.search_options)
        mode_label = label_for_code(SEARCH_MODE_OPTIONS, self.ctx.state.search_options.search_mode)
        scope_label = label_for_code(SEARCH_SCOPE_OPTIONS, self.ctx.state.search_options.search_scope)
        exclude_text = self.ctx.state.search_options.exclude_keywords or "없음"
        period_text = (
            "전체 기간"
            if not self.ctx.state.search_options.start_year and not self.ctx.state.search_options.end_year
            else f"{self.ctx.state.search_options.start_year or '처음'}~{self.ctx.state.search_options.end_year or '현재'}"
        )
        open_label = label_for_code(OPEN_FL_OPTIONS, self.ctx.state.search_options.open_fl)
        if type_code == "A":
            return (
                f"입력현황={status_label}, 협의기관={organ_label}, 공개여부={open_label}, 검색대상={scope_label}, 검색방식={mode_label}, 제외어={exclude_text}, "
                f"기간={period_text}, 사업구분=미적용"
            )
        business_type_id = self.ctx.state.search_options.business_type_id
        biz_label = business_type_label(business_type_id)
        wnch_opts = WNCH_OPTIONS_EIA if type_code == "E" else WNCH_OPTIONS_PER
        wnch_label = label_for_code(wnch_opts, self.ctx.state.search_options.wnch_fl)
        climate_label = label_for_code(CLIMATE_EIA_OPTIONS, self.ctx.state.search_options.climate_eia_fl)
        basis_label = label_for_code(PERIOD_BASIS_OPTIONS, self.ctx.state.search_options.period_basis)
        if status_label == "완료":
            status_label = "완료(본안·변경협의)"
        elif status_label == "진행중":
            status_label = "진행중(초안 완료 포함)"
        extra_parts = [f"공개여부={open_label}"]
        if self.ctx.state.search_options.wnch_fl:
            extra_parts.append(f"평가단계={wnch_label}")
        if type_code in {"", "S", "E"} and self.ctx.state.search_options.climate_eia_fl:
            extra_parts.append(f"기후변화={climate_label}")
        extra_str = ", ".join(extra_parts)
        return (
            f"진행현황={status_label}, 협의기관={organ_label}, {extra_str}, 검색대상={scope_label}, 검색방식={mode_label}, 제외어={exclude_text}, "
            f"기간({basis_label})={period_text}, 사업구분={biz_label}"
        )

    def update_search_options_tooltip(self) -> None:
        summary = self.search_options_summary()
        type_label = self.ctx.views.search.combo_search_type.currentText()
        type_code = primary_type_code(type_label)
        options = self.ctx.state.search_options
        status_label = status_label_for_options(type_code, options)
        organ_label = label_for_code(ORG_OPTIONS, options.organ_cd)
        compact_parts = [type_label, status_label, organ_label]
        if options.business_type_id:
            compact_parts.append(business_type_label(options.business_type_id))
        if options.start_year or options.end_year:
            compact_parts.append(f"{options.start_year or '처음'}~{options.end_year or '현재'}")
        # The complete condition list is available on hover.  The persistent
        # search summary keeps only the decision-critical filters on one line
        # so it remains useful without turning the sidebar into a text wall.
        text = f"현재 조건: {' · '.join(compact_parts)}"
        tooltip = f"▶ 현재 검색조건: [{type_label}] / {summary}"
        if tooltip == self._last_options_tooltip_text:
            return
        self._last_options_tooltip_text = tooltip
        self.ctx.views.search.lbl_filter_summary.setText(text)
        self.ctx.views.search.lbl_filter_summary.setToolTip(tooltip)
        # The visible duplicate summary line was removed in v4.6.4. Keep the
        # complete current-condition text available from the compact progress
        # card itself so no diagnostic/context information is lost.
        self.ctx.views.search.summary_frame.setToolTip(tooltip)
        self.ctx.views.search.combo_search_type.setToolTip(summary)

    def _reset_result_ui(self) -> None:
        results_controller = self.ctx.controllers.require_results()
        results_controller.reset_for_new_search()
        self.ctx.controllers.require_download().reset_for_new_search()
        self.ctx.controllers.require_pdf().clean_pdf_cache()
        self.ctx.state.search_results.clear()
        self.ctx.state.checked_project_keys.clear()
        self.ctx.result_pages.reset()
        self._partial_seen.clear()
        self.ctx.state.current_project = None
        self.ctx.state.current_attachments.clear()
        self.ctx.views.documents.doc_table.setRowCount(0)
        self.ctx.views.documents.filter_bar.set_options([])
        self.ctx.views.documents.availability_frame.hide()
        self.ctx.views.documents.lbl_availability.clear()
        self.ctx.views.documents.lbl_availability.hide()
        self.ctx.views.documents.btn_open_progress.hide()
        if hasattr(self.ctx.views.documents, "btn_open_public_decision"):
            self.ctx.views.documents.btn_open_public_decision.hide()
        self.ctx.views.documents.btn_open_public_draft.hide()
        if hasattr(self.ctx.views.documents, "btn_open_hearing"):
            self.ctx.views.documents.btn_open_hearing.hide()
        self.ctx.state.current_detail = None
        self.ctx.views.detail.reset_details()
        self.ctx.views.detail.lbl_project_name.setText("사업을 선택하면 사업명이 표시됩니다.")
        self.ctx.views.detail.btn_map_search.setEnabled(False)
        if hasattr(self.ctx.views.detail, "btn_open_eiass"):
            self.ctx.views.detail.btn_open_eiass.setEnabled(False)
        self.ctx.controllers.require_pdf().update_preview_status("검색 결과에서 사업을 선택하면 문서 목록이 표시됩니다.")
        self.ctx.views.results.tabs.clear()
        self.ctx.views.results.show_empty_state()
        results_controller._refresh_result_pager()
        self._set_result_count(0)
        for table in self.ctx.views.results.tab_tables.values():
            table.setRowCount(0)

    def run_search(self) -> None:
        keyword = normalize_space(self.ctx.views.search.keyword_input.text())
        type_filter = self.ctx.views.search.combo_search_type.currentText()
        self._sync_search_options_from_ui()
        search_options = self.ctx.state.search_options
        if self.search_worker and self.search_worker.isRunning():
            self.cancel_search()
            return

        self._search_request_id += 1
        request_id = self._search_request_id
        self._reset_result_ui()
        self._last_search_warning = ""
        self.ctx.views.search.btn_search.setText("검색 중지")
        self.ctx.views.search.btn_search.setEnabled(True)
        search_target = f"사업명='{keyword}'" if keyword else "사업명 미입력·조건검색"
        self._set_search_status(
            f"▶ 검색 준비 중... {search_target} / [{type_filter}] / {self.search_options_summary()}"
        )
        self.search_worker = self.ctx.track_worker(
            SearchWorker(keyword, type_filter, search_options, self.ctx.make_config())
        )
        self.search_worker._sunrise_request_id = request_id
        self.search_worker.progress.connect(self._on_search_progress_signal)
        if hasattr(self.search_worker, "partial_results"):
            self.search_worker.partial_results.connect(self._on_search_partial_signal)
        self.search_worker.finished_ok.connect(self._on_search_finished_signal)
        self.search_worker.failed.connect(self._on_search_failed_signal)
        self.search_worker.cancelled.connect(self._on_search_cancelled_signal)
        self.search_worker.partial_failure.connect(self._on_search_warning_signal)
        self.search_worker.diagnostics_ready.connect(self._on_search_diagnostics_signal)
        self.search_worker.finished.connect(self._on_search_thread_finished_signal)
        self.search_worker.start()

    start_search = run_search

    def _signal_request_id(self) -> int:
        source = self.sender()
        return int(getattr(source, "_sunrise_request_id", -1))

    def _on_search_progress_signal(self, message: str) -> None:
        self._on_search_progress(self._signal_request_id(), message)

    def _on_search_partial_signal(self, projects: List[Project]) -> None:
        self._on_search_partial_request(self._signal_request_id(), projects)

    def _on_search_finished_signal(self, results: List[Project]) -> None:
        self._on_search_finished_request(self._signal_request_id(), results)

    def _on_search_failed_signal(self, message: str) -> None:
        self._on_search_failed_request(self._signal_request_id(), message)

    def _on_search_cancelled_signal(self) -> None:
        self._on_search_cancelled_request(self._signal_request_id())

    def _on_search_warning_signal(self, message: str) -> None:
        self._on_search_warning_request(self._signal_request_id(), message)

    def _on_search_diagnostics_signal(self, payload: dict) -> None:
        self._on_search_diagnostics_request(self._signal_request_id(), payload)

    def _on_search_thread_finished_signal(self) -> None:
        source = self.sender()
        self._on_search_thread_finished(self._signal_request_id(), source)

    def _on_search_progress(self, request_id: int, message: str) -> None:
        if request_id == self._search_request_id:
            self._set_search_status(f"▶ {message}")

    def _on_search_partial_request(self, request_id: int, projects: List[Project]) -> None:
        if request_id == self._search_request_id:
            self.on_search_partial(projects)

    def _on_search_finished_request(self, request_id: int, results: List[Project]) -> None:
        if request_id == self._search_request_id:
            self.on_search_finished(results)

    def _on_search_failed_request(self, request_id: int, message: str) -> None:
        if request_id == self._search_request_id:
            self.on_search_failed(message)

    def _on_search_cancelled_request(self, request_id: int) -> None:
        if request_id == self._search_request_id:
            self.on_search_cancelled()

    def _on_search_warning_request(self, request_id: int, message: str) -> None:
        if request_id == self._search_request_id:
            self.on_search_warning(message)

    def _on_search_diagnostics_request(self, request_id: int, payload: dict) -> None:
        if request_id == self._search_request_id:
            self.on_search_diagnostics(payload)

    def _on_search_thread_finished(self, request_id: int, source) -> None:
        # A reset invalidates the queued worker signals. Restore the button only
        # after the old QThread has actually exited, so a new search cannot
        # overlap a still-closing client/session.
        if request_id != self._search_request_id and source is self.search_worker:
            self._restore_search_button()

    def cancel_search(self) -> None:
        if not self.search_worker or not self.search_worker.isRunning():
            return
        self.search_worker.request_cancel()
        self.ctx.views.search.btn_search.setText("중지 중...")
        self.ctx.views.search.btn_search.setEnabled(False)
        self._set_search_status(
            f"▶ 검색 중지 요청됨 · 현재 {len(self.ctx.state.search_results):,}건은 유지합니다."
        )

    def _restore_search_button(self) -> None:
        self.ctx.views.search.btn_search.setText("검색 실행")
        self.ctx.views.search.btn_search.setEnabled(True)

    def on_search_cancelled(self) -> None:
        self._restore_search_button()
        count = len(self.ctx.state.search_results)
        self._set_result_count(count)
        self._set_search_status(
            f"▶ 검색이 중지되었습니다. 현재 {count:,}건의 수신 결과를 유지합니다."
        )
        self.ctx.controllers.require_results().schedule_visible_original_verification()

    def on_search_warning(self, message: str) -> None:
        self._last_search_warning = message

    def on_search_diagnostics(self, payload: dict) -> None:
        self._last_diagnostic_path = write_search_diagnostic(payload)
        if self._last_diagnostic_path is not None:
            self.ctx.views.search.lbl_search_status.setToolTip(
                f"검색 진단 보고서: {self._last_diagnostic_path}"
            )

    def _set_result_tab_caption(self, type_name: str, count: int) -> int:
        table = self.ctx.views.results.tab_tables[type_name]
        tabs = self.ctx.views.results.tabs
        self.ctx.views.results.prepare_result_tabs()
        caption = f"{type_name} ({count:,}건)"
        index = tabs.indexOf(table)
        if index is None or index < 0:
            index = tabs.addTab(table, caption)
        else:
            tabs.setTabText(index, caption)
        tabs.setTabToolTip(index, caption)
        return index

    def on_search_partial(self, projects: List[Project]) -> None:
        new_projects = [project for project in projects if project.key not in self._partial_seen]
        if not new_projects:
            return
        for project in new_projects:
            self._partial_seen.add(project.key)
        prev_counts = {
            type_name: self.ctx.result_pages.total_count(type_name)
            for type_name in TAB_NAMES
        }
        new_types = {project.type for project in new_projects}
        self.ctx.state.search_results.extend(new_projects)
        self.ctx.result_pages.append_items(new_projects, key=lambda project: project.type)

        results_controller = self.ctx.controllers.require_results()
        page_size = self.ctx.result_pages.page_size
        for type_name in TAB_NAMES:
            if type_name not in new_types:
                continue
            self._set_result_tab_caption(
                type_name,
                self.ctx.result_pages.total_count(type_name),
            )
            if self.ctx.result_pages.current_page(type_name) == 1:
                table = self.ctx.views.results.tab_tables[type_name]
                if prev_counts[type_name] < page_size or table.rowCount() < page_size:
                    results_controller._render_result_page(type_name)
        results_controller._refresh_result_pager()
        self._set_result_count(len(self.ctx.state.search_results))
        self._set_search_status(
            f"▶ 검색 중... 현재 {len(self.ctx.state.search_results):,}건 수신"
        )

    def _visible_result_keys_by_type(self) -> dict[str, list[str]]:
        return {
            type_name: [project.key for project in self.ctx.result_pages.items_by_type[type_name]]
            for type_name in TAB_NAMES
        }

    def _find_best_matching_project(self, results: List[Project]) -> Optional[Project]:
        target_code = normalize_space(getattr(self.ctx.state, "jump_target_eia_cd", "") or "")
        target_name = normalize_space(
            getattr(self.ctx.state, "jump_target_name", "")
            or self.ctx.views.search.keyword_input.text()
        )
        if target_code and target_code not in {"EIASS", "EIASS2026"}:
            by_code = next(
                (p for p in results if normalize_space(p.eia_cd).upper() == target_code.upper()),
                None,
            )
            if by_code is not None:
                return by_code
        if target_name:
            target_norm = normalize_project_search_text(target_name)
            if target_norm:
                by_exact_name = next(
                    (p for p in results if normalize_project_search_text(p.name) == target_norm),
                    None,
                )
                if by_exact_name is not None:
                    return by_exact_name
                by_contains = next(
                    (p for p in results if target_norm in normalize_project_search_text(p.name)),
                    None,
                )
                if by_contains is not None:
                    return by_contains
        return None

    def on_search_finished(self, results: List[Project]) -> None:
        self._restore_search_button()
        grouped_results = {
            type_name: [project for project in results if project.type == type_name]
            for type_name in TAB_NAMES
        }
        final_keys = {
            type_name: [project.key for project in grouped_results[type_name]]
            for type_name in TAB_NAMES
        }
        partial_keys = self._visible_result_keys_by_type()
        self.ctx.state.search_results = list(results)

        results_controller = self.ctx.controllers.require_results()
        previous_active_widget = self.ctx.views.results.tabs.currentWidget()
        if partial_keys != final_keys:
            # Compatibility workers may not emit partial batches. Rebuild only in
            # that case; normal searches keep the rows already shown on screen.
            self.ctx.result_pages.set_grouped_items(grouped_results)
            self.ctx.views.results.tabs.blockSignals(True)
            try:
                self.ctx.views.results.tabs.clear()
                for type_name in TAB_NAMES:
                    type_results = self.ctx.result_pages.items_by_type[type_name]
                    if not type_results:
                        continue
                    self._set_result_tab_caption(type_name, len(type_results))
                    results_controller._render_result_page(type_name)
                if previous_active_widget is not None:
                    restored_idx = self.ctx.views.results.tabs.indexOf(previous_active_widget)
                    if restored_idx is not None and restored_idx >= 0:
                        self.ctx.views.results.tabs.setCurrentIndex(restored_idx)
            finally:
                self.ctx.views.results.tabs.blockSignals(False)
        else:
            # The final signal used to clear and recreate every row. It usually
            # repeats the already-rendered partial rows, so preserve the page
            # and repaint only when the final objects were enriched.
            self.ctx.result_pages.replace_grouped_items(grouped_results)
            for type_name in TAB_NAMES:
                table = self.ctx.views.results.tab_tables[type_name]
                index = self.ctx.views.results.tabs.indexOf(table)
                count = len(grouped_results[type_name])
                if count:
                    self._set_result_tab_caption(type_name, count)
                    displayed = []
                    for row in range(table.rowCount()):
                        item = table.item(row, 1)
                        displayed.append(item.data(Qt.UserRole) if item else None)
                    final_page = self.ctx.result_pages.page_items(type_name)
                    if len(displayed) != len(final_page) or any(
                        not isinstance(old, Project) or old != new
                        for old, new in zip(displayed, final_page)
                    ):
                        results_controller._render_result_page(type_name)
                elif index is not None and index >= 0:
                    self.ctx.views.results.tabs.removeTab(index)
        results_controller._refresh_result_pager()
        results_controller.schedule_visible_original_verification()
        has_jump_target = bool(
            getattr(self.ctx.state, "jump_target_name", "")
            or getattr(self.ctx.state, "jump_target_eia_cd", "")
        )
        if results and (self.ctx.state.current_project is None or has_jump_target):
            best_proj = self._find_best_matching_project(results)
            self.ctx.state.jump_target_name = ""
            self.ctx.state.jump_target_eia_cd = ""
            selected_ok = False
            if best_proj is not None and best_proj.type in self.ctx.views.results.tab_tables:
                target_table = self.ctx.views.results.tab_tables[best_proj.type]
                tab_idx = self.ctx.views.results.tabs.indexOf(target_table)
                if tab_idx is not None and tab_idx >= 0:
                    self.ctx.views.results.tabs.setCurrentIndex(tab_idx)
                type_items = grouped_results.get(best_proj.type, [])
                if best_proj in type_items:
                    item_idx = type_items.index(best_proj)
                    target_page = (item_idx // max(1, self.ctx.result_pages.page_size)) + 1
                    if target_page != self.ctx.result_pages.current_page(best_proj.type):
                        self.ctx.result_pages.set_page(best_proj.type, target_page)
                        results_controller._render_result_page(best_proj.type)
                        results_controller._refresh_result_pager()
                target_row = -1
                for r in range(target_table.rowCount()):
                    cell = target_table.item(r, 1) or target_table.item(r, 0)
                    row_proj = cell.data(Qt.UserRole) if cell is not None else None
                    if isinstance(row_proj, Project) and (
                        row_proj.key == best_proj.key or row_proj.name == best_proj.name
                    ):
                        target_row = r
                        break
                if target_row >= 0:
                    if hasattr(target_table, "clearSelection"):
                        target_table.clearSelection()
                    if hasattr(target_table, "setCurrentCell"):
                        target_table.setCurrentCell(target_row, 1)
                    target_table.selectRow(target_row)
                    results_controller.on_project_selected(target_table)
                    selected_ok = True
            if not selected_ok:
                active_table = self.ctx.views.results.tabs.currentWidget()
                if active_table is not None and hasattr(active_table, "rowCount") and active_table.rowCount() > 0:
                    if hasattr(active_table, "clearSelection"):
                        active_table.clearSelection()
                    if hasattr(active_table, "setCurrentCell"):
                        active_table.setCurrentCell(0, 1)
                    active_table.selectRow(0)
                    results_controller.on_project_selected(active_table)
        selected_type = self.ctx.views.search.combo_search_type.currentText()
        condition_summary = self.search_options_summary()
        self._set_result_count(len(results))
        if not results:
            self.ctx.views.results.show_empty_state()
            results_controller._refresh_result_pager()
            self._set_search_status(
                f"▶ 검색 결과가 없습니다. [{selected_type}] / {condition_summary}"
            )
        else:
            warning = f" · {self._last_search_warning}" if self._last_search_warning else ""
            self._set_search_status(
                f"▶ 총 <b>{len(results):,}</b>건 검색됨 · 목록은 "
                f"{self.ctx.result_pages.page_size}건씩 표시 [{selected_type}] / {condition_summary}{warning}"
            )

    def on_search_failed(self, message: str) -> None:
        self._restore_search_button()
        self._set_result_count("실패")
        self._set_search_status("▶ 검색 실패")
        QMessageBox.critical(self.ctx.window, "검색 오류", message)
