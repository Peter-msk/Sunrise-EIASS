# -*- coding: utf-8 -*-
from __future__ import annotations

import csv
from pathlib import Path
from typing import Iterable

from ...models import DownloadResult


class DownloadLogWriter:
    """Append-only CSV writer for completed download attempts."""

    HEADERS = [
        "SEQ", "문서명", "성공여부", "저장경로", "파일크기", "Content-Type",
        "SHA-256", "처리상태", "무결성검사", "오류",
    ]

    def write(self, log_folder: Path, results: Iterable[DownloadResult]) -> Path:
        log_folder.mkdir(parents=True, exist_ok=True)
        log_path = log_folder / "download_log.csv"
        append_mode = log_path.exists() and log_path.stat().st_size > 0
        with log_path.open("a" if append_mode else "w", newline="", encoding="utf-8-sig") as file_obj:
            writer = csv.writer(file_obj)
            if not append_mode:
                writer.writerow(self.HEADERS)
            for result in results:
                writer.writerow([
                    result.seq,
                    result.title,
                    "성공" if result.ok else "실패",
                    result.file_path,
                    result.size_bytes,
                    result.content_type,
                    result.sha256,
                    "기존파일 재사용" if result.skipped else ("다운로드" if result.ok else "실패"),
                    result.integrity_status,
                    result.error,
                ])
        return log_path
