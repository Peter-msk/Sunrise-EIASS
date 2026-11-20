# -*- coding: utf-8 -*-
from __future__ import annotations

from pathlib import Path

from .base import QThread
try:
    from PyQt5.QtCore import pyqtSignal
except ImportError:
    class _StubBoundSignal:
        def __init__(self):
            self._slots = []
        def connect(self, slot):
            self._slots.append(slot)
        def emit(self, *args):
            for slot in list(self._slots):
                slot(*args)
    class pyqtSignal:
        def __init__(self, *args, **kwargs):
            self._name = ""
        def __set_name__(self, owner, name):
            self._name = f"_sig_{name}"
        def __get__(self, instance, owner=None):
            if instance is None:
                return self
            sig = getattr(instance, self._name, None)
            if sig is None:
                sig = _StubBoundSignal()
                setattr(instance, self._name, sig)
            return sig

from ..constants import APP_VERSION
from ..services.sunrise_control import fallback_policy, make_decision, resolve_control
from ..services.sunrise_update import (
    SunriseUpdateError,
    UpdateManifest,
    download_update,
    fetch_manifest,
    fetch_notice,
)


class SunriseControlWorker(QThread):
    finished_ok = pyqtSignal(object)

    def run(self) -> None:
        # resolve_control is fail-open by contract: remote -> valid cache -> fallback.
        # Keep an unexpected local parsing/cache error fail-open as well; this
        # worker must never strand application startup without a decision.
        try:
            decision = resolve_control()
        except Exception:
            decision = make_decision(fallback_policy(), APP_VERSION, "fallback")
        self.finished_ok.emit(decision)


class SunriseMetadataWorker(QThread):
    finished_ok = pyqtSignal(object, object)
    failed = pyqtSignal(str)

    def run(self) -> None:
        manifest = None
        notice = None
        errors: list[str] = []
        try:
            manifest = fetch_manifest()
        except Exception as exc:
            errors.append(str(exc))
        try:
            notice = fetch_notice(manifest.notice_url if manifest and manifest.notice_url else None) if manifest and manifest.notice_url else fetch_notice()
        except Exception as exc:
            errors.append(str(exc))
        if manifest is None and notice is None:
            self.failed.emit(" / ".join(errors) or "공지·업데이트 정보를 확인하지 못했습니다.")
            return
        self.finished_ok.emit(manifest, notice)


class SunriseUpdateDownloadWorker(QThread):
    progress = pyqtSignal(int, int)
    finished_ok = pyqtSignal(str)
    failed = pyqtSignal(str)

    def __init__(self, manifest: UpdateManifest, destination: Path):
        super().__init__()
        self.manifest = manifest
        self.destination = destination

    def run(self) -> None:
        try:
            path = download_update(
                self.manifest,
                self.destination,
                progress=lambda done, total: self.progress.emit(int(done), int(total)),
            )
            self.finished_ok.emit(str(path))
        except SunriseUpdateError as exc:
            self.failed.emit(str(exc))
        except Exception as exc:
            self.failed.emit(f"업데이트 다운로드 실패: {exc}")
