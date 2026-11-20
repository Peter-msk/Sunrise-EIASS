# -*- coding: utf-8 -*-
"""Windows user-data locations for every EIASS deployment profile.

The EXE location is independent from writable AppData. Do not relocate the
running executable or change its update transaction paths on application start.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Mapping

GROUP_FOLDER = "Sunrise Group"
PRODUCT_FOLDER = "Sunrise EIASS"


def _base(variable: str, *, environ: Mapping[str, str], home: Path) -> Path:
    value = str(environ.get(variable, "")).strip()
    if value:
        return Path(value)
    if variable == "LOCALAPPDATA":
        return home / ("AppData/Local" if os.name == "nt" else ".local/share")
    if variable == "APPDATA":
        return home / ("AppData/Roaming" if os.name == "nt" else ".config")
    raise ValueError(f"Unsupported environment directory: {variable}")


def user_data_root(variable: str, *, environ: Mapping[str, str] | None = None, home: Path | None = None) -> Path:
    """No writing or environment mutation occurs during path calculation."""
    env = os.environ if environ is None else environ
    user_home = Path.home() if home is None else Path(home)
    return _base(variable, environ=env, home=user_home) / GROUP_FOLDER / PRODUCT_FOLDER


LOCAL_DATA_ROOT = user_data_root("LOCALAPPDATA")
ROAMING_DATA_ROOT = user_data_root("APPDATA")
SETTINGS_FILE = ROAMING_DATA_ROOT / "config" / "settings.ini"
