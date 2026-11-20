# -*- coding: utf-8 -*-
"""Sunrise EIASS 실행 진입점.

PyInstaller windowed 빌드에서 import/DLL 오류가 발생해도 원인을 확인할 수 있도록
패키지 import 이전에 표준 라이브러리만 사용하는 부트스트랩 로그를 남긴다.
"""
from __future__ import annotations

import os
import sys
import traceback
from datetime import datetime
from pathlib import Path


def _bootstrap_log_path() -> Path:
    local = os.environ.get("LOCALAPPDATA", "").strip()
    base = (Path(local) if local else (Path.home() / ("AppData/Local" if os.name == "nt" else ".local/share"))) / "Sunrise Group" / "Sunrise EIASS"
    try:
        base.mkdir(parents=True, exist_ok=True)
        return base / "sunrise_eiass_bootstrap_error.log"
    except Exception:
        return Path(os.environ.get("TEMP", ".")) / "sunrise_eiass_bootstrap_error.log"


def _write_bootstrap_error(exc: BaseException) -> None:
    try:
        path = _bootstrap_log_path()
        with path.open("w", encoding="utf-8") as f:
            f.write("Sunrise EIASS bootstrap failure\n")
            f.write("=" * 72 + "\n")
            f.write(f"time: {datetime.now().isoformat(timespec='seconds')}\n")
            f.write(f"python: {sys.version}\n")
            f.write(f"executable: {sys.executable}\n")
            f.write(f"frozen: {bool(getattr(sys, 'frozen', False))}\n")
            f.write(f"cwd: {Path.cwd()}\n")
            f.write("\n")
            traceback.print_exception(type(exc), exc, exc.__traceback__, file=f)
    except Exception:
        pass


_PENDING_UPDATE_CLEANUP: tuple[str, str, str] | None = None


def _handle_update_modes() -> int | None:
    global _PENDING_UPDATE_CLEANUP
    args = sys.argv[1:]
    if "--sunrise-update-helper" in args:
        import argparse
        parser = argparse.ArgumentParser(add_help=False)
        parser.add_argument("--sunrise-update-helper", action="store_true")
        parser.add_argument("--target", required=True)
        parser.add_argument("--pid", required=True, type=int)
        parser.add_argument("--sha256", required=True)
        parsed, _ = parser.parse_known_args(args)
        from eiass_report_reviewer.update_helper import run_update_helper
        return int(run_update_helper(parsed.target, parsed.pid, parsed.sha256))
    if "--sunrise-update-cleanup" in args:
        index = args.index("--sunrise-update-cleanup")
        staging_path = args[index + 1] if index + 1 < len(args) else ""
        backup_path = ""
        incoming_path = ""
        if "--sunrise-update-backup" in args:
            backup_index = args.index("--sunrise-update-backup")
            if backup_index + 1 < len(args):
                backup_path = args[backup_index + 1]
        if "--sunrise-update-incoming" in args:
            incoming_index = args.index("--sunrise-update-incoming")
            if incoming_index + 1 < len(args):
                incoming_path = args[incoming_index + 1]
        _PENDING_UPDATE_CLEANUP = (staging_path, backup_path, incoming_path)
        return None
    return None


def _run() -> int:
    try:
        helper_result = _handle_update_modes()
        if helper_result is not None:
            return helper_result
        from eiass_report_reviewer.app import main
        if _PENDING_UPDATE_CLEANUP is not None:
            from eiass_report_reviewer.update_helper import schedule_update_cleanup
            schedule_update_cleanup(*_PENDING_UPDATE_CLEANUP)
    except BaseException as exc:
        _write_bootstrap_error(exc)
        return 2

    try:
        return int(main())
    except BaseException as exc:
        _write_bootstrap_error(exc)
        return 3


if __name__ == "__main__":
    sys.exit(_run())
