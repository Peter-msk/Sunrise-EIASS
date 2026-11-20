# -*- coding: utf-8 -*-
from __future__ import annotations

from datetime import date

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ...constants import (
    CLIMATE_EIA_OPTIONS,
    EIASS_EXTERNAL_SERVICE_URLS,
    NRVR_OPTIONS,
    OPEN_FL_OPTIONS,
    ORG_OPTIONS,
    PERIOD_BASIS_OPTIONS,
    SEARCH_MODE_OPTIONS,
    SEARCH_SCOPE_OPTIONS,
    SEARCH_TYPE_OPTIONS,
    WNCH_OPTIONS_EIA,
)
from ...ui_helpers import combo_add_options


class SearchPanel(QFrame):
    """Vertical search sidebar aligned with the actual EIASS work flow."""

    MIN_YEAR = 2000
    RAIL_WIDTH = 390

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("SearchPanel")
        # Korean labels and the three-column search rows need a stable readable
        # width.  This is a fixed rail in the released workspace: the result
        # surface receives window-resize space, while the search form never
        # needs a manual splitter adjustment before every search.
        self.setFixedWidth(self.RAIL_WIDTH)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
        self._build_ui()

    @staticmethod
    def _field_label(text: str) -> QLabel:
        label = QLabel(f"<b>{text}</b>")
        label.setObjectName("SearchFieldLabel")
        return label

    @staticmethod
    def _section_layout(group: QGroupBox) -> QVBoxLayout:
        layout = QVBoxLayout(group)
        # v4.6.5: one-row groups own only their content height.  Do not let
        # them absorb spare sidebar height that is more useful to multi-row
        # search controls.
        layout.setContentsMargins(8, 10, 8, 6)
        layout.setSpacing(5)
        return layout

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea(self)
        scroll.setObjectName("SearchSidebarScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)

        body = QWidget(scroll)
        body.setObjectName("SearchSidebarBody")
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(5, 4, 5, 3)
        body_layout.setSpacing(4)

        heading = QLabel("검색 조건")
        heading.setObjectName("SearchSidebarTitle")
        # Font-driven minimum prevents Korean heading clipping at 125/150% DPI.
        heading.setMinimumHeight(max(24, heading.fontMetrics().height() + 6))
        body_layout.addWidget(heading)

        preset_group = QGroupBox("검색 프리셋")
        preset_group.setObjectName("SearchPresetGroup")
        preset_layout = QHBoxLayout(preset_group)
        preset_layout.setContentsMargins(8, 10, 8, 6)
        preset_layout.setSpacing(5)
        preset_group.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self.combo_preset = QComboBox()
        self.combo_preset.addItem("저장된 조건 선택", None)
        self.combo_preset.setToolTip("반복 사용하는 평가구분·진행현황·기관·기간·키워드 조건을 불러옵니다.")
        preset_layout.addWidget(self.combo_preset, stretch=1)
        self.btn_preset_save = QPushButton("저장")
        self.btn_preset_delete = QPushButton("삭제")
        self.btn_preset_save.setObjectName("SearchOptionBtn")
        self.btn_preset_delete.setObjectName("SearchOptionBtn")
        self.btn_preset_save.setToolTip("현재 검색 조건을 프리셋으로 저장")
        self.btn_preset_delete.setToolTip("선택한 검색 프리셋 삭제")
        preset_layout.addWidget(self.btn_preset_save)
        preset_layout.addWidget(self.btn_preset_delete)
        body_layout.addWidget(preset_group, stretch=0)

        keyword_group = QGroupBox("사업 검색")
        keyword_group.setObjectName("SearchKeywordGroup")
        keyword_layout = QGridLayout(keyword_group)
        keyword_layout.setContentsMargins(8, 11, 8, 8)
        keyword_layout.setHorizontalSpacing(5)
        keyword_layout.setVerticalSpacing(5)
        keyword_group.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        # Keep labels compact and let only the actual input columns consume
        # spare width. Without an explicit policy, Qt can distribute the
        # radio/combo size hints across the label columns and create a large
        # dead gap before the controls in the compact fixed rail.
        keyword_layout.setColumnMinimumWidth(0, 64)
        keyword_layout.setColumnMinimumWidth(2, 30)
        keyword_layout.setColumnStretch(0, 0)
        keyword_layout.setColumnStretch(1, 1)
        keyword_layout.setColumnStretch(2, 0)
        keyword_layout.setColumnStretch(3, 1)
        keyword_layout.addWidget(self._field_label("사업명"), 0, 0)
        self.keyword_input = QLineEdit()
        self.keyword_input.setPlaceholderText("사업명 또는 주요 키워드 입력")
        self.keyword_input.setClearButtonEnabled(True)
        self.keyword_input.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        keyword_layout.addWidget(self.keyword_input, 0, 1, 1, 3)

        keyword_layout.addWidget(self._field_label("대상"), 1, 0)
        self.combo_search_scope = QComboBox()
        for label, value in SEARCH_SCOPE_OPTIONS:
            self.combo_search_scope.addItem(label, value)
        self.combo_search_scope.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.combo_search_scope.setToolTip(
            "통합항목은 EIASS 공식 통합색인 범위를 사용합니다. 정확히 일치·정규식은 상세정보까지 확인합니다."
        )
        keyword_layout.addWidget(self.combo_search_scope, 1, 1)

        keyword_layout.addWidget(self._field_label("방식"), 1, 2)
        self.combo_search_mode = QComboBox()
        for label, value in SEARCH_MODE_OPTIONS:
            self.combo_search_mode.addItem(label, value)
        self.combo_search_mode.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        keyword_layout.addWidget(self.combo_search_mode, 1, 3)

        keyword_layout.addWidget(self._field_label("제외어"), 2, 0)
        self.exclude_input = QLineEdit()
        self.exclude_input.setPlaceholderText("쉼표(,)로 여러 단어 구분")
        self.exclude_input.setClearButtonEnabled(True)
        self.exclude_input.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        keyword_layout.addWidget(self.exclude_input, 2, 1, 1, 3)
        body_layout.addWidget(keyword_group, stretch=3)

        classification_group = QGroupBox("평가구분별 사업 조회")
        classification_group.setObjectName("SearchClassificationGroup")
        classification_layout = QGridLayout(classification_group)
        classification_layout.setContentsMargins(8, 11, 8, 8)
        classification_layout.setHorizontalSpacing(5)
        classification_layout.setVerticalSpacing(5)
        classification_group.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        # This group has one label column and one control column. In
        # particular, the progress selector must not make the label column
        # absorb leftover width; all combos and radios stay adjacent to their
        # labels and remain fully readable at the fixed rail width.
        classification_layout.setColumnMinimumWidth(0, 72)
        classification_layout.setColumnStretch(0, 0)
        classification_layout.setColumnStretch(1, 1)
        classification_layout.addWidget(self._field_label("평가구분"), 0, 0)
        self.combo_search_type = QComboBox()
        self.combo_search_type.addItems(SEARCH_TYPE_OPTIONS)
        self.combo_search_type.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        classification_layout.addWidget(self.combo_search_type, 0, 1)

        self.status_title_label = self._field_label("진행현황")
        classification_layout.addWidget(self.status_title_label, 1, 0)
        self.status_radio_widget = QWidget(classification_group)
        self.status_radio_widget.setObjectName("ProgressStatusSelector")
        self.status_radio_layout = QGridLayout(self.status_radio_widget)
        self.status_radio_layout.setContentsMargins(0, 0, 0, 0)
        self.status_radio_layout.setHorizontalSpacing(10)
        self.status_radio_layout.setVerticalSpacing(5)
        self.status_radio_widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        classification_layout.addWidget(self.status_radio_widget, 1, 1)

        classification_layout.addWidget(self._field_label("협의기관"), 2, 0)
        self.combo_organ = QComboBox()
        self.combo_organ.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        combo_add_options(self.combo_organ, ORG_OPTIONS)
        classification_layout.addWidget(self.combo_organ, 2, 1)

        self.label_biz = self._field_label("사업구분")
        classification_layout.addWidget(self.label_biz, 3, 0)
        self.combo_biz = QComboBox()
        self.combo_biz.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        classification_layout.addWidget(self.combo_biz, 3, 1)

        self.label_wnch = self._field_label("평가단계")
        classification_layout.addWidget(self.label_wnch, 4, 0)
        self.combo_wnch = QComboBox()
        self.combo_wnch.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        combo_add_options(self.combo_wnch, WNCH_OPTIONS_EIA)
        self.combo_wnch.setToolTip("환경·전략·소규모 환경영향평가 세부 평가단계(초안·본안·재협의·변경협의 등)")
        classification_layout.addWidget(self.combo_wnch, 4, 1)

        self.label_open_fl = self._field_label("공개·기후")
        classification_layout.addWidget(self.label_open_fl, 5, 0)
        sub_filter_widget = QWidget(classification_group)
        sub_filter_row = QHBoxLayout(sub_filter_widget)
        sub_filter_row.setContentsMargins(0, 0, 0, 0)
        sub_filter_row.setSpacing(5)
        self.combo_open_fl = QComboBox(sub_filter_widget)
        self.combo_open_fl.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        combo_add_options(self.combo_open_fl, OPEN_FL_OPTIONS)
        self.combo_open_fl.setToolTip("EIASS 원문 공개여부(공개·비공개) 조건")
        self.label_climate_eia = self._field_label("기후")
        self.combo_climate_eia = QComboBox(sub_filter_widget)
        self.combo_climate_eia.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        combo_add_options(self.combo_climate_eia, CLIMATE_EIA_OPTIONS)
        self.combo_climate_eia.setToolTip("전략·환경영향평가 기후변화영향평가 대상여부 필터")
        sub_filter_row.addWidget(self.combo_open_fl, stretch=1)
        sub_filter_row.addWidget(self.label_climate_eia)
        sub_filter_row.addWidget(self.combo_climate_eia, stretch=1)
        classification_layout.addWidget(sub_filter_widget, 5, 1)
        body_layout.addWidget(classification_group, stretch=4)

        period_group = QGroupBox("기간별 사업 조회")
        period_group.setObjectName("SearchPeriodGroup")
        period_layout = QGridLayout(period_group)
        period_layout.setContentsMargins(8, 11, 8, 8)
        period_layout.setHorizontalSpacing(5)
        period_layout.setVerticalSpacing(5)
        period_group.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        # The checkbox and separator keep their natural width; the two year
        # selectors share the remaining width evenly. This prevents the
        # start/end controls drifting apart when the rail is resized by Qt.
        period_layout.setColumnStretch(0, 0)
        period_layout.setColumnStretch(1, 1)
        period_layout.setColumnStretch(2, 0)
        period_layout.setColumnStretch(3, 1)
        self.chk_all_period = QCheckBox("전체 기간")
        self.chk_all_period.setChecked(True)
        self.chk_all_period.setToolTip(
            "선택 시 기간조건 없이 조회합니다. 해제하면 EIASS 접수년도/조사년도 범위를 사용합니다."
        )
        period_layout.addWidget(self.chk_all_period, 0, 0)

        self.combo_start_year = QComboBox()
        self.combo_end_year = QComboBox()
        self.combo_start_year.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.combo_end_year.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._populate_years()
        self.combo_start_year.setToolTip("시작 연도")
        self.combo_end_year.setToolTip("종료 연도")
        self.combo_start_year.setAccessibleName("시작 연도")
        self.combo_end_year.setAccessibleName("종료 연도")
        period_layout.addWidget(self.combo_start_year, 0, 1)
        period_layout.addWidget(QLabel("~"), 0, 2)
        period_layout.addWidget(self.combo_end_year, 0, 3)

        self.label_period_basis = self._field_label("기간기준")
        period_layout.addWidget(self.label_period_basis, 1, 0)
        self.combo_period_basis = QComboBox()
        self.combo_period_basis.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        combo_add_options(self.combo_period_basis, PERIOD_BASIS_OPTIONS)
        self.combo_period_basis.setToolTip("접수년도(asYear~aeYear) 또는 협의완료년도(rsYear~reYear) 기준")
        period_layout.addWidget(self.combo_period_basis, 1, 1, 1, 3)

        self.lbl_period_note = QLabel(
            "일반 평가는 접수·협의완료년도 선택 가능 · 사후환경영향조사는 조사년도 기준"
        )
        self.lbl_period_note.setObjectName("PeriodSearchNote")
        self.lbl_period_note.setWordWrap(True)
        period_layout.addWidget(self.lbl_period_note, 2, 0, 1, 4)
        body_layout.addWidget(period_group, stretch=2)

        advanced_group = QGroupBox("조회 범위")
        advanced_group.setObjectName("SearchAdvancedGroup")
        advanced_group.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        advanced_layout = self._section_layout(advanced_group)
        max_row = QHBoxLayout()
        max_row.addWidget(QLabel("최대 조회 페이지"))
        self.spin_max_pages = QSpinBox()
        self.spin_max_pages.setRange(1, 200)
        self.spin_max_pages.setValue(5)
        self.spin_max_pages.setToolTip(
            "평가유형별 실제 EIASS 서버 조회 페이지 상한입니다. 1페이지를 선택하면 1페이지만 요청합니다."
        )
        self.spin_max_pages.setFixedWidth(76)
        max_row.addStretch(1)
        max_row.addWidget(self.spin_max_pages)
        advanced_layout.addLayout(max_row)
        body_layout.addWidget(advanced_group, stretch=0)

        # Search state belongs with the filters.  Keeping it directly below
        # 조회 범위 makes the left panel self-contained and releases the
        # result header from carrying a long, frequently changing status line.
        summary_frame = QFrame(body)
        summary_frame.setObjectName("SearchProgressFrame")
        self.summary_frame = summary_frame
        # The progress board is a status strip, not a work area.  v4.6.5 keeps
        # it near content height and gives spare vertical room to the three
        # multi-row filter groups above in a stable 3:4:2 ratio.
        summary_frame.setMinimumHeight(58)
        summary_frame.setMaximumHeight(68)
        summary_frame.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        summary_layout = QVBoxLayout(summary_frame)
        summary_layout.setContentsMargins(7, 5, 7, 5)
        summary_layout.setSpacing(2)
        summary_title_row = QHBoxLayout()
        summary_title_row.setContentsMargins(0, 0, 0, 0)
        summary_title_row.setSpacing(5)
        summary_title = QLabel("검색 진행 현황")
        summary_title.setObjectName("SearchProgressTitle")
        summary_title_row.addWidget(summary_title)
        summary_title_row.addStretch(1)
        self.lbl_result_count = QLabel("검색 결과: <b>0건</b>")
        self.lbl_result_count.setObjectName("SearchResultCount")
        self.lbl_result_count.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        summary_title_row.addWidget(self.lbl_result_count)
        summary_layout.addLayout(summary_title_row)

        self.lbl_search_status = QLabel("▶ 검색 대기 · 조건을 설정한 뒤 검색 실행을 누르세요.")
        self.lbl_search_status.setObjectName("SearchStatus")
        self.lbl_search_status.setWordWrap(True)
        self.lbl_search_status.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.lbl_search_status.setMinimumHeight(20)
        self.lbl_search_status.setMaximumHeight(28)
        summary_layout.addWidget(self.lbl_search_status)

        # Kept as a compatibility target for controllers/presets, but the
        # visible "현재 조건" line duplicated the controls immediately above
        # and consumed disproportionate height.  The full text remains in the
        # label/tooltip for diagnostics without occupying the normal layout.
        self.lbl_filter_summary = QLabel("현재 조건: 기본 조건")
        self.lbl_filter_summary.setObjectName("FilterSummary")
        self.lbl_filter_summary.setWordWrap(True)
        self.lbl_filter_summary.setMinimumWidth(0)
        self.lbl_filter_summary.hide()
        body_layout.addWidget(summary_frame, stretch=0)

        # Compatibility-only ecological-burden controls remain hidden until the
        # corresponding EIASS request/response contract can be reproduced.
        self.label_nrvr = QLabel("<b>생태계보전부담금</b>", self)
        self.combo_nrvr = QComboBox(self)
        combo_add_options(self.combo_nrvr, NRVR_OPTIONS)
        self.label_nrvr.hide()
        self.combo_nrvr.hide()

        scroll.setWidget(body)
        outer.addWidget(scroll, stretch=1)

        # Keep the command which starts the workflow in a stable lower dock.
        # It must remain visible even when a smaller monitor makes the filter
        # body scrollable.
        action_dock = QFrame(self)
        action_dock.setObjectName("SearchActionDock")
        action_dock.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        action_layout = QVBoxLayout(action_dock)
        action_layout.setContentsMargins(5, 3, 5, 4)
        action_layout.setSpacing(4)

        # Keep only high-frequency commands visible.  Secondary choices live
        # in compact menus so the fixed search rail does not spend vertical
        # space on duplicate variants of the same task.
        button_row = QHBoxLayout()
        button_row.setSpacing(5)
        self.btn_search = QPushButton("검색 실행")
        self.btn_search.setObjectName("SearchBtn")
        self.btn_search.setMinimumHeight(26)
        self.btn_search.setToolTip(
            "검색을 시작합니다. 검색 중에는 같은 버튼으로 안전하게 중지할 수 있습니다."
        )
        self.btn_reset_filters = QPushButton("검색 초기화")
        self.btn_reset_filters.setObjectName("SearchOptionBtn")
        self.btn_reset_filters.setMinimumHeight(26)
        button_row.addWidget(self.btn_search, stretch=2)
        button_row.addWidget(self.btn_reset_filters, stretch=1)
        action_layout.addLayout(button_row)

        command_row = QHBoxLayout()
        command_row.setSpacing(5)

        self.btn_my_projects = QPushButton("내 사업")
        self.btn_my_projects.setObjectName("SearchCommandBtn")
        self.menu_my_projects = QMenu(self.btn_my_projects)
        self.act_add_favorites = self.menu_my_projects.addAction("체크 사업 즐겨찾기 추가")
        self.act_open_my_projects = self.menu_my_projects.addAction("즐겨찾기 · 최근사업 열기")
        self.btn_my_projects.setMenu(self.menu_my_projects)
        self.btn_my_projects.setToolTip("즐겨찾기 추가와 최근 검색사업 목록을 관리합니다.")

        self.btn_export = QPushButton("CSV 내보내기")
        self.btn_export.setObjectName("SearchCommandBtn")
        self.menu_export = QMenu(self.btn_export)
        self.act_export_current = self.menu_export.addAction("현재 탭 CSV")
        self.act_export_all = self.menu_export.addAction("전체 결과 CSV")
        self.btn_export.setMenu(self.menu_export)
        self.btn_export.setToolTip("현재 탭 또는 전체 검색결과를 CSV로 내보냅니다.")

        self.btn_manage = QPushButton("관리")
        self.btn_manage.setObjectName("SearchUtilityBtn")
        self.menu_manage = QMenu(self.btn_manage)
        self.act_notice = self.menu_manage.addAction("공지사항")
        self.act_update = self.menu_manage.addAction("업데이트 확인")
        self.menu_manage.addSeparator()
        self.act_diagnostics = self.menu_manage.addAction("진단자료 생성")
        self.menu_manage.addSeparator()
        self.act_open_data_dir = self.menu_manage.addAction("프로그램 데이터 폴더 열기")
        self.act_open_settings_dir = self.menu_manage.addAction("설정 폴더 열기")
        self.act_open_data_dir.setToolTip("Sunrise Group / Sunrise EIASS 사용자 데이터 위치")
        self.act_open_settings_dir.setToolTip("Sunrise Group / Sunrise EIASS 설정 파일 위치")
        self.eiass_service_actions = {}
        self.btn_manage.setMenu(self.menu_manage)
        self.btn_manage.setToolTip("공지·업데이트·진단자료·설정 및 데이터 폴더 관리")

        for button in (self.btn_my_projects, self.btn_export, self.btn_manage):
            button.setMinimumHeight(26)
            button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            command_row.addWidget(button, stretch=1)
        action_layout.addLayout(command_row)
        outer.addWidget(action_dock)
        self.chk_all_period.toggled.connect(self._sync_period_enabled)
        self._sync_period_enabled()

    def set_search_status(self, text: str) -> None:
        """Show the live search state in the compact filter-panel summary."""
        value = str(text or "")
        self.lbl_search_status.setText(value)
        self.lbl_search_status.setToolTip(value)

    def _populate_years(self) -> None:
        current_year = date.today().year
        options = [("선택 안 함", ""), ("1982~1999", "82~1999")]
        options.extend((str(year), str(year)) for year in range(self.MIN_YEAR, current_year + 1))
        for label, value in options:
            self.combo_start_year.addItem(label, value)
            self.combo_end_year.addItem(label, value)
        start_default = self.combo_start_year.findData(str(max(self.MIN_YEAR, current_year - 5)))
        end_default = self.combo_end_year.findData(str(current_year))
        self.combo_start_year.setCurrentIndex(max(0, start_default))
        self.combo_end_year.setCurrentIndex(max(0, end_default))

    def _sync_period_enabled(self) -> None:
        enabled = not self.chk_all_period.isChecked()
        self.combo_start_year.setEnabled(enabled)
        self.combo_end_year.setEnabled(enabled)

    def selected_period(self) -> tuple[str, str]:
        if self.chk_all_period.isChecked():
            return "", ""
        return (
            str(self.combo_start_year.currentData() or ""),
            str(self.combo_end_year.currentData() or ""),
        )

    def set_period(self, start_year: str, end_year: str) -> None:
        enabled = bool(start_year or end_year)
        controls = (self.chk_all_period, self.combo_start_year, self.combo_end_year)
        for control in controls:
            control.blockSignals(True)
        try:
            self.chk_all_period.setChecked(not enabled)
            start_index = self.combo_start_year.findData(str(start_year or ""))
            end_index = self.combo_end_year.findData(str(end_year or ""))
            self.combo_start_year.setCurrentIndex(max(0, start_index))
            self.combo_end_year.setCurrentIndex(max(0, end_index))
        finally:
            for control in controls:
                control.blockSignals(False)
        self._sync_period_enabled()
