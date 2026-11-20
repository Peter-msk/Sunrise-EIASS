# -*- coding: utf-8 -*-
from __future__ import annotations

import sys

from .constants import APP_ID, APP_NAME, APP_PUBLISHER, CRASH_FILE
from .logging_config import LOGGER, write_crash_log


def _configure_qt_desktop_rendering() -> None:
    """Configure Qt before QApplication exists, without altering UI-local geometry.

    Windows uses different font baselines and logical-pixel scaling at 100/125/
    150 percent.  Enable Qt's native high-DPI path before widgets are created;
    layout owners then retain their own size hints and do not need global
    compensating heights.  Every attribute is feature-detected for PyQt5/Qt
    point-release compatibility.
    """
    from PyQt5.QtCore import Qt
    from PyQt5.QtGui import QGuiApplication
    from PyQt5.QtWidgets import QApplication

    for attribute_name in ("AA_EnableHighDpiScaling", "AA_UseHighDpiPixmaps"):
        attribute = getattr(Qt, attribute_name, None)
        if attribute is not None:
            QApplication.setAttribute(attribute, True)

    policy_type = getattr(Qt, "HighDpiScaleFactorRoundingPolicy", None)
    set_policy = getattr(QGuiApplication, "setHighDpiScaleFactorRoundingPolicy", None)
    pass_through = getattr(policy_type, "PassThrough", None) if policy_type is not None else None
    if callable(set_policy) and pass_through is not None:
        set_policy(pass_through)


def _apply_windows_korean_font(app) -> None:
    """Prefer the Windows Korean UI font while keeping non-Windows fallback native."""
    if sys.platform != "win32":
        return
    from PyQt5.QtGui import QFont, QFontDatabase

    available = set(QFontDatabase().families())
    family = next(
        (candidate for candidate in ("맑은 고딕", "Malgun Gothic", "Segoe UI") if candidate in available),
        "",
    )
    if not family:
        return
    font = QFont(family)
    font.setPointSize(9)
    font.setStyleStrategy(QFont.PreferAntialias)
    if hasattr(font, "setHintingPreference"):
        font.setHintingPreference(QFont.PreferFullHinting)
    app.setFont(font)


def _set_windows_app_user_model_id() -> None:
    """Keep the official EXE/taskbar icon grouped under the Sunrise EIASS ID."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:
        LOGGER.debug("Windows AppUserModelID could not be applied", exc_info=True)


def main() -> int:
    app = None
    try:
        _set_windows_app_user_model_id()
        # Keep imports inside the guarded block so Qt DLL/plugin failures are logged.
        from PyQt5.QtCore import Qt, QCoreApplication
        # Qt WebEngine shares OpenGL contexts. This attribute must be set
        # BEFORE QApplication, even though WebEngine is lazy-loaded later.
        QCoreApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
        from PyQt5.QtWidgets import QApplication, QMessageBox
        from .main_window import EIASSPDFDownloader
        from .resources import official_icon

        _configure_qt_desktop_rendering()
        app = QApplication(sys.argv)
        _apply_windows_korean_font(app)
        app.setApplicationName(APP_NAME)
        app.setOrganizationName(APP_PUBLISHER)
        app.setApplicationDisplayName(APP_NAME)

        icon = official_icon()
        if not icon.isNull():
            app.setWindowIcon(icon)

        startup_selftest = "--startup-selftest" in sys.argv[1:]
        window = EIASSPDFDownloader()
        if startup_selftest:
            app.processEvents()
            LOGGER.info("Startup self-test passed: main window constructed without network startup checks")
            window.deleteLater()
            app.processEvents()
            return 0

        # Control is a policy gate only. Keep the main window constructed but
        # hidden until Control admits normal operation; do not create a second
        # top-level startup dialog that can keep the process alive during update.
        window.schedule_startup_checks()
        return int(app.exec_())

    except BaseException:
        exc_type, exc_value, exc_tb = sys.exc_info()
        if exc_type is not None:
            write_crash_log(exc_type, exc_value, exc_tb)
        LOGGER.exception("Application startup failure")

        if app is not None:
            try:
                from PyQt5.QtWidgets import QMessageBox
                QMessageBox.critical(
                    None,
                    "실행 오류",
                    "프로그램 실행 중 오류가 발생했습니다.\n\n"
                    f"오류: {exc_type.__name__ if exc_type else 'UnknownError'}: {exc_value}\n\n"
                    f"오류 기록:\n{CRASH_FILE}",
                )
            except Exception:
                pass
        return 1
