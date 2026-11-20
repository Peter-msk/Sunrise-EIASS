# -*- coding: utf-8 -*-
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from typing import Iterable

from ..models import SearchOptions

SETTINGS_KEY = "searchPresetsV1"


@dataclass(frozen=True)
class SearchPreset:
    name: str
    keyword: str
    type_filter: str
    max_pages: int
    options: SearchOptions

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "keyword": self.keyword,
            "type_filter": self.type_filter,
            "max_pages": int(self.max_pages),
            "options": asdict(self.options),
        }

    @classmethod
    def from_dict(cls, value: dict[str, object]) -> "SearchPreset":
        raw_options = value.get("options") if isinstance(value.get("options"), dict) else {}
        allowed = SearchOptions.__dataclass_fields__.keys()
        options = SearchOptions(**{key: str(raw_options.get(key, "")) for key in allowed})
        return cls(
            name=str(value.get("name", "")).strip(),
            keyword=str(value.get("keyword", "")),
            type_filter=str(value.get("type_filter", "전체")) or "전체",
            max_pages=max(1, min(200, int(value.get("max_pages", 5) or 5))),
            options=options,
        )


def normalize_presets(values: Iterable[SearchPreset]) -> list[SearchPreset]:
    by_name: dict[str, SearchPreset] = {}
    for preset in values:
        name = preset.name.strip()
        if name:
            by_name[name.casefold()] = SearchPreset(
                name=name,
                keyword=preset.keyword,
                type_filter=preset.type_filter,
                max_pages=preset.max_pages,
                options=preset.options,
            )
    return sorted(by_name.values(), key=lambda item: item.name.casefold())


def load_presets(settings) -> list[SearchPreset]:
    raw = settings.value(SETTINGS_KEY, "[]")
    try:
        data = json.loads(str(raw or "[]"))
    except (TypeError, ValueError, json.JSONDecodeError):
        data = []
    values: list[SearchPreset] = []
    for item in data if isinstance(data, list) else []:
        if not isinstance(item, dict):
            continue
        try:
            preset = SearchPreset.from_dict(item)
        except (TypeError, ValueError):
            continue
        if preset.name:
            values.append(preset)
    return normalize_presets(values)


def save_presets(settings, presets: Iterable[SearchPreset]) -> list[SearchPreset]:
    normalized = normalize_presets(presets)
    settings.setValue(
        SETTINGS_KEY,
        json.dumps([preset.to_dict() for preset in normalized], ensure_ascii=False),
    )
    return normalized
