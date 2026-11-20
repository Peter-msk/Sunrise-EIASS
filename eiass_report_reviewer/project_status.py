# -*- coding: utf-8 -*-
"""Normalize EIASS workflow stages and actual original-document indicators.

The result list must not present a guessed document state as a fact.  Every row
starts with ``…`` and changes to ``○`` or ``×`` only after the detail HTML has
been parsed.  Workflow classification and document availability are therefore
kept as separate responsibilities.
"""
from __future__ import annotations

from dataclasses import dataclass
import re

from .utils import normalize_space

ORIGINAL_PENDING = "…"
ORIGINAL_PRESENT = "○"
ORIGINAL_ABSENT = "×"


@dataclass(frozen=True)
class ProjectStageClassification:
    stage_label: str
    original_state: str
    reason: str
    rank: int


def _compact(value: str) -> str:
    return normalize_space(value).replace(" ", "")


def classify_project_stage(status: str, project_type: str = "") -> ProjectStageClassification:
    """Classify the visible EIASS stage without guessing document availability.

    For general evaluations the user's completed bucket contains only main-report
    completion and change-consultation completion.  A completed draft and every
    other stage remain operationally ongoing.
    """
    raw = normalize_space(status)
    compact = _compact(raw)
    type_compact = _compact(project_type)

    if not compact:
        return ProjectStageClassification(
            "상태 미표시", ORIGINAL_PENDING,
            "검색목록에 진행현황이 없어 상세정보 확인이 필요합니다.", 80,
        )

    if "사후환경영향조사" in type_compact:
        if "승인완료" in compact:
            return ProjectStageClassification(
                "승인완료", ORIGINAL_PENDING,
                "입력현황은 승인완료지만 실제 원문 유무는 상세정보에서 확인합니다.", 10,
            )
        if "정보반려" in compact:
            return ProjectStageClassification("정보반려", ORIGINAL_PENDING, "입력정보가 반려 상태입니다.", 70)
        if "검토중" in compact:
            return ProjectStageClassification("검토 중", ORIGINAL_PENDING, "입력정보 검토가 진행 중입니다.", 40)
        if "정보입력중" in compact:
            return ProjectStageClassification("정보 입력 중", ORIGINAL_PENDING, "입력정보 작성이 진행 중입니다.", 50)
        return ProjectStageClassification(raw, ORIGINAL_PENDING, "승인 여부를 목록 표기만으로 확정할 수 없습니다.", 80)

    if "초안" in compact and "완료" in compact:
        return ProjectStageClassification(
            "초안 완료·본안 전", ORIGINAL_PENDING,
            "초안 완료는 최종 완료가 아니며 진행중 검색에 포함됩니다.", 45,
        )

    completion_marker = "완료" in compact and "미완료" not in compact
    if completion_marker and (
        "변경협의" in compact
        or re.search(r"변경\d+차", compact)
        or compact.startswith("변경")
    ):
        return ProjectStageClassification(
            "변경협의 완료", ORIGINAL_PENDING,
            "변경협의 완료로 최종 완료 검색에 포함됩니다.", 10,
        )
    if completion_marker and any(marker in compact for marker in ("본협의", "본안", "평가서")):
        return ProjectStageClassification(
            "본안 협의완료", ORIGINAL_PENDING,
            "본안 협의완료로 최종 완료 검색에 포함됩니다.", 10,
        )
    if completion_marker and "재협의" in compact:
        return ProjectStageClassification(
            "재협의 완료", ORIGINAL_PENDING,
            "사용자 기준상 본안·변경협의 완료 이외 단계이므로 진행중 검색에 포함됩니다.", 35,
        )
    if completion_marker:
        return ProjectStageClassification(
            raw or "완료 단계 확인 필요", ORIGINAL_PENDING,
            "완료 표기만으로 본안·변경협의 완료인지 확정할 수 없습니다.", 60,
        )

    restricted_markers = ("반려", "취하", "철회", "비공개", "군사", "국가주요시설")
    if any(marker in compact for marker in restricted_markers):
        return ProjectStageClassification(
            raw, ORIGINAL_PENDING,
            "본안·변경협의 완료가 아니므로 진행중 검색에 포함됩니다.", 70,
        )

    if "초안" in compact:
        return ProjectStageClassification("초안 협의 중", ORIGINAL_PENDING, "초안 단계입니다.", 50)
    if "본협의" in compact or "본안" in compact or "평가서" in compact:
        return ProjectStageClassification("본안 협의 중", ORIGINAL_PENDING, "본안 협의가 진행 중입니다.", 40)
    if "변경협의" in compact or re.search(r"변경\d+차", compact):
        return ProjectStageClassification("변경협의 중", ORIGINAL_PENDING, "변경협의가 진행 중입니다.", 25)
    if "재협의" in compact:
        return ProjectStageClassification("재협의 중", ORIGINAL_PENDING, "재협의 절차가 진행 중입니다.", 25)
    if "약식" in compact:
        return ProjectStageClassification("약식평가 진행", ORIGINAL_PENDING, "약식평가 절차가 진행 중입니다.", 45)
    if any(marker in compact for marker in ("진행", "접수", "검토", "보완")):
        return ProjectStageClassification(raw, ORIGINAL_PENDING, "협의 절차가 진행 중입니다.", 50)

    return ProjectStageClassification(raw, ORIGINAL_PENDING, "본안·변경협의 완료가 아닌 상태로 분류합니다.", 80)


def actual_original_state(attachment_count: int, availability_message: str = "") -> tuple[str, str]:
    """Return the final list indicator after detail HTML parsing.

    ``○`` means at least one actual original-document attachment was parsed.
    ``×`` means detail parsing completed but no downloadable original was found.
    Network or parsing failures are handled by the controller and remain ``…``.
    """
    if attachment_count > 0:
        return ORIGINAL_PRESENT, f"원문정보 영역에서 실제 문서 {attachment_count}건을 확인했습니다."
    compact = _compact(availability_message)
    if any(marker in compact for marker in ("비공개", "열람제한", "반려", "취하")):
        reason = availability_message or "원문이 비공개 또는 열람 제한 상태입니다."
    elif any(marker in compact for marker in ("진행중", "아직공개되지", "초안공람")):
        reason = availability_message or "협의 진행 중으로 원문이 아직 공개되지 않았습니다."
    else:
        reason = availability_message or "상세화면 원문정보 영역에 등록된 문서가 없습니다."
    return ORIGINAL_ABSENT, reason
