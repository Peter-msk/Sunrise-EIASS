# -*- coding: utf-8 -*-
from __future__ import annotations

from datetime import datetime
from pathlib import Path


class HtmlDiagnosticStore:
    """Persist unexpected EIASS responses for adapter maintenance."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def save(self, kind: str, html: str) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        safe_kind = "".join(ch if ch.isalnum() or ch in "_-" else "_" for ch in kind)
        path = self.root / f"{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}_{safe_kind}.html"
        path.write_text(html or "", encoding="utf-8", errors="ignore")
        return path
