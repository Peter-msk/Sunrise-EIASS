# -*- coding: utf-8 -*-
from __future__ import annotations

from ..controllers.context import AppViews, ControllerSet


def wire_ui(views: AppViews, controllers: ControllerSet) -> None:
    """Connect main-window signals. PDF dialog controls are wired when opened."""
    if not all((controllers.search, controllers.results, controllers.pdf, controllers.download, controllers.update, controllers.support)):
        raise RuntimeError("모든 컨트롤러가 생성된 뒤 UI를 연결해야 합니다.")

    search = controllers.search
    results = controllers.results
    download = controllers.download
    update = controllers.update
    support = controllers.support

    views.search.act_notice.triggered.connect(lambda _checked=False: update.show_notice())
    views.search.act_update.triggered.connect(lambda _checked=False: update.check_now())
    views.search.act_diagnostics.triggered.connect(lambda _checked=False: support.create_diagnostic_bundle())
    views.search.act_open_data_dir.triggered.connect(lambda _checked=False: support.open_group_directory("data"))
    views.search.act_open_settings_dir.triggered.connect(lambda _checked=False: support.open_group_directory("settings"))
    for svc_label, act in getattr(views.search, "eiass_service_actions", {}).items():
        act.triggered.connect(lambda _checked=False, url=act.data(), label=svc_label: support.open_external_service(label, url))
    views.search.combo_preset.currentIndexChanged.connect(search.apply_selected_preset)
    views.search.btn_preset_save.clicked.connect(search.save_current_preset)
    views.search.btn_preset_delete.clicked.connect(search.delete_selected_preset)
    views.search.combo_search_type.currentIndexChanged.connect(search.on_search_type_changed)
    views.search.keyword_input.returnPressed.connect(search.run_search)
    views.search.combo_search_mode.currentIndexChanged.connect(search._sync_search_options_from_ui)
    views.search.combo_search_scope.currentIndexChanged.connect(search._sync_search_options_from_ui)
    views.search.exclude_input.textChanged.connect(search._sync_search_options_from_ui)
    views.search.combo_organ.currentIndexChanged.connect(search._sync_search_options_from_ui)
    views.search.combo_nrvr.currentIndexChanged.connect(search._sync_search_options_from_ui)
    views.search.combo_biz.currentIndexChanged.connect(search._sync_search_options_from_ui)
    if hasattr(views.search, "combo_open_fl"):
        views.search.combo_open_fl.currentIndexChanged.connect(search._sync_search_options_from_ui)
    if hasattr(views.search, "combo_wnch"):
        views.search.combo_wnch.currentIndexChanged.connect(search._sync_search_options_from_ui)
    if hasattr(views.search, "combo_climate_eia"):
        views.search.combo_climate_eia.currentIndexChanged.connect(search._sync_search_options_from_ui)
    if hasattr(views.search, "combo_period_basis"):
        views.search.combo_period_basis.currentIndexChanged.connect(search._sync_search_options_from_ui)
    views.search.chk_all_period.toggled.connect(search._sync_search_options_from_ui)
    views.search.combo_start_year.currentIndexChanged.connect(search._sync_search_options_from_ui)
    views.search.combo_end_year.currentIndexChanged.connect(search._sync_search_options_from_ui)
    views.search.btn_search.clicked.connect(search.run_search)
    views.search.btn_reset_filters.clicked.connect(search.reset_inline_search_filters)

    views.results.tabs.tabCloseRequested.connect(results.close_tab)
    views.results.tabs.currentChanged.connect(results.on_result_tab_changed)
    views.results.btn_result_prev.clicked.connect(results.show_result_prev_page)
    views.results.spin_result_page.valueChanged.connect(results.on_result_page_changed)
    if hasattr(views.results, "combo_result_page_size"):
        views.results.combo_result_page_size.currentIndexChanged.connect(results.on_result_page_size_changed)
    views.results.btn_result_next.clicked.connect(results.show_result_next_page)
    views.results.btn_batch_download.clicked.connect(download.run_batch_download)
    views.search.act_export_current.triggered.connect(lambda _checked=False: results.export_results("current"))
    views.search.act_export_all.triggered.connect(lambda _checked=False: results.export_results("all"))
    views.search.act_add_favorites.triggered.connect(lambda _checked=False: results.add_checked_projects_to_favorites())
    views.search.act_open_my_projects.triggered.connect(lambda _checked=False: results.show_my_projects())
    views.results.btn_review_package.clicked.connect(download.run_review_package)
    for table in views.results.tab_tables.values():
        table.cellClicked.connect(lambda row, column, source=table: results.on_project_clicked(source, row, column))
        if hasattr(table, "cellDoubleClicked"):
            table.cellDoubleClicked.connect(lambda row, column, source=table: results.on_project_clicked(source, row, column))
        table.itemChanged.connect(lambda item, source=table: results.on_project_check_changed(source, item))

    views.detail.btn_favorite.clicked.connect(results.toggle_current_favorite)
    views.detail.btn_map_search.clicked.connect(results.open_naver_map)
    if hasattr(views.detail, "btn_open_eiass"):
        views.detail.btn_open_eiass.clicked.connect(results.open_eiass_detail_page)
    views.documents.filter_bar.filter_changed.connect(download.filter_documents)
    views.documents.doc_table.cellClicked.connect(results.on_document_action)
    views.documents.btn_set_path.clicked.connect(download.set_download_path)
    views.documents.btn_toggle_all.clicked.connect(download.toggle_all_checkboxes)
    views.documents.btn_dl_selected.clicked.connect(lambda: download.run_download(mode="selected"))
    views.documents.btn_dl_all.clicked.connect(lambda: download.run_download(mode="all"))
    views.documents.btn_pause_resume.clicked.connect(download.toggle_pause_resume)
    views.documents.btn_stop_retry.clicked.connect(download.stop_or_retry_download)
    views.documents.btn_open_progress.clicked.connect(results.open_public_progress)
    if hasattr(views.documents, "btn_open_public_decision"):
        views.documents.btn_open_public_decision.clicked.connect(results.open_public_decision)
    views.documents.btn_open_public_draft.clicked.connect(results.open_public_draft)
    if hasattr(views.documents, "btn_open_hearing"):
        views.documents.btn_open_hearing.clicked.connect(results.open_public_hearing)
