# -*- coding: utf-8 -*-
from __future__ import annotations

import sys
from pathlib import Path

ASSET_ICON_PNG = "assets/Sunrise_EIASS_Official.png"
ASSET_ICON_ICO = "assets/Sunrise_EIASS_Official.ico"


def runtime_root() -> Path:
    """Return source root or PyInstaller onefile extraction root."""
    frozen_root = getattr(sys, "_MEIPASS", "")
    if frozen_root:
        return Path(str(frozen_root))
    return Path(__file__).resolve().parents[1]


def resource_path(relative_path: str) -> Path:
    return runtime_root() / relative_path


def official_icon_path() -> Path:
    return resource_path(ASSET_ICON_PNG)


def official_icon():
    """Create the Qt application icon lazily so non-GUI validation stays light."""
    from PyQt5.QtGui import QIcon

    path = official_icon_path()
    return QIcon(str(path)) if path.is_file() else QIcon()
