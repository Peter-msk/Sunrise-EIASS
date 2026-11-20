# -*- coding: utf-8 -*-
from __future__ import annotations

import threading
import time
from collections import OrderedDict
from collections.abc import Iterator, MutableMapping
from typing import Generic, List, Optional, Tuple, TypeVar

from ..models import Attachment, Project, ProjectDetail

K = TypeVar("K")
V = TypeVar("V")


class BoundedLruCache(MutableMapping[K, V], Generic[K, V]):
    """UI 상태 캐시가 장시간 사용 중 무제한 증가하지 않도록 제한한다."""

    def __init__(self, max_entries: int = 256):
        if max_entries < 1:
            raise ValueError("max_entries는 1 이상이어야 합니다.")
        self.max_entries = int(max_entries)
        self._items: OrderedDict[K, V] = OrderedDict()

    def __getitem__(self, key: K) -> V:
        value = self._items.pop(key)
        self._items[key] = value
        return value

    def __setitem__(self, key: K, value: V) -> None:
        self._items.pop(key, None)
        self._items[key] = value
        while len(self._items) > self.max_entries:
            self._items.popitem(last=False)

    def __delitem__(self, key: K) -> None:
        del self._items[key]

    def __iter__(self) -> Iterator[K]:
        return iter(self._items)

    def __len__(self) -> int:
        return len(self._items)

    def get(self, key: K, default=None):
        try:
            return self[key]
        except KeyError:
            return default


class SharedDetailCache:
    """프로세스 안의 모든 EIASS 클라이언트가 공유하는 제한형 상세 캐시."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._items: "OrderedDict[tuple[str, str], tuple[float, ProjectDetail, List[Attachment]]]" = OrderedDict()

    @staticmethod
    def _key(project: Project) -> tuple[str, str]:
        return (project.key, project.name)

    def get(
        self,
        project: "Project | str",
        *,
        ttl_seconds: float = 900.0,
    ) -> Optional[Tuple[ProjectDetail, List[Attachment]]]:
        now = time.monotonic()
        with self._lock:
            if isinstance(project, str):
                target = project.strip()
                if not target:
                    return None
                for k, cached in list(self._items.items()):
                    if target in k[0] or target == k[1]:
                        stored_at, detail, attachments = cached
                        if ttl_seconds > 0 and now - stored_at > ttl_seconds:
                            return None
                        return detail, list(attachments)
                return None
            key = self._key(project)
            cached = self._items.pop(key, None)
            if cached is None:
                return None
            stored_at, detail, attachments = cached
            if ttl_seconds > 0 and now - stored_at > ttl_seconds:
                return None
            self._items[key] = cached
            return detail, list(attachments)

    def __setitem__(self, key: str, value: Tuple[object, List[Attachment]]) -> None:
        raw_det, atts = value
        det = raw_det if isinstance(raw_det, ProjectDetail) else ProjectDetail(details=dict(raw_det or {}))
        with self._lock:
            self._items[(str(key), str(det.details.get("사 업 명", key)))] = (time.monotonic(), det, list(atts))

    def put(
        self,
        project: Project,
        detail: ProjectDetail,
        attachments: List[Attachment],
        *,
        max_entries: int = 256,
    ) -> None:
        with self._lock:
            key = self._key(project)
            self._items.pop(key, None)
            self._items[key] = (time.monotonic(), detail, list(attachments))
            while len(self._items) > max(1, int(max_entries)):
                self._items.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


SHARED_DETAIL_CACHE = SharedDetailCache()
