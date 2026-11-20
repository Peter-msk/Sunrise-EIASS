# -*- coding: utf-8 -*-
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .models import Attachment, Project, ProjectDetail, SearchOptions
from .services.detail_cache import BoundedLruCache


@dataclass
class ApplicationState:
    """컨트롤러가 공유하는 업무 상태.

    UI 위젯과 작업 스레드 객체는 포함하지 않는다. 검색 결과와 현재 선택 사업처럼
    여러 기능이 함께 사용하는 데이터만 한곳에서 관리한다.
    """

    download_path: Path
    search_results: List[Project] = field(default_factory=list)
    current_project: Optional[Project] = None
    current_detail: Optional[ProjectDetail] = None
    current_attachments: List[Attachment] = field(default_factory=list)
    search_options: SearchOptions = field(default_factory=SearchOptions)
    checked_project_keys: set[str] = field(default_factory=set)
    original_state_cache: Dict[str, Tuple[str, str]] = field(default_factory=dict)
    detail_cache: BoundedLruCache[str, Tuple[ProjectDetail, List[Attachment]]] = field(
        default_factory=lambda: BoundedLruCache(max_entries=256)
    )
    jump_target_name: str = ""
    jump_target_eia_cd: str = ""
