# -*- coding: utf-8 -*-
from __future__ import annotations

try:
    from PyQt5.QtCore import QObject
except ImportError:  # pragma: no cover - lightweight contract stubs
    class QObject:
        def __init__(self, parent=None):
            self._parent = parent

from .context import ControllerContext


class WindowController(QObject):
    """명시적으로 주입된 ControllerContext만 사용하는 컨트롤러 기반 클래스."""

    def __init__(self, context: ControllerContext):
        try:
            super().__init__(getattr(context, "window", None))
        except TypeError:
            super().__init__(None)
        self.ctx = context
