# -*- coding: utf-8 -*-
"""Persist Qt settings under the Sunrise Group roaming-data hierarchy.

Windows v4.6.1 used QSettings(NativeFormat) in HKCU. Its values are copied
into the new INI file on first use without clearing the old registry keys.
The INI file becomes authoritative afterwards, including during updates.
"""
from __future__ import annotations

from pathlib import Path

from ..constants import APP_NAME, APP_PUBLISHER
from ..storage_paths import SETTINGS_FILE


def open_desktop_settings(*, file_path: Path | None = None, qsettings_class=None):
    if qsettings_class is None:
        from PyQt5.QtCore import QSettings
        qsettings_class = QSettings
    destination = Path(file_path) if file_path is not None else SETTINGS_FILE
    destination.parent.mkdir(parents=True, exist_ok=True)
    new = qsettings_class(str(destination), qsettings_class.IniFormat)
    # Existing INI data ALWAYS takes precedence over legacy registry settings.
    # Import exactly once when the file does not exist and the new store is empty.
    if not destination.exists() and not new.allKeys():
        previous = qsettings_class(APP_PUBLISHER, APP_NAME)
        keys = previous.allKeys()
        if keys:
            for key in keys:
                new.setValue(key, previous.value(key))
            new.sync()
            if new.status() != qsettings_class.NoError and file_path is not None:
                raise OSError("Sunrise EIASS 설정을 그룹 AppData로 이전하지 못했습니다.")
    if new.status() != qsettings_class.NoError and file_path is None:
        import tempfile
        fallback = Path(tempfile.gettempdir()) / "SunriseEIASS" / destination.name
        fallback.parent.mkdir(parents=True, exist_ok=True)
        new = qsettings_class(str(fallback), qsettings_class.IniFormat)
    return new
