# -*- coding: utf-8 -*-
from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable, Mapping, Sequence

from ..models import Attachment, DownloadResult, Project, ProjectDetail
from ..project_status import classify_project_stage
from ..utils import classify_original_attachment, sanitize_filename


@dataclass(frozen=True)
class ReviewPackagePlan:
    root: Path
    tasks: list[tuple[Attachment, Path, str]]
    attachment_count: int


def _stage_folder(category: str) -> str:
    normalized = (category or "").replace(" ", "")
    if "변경협의" in normalized or normalized.startswith("변경"):
        return "03_변경협의"
    if "보완" in normalized:
        return "02_보완"
    if "본안" in normalized or "평가서" in normalized:
        return "01_본안"
    if "초안" in normalized:
        return "00_초안"
    return "04_기타"


class ReviewPackageService:
    def create_plan(
        self,
        base_folder: Path,
        projects: Sequence[Project],
        resolved: Mapping[str, tuple[ProjectDetail, Sequence[Attachment]]],
    ) -> ReviewPackagePlan:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M")
        base_root = Path(base_folder) / f"EIASS_검토자료_{timestamp}"
        root = base_root
        for index in range(1, 10_000):
            if not root.exists():
                break
            root = base_root.with_name(f"{base_root.name} ({index})")
        root.mkdir(parents=True, exist_ok=False)
        tasks: list[tuple[Attachment, Path, str]] = []
        manifest_rows: list[list[str]] = []

        with (root / "00_사업정보.csv").open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow([
                "번호", "사업명", "사업코드", "평가유형", "업무상 분류",
                "EIASS 원본상태", "협의기관", "접수일·조사년도", "원문건수"
            ])
            for number, project in enumerate(projects, start=1):
                _detail, attachments = resolved.get(project.key, (ProjectDetail(), []))
                classification = classify_project_stage(project.status, project.type)
                writer.writerow([
                    number, project.name, project.eia_cd, project.type,
                    classification.stage_label, project.status, project.agency,
                    project.date, len(attachments),
                ])

        for project in projects:
            _detail, attachments = resolved.get(project.key, (ProjectDetail(), []))
            project_root = root / sanitize_filename(project.name, 120)
            for attachment in attachments:
                category = classify_original_attachment(attachment)
                target = project_root / _stage_folder(category)
                tasks.append((attachment, target, ""))
                manifest_rows.append([
                    project.name, project.eia_cd, category, attachment.seq,
                    attachment.title, str(target), "다운로드 예정",
                ])

        with (root / "download_manifest.csv").open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["사업명", "사업코드", "분류", "FILE_SEQ", "문서명", "저장폴더", "상태"])
            writer.writerows(manifest_rows)
        (root / "integrity_sha256.txt").write_text(
            "다운로드 완료 후 SHA-256 결과가 기록됩니다.\n", encoding="utf-8"
        )
        return ReviewPackagePlan(root=root, tasks=tasks, attachment_count=len(tasks))

    def finalize_integrity(self, root: Path, results: Iterable[DownloadResult]) -> Path:
        lines = ["# Sunrise EIASS 검토자료 SHA-256"]
        # Resume/retry can report the same FILE_SEQ more than once. Keep the
        # newest result so the manifest never leaves an obsolete FAILED row
        # beside a later successful retry.
        latest: dict[str, DownloadResult] = {}
        for result in results:
            latest[result.seq] = result
        for result in latest.values():
            status = "REUSED" if result.skipped else ("OK" if result.ok else "FAILED")
            lines.append(f"{status}\t{result.sha256 or '-'}\t{result.file_path or result.title}")
        output = Path(root) / "integrity_sha256.txt"
        output.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return output
