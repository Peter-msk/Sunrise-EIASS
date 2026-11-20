# -*- coding: utf-8 -*-
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Generic, Iterable, List, Sequence, TypeVar

T = TypeVar("T")


@dataclass
class ResultPaginationModel(Generic[T]):
    """평가유형별 검색결과와 현재 목록 페이지를 UI와 독립적으로 관리한다."""

    type_names: Sequence[str]
    page_size: int
    items_by_type: Dict[str, List[T]] = field(init=False)
    current_page_by_type: Dict[str, int] = field(init=False)

    def __post_init__(self) -> None:
        if self.page_size <= 0:
            raise ValueError("page_size는 1 이상이어야 합니다.")
        self.items_by_type = {name: [] for name in self.type_names}
        self.current_page_by_type = {name: 1 for name in self.type_names}

    def reset(self) -> None:
        for name in self.type_names:
            self.items_by_type[name] = []
            self.current_page_by_type[name] = 1

    def set_grouped_items(self, grouped: Dict[str, Iterable[T]]) -> None:
        for name in self.type_names:
            self.items_by_type[name] = list(grouped.get(name, []))
            self.current_page_by_type[name] = 1

    def replace_grouped_items(self, grouped: Dict[str, Iterable[T]]) -> None:
        """Replace final search data while keeping each tab's current page."""
        for name in self.type_names:
            current_page = self.current_page(name)
            self.items_by_type[name] = list(grouped.get(name, []))
            self.set_page(name, current_page)


    def append_items(self, items: Iterable[T], key) -> None:
        """검색 중 도착한 결과를 평가유형별 목록에 누적한다."""
        for item in items:
            type_name = key(item)
            if type_name in self.items_by_type:
                self.items_by_type[type_name].append(item)

    def total_count(self, type_name: str) -> int:
        return len(self.items_by_type.get(type_name, []))

    def total_pages(self, type_name: str) -> int:
        count = self.total_count(type_name)
        return max(1, (count + self.page_size - 1) // self.page_size)

    def current_page(self, type_name: str) -> int:
        return self.current_page_by_type.get(type_name, 1)

    def set_page(self, type_name: str, page: int) -> int:
        normalized = max(1, min(int(page), self.total_pages(type_name)))
        self.current_page_by_type[type_name] = normalized
        return normalized

    def page_items(self, type_name: str) -> List[T]:
        page = self.set_page(type_name, self.current_page(type_name))
        start = (page - 1) * self.page_size
        return self.items_by_type.get(type_name, [])[start:start + self.page_size]

    def previous_page(self, type_name: str) -> int:
        return self.set_page(type_name, self.current_page(type_name) - 1)

    def next_page(self, type_name: str) -> int:
        return self.set_page(type_name, self.current_page(type_name) + 1)
