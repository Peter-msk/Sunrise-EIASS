# -*- coding: utf-8 -*-
from __future__ import annotations

import logging
import sys
import traceback

from .constants import APP_DATA_DIR, CRASH_FILE, LOG_FILE

APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
logging.basicConfig(
    filename=str(LOG_FILE), level=logging.INFO, encoding="utf-8",
    format="%(asctime)s [%(levelname)s] %(name)s - %(message)s",
)
LOGGER = logging.getLogger("EIASS")

def write_crash_log(exc_type, exc_value, exc_tb) -> None:
    try:
        APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
        with CRASH_FILE.open("w", encoding="utf-8") as f:
            f.write("Sunrise EIASS crash report\n")
            f.write("=" * 60 + "\n")
            traceback.print_exception(exc_type, exc_value, exc_tb, file=f)
        LOGGER.exception("Unhandled exception", exc_info=(exc_type, exc_value, exc_tb))
    except Exception:
        pass

def _global_excepthook(exc_type, exc_value, exc_tb) -> None:
    write_crash_log(exc_type, exc_value, exc_tb)
    try:
        sys.__excepthook__(exc_type, exc_value, exc_tb)
    except Exception:
        pass

sys.excepthook = _global_excepthook
