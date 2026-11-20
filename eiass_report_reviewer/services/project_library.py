# -*- coding: utf-8 -*-
from __future__ import annotations

import csv
import json
import os
import threading
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from ..constants import PROJECT_LIBRARY_FILE
from ..models import Project


@dataclass(frozen=True)
class ProjectLibraryEntry:
    key: str
    category: str
    note: str
    added_at: str
    project: dict[str, str]

    @classmethod
    def from_project(cls, project: Project, category: str, note: str = "") -> "ProjectLibraryEntry":
        return cls(
            key=project.key,
            category=(category or "관심 사업").strip(),
            note=(note or "").strip(),
            added_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            project={key: str(value) for key, value in asdict(project).items()},
        )

    def to_project(self) -> Project:
        allowed = Project.__dataclass_fields__.keys()
        return Project(**{key: str(self.project.get(key, "")) for key in allowed})


class ProjectLibraryService:
    def __init__(self, path: Path = PROJECT_LIBRARY_FILE) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()

    def _load_unlocked(self) -> list[ProjectLibraryEntry]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, OSError, ValueError, TypeError, json.JSONDecodeError):
            return []
        values: list[ProjectLibraryEntry] = []
        for item in raw if isinstance(raw, list) else []:
            if not isinstance(item, dict) or not isinstance(item.get("project"), dict):
                continue
            try:
                values.append(ProjectLibraryEntry(
                    key=str(item.get("key", "")),
                    category=str(item.get("category", "관심 사업")),
                    note=str(item.get("note", "")),
                    added_at=str(item.get("added_at", "")),
                    project={str(k): str(v) for k, v in item["project"].items()},
                ))
            except (TypeError, ValueError):
                continue
        return values

    def load(self) -> list[ProjectLibraryEntry]:
        with self._lock:
            return self._load_unlocked()

    def _atomic_write(self, payload: str) -> None:
        """Replace the small JSON store atomically within its data directory."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(f".{self.path.name}.{uuid.uuid4().hex}.tmp")
        try:
            with temporary.open("w", encoding="utf-8", newline="") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
        finally:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass

    def save_projects(self, projects: Iterable[Project], category: str, note: str = "") -> list[ProjectLibraryEntry]:
        with self._lock:
            current = {entry.key: entry for entry in self._load_unlocked()}
            for project in projects:
                current[project.key] = ProjectLibraryEntry.from_project(project, category, note)
            values = sorted(current.values(), key=lambda item: item.added_at, reverse=True)
            payload = json.dumps([asdict(item) for item in values], ensure_ascii=False, indent=2) + "\n"
            self._atomic_write(payload)
            return values

    def contains(self, project_or_key: Project | str) -> bool:
        key = project_or_key.key if isinstance(project_or_key, Project) else str(project_or_key)
        with self._lock:
            return any(entry.key == key for entry in self._load_unlocked())

    def remove_keys(self, keys: Iterable[str]) -> list[ProjectLibraryEntry]:
        remove = {str(key) for key in keys if str(key)}
        with self._lock:
            values = [entry for entry in self._load_unlocked() if entry.key not in remove]
            payload = json.dumps([asdict(item) for item in values], ensure_ascii=False, indent=2) + "\n"
            self._atomic_write(payload)
            return values

    def export_csv(self, path: Path) -> Path:
        entries = self.load()
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            with temporary.open("w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow([
                    "분류", "메모", "등록일", "사업명", "사업코드", "평가유형",
                    "업무상 원본상태", "협의기관", "접수일·조사년도"
                ])
                for entry in entries:
                    project = entry.to_project()
                    writer.writerow([
                        entry.category, entry.note, entry.added_at, project.name,
                        project.eia_cd, project.type, project.status, project.agency, project.date,
                    ])
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
        return path
