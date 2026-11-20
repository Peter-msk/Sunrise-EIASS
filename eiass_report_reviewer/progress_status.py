# -*- coding: utf-8 -*-
from __future__ import annotations

from dataclasses import replace
from typing import List, Tuple

from .constants import STATUS_OPTIONS_AFTER, STATUS_OPTIONS_GENERAL
from .models import ProjectDetail, SearchOptions
from .search_filters import (
    approv_fls_from_complete_fl,
    normalize_complete_fl_for_api,
    normalize_project_status,
)
from .utils import normalize_space

AFTER_STATUS_ALL = "0,1,2,3"
_AFTER_STATUS_CODES = {
    "정보입력중": "0",
    "검토중": "1",
    "정보반려": "2",
    "승인완료": "3",
}
_DETAIL_STAGE_KEYS = (
    "사업 등록 유형",
    "사업등록유형",
    "진행구분",
    "평가서구분",
    "등록유형",
)
_DETAIL_COMPLETE_DATE_KEYS = (
    "협의완료일",
    "통보일",
    "협의일",
)


def status_options_for_type_code(type_code: str) -> List[Tuple[str, str]]:
    """Return the left-panel status choices for the selected evaluation type."""
    return list(STATUS_OPTIONS_AFTER if type_code == "A" else STATUS_OPTIONS_GENERAL)


def complete_fl_from_approv_fls(approv_fls: str) -> str:
    """Map after-survey input status to the common complete/in-progress semantic."""
    normalized = normalize_space(approv_fls).replace(" ", "")
    if normalized == "3":
        return "완료"
    if normalized and normalized != AFTER_STATUS_ALL:
        return "진행중"
    return ""


def status_label_for_options(type_code: str, options: SearchOptions) -> str:
    values = status_options_for_type_code(type_code)
    selected = options.approv_fls if type_code == "A" else normalize_complete_fl_for_api(options.complete_fl)
    for label, value in values:
        if value == selected:
            return label
    return "전체"


def status_filter_is_active(type_code: str, options: SearchOptions) -> bool:
    if type_code == "A":
        return normalize_space(options.approv_fls).replace(" ", "") not in {"", AFTER_STATUS_ALL}
    return bool(normalize_complete_fl_for_api(options.complete_fl))


def server_request_options_for_status_filter(type_code: str, options: SearchOptions) -> SearchOptions:
    """Return the EIASS request options needed to preserve local status semantics.

    EIASS treats a completed draft as ``완료``.  Sunrise EIASS intentionally puts
    it in the user's ``진행중`` bucket until main-report or change-consultation
    completion.  Therefore a general-evaluation ongoing search must request the
    unfiltered server list and apply the stricter local classifier.  Sending
    ``completeFl=진행중`` would omit completed drafts before local validation can
    see them.
    """
    if type_code != "A" and normalize_complete_fl_for_api(options.complete_fl) == "진행중":
        return replace(options, complete_fl="")
    return options


def normalize_after_status_code(status: str) -> str:
    compact = normalize_space(status).replace(" ", "")
    if not compact:
        return ""
    for label, code in _AFTER_STATUS_CODES.items():
        if label in compact:
            return code
    return ""


def project_status_filter_result(
    project_status: str,
    type_code: str,
    options: SearchOptions,
) -> bool | None:
    """Return True/False/None for one result-row status.

    General-evaluation ``완료`` means only main-report/main-consultation complete
    or change-consultation complete.  A completed draft, re-consultation and all
    other explicit stages are part of the user's ``진행중`` bucket.  Bare legacy
    completion words remain unresolved so the detail table can provide the stage.
    """
    if type_code == "A":
        selected = normalize_space(options.approv_fls).replace(" ", "") or AFTER_STATUS_ALL
        if selected == AFTER_STATUS_ALL:
            return True
        actual = normalize_after_status_code(project_status)
        if not actual:
            return None
        allowed = {token for token in selected.split(",") if token}
        return actual in allowed

    selected = normalize_complete_fl_for_api(options.complete_fl)
    if not selected:
        return True
    actual = normalize_project_status(project_status)
    if actual not in {"완료", "진행중"}:
        return None
    return actual == selected


def detail_status_text(detail: ProjectDetail, type_code: str) -> str:
    """Extract a status value from an EIASS detail table with key variations."""
    preferred = (
        ("입력현황", "진행현황", "협의진행현황", "상태")
        if type_code == "A"
        else ("진행현황", "협의진행현황", "입력현황", "상태")
    )
    compact_map = {
        normalize_space(key).replace(" ", ""): normalize_space(value)
        for key, value in detail.details.items()
    }
    for key in preferred:
        value = compact_map.get(key.replace(" ", ""), "")
        if value and value != "-":
            return value
    return ""


def _detail_value(detail: ProjectDetail, keys: tuple[str, ...]) -> str:
    compact_map = {
        normalize_space(key).replace(" ", ""): normalize_space(value)
        for key, value in detail.details.items()
    }
    for key in keys:
        value = compact_map.get(normalize_space(key).replace(" ", ""), "")
        if value and value != "-":
            return value
    return ""



def detail_project_status_text(detail: ProjectDetail, type_code: str) -> str:
    """Build the most specific workflow status available on a detail page.

    EIASS legacy pages often split stage and completion into different fields.
    Combining them prevents a bare ``협의완료`` value from hiding whether the
    completed item was a draft, main report or change consultation.
    """
    status = detail_status_text(detail, type_code)
    if type_code == "A":
        return status
    stage = _detail_value(detail, _DETAIL_STAGE_KEYS)
    complete_date = _detail_value(detail, _DETAIL_COMPLETE_DATE_KEYS)
    if stage and status and status.replace(" ", "").startswith(stage.replace(" ", "")):
        combined = status
    elif stage and status and stage.replace(" ", "") == status.replace(" ", ""):
        combined = status
    else:
        combined = " ".join(part for part in (stage, status) if part)
    if complete_date and "완료" not in combined.replace(" ", ""):
        combined = f"{combined} 완료".strip()
    return combined or status

def detail_project_status_filter_result(
    detail: ProjectDetail,
    type_code: str,
    options: SearchOptions,
) -> bool | None:
    """Verify one detail page against the selected status semantics.

    A legacy detail page may say only ``협의완료``.  In that case the stage from
    ``사업 등록 유형`` and the completion date are combined before classification.
    Only a main-report/main-consultation or change-consultation completion can
    satisfy the general ``완료`` filter.
    """
    if type_code == "A":
        return project_status_filter_result(detail_status_text(detail, type_code), type_code, options)

    selected = normalize_complete_fl_for_api(options.complete_fl)
    if not selected:
        return True

    status = detail_status_text(detail, type_code)
    stage = _detail_value(detail, _DETAIL_STAGE_KEYS)
    complete_date = _detail_value(detail, _DETAIL_COMPLETE_DATE_KEYS)
    combined = detail_project_status_text(detail, type_code)

    actual = normalize_project_status(combined)
    if actual in {"완료", "진행중"}:
        return actual == selected

    # A meaningful detail record that still lacks a final-stage identity belongs
    # to ongoing by the user's explicit rule: only the two final stages are done.
    if status or stage or complete_date:
        return selected == "진행중"
    return None


def status_values_for_selection(type_code: str, selected_value: str) -> tuple[str, str]:
    """Convert one UI selection to SearchOptions complete/after values."""
    if type_code == "A":
        approv_fls = normalize_space(selected_value).replace(" ", "") or AFTER_STATUS_ALL
        valid = {value for _label, value in STATUS_OPTIONS_AFTER}
        if approv_fls not in valid:
            approv_fls = AFTER_STATUS_ALL
        return complete_fl_from_approv_fls(approv_fls), approv_fls

    complete_fl = normalize_complete_fl_for_api(selected_value)
    return complete_fl, approv_fls_from_complete_fl(complete_fl)
