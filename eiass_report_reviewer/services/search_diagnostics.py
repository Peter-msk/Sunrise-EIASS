# -*- coding: utf-8 -*-
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from ..constants import APP_DATA_DIR
from ..logging_config import LOGGER

DIAGNOSTIC_DIR = APP_DATA_DIR / "search_diagnostics"


def write_search_diagnostic(payload: Mapping[str, Any], keep: int = 20) -> Path | None:
    """검색 실행 요약을 사용자 쓰기 경로에 저장하고 오래된 보고서를 정리한다."""
    try:
        DIAGNOSTIC_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        target = DIAGNOSTIC_DIR / f"search_{stamp}.json"
        target.write_text(json.dumps(dict(payload), ensure_ascii=False, indent=2), encoding="utf-8")
        files = sorted(DIAGNOSTIC_DIR.glob("search_*.json"), key=lambda p: p.name, reverse=True)
        for stale in files[max(1, int(keep)):]:
            try:
                stale.unlink()
            except OSError:
                LOGGER.warning("오래된 검색 진단 파일 삭제 실패: %s", stale)
        return target
    except Exception as exc:
        LOGGER.warning("검색 진단 보고서 저장 실패: %s", exc)
        return None
