# -*- coding: utf-8 -*-
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from ..models import Project
from ..parsers.html_v1 import EIASSHtmlV1Adapter


@dataclass(frozen=True)
class ContractCheckResult:
    passed: bool
    checks: int
    errors: tuple[str, ...]


def validate_contract_fixture_set(folder: Path) -> ContractCheckResult:
    """Validate recorded EIASS HTML contracts against the current parser.

    Fixtures contain no user data.  They preserve the list/detail structures and
    Korean status values that previously caused regressions.
    """
    manifest = json.loads((folder / "contract.json").read_text(encoding="utf-8"))
    adapter = EIASSHtmlV1Adapter()
    errors: list[str] = []
    checks = 0

    for item in manifest.get("search", []):
        html = (folder / item["file"]).read_text(encoding="utf-8")
        projects = adapter.parse_search_results(html, item["type_code"])
        total = adapter.parse_search_total_count(html, item["type_code"])
        checks += 1
        if total != item["total_count"]:
            errors.append(f"{item['file']}: total expected {item['total_count']}, got {total}")
        checks += 1
        if len(projects) != len(item["projects"]):
            errors.append(f"{item['file']}: project count expected {len(item['projects'])}, got {len(projects)}")
        by_code = {project.eia_cd: project for project in projects}
        for expected in item["projects"]:
            checks += 1
            actual = by_code.get(expected["eia_cd"])
            if actual is None:
                errors.append(f"{item['file']}: project missing {expected['eia_cd']}")
                continue
            for field in ("name", "status"):
                checks += 1
                if getattr(actual, field) != expected[field]:
                    errors.append(
                        f"{item['file']}: {expected['eia_cd']} {field} expected {expected[field]!r}, got {getattr(actual, field)!r}"
                    )

    for item in manifest.get("detail", []):
        html = (folder / item["file"]).read_text(encoding="utf-8")
        project = Project(**item["project"])
        detail, attachments = adapter.parse_project_detail(html, project)
        checks += 1
        if detail.details.get("협의기관") != item["agency"]:
            errors.append(
                f"{item['file']}: agency expected {item['agency']!r}, got {detail.details.get('협의기관')!r}"
            )
        checks += 1
        if len(attachments) != item["attachment_count"]:
            errors.append(
                f"{item['file']}: attachment count expected {item['attachment_count']}, got {len(attachments)}"
            )
        if attachments:
            checks += 1
            if attachments[0].seq != item["attachment_seq"]:
                errors.append(
                    f"{item['file']}: attachment seq expected {item['attachment_seq']!r}, got {attachments[0].seq!r}"
                )

    return ContractCheckResult(not errors, checks, tuple(errors))
