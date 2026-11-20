# -*- coding: utf-8 -*-
from __future__ import annotations

from pathlib import Path
from typing import Optional

from .logging_config import LOGGER


class PdfCacheManager:
    """Owns the active temporary preview PDF and removes stale files safely."""

    def __init__(self) -> None:
        self._active_path: Optional[Path] = None

    @property
    def active_path(self) -> Optional[str]:
        return str(self._active_path) if self._active_path else None

    def adopt(self, path: str) -> str:
        new_path = Path(path)
        if self._active_path and self._active_path != new_path:
            self._remove(self._active_path)
        self._active_path = new_path
        return str(new_path)

    def discard(self, path: Optional[str]) -> None:
        if not path:
            return
        candidate = Path(path)
        if self._active_path and candidate == self._active_path:
            return
        self._remove(candidate)

    def clear(self) -> None:
        if self._active_path:
            self._remove(self._active_path)
        self._active_path = None

    @staticmethod
    def _remove(path: Path) -> None:
        try:
            path.unlink(missing_ok=True)
        except Exception as exc:
            LOGGER.warning("PDF cache cleanup failed for %s: %s", path, exc)
