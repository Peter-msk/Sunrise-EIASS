# -*- coding: utf-8 -*-
from __future__ import annotations

import hashlib
import json
import os
import re
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable
from urllib.parse import urlparse

import requests

from ..constants import (
    APP_ID,
    APP_NAME,
    OFFICIAL_EXE_NAME,
    OFFICIAL_RELEASE_EXE_NAME,
    APP_VERSION,
    NOTICE_URL,
    PACKAGE_KIND,
    UPDATE_ALLOWED_HOSTS,
    UPDATE_MANIFEST_URL,
)

MAX_MANIFEST_BYTES = 256 * 1024
MAX_NOTICE_BYTES = 64 * 1024
MAX_UPDATE_BYTES = 300 * 1024 * 1024
NETWORK_TIMEOUT = (5, 12)


class SunriseUpdateError(RuntimeError):
    pass


@dataclass(frozen=True)
class UpdateManifest:
    schema_version: str
    app_id: str
    latest_version: str
    package_kind: str
    download_url: str
    download_file_name: str
    sha256: str
    release_date: str = ""
    file_size_bytes: int = 0
    release_notes_url: str = ""
    notice_url: str = ""
    is_critical: bool = False
    release_notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class SunriseNotice:
    notice_id: str
    title: str
    date: str
    level: str
    target_app: str
    target_version: str
    show_once: bool
    body: str


def _version_tuple(value: str) -> tuple[int, ...]:
    numbers = [int(part) for part in re.findall(r"\d+", value or "")]
    return tuple(numbers[:4] or [0])


def is_newer_version(latest: str, current: str = APP_VERSION) -> bool:
    left = _version_tuple(latest)
    right = _version_tuple(current)
    width = max(len(left), len(right))
    return left + (0,) * (width - len(left)) > right + (0,) * (width - len(right))


def _ensure_allowed_https(url: str, allowed_hosts: Iterable[str] = UPDATE_ALLOWED_HOSTS) -> str:
    parsed = urlparse((url or "").strip())
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise SunriseUpdateError("업데이트 주소는 HTTPS만 허용됩니다.")
    hostname = parsed.hostname.lower()
    normalized = tuple(host.lower() for host in allowed_hosts)
    if not any(hostname == host or hostname.endswith("." + host) for host in normalized):
        raise SunriseUpdateError("공식 Sunrise 배포 도메인이 아닌 주소는 사용할 수 없습니다.")
    return parsed.geturl()


def _fetch_limited_text(url: str, max_bytes: int) -> str:
    safe_url = _ensure_allowed_https(url)
    try:
        with requests.get(safe_url, timeout=NETWORK_TIMEOUT, stream=True, allow_redirects=True) as response:
            response.raise_for_status()
            final_url = _ensure_allowed_https(response.url)
            del final_url
            chunks: list[bytes] = []
            total = 0
            for chunk in response.iter_content(16 * 1024):
                if not chunk:
                    continue
                total += len(chunk)
                if total > max_bytes:
                    raise SunriseUpdateError("원격 업데이트 정보가 허용 크기를 초과했습니다.")
                chunks.append(chunk)
            encoding = response.encoding or "utf-8"
            return b"".join(chunks).decode(encoding, errors="replace")
    except SunriseUpdateError:
        raise
    except Exception as exc:
        raise SunriseUpdateError(f"원격 정보를 확인하지 못했습니다: {exc}") from exc



def _parse_release_notes(value) -> tuple[str, ...]:
    if isinstance(value, str):
        items = [line.strip(" -•\t") for line in value.replace("\r", "").split("\n")]
    elif isinstance(value, (list, tuple)):
        items = [str(item).strip() for item in value]
    else:
        items = []
    return tuple(item for item in items if item)[:12]


def _response_content_length(response) -> int:
    raw_value = str(response.headers.get("Content-Length") or "").strip()
    if not raw_value:
        return 0
    try:
        value = int(raw_value)
    except (TypeError, ValueError) as exc:
        raise SunriseUpdateError("업데이트 서버의 Content-Length가 올바르지 않습니다.") from exc
    if value < 0:
        raise SunriseUpdateError("업데이트 서버의 Content-Length가 올바르지 않습니다.")
    return value

def parse_manifest_text(text: str) -> UpdateManifest:
    try:
        raw = json.loads(text)
    except Exception as exc:
        raise SunriseUpdateError("latest.json 형식이 올바르지 않습니다.") from exc
    if not isinstance(raw, dict):
        raise SunriseUpdateError("latest.json 최상위 형식이 객체가 아닙니다.")

    required = (
        "schema_version",
        "app_id",
        "latest_version",
        "package_kind",
        "download_url",
        "download_file_name",
        "sha256",
    )
    missing = [key for key in required if not str(raw.get(key, "")).strip()]
    if missing:
        raise SunriseUpdateError("latest.json 필수 필드 누락: " + ", ".join(missing))

    app_id = str(raw["app_id"]).strip()
    package_kind = str(raw["package_kind"]).strip().lower()
    if app_id != APP_ID:
        raise SunriseUpdateError("다른 Sunrise 제품의 업데이트 정보입니다.")
    if package_kind != PACKAGE_KIND:
        raise SunriseUpdateError("현재 실행파일 포장방식과 업데이트 포장방식이 다릅니다.")

    download_url = _ensure_allowed_https(str(raw["download_url"]))
    download_file_name = Path(str(raw["download_file_name"])).name
    if download_file_name not in {OFFICIAL_EXE_NAME, OFFICIAL_RELEASE_EXE_NAME}:
        raise SunriseUpdateError("공식 Sunrise EIASS 실행파일명이 아닙니다.")
    notice_url = str(raw.get("notice_url", "")).strip()
    if notice_url:
        notice_url = _ensure_allowed_https(notice_url)
    release_notes_url = str(raw.get("release_notes_url", "")).strip()
    if release_notes_url:
        release_notes_url = _ensure_allowed_https(release_notes_url)

    digest = str(raw["sha256"]).strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise SunriseUpdateError("latest.json의 SHA-256 값이 올바르지 않습니다.")

    raw_file_size = raw.get("file_size_bytes")
    try:
        file_size = int(raw_file_size or 0)
    except (TypeError, ValueError) as exc:
        raise SunriseUpdateError("latest.json의 파일 크기 정보가 올바르지 않습니다.") from exc
    if file_size < 0 or file_size > MAX_UPDATE_BYTES:
        raise SunriseUpdateError("업데이트 파일 크기 정보가 허용 범위를 벗어났습니다.")

    return UpdateManifest(
        schema_version=str(raw["schema_version"]).strip(),
        app_id=app_id,
        latest_version=str(raw["latest_version"]).strip(),
        package_kind=package_kind,
        download_url=download_url,
        download_file_name=download_file_name,
        sha256=digest,
        release_date=str(raw.get("release_date", "")).strip(),
        file_size_bytes=file_size,
        release_notes_url=release_notes_url,
        notice_url=notice_url,
        is_critical=bool(raw.get("is_critical", False)),
        release_notes=_parse_release_notes(raw.get("release_notes", ())),
    )


def fetch_manifest(url: str = UPDATE_MANIFEST_URL) -> UpdateManifest:
    return parse_manifest_text(_fetch_limited_text(url, MAX_MANIFEST_BYTES))


def parse_notice_text(text: str) -> SunriseNotice:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    headers: dict[str, str] = {}
    body_start = 0
    for index, raw_line in enumerate(lines):
        line = raw_line.strip()
        if not line:
            body_start = index + 1
            break
        if line.startswith("[") and line.endswith("]"):
            continue
        if "=" not in line:
            body_start = index
            break
        key, value = line.split("=", 1)
        headers[key.strip().upper()] = value.strip()
        body_start = index + 1

    notice_id = headers.get("ID", "").strip()
    title = headers.get("TITLE", "Sunrise EIASS 공지사항").strip()
    if not notice_id:
        notice_id = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]
    target_app = headers.get("TARGET_APP", "all").strip()
    if target_app not in {"all", APP_ID, APP_NAME}:
        raise SunriseUpdateError("현재 제품 대상 공지가 아닙니다.")
    target_version = headers.get("TARGET_VERSION", "all").strip()
    if target_version not in {"all", APP_VERSION}:
        raise SunriseUpdateError("현재 버전 대상 공지가 아닙니다.")

    body = "\n".join(lines[body_start:]).strip()
    return SunriseNotice(
        notice_id=notice_id,
        title=title,
        date=headers.get("DATE", "").strip(),
        level=headers.get("LEVEL", "info").strip().lower() or "info",
        target_app=target_app,
        target_version=target_version,
        show_once=headers.get("SHOW_ONCE", "true").strip().lower() not in {"0", "false", "no"},
        body=body,
    )


def fetch_notice(url: str = NOTICE_URL) -> SunriseNotice:
    return parse_notice_text(_fetch_limited_text(url, MAX_NOTICE_BYTES))


def calculate_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _is_transient_file_lock(exc: BaseException) -> bool:
    if not isinstance(exc, OSError):
        return False
    return (
        getattr(exc, "winerror", None) in {5, 32, 33}
        or getattr(exc, "errno", None) in {13, 16, 26}
    )


def _retry_transient_file_op(operation, timeout_seconds: float = 45.0):
    deadline = time.monotonic() + max(0.0, float(timeout_seconds))
    delay = 0.20
    while True:
        try:
            return operation()
        except BaseException as exc:
            if not _is_transient_file_lock(exc) or time.monotonic() >= deadline:
                raise
            time.sleep(delay)
            delay = min(2.0, delay * 1.6)


def _best_effort_unlink(path: Path, timeout_seconds: float = 20.0) -> bool:
    def _remove() -> bool:
        try:
            path.unlink()
        except FileNotFoundError:
            return True
        return not path.exists()

    try:
        return bool(_retry_transient_file_op(_remove, timeout_seconds))
    except OSError:
        return not path.exists()


def download_update(manifest: UpdateManifest, destination: Path, progress=None) -> Path:
    if destination.name not in {OFFICIAL_EXE_NAME, OFFICIAL_RELEASE_EXE_NAME}:
        raise SunriseUpdateError("업데이트 저장 파일명이 공식 Sunrise EIASS 실행파일명이 아닙니다.")
    safe_url = _ensure_allowed_https(manifest.download_url)
    destination.parent.mkdir(parents=True, exist_ok=True)
    token = uuid.uuid4().hex[:12]
    partial = destination.with_name(f"{destination.name}.{token}.part")
    total = 0
    primary_error: BaseException | None = None
    try:
        with requests.get(safe_url, timeout=(8, 60), stream=True, allow_redirects=True) as response:
            response.raise_for_status()
            _ensure_allowed_https(response.url)
            expected_header = _response_content_length(response)
            if expected_header > MAX_UPDATE_BYTES:
                raise SunriseUpdateError("업데이트 파일이 최대 허용 크기를 초과했습니다.")
            if (
                expected_header
                and manifest.file_size_bytes
                and expected_header != manifest.file_size_bytes
            ):
                raise SunriseUpdateError("업데이트 서버 응답 크기가 latest.json과 일치하지 않습니다.")
            with partial.open("xb") as output:
                for chunk in response.iter_content(1024 * 1024):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > MAX_UPDATE_BYTES:
                        raise SunriseUpdateError("업데이트 파일이 최대 허용 크기를 초과했습니다.")
                    output.write(chunk)
                    if progress:
                        progress(total, manifest.file_size_bytes or expected_header)
                output.flush()
                os.fsync(output.fileno())
        if manifest.file_size_bytes and total != manifest.file_size_bytes:
            raise SunriseUpdateError("다운로드 파일 크기가 latest.json과 일치하지 않습니다.")
        with partial.open("rb") as stream:
            if stream.read(2) != b"MZ":
                raise SunriseUpdateError("다운로드 파일이 Windows 실행파일이 아닙니다.")
        actual = calculate_sha256(partial)
        if actual.lower() != manifest.sha256.lower():
            raise SunriseUpdateError("다운로드 파일 SHA-256이 latest.json과 일치하지 않습니다.")

        # The transaction directory gives destination a unique path, while the
        # bounded retry handles short Defender/endpoint-security locks.
        _retry_transient_file_op(
            lambda: os.replace(partial, destination),
            timeout_seconds=45.0,
        )
        return destination
    except BaseException as exc:
        primary_error = exc
        raise
    finally:
        if partial.exists():
            cleaned = _best_effort_unlink(partial, timeout_seconds=30.0)
            if not cleaned and primary_error is None:
                raise SunriseUpdateError(
                    f"업데이트 임시파일을 정리하지 못했습니다: {partial}"
                )
