# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import os
import threading
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from ..constants import RECENT_PROJECTS_FILE
from ..models import Project


@dataclass(frozen=True)
class RecentProjectEntry:
    key: str
    viewed_at: str
    project: dict[str, str]

    @classmethod
    def from_project(cls, project: Project) -> "RecentProjectEntry":
        return cls(
            key=project.key,
            viewed_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            project={key: str(value) for key, value in asdict(project).items()},
        )

    def to_project(self) -> Project:
        allowed = Project.__dataclass_fields__.keys()
        return Project(**{key: str(self.project.get(key, "")) for key in allowed})


class RecentProjectsService:
    """Small, update-safe local MRU list for projects opened by the user."""

    def __init__(self, path: Path = RECENT_PROJECTS_FILE, *, limit: int = 50) -> None:
        self.path = Path(path)
        self.limit = max(1, int(limit))
        self._lock = threading.RLock()

    def _load_unlocked(self) -> list[RecentProjectEntry]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, OSError, ValueError, TypeError, json.JSONDecodeError):
            return []
        entries: list[RecentProjectEntry] = []
        for item in raw if isinstance(raw, list) else []:
            if not isinstance(item, dict) or not isinstance(item.get("project"), dict):
                continue
            key = str(item.get("key", "")).strip()
            if not key:
                continue
            entries.append(
                RecentProjectEntry(
                    key=key,
                    viewed_at=str(item.get("viewed_at", "")),
                    project={str(k): str(v) for k, v in item["project"].items()},
                )
            )
        return entries[: self.limit]

    def load(self) -> list[RecentProjectEntry]:
        with self._lock:
            return self._load_unlocked()

    def _atomic_write(self, entries: list[RecentProjectEntry]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(f".{self.path.name}.{uuid.uuid4().hex}.tmp")
        payload = json.dumps([asdict(entry) for entry in entries], ensure_ascii=False, indent=2) + "\n"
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

    def record(self, project: Project) -> list[RecentProjectEntry]:
        with self._lock:
            entry = RecentProjectEntry.from_project(project)
            remaining = [item for item in self._load_unlocked() if item.key != project.key]
            values = [entry, *remaining][: self.limit]
            self._atomic_write(values)
            return values

    def clear(self) -> None:
        with self._lock:
            self._atomic_write([])
