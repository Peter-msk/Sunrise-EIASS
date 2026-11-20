# -*- coding: utf-8 -*-
from __future__ import annotations

import configparser
import json
import os
import tempfile
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping
from urllib.parse import urlparse

import requests

from ..constants import APP_DATA_DIR, APP_VERSION

CONTROL_ID = "sunrise_eiass"
CONTROL_URL = "https://raw.githubusercontent.com/Peter-msk/Sunrise_Control/main/control.txt"
CONTROL_SCHEMA_VERSION = 1
CONTROL_CACHE_FILE = APP_DATA_DIR / "control_cache.json"
DEFAULT_CACHE_TTL_SECONDS = 21600
DEFAULT_OPERATION = "allow"
DEFAULT_UPDATE = "allow"
FALLBACK_OPERATION = "allow"
FALLBACK_UPDATE = "allow"
_ALLOWED_OPERATIONS = {"allow", "maintenance", "block"}
_ALLOWED_UPDATES = {"allow", "block", "required"}
_ALLOWED_CONTROL_HOSTS = {"raw.githubusercontent.com"}


class SunriseControlError(RuntimeError):
    pass


@dataclass(frozen=True)
class ControlPolicy:
    schema_version: int
    control_revision: int
    cache_ttl_seconds: int
    operation: str
    update: str
    minimum_version: str
    message: str
    fallback_operation: str
    fallback_update: str


@dataclass(frozen=True)
class ControlDecision:
    source: str
    operation: str
    update: str
    minimum_version: str
    update_required_now: bool
    message: str
    control_revision: int


def _ensure_control_url(url: str) -> str:
    parsed = urlparse(str(url).strip())
    if parsed.scheme.lower() != "https" or (parsed.hostname or "").lower() not in _ALLOWED_CONTROL_HOSTS:
        raise SunriseControlError("Sunrise Control 주소가 허용된 HTTPS 원본이 아닙니다.")
    return parsed.geturl()


def _parse_int(value: object, name: str, *, minimum: int = 0, maximum: int = 2_147_483_647) -> int:
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise SunriseControlError(f"Sunrise Control {name} 값이 올바르지 않습니다.") from exc
    if parsed < minimum or parsed > maximum:
        raise SunriseControlError(f"Sunrise Control {name} 값이 허용 범위를 벗어났습니다.")
    return parsed


def _normalize_operation(value: str, *, fallback: str) -> str:
    normalized = str(value or fallback).strip().lower()
    if normalized not in _ALLOWED_OPERATIONS:
        raise SunriseControlError("Sunrise Control operation 값이 올바르지 않습니다.")
    return normalized


def _normalize_update(value: str, *, fallback: str) -> str:
    normalized = str(value or fallback).strip().lower()
    if normalized not in _ALLOWED_UPDATES:
        raise SunriseControlError("Sunrise Control update 값이 올바르지 않습니다.")
    return normalized


def _version_tuple(value: str) -> tuple[int, int, int]:
    text = str(value or "").strip()
    if text.lower().startswith("v"):
        text = text[1:]
    parts = text.split(".")
    if len(parts) != 3 or any(not part.isdigit() for part in parts):
        raise SunriseControlError(f"버전 형식이 올바르지 않습니다: {value!r}")
    return tuple(int(part) for part in parts)  # type: ignore[return-value]


def version_is_below(current_version: str, minimum_version: str) -> bool:
    minimum = str(minimum_version or "").strip()
    if not minimum:
        return False
    return _version_tuple(current_version) < _version_tuple(minimum)


def parse_control_text(text: str, control_id: str = CONTROL_ID) -> ControlPolicy:
    parser = configparser.ConfigParser(interpolation=None, strict=True)
    parser.optionxform = str.lower
    try:
        parser.read_string(text)
    except (configparser.Error, UnicodeError) as exc:
        raise SunriseControlError("Sunrise Control 정책 파일을 해석하지 못했습니다.") from exc

    if not parser.has_section("global"):
        raise SunriseControlError("Sunrise Control global 섹션이 없습니다.")
    global_section: Mapping[str, str] = parser["global"]
    schema_version = _parse_int(global_section.get("schema_version", ""), "schema_version", minimum=1, maximum=999)
    if schema_version != CONTROL_SCHEMA_VERSION:
        raise SunriseControlError(f"지원하지 않는 Sunrise Control schema v{schema_version}입니다.")
    revision = _parse_int(global_section.get("control_revision", "0"), "control_revision", minimum=0)
    cache_ttl = _parse_int(
        global_section.get("cache_ttl_seconds", str(DEFAULT_CACHE_TTL_SECONDS)),
        "cache_ttl_seconds",
        minimum=0,
        maximum=7 * 24 * 60 * 60,
    )
    default_operation = _normalize_operation(global_section.get("default_operation", DEFAULT_OPERATION), fallback=DEFAULT_OPERATION)
    default_update = _normalize_update(global_section.get("default_update", DEFAULT_UPDATE), fallback=DEFAULT_UPDATE)
    fallback_operation = _normalize_operation(global_section.get("fallback_operation", FALLBACK_OPERATION), fallback=FALLBACK_OPERATION)
    fallback_update = _normalize_update(global_section.get("fallback_update", FALLBACK_UPDATE), fallback=FALLBACK_UPDATE)

    section_name = f"product.{control_id}"
    if parser.has_section(section_name):
        product = parser[section_name]
        operation = _normalize_operation(product.get("operation", default_operation), fallback=default_operation)
        update = _normalize_update(product.get("update", default_update), fallback=default_update)
        minimum_version = str(product.get("minimum_version", "")).strip()
        message = str(product.get("message", "")).strip()
    else:
        operation = default_operation
        update = default_update
        minimum_version = ""
        message = ""

    if minimum_version:
        _version_tuple(minimum_version)

    return ControlPolicy(
        schema_version=schema_version,
        control_revision=revision,
        cache_ttl_seconds=cache_ttl,
        operation=operation,
        update=update,
        minimum_version=minimum_version,
        message=message,
        fallback_operation=fallback_operation,
        fallback_update=fallback_update,
    )


def fetch_control_text(url: str = CONTROL_URL) -> str:
    safe_url = _ensure_control_url(url)
    try:
        with requests.get(safe_url, timeout=(3.5, 5.0), allow_redirects=True) as response:
            response.raise_for_status()
            _ensure_control_url(response.url)
            data = response.content
    except SunriseControlError:
        raise
    except Exception as exc:
        raise SunriseControlError(f"Sunrise Control을 확인하지 못했습니다: {exc}") from exc
    if len(data) > 128 * 1024:
        raise SunriseControlError("Sunrise Control 정책 파일이 허용 크기를 초과했습니다.")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise SunriseControlError("Sunrise Control 정책 파일이 UTF-8이 아닙니다.") from exc


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_cached_time(value: object) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def save_valid_cache(policy: ControlPolicy, path: Path = CONTROL_CACHE_FILE) -> None:
    payload = {
        "fetched_at": _utc_now().isoformat(timespec="seconds"),
        "control_id": CONTROL_ID,
        **asdict(policy),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix="control_cache_", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def load_valid_cache(path: Path = CONTROL_CACHE_FILE) -> ControlPolicy | None:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(raw, dict) or raw.get("control_id") != CONTROL_ID:
        return None
    fetched_at = _parse_cached_time(raw.get("fetched_at"))
    if fetched_at is None:
        return None
    try:
        ttl = _parse_int(raw.get("cache_ttl_seconds", DEFAULT_CACHE_TTL_SECONDS), "cache_ttl_seconds", minimum=0, maximum=7 * 24 * 60 * 60)
        age = (_utc_now() - fetched_at).total_seconds()
        if age < 0 or age > ttl:
            return None
        policy = ControlPolicy(
            schema_version=_parse_int(raw.get("schema_version", ""), "schema_version", minimum=1, maximum=999),
            control_revision=_parse_int(raw.get("control_revision", "0"), "control_revision", minimum=0),
            cache_ttl_seconds=ttl,
            operation=_normalize_operation(str(raw.get("operation", "")), fallback=DEFAULT_OPERATION),
            update=_normalize_update(str(raw.get("update", "")), fallback=DEFAULT_UPDATE),
            minimum_version=str(raw.get("minimum_version", "")).strip(),
            message=str(raw.get("message", "")).strip(),
            fallback_operation=_normalize_operation(str(raw.get("fallback_operation", FALLBACK_OPERATION)), fallback=FALLBACK_OPERATION),
            fallback_update=_normalize_update(str(raw.get("fallback_update", FALLBACK_UPDATE)), fallback=FALLBACK_UPDATE),
        )
        if policy.schema_version != CONTROL_SCHEMA_VERSION:
            return None
        if policy.minimum_version:
            _version_tuple(policy.minimum_version)
        return policy
    except SunriseControlError:
        return None


def fallback_policy() -> ControlPolicy:
    return ControlPolicy(
        schema_version=CONTROL_SCHEMA_VERSION,
        control_revision=0,
        cache_ttl_seconds=DEFAULT_CACHE_TTL_SECONDS,
        operation=FALLBACK_OPERATION,
        update=FALLBACK_UPDATE,
        minimum_version="",
        message="",
        fallback_operation=FALLBACK_OPERATION,
        fallback_update=FALLBACK_UPDATE,
    )


def make_decision(policy: ControlPolicy, current_version: str, source: str) -> ControlDecision:
    required_now = policy.update == "required" and version_is_below(current_version, policy.minimum_version)
    return ControlDecision(
        source=source,
        operation=policy.operation,
        update=policy.update,
        minimum_version=policy.minimum_version,
        update_required_now=required_now,
        message=policy.message,
        control_revision=policy.control_revision,
    )


def resolve_control(
    control_id: str = CONTROL_ID,
    current_version: str = APP_VERSION,
    *,
    url: str = CONTROL_URL,
    cache_path: Path = CONTROL_CACHE_FILE,
) -> ControlDecision:
    try:
        policy = parse_control_text(fetch_control_text(url), control_id)
        try:
            save_valid_cache(policy, cache_path)
        except OSError:
            # A cache write failure must not become an application-start failure.
            pass
        source = "remote"
    except SunriseControlError:
        policy = load_valid_cache(cache_path)
        if policy is not None:
            source = "cache"
        else:
            policy = fallback_policy()
            source = "fallback"
    return make_decision(policy, current_version, source)
