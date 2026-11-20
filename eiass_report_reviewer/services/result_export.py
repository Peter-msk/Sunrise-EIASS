# -*- coding: utf-8 -*-
from __future__ import annotations

import csv
from pathlib import Path
from typing import Iterable, Mapping

from ..models import Project
from ..project_status import classify_project_stage
from ..utils import clean_agency_display

EXPORT_COLUMNS = (
    "번호", "사업명", "사업코드", "평가유형", "진행상태", "협의기관",
    "접수일·조사년도", "원문상태", "원문상태 사유",
    "협의완료일", "기후변화영향평가", "공청회일정", "EIASS상세URL",
)


def project_export_row(
    project: Project,
    number: int,
    original_states: Mapping[str, tuple[str, str]],
) -> tuple[str, ...]:
    classification = classify_project_stage(project.status, project.type)
    original, reason = original_states.get(
        project.key,
        (classification.original_state, "상세 원문정보 확인 전"),
    )
    return (
        str(number),
        project.name,
        project.eia_cd,
        project.type,
        project.status or "미표시",
        clean_agency_display(project.agency),
        project.date,
        original,
        reason,
        getattr(project, "completion_date", "") or "-",
        getattr(project, "climate_eia", "") or "-",
        getattr(project, "hearing_schedule", "") or "-",
        getattr(project, "source_url", "") or "",
    )


def export_projects_csv(
    path: Path,
    projects: Iterable[Project],
    original_states: Mapping[str, tuple[str, str]],
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(EXPORT_COLUMNS)
        for number, project in enumerate(projects, start=1):
            writer.writerow(project_export_row(project, number, original_states))
    return path
