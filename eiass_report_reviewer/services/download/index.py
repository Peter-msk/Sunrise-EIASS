# -*- coding: utf-8 -*-
from __future__ import annotations

import hashlib
import hmac
import re
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from ...constants import DOWNLOAD_INDEX_DB
from ...models import DownloadResult


@dataclass(frozen=True)
class DownloadIndexEntry:
    seq: str
    title: str
    file_path: str
    size_bytes: int
    sha256: str
    project_name: str
    downloaded_at: str


class DownloadIndex:
    """Persistent FILE_SEQ index used to avoid unnecessary repeat transfers.

    A connection is opened per operation, which keeps SQLite ownership local to
    the calling worker thread and avoids cross-thread connection reuse.
    """

    def __init__(self, path: Path = DOWNLOAD_INDEX_DB) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        self._ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(str(self.path), timeout=10.0)
        connection.row_factory = sqlite3.Row
        return connection

    def _ensure_schema(self) -> None:
        schema_sql = """
                CREATE TABLE IF NOT EXISTS downloads (
                    seq TEXT NOT NULL,
                    file_path TEXT NOT NULL,
                    title TEXT NOT NULL DEFAULT '',
                    size_bytes INTEGER NOT NULL DEFAULT 0,
                    sha256 TEXT NOT NULL DEFAULT '',
                    project_name TEXT NOT NULL DEFAULT '',
                    downloaded_at TEXT NOT NULL,
                    verified_origin INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (seq, file_path)
                )
                """
        idx_sql = (
            "CREATE INDEX IF NOT EXISTS idx_downloads_seq_time "
            "ON downloads(seq, downloaded_at DESC)"
        )
        try:
            with self._lock, self._connect() as connection:
                connection.execute(schema_sql)
                columns = {r[1] for r in connection.execute("PRAGMA table_info(downloads)")}
                if "verified_origin" not in columns:
                    # Old rows may contain Gemini/Sunrise-generated PDF stand-ins.
                    # Preserve files but never consider them verified originals.
                    connection.execute("ALTER TABLE downloads ADD COLUMN verified_origin INTEGER NOT NULL DEFAULT 0")
                connection.execute(idx_sql)
        except sqlite3.OperationalError:
            import tempfile
            self.path = Path(tempfile.gettempdir()) / "SunriseEIASS" / self.path.name
            with self._lock, self._connect() as connection:
                connection.execute(schema_sql)
                columns = {r[1] for r in connection.execute("PRAGMA table_info(downloads)")}
                if "verified_origin" not in columns:
                    # Old rows may contain Gemini/Sunrise-generated PDF stand-ins.
                    # Preserve files but never consider them verified originals.
                    connection.execute("ALTER TABLE downloads ADD COLUMN verified_origin INTEGER NOT NULL DEFAULT 0")
                connection.execute(idx_sql)

    @staticmethod
    def _entry(row: sqlite3.Row) -> DownloadIndexEntry:
        return DownloadIndexEntry(
            seq=str(row["seq"]),
            title=str(row["title"]),
            file_path=str(row["file_path"]),
            size_bytes=int(row["size_bytes"] or 0),
            sha256=str(row["sha256"] or ""),
            project_name=str(row["project_name"] or ""),
            downloaded_at=str(row["downloaded_at"] or ""),
        )

    _SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
    _STAT_CACHE_LOCK = threading.RLock()
    _verified_stat_cache: dict[str, tuple[int, int, str]] = {}

    @classmethod
    def _file_matches_entry(cls, entry: DownloadIndexEntry) -> bool:
        """Validate the indexed file before it is reused.

        The index is only metadata; a path existing on disk is not proof that it
        is the same EIASS response.  This check deliberately never deletes the
        user's file.  Invalid metadata is discarded by ``find_existing`` and the
        caller performs a fresh download to a newly reserved filename.
        """
        try:
            path = Path(entry.file_path)
            if not path.is_file() or path.is_symlink():
                return False
            stat_res = path.stat()
            if entry.size_bytes <= 0 or stat_res.st_size != entry.size_bytes:
                return False
            expected = entry.sha256.strip().lower()
            if not cls._SHA256_PATTERN.fullmatch(expected):
                return False
            if stat_res.st_size >= 65536:
                with path.open("rb") as sample_stream:
                    head_sample = sample_stream.read(4096)
                stat_signature = (stat_res.st_size, stat_res.st_mtime_ns, head_sample, expected)
                with cls._STAT_CACHE_LOCK:
                    if cls._verified_stat_cache.get(entry.file_path) == stat_signature:
                        return True
            else:
                stat_signature = None
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(block)
            matched = hmac.compare_digest(digest.hexdigest(), expected)
            if stat_signature is not None:
                with cls._STAT_CACHE_LOCK:
                    if matched:
                        cls._verified_stat_cache[entry.file_path] = stat_signature
                    else:
                        cls._verified_stat_cache.pop(entry.file_path, None)
            return matched
        except (OSError, ValueError):
            return False

    def find_existing(self, seq: str) -> Optional[DownloadIndexEntry]:
        seq = str(seq or "").strip()
        if not seq.isascii() or not seq.isdecimal():
            # Legacy synthetic IDs must never be reused as originals.
            return None
        with self._lock, self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM downloads WHERE seq=? AND verified_origin=1 ORDER BY downloaded_at DESC",
                (seq,),
            ).fetchall()
            invalid_paths: list[str] = []
            for row in rows:
                entry = self._entry(row)
                if self._file_matches_entry(entry):
                    return entry
                invalid_paths.append(entry.file_path)
            # Remove stale metadata only. Never delete, rename, or overwrite a
            # physical file merely because its indexed digest no longer matches.
            for file_path in invalid_paths:
                connection.execute(
                    "DELETE FROM downloads WHERE seq=? AND file_path=?",
                    (seq, file_path),
                )
        return None

    def record(self, result: DownloadResult, project_name: str = "") -> None:
        if not result.ok or result.skipped or not result.file_path:
            return
        if not str(result.seq).isascii() or not str(result.seq).isdecimal():
            return
        digest = str(result.sha256 or "").strip().lower()
        if int(result.size_bytes or 0) <= 0 or not self._SHA256_PATTERN.fullmatch(digest):
            return
        downloaded_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._lock, self._connect() as connection:
            connection.execute(
                """
                INSERT INTO downloads
                    (seq, file_path, title, size_bytes, sha256, project_name, downloaded_at, verified_origin)
                VALUES (?, ?, ?, ?, ?, ?, ?, 1)
                ON CONFLICT(seq, file_path) DO UPDATE SET
                    title=excluded.title,
                    size_bytes=excluded.size_bytes,
                    sha256=excluded.sha256,
                    project_name=excluded.project_name,
                    downloaded_at=excluded.downloaded_at,
                    verified_origin=1
                """,
                (
                    str(result.seq), str(result.file_path), str(result.title),
                    int(result.size_bytes), digest, str(project_name), downloaded_at,
                ),
            )
        try:
            p_rec = Path(result.file_path)
            stat_res = p_rec.stat()
            if stat_res.st_size >= 65536 and stat_res.st_size == int(result.size_bytes):
                with p_rec.open("rb") as sample_stream:
                    head_sample = sample_stream.read(4096)
                with self._STAT_CACHE_LOCK:
                    self._verified_stat_cache[str(result.file_path)] = (
                        stat_res.st_size,
                        stat_res.st_mtime_ns,
                        head_sample,
                        digest,
                    )
        except OSError:
            pass

    def entries(self, limit: int = 10_000) -> list[DownloadIndexEntry]:
        with self._lock, self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM downloads WHERE verified_origin=1 ORDER BY downloaded_at DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
        return [self._entry(row) for row in rows]
