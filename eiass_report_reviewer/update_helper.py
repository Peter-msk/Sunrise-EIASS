# -*- coding: utf-8 -*-
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable, TypeVar

_T = TypeVar("_T")
_RETRYABLE_WINERRORS = {5, 32, 33}
_RETRYABLE_ERRNOS = {13, 16, 26}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        SYNCHRONIZE = 0x00100000
        handle = ctypes.windll.kernel32.OpenProcess(SYNCHRONIZE, False, pid)
        if not handle:
            return False
        WAIT_TIMEOUT = 0x00000102
        result = ctypes.windll.kernel32.WaitForSingleObject(handle, 0)
        ctypes.windll.kernel32.CloseHandle(handle)
        return result == WAIT_TIMEOUT
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _process_image_path(pid: int) -> Path | None:
    if pid <= 0 or os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return None
        try:
            capacity = wintypes.DWORD(32768)
            buffer = ctypes.create_unicode_buffer(capacity.value)
            ok = ctypes.windll.kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(capacity))
            return Path(buffer.value).resolve() if ok else None
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    except Exception:
        return None


def _terminate_verified_stuck_parent(pid: int, target: Path) -> bool:
    """Compatibility fallback for the already-released v4.6.0 startup-gate defect.

    Normal/current versions exit on their own and never use this branch.  A
    process is terminated only when Windows confirms its executable image is
    exactly the update target, preventing an unrelated/recycled PID kill.
    """
    if os.name != "nt" or not _pid_alive(pid):
        return False
    image = _process_image_path(pid)
    if image is None:
        return False
    try:
        if os.path.normcase(str(image.resolve())) != os.path.normcase(str(target.resolve())):
            return False
        import ctypes
        PROCESS_TERMINATE = 0x0001
        SYNCHRONIZE = 0x00100000
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_TERMINATE | SYNCHRONIZE, False, int(pid))
        if not handle:
            return False
        try:
            if not ctypes.windll.kernel32.TerminateProcess(handle, 0):
                return False
            WAIT_OBJECT_0 = 0x00000000
            return ctypes.windll.kernel32.WaitForSingleObject(handle, 5000) == WAIT_OBJECT_0
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    except Exception:
        return False


def _is_retryable_file_error(exc: BaseException) -> bool:
    if not isinstance(exc, OSError):
        return False
    winerror = getattr(exc, "winerror", None)
    errno_value = getattr(exc, "errno", None)
    return winerror in _RETRYABLE_WINERRORS or errno_value in _RETRYABLE_ERRNOS


def _retry_file_operation(
    operation: Callable[[], _T],
    *,
    timeout_seconds: float = 45.0,
    initial_delay: float = 0.20,
    maximum_delay: float = 2.0,
) -> _T:
    """Retry only transient Windows file-lock/access failures.

    Newly downloaded PE files are often scanned briefly by Defender or another
    endpoint security product.  A single rename/delete attempt is therefore not
    a reliable update transaction boundary on Windows.
    """
    deadline = time.monotonic() + max(0.0, float(timeout_seconds))
    delay = max(0.05, float(initial_delay))
    while True:
        try:
            return operation()
        except BaseException as exc:
            if not _is_retryable_file_error(exc) or time.monotonic() >= deadline:
                raise
            time.sleep(delay)
            delay = min(maximum_delay, delay * 1.6)


def _robust_unlink(path: Path, *, timeout_seconds: float = 30.0) -> bool:
    if not path:
        return True

    def _remove() -> bool:
        try:
            path.unlink()
        except FileNotFoundError:
            return True
        return not path.exists()

    try:
        return bool(
            _retry_file_operation(
                _remove,
                timeout_seconds=timeout_seconds,
            )
        )
    except OSError:
        return not path.exists()


def _robust_replace(source: Path, destination: Path, *, timeout_seconds: float = 60.0) -> None:
    _retry_file_operation(
        lambda: os.replace(source, destination),
        timeout_seconds=timeout_seconds,
    )


def _copy_verified(
    source: Path,
    destination: Path,
    expected_sha256: str,
    *,
    timeout_seconds: float = 60.0,
) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    _robust_unlink(destination, timeout_seconds=20.0)

    def _copy() -> None:
        shutil.copy2(source, destination)

    _retry_file_operation(_copy, timeout_seconds=timeout_seconds)
    actual = _sha256(destination).lower()
    if actual != expected_sha256.lower():
        _robust_unlink(destination, timeout_seconds=20.0)
        raise RuntimeError("staged hash mismatch")


def _transaction_report_path(source: Path) -> Path:
    return source.parent / "last_update_transaction.json"


def _write_transaction_report(path: Path, report: dict[str, object]) -> None:
    try:
        report["updated_at"] = datetime.now().isoformat(timespec="seconds")
        path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception:
        pass


def _cmd_escape_path(path: Path) -> str:
    # Percent signs are variable expansion characters in cmd files.
    return str(path).replace("%", "%%")


def _schedule_windows_cleanup_fallback(paths: Iterable[Path], source: Path) -> str:
    """Start a detached local CMD cleanup loop.

    The running helper cannot delete its own onefile EXE.  The generated local
    fixed-template CMD waits/retries after the helper exits and removes only the
    explicitly supplied update artifacts.  No network access or elevation is used.
    """
    if os.name != "nt":
        return ""
    unique_paths: list[Path] = []
    seen: set[str] = set()
    for raw in paths:
        candidate = Path(raw)
        key = os.path.normcase(str(candidate.resolve(strict=False)))
        if not str(candidate).strip() or key in seen:
            continue
        seen.add(key)
        unique_paths.append(candidate)
    if not unique_paths:
        return ""

    script = source.parent / f"sunrise_update_cleanup_{os.getpid()}_{int(time.time())}.cmd"
    lines = [
        "@echo off",
        "@chcp 65001 >nul",
        "setlocal EnableExtensions DisableDelayedExpansion",
        "for /L %%I in (1,1,90) do (",
    ]
    for path in unique_paths:
        escaped = _cmd_escape_path(path)
        lines.append(f'  del /F /Q "{escaped}" >nul 2>&1')
    lines.append('  set "SUNRISE_PENDING="')
    for path in unique_paths:
        escaped = _cmd_escape_path(path)
        lines.append(f'  if exist "{escaped}" set "SUNRISE_PENDING=1"')
    lines.extend(
        [
            "  if not defined SUNRISE_PENDING goto :done",
            "  >nul 2>&1 ping 127.0.0.1 -n 2",
            ")",
            ":done",
            'del /F /Q "%~f0" >nul 2>&1',
            "endlocal",
        ]
    )
    try:
        script.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
        creationflags = int(getattr(subprocess, "CREATE_NO_WINDOW", 0)) | int(
            getattr(subprocess, "DETACHED_PROCESS", 0)
        )
        subprocess.Popen(
            ["cmd.exe", "/d", "/q", "/c", str(script)],
            cwd=str(source.parent),
            close_fds=True,
            creationflags=creationflags,
        )
        return str(script)
    except Exception:
        return ""


def _restore_backup(target: Path, backup: Path, failed_new: Path) -> bool:
    try:
        if target.exists():
            _robust_unlink(failed_new, timeout_seconds=10.0)
            _robust_replace(target, failed_new, timeout_seconds=30.0)
        if backup.exists():
            _robust_replace(backup, target, timeout_seconds=60.0)
        _robust_unlink(failed_new, timeout_seconds=30.0)
        return target.exists()
    except Exception:
        return False


def run_update_helper(target: str, pid: int, expected_sha256: str) -> int:
    """Replace a running onefile executable with bounded lock retries and rollback.

    Compatibility note: older Sunrise EIASS versions launch the downloaded new
    EXE itself with ``--sunrise-update-helper``.  This implementation therefore
    remains self-contained while making the swap resilient to temporary Defender/
    antivirus locks.
    """
    source = Path(sys.executable).resolve()
    target_path = Path(target).resolve()
    expected = expected_sha256.strip().lower()
    report_path = _transaction_report_path(source)
    backup = target_path.with_name(target_path.stem + ".sunrise_backup" + target_path.suffix)
    incoming = target_path.with_name(target_path.stem + ".sunrise_new" + target_path.suffix)
    failed_new = target_path.with_name(target_path.stem + ".sunrise_failed" + target_path.suffix)
    report: dict[str, object] = {
        "schema_version": "1.0",
        "target": str(target_path),
        "source": str(source),
        "backup": str(backup),
        "incoming": str(incoming),
        "expected_sha256": expected,
        "old_pid": int(pid),
        "replacement_completed": False,
        "relaunch_requested": False,
        "rollback_performed": False,
        "cleanup_scheduled": False,
        "result_code": None,
    }
    _write_transaction_report(report_path, report)

    if not source.is_file() or not target_path.is_file() or len(expected) != 64:
        report.update(result_code=31, failure="invalid helper arguments")
        _write_transaction_report(report_path, report)
        return 31
    source_sha256 = _sha256(source).lower()
    report["source_sha256"] = source_sha256
    if source_sha256 != expected:
        report.update(result_code=32, failure="helper source hash mismatch")
        _write_transaction_report(report_path, report)
        return 32

    # Prepare the verified sibling candidate before touching the installed EXE.
    try:
        _copy_verified(source, incoming, expected, timeout_seconds=60.0)
        report["incoming_sha256"] = _sha256(incoming).lower()
        _write_transaction_report(report_path, report)
    except Exception as exc:
        report.update(result_code=34, failure=f"incoming preparation failed: {exc}")
        _write_transaction_report(report_path, report)
        _schedule_windows_cleanup_fallback((incoming, source), source)
        return 34

    # Preserve the original updater contract: normally just wait for the old
    # process to exit.  Only the already-released v4.6.0 startup-gate defect
    # needs a compatibility fallback because that process can remain alive after
    # its hidden MainWindow is closed.
    deadline = time.monotonic() + 5.0
    while _pid_alive(pid) and time.monotonic() < deadline:
        time.sleep(0.25)
    legacy_parent_terminated = False
    if _pid_alive(pid):
        legacy_parent_terminated = _terminate_verified_stuck_parent(pid, target_path)
        if legacy_parent_terminated:
            report["legacy_stuck_parent_terminated"] = True
            _write_transaction_report(report_path, report)
            deadline = time.monotonic() + 5.0
            while _pid_alive(pid) and time.monotonic() < deadline:
                time.sleep(0.10)
    if _pid_alive(pid):
        report.update(result_code=33, failure="old process did not exit; verified legacy fallback unavailable or failed")
        _write_transaction_report(report_path, report)
        _schedule_windows_cleanup_fallback((incoming, source), source)
        return 33

    try:
        # A stale backup must not block the next transaction indefinitely.
        if backup.exists() and not _robust_unlink(backup, timeout_seconds=45.0):
            raise PermissionError(f"stale backup remains locked: {backup}")
        _robust_unlink(failed_new, timeout_seconds=20.0)

        old_sha256 = _sha256(target_path).lower()
        report["target_before_sha256"] = old_sha256
        _robust_replace(target_path, backup, timeout_seconds=60.0)
        report["backup_created"] = backup.exists()
        _write_transaction_report(report_path, report)

        try:
            _robust_replace(incoming, target_path, timeout_seconds=60.0)
            installed_sha256 = _sha256(target_path).lower()
            report["target_after_sha256"] = installed_sha256
            if installed_sha256 != expected:
                raise RuntimeError("installed target hash mismatch")
        except Exception:
            report["rollback_performed"] = _restore_backup(target_path, backup, failed_new)
            raise

        report["replacement_completed"] = True
        _write_transaction_report(report_path, report)

        try:
            subprocess.Popen(
                [
                    str(target_path),
                    "--sunrise-update-cleanup",
                    str(source),
                    "--sunrise-update-backup",
                    str(backup),
                    "--sunrise-update-incoming",
                    str(incoming),
                ],
                cwd=str(target_path.parent),
                close_fds=True,
            )
        except Exception as exc:
            report["rollback_performed"] = _restore_backup(target_path, backup, failed_new)
            if report["rollback_performed"]:
                report["replacement_completed"] = False
            report.update(result_code=35, failure=f"relaunch failed: {exc}")
            _write_transaction_report(report_path, report)
            _schedule_windows_cleanup_fallback((incoming, source, failed_new), source)
            return 35

        report["relaunch_requested"] = True
        cleanup_script = _schedule_windows_cleanup_fallback(
            (
                backup,
                incoming,
                failed_new,
                source,
            ),
            source,
        )
        report["cleanup_scheduled"] = bool(cleanup_script)
        if cleanup_script:
            report["cleanup_script"] = cleanup_script
        report["result_code"] = 0
        _write_transaction_report(report_path, report)
        return 0
    except Exception as exc:
        if backup.exists() and not target_path.exists():
            report["rollback_performed"] = _restore_backup(target_path, backup, failed_new)
            if report["rollback_performed"]:
                report["replacement_completed"] = False
        report.update(result_code=34, failure=f"replacement failed: {exc}")
        _write_transaction_report(report_path, report)
        _schedule_windows_cleanup_fallback((incoming, source, failed_new), source)
        return 34


def _cleanup_candidate(path: str, *, timeout_seconds: float = 90.0) -> bool:
    if not str(path or "").strip():
        return True
    return _robust_unlink(Path(path), timeout_seconds=timeout_seconds)


def _record_cleanup_results(staging_path: str, results: dict[str, bool]) -> None:
    if not str(staging_path or "").strip():
        return
    report_path = Path(staging_path).parent / "last_update_transaction.json"
    try:
        report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.is_file() else {}
        if not isinstance(report, dict):
            report = {}
        report["cleanup_results"] = results
        report["cleanup_completed"] = all(results.values())
        report["cleanup_checked_at"] = datetime.now().isoformat(timespec="seconds")
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception:
        pass


def cleanup_update_artifacts(
    staging_path: str,
    backup_path: str = "",
    incoming_path: str = "",
) -> None:
    """Remove named update artifacts and record the final cleanup result."""
    results = {
        "backup_deleted": _cleanup_candidate(backup_path, timeout_seconds=90.0),
        "incoming_deleted": _cleanup_candidate(incoming_path, timeout_seconds=90.0),
        "staging_deleted": _cleanup_candidate(staging_path, timeout_seconds=90.0),
    }
    _record_cleanup_results(staging_path, results)


def cleanup_update_staging(path: str) -> None:
    """Backward-compatible cleanup entry point for older update commands."""
    cleanup_update_artifacts(path)


def schedule_update_cleanup(
    staging_path: str,
    backup_path: str = "",
    incoming_path: str = "",
    delay_seconds: float = 4.0,
) -> None:
    """Run post-relaunch cleanup without blocking the Qt startup path."""

    def _worker() -> None:
        time.sleep(max(0.0, float(delay_seconds)))
        cleanup_update_artifacts(staging_path, backup_path, incoming_path)

    threading.Thread(
        target=_worker,
        name="SunriseUpdateCleanup",
        daemon=True,
    ).start()
