# -*- coding: utf-8 -*-
from __future__ import annotations

from typing import Optional

from PyQt5.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QVBoxLayout, QWidget,
)

from .constants import ORG_OPTIONS, STATUS_OPTIONS_AFTER, STATUS_OPTIONS_GENERAL
from .models import SearchOptions
from .search_filters import (
    approv_fls_from_complete_fl, canonical_business_options_for_type_filter,
    normalize_complete_fl_for_api, primary_type_code,
)
from .ui_helpers import combo_add_options, combo_set_data
from .utils import normalize_space
from .resources import official_icon
from .ui.theme import APP_STYLESHEET


class SearchOptionsDialog(QDialog):
    def __init__(self, parent: Optional[QWidget], type_filter: str, options: SearchOptions):
        super().__init__(parent)
        self.setObjectName("SearchOptionsDialog")
        self.setStyleSheet(APP_STYLESHEET)
        self.type_filter = normalize_space(type_filter) or "전체"
        self.search_mode = options.search_mode
        self.search_scope = options.search_scope
        self.exclude_keywords = options.exclude_keywords
        self.start_year = options.start_year
        self.end_year = options.end_year
        self.setWindowTitle("상세검색 조건")
        icon = official_icon()
        if not icon.isNull():
            self.setWindowIcon(icon)
        self.setModal(True)
        self.resize(440, 280)

        layout = QVBoxLayout(self)
        guide = QLabel(f"현재 평가구분: <b>{self.type_filter}</b>")
        guide.setWordWrap(True)
        layout.addWidget(guide)

        form = QFormLayout()
        form.setSpacing(10)

        self.combo_status = QComboBox()
        if primary_type_code(self.type_filter) == "A":
            combo_add_options(self.combo_status, STATUS_OPTIONS_AFTER)
            combo_set_data(self.combo_status, options.approv_fls or "3")
            form.addRow("입력현황", self.combo_status)
        else:
            combo_add_options(self.combo_status, STATUS_OPTIONS_GENERAL)
            combo_set_data(self.combo_status, normalize_complete_fl_for_api(options.complete_fl) or "완료")
            form.addRow("진행현황", self.combo_status)

        self.combo_organ = QComboBox()
        combo_add_options(self.combo_organ, ORG_OPTIONS)
        combo_set_data(self.combo_organ, options.organ_cd)
        form.addRow("협의기관", self.combo_organ)

        # 호환 속성만 유지한다. 공개 searchApi의 조건 계약이 안정적으로 확인될 때까지 숨김.
        self.combo_nrvr = QComboBox(self)
        self.combo_nrvr.addItem("미사용", "")
        self.combo_nrvr.hide()

        self.combo_biz = QComboBox()
        biz_options = canonical_business_options_for_type_filter(self.type_filter)
        combo_add_options(self.combo_biz, biz_options)
        combo_set_data(self.combo_biz, options.business_type_id)
        biz_enabled = primary_type_code(self.type_filter) in {"S", "M", "E", "P"}
        self.combo_biz.setEnabled(biz_enabled)
        form.addRow("사업구분", self.combo_biz)

        layout.addLayout(form)

        note = QLabel("※ 사업구분은 단일 평가구분에서만 적용됩니다. 생태계보전부담금 조건은 searchApi 응답 일치성이 확인될 때까지 숨김 처리했습니다.")
        note.setObjectName("SearchOptionsNote")
        note.setWordWrap(True)
        layout.addWidget(note)

        self.button_box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel | QDialogButtonBox.Reset)
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        reset_btn = self.button_box.button(QDialogButtonBox.Reset)
        if reset_btn:
            reset_btn.setText("초기화")
            reset_btn.clicked.connect(self.reset_defaults)
        ok_btn = self.button_box.button(QDialogButtonBox.Ok)
        if ok_btn:
            ok_btn.setText("적용")
        cancel_btn = self.button_box.button(QDialogButtonBox.Cancel)
        if cancel_btn:
            cancel_btn.setText("취소")
        layout.addWidget(self.button_box)

    def reset_defaults(self) -> None:
        if primary_type_code(self.type_filter) == "A":
            combo_set_data(self.combo_status, "3")
        else:
            combo_set_data(self.combo_status, "완료")
        combo_set_data(self.combo_organ, "")
        combo_set_data(self.combo_nrvr, "")
        combo_set_data(self.combo_biz, "")

    def selected_options(self) -> SearchOptions:
        type_code = primary_type_code(self.type_filter)
        organ_cd = self.combo_organ.currentData() or ""
        if type_code == "A":
            return SearchOptions(
                complete_fl="완료",
                approv_fls=self.combo_status.currentData() or "3",
                organ_cd=organ_cd,
                nrvr_fl="",
                business_type_id="",
                biz_gubun_cd="",
                search_mode=self.search_mode,
                search_scope=self.search_scope,
                exclude_keywords=self.exclude_keywords,
                start_year=self.start_year,
                end_year=self.end_year,
            )

        complete_fl = self.combo_status.currentData()
        if complete_fl is None:
            complete_fl = "완료"
        return SearchOptions(
            complete_fl=complete_fl,
            approv_fls=approv_fls_from_complete_fl(complete_fl),
            organ_cd=organ_cd,
            nrvr_fl="",
            business_type_id=self.combo_biz.currentData() or "",
            biz_gubun_cd="",
            search_mode=self.search_mode,
            search_scope=self.search_scope,
            exclude_keywords=self.exclude_keywords,
            start_year=self.start_year,
            end_year=self.end_year,
        )
