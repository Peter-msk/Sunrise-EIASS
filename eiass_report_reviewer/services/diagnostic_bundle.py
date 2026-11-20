# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import os
import platform
import re
import sys
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Iterable, Mapping

from ..constants import APP_DATA_DIR, APP_NAME, APP_VERSION, LOG_FILE
from ..logging_config import LOGGER

_DIAGNOSTIC_SOURCES = (
    LOG_FILE,
    APP_DATA_DIR / "last_crash.txt",
    APP_DATA_DIR / "updates" / "last_update_transaction.json",
)
_WINDOWS_PATH_RE = re.compile(r"(?i)(?:[A-Z]:\\|\\\\)[^\r\n\t\"']+")
_HOME_TEXT = str(Path.home())


def redact_text(text: str) -> str:
    """Remove user-specific absolute paths and obvious secrets from diagnostics."""
    value = str(text or "")
    if _HOME_TEXT:
        value = value.replace(_HOME_TEXT, "%USERPROFILE%")
        value = value.replace(_HOME_TEXT.replace("/", "\\"), "%USERPROFILE%")
    value = _WINDOWS_PATH_RE.sub("<REDACTED_PATH>", value)
    value = re.sub(
        r"(?i)(token|password|passwd|secret|api[_-]?key)\s*[:=]\s*[^\s,;]+",
        r"\1=<REDACTED>",
        value,
    )
    return value


def _copy_text_entry(archive: zipfile.ZipFile, source: Path, arcname: str) -> bool:
    try:
        if not source.is_file():
            return False
        text = source.read_text(encoding="utf-8", errors="replace")
        archive.writestr(arcname, redact_text(text).encode("utf-8"))
        return True
    except Exception as exc:
        LOGGER.warning("진단자료 파일 수집 실패: %s: %s", source, exc)
        return False


def _bounded_recent_files(folder: Path, pattern: str, keep: int = 5) -> Iterable[Path]:
    if not folder.is_dir():
        return ()
    return sorted(folder.glob(pattern), key=lambda path: path.stat().st_mtime, reverse=True)[:keep]


def create_diagnostic_bundle(
    destination_folder: Path,
    *,
    worker_snapshots: Iterable[Mapping[str, object]] = (),
    extra_summary: Mapping[str, object] | None = None,
) -> Path:
    destination_folder.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output = destination_folder / f"Sunrise_EIASS_Diagnostics_{timestamp}.zip"
    summary = {
        "app_name": APP_NAME,
        "app_version": APP_VERSION,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "executable": redact_text(sys.executable),
        "frozen": bool(getattr(sys, "frozen", False)),
        "worker_snapshots": list(worker_snapshots),
        "environment": {
            "PROCESSOR_ARCHITECTURE": os.environ.get("PROCESSOR_ARCHITECTURE", ""),
            "LOCALAPPDATA": "<REDACTED_PATH>" if os.environ.get("LOCALAPPDATA") else "",
        },
    }
    if extra_summary:
        summary["application"] = dict(extra_summary)

    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "diagnostic_summary.json",
            json.dumps(summary, ensure_ascii=False, indent=2, default=str).encode("utf-8"),
        )
        for source in _DIAGNOSTIC_SOURCES:
            _copy_text_entry(archive, source, f"logs/{source.name}")
        for source in _bounded_recent_files(APP_DATA_DIR / "search_diagnostics", "*.json"):
            _copy_text_entry(archive, source, f"search_diagnostics/{source.name}")
        for source in _bounded_recent_files(APP_DATA_DIR / "html_diagnostics", "*.html", keep=3):
            _copy_text_entry(archive, source, f"html_diagnostics/{source.name}")
    return output
