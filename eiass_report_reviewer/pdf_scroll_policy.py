# -*- coding: utf-8 -*-
from __future__ import annotations


def classify_pdf_wheel_action(
    delta: int,
    *,
    ctrl_pressed: bool,
    shift_pressed: bool,
    minimum: int,
    maximum: int,
    value: int,
    epsilon: int = 4,
) -> str:
    """Return zoom, native, scroll, or page without importing Qt.

    The pure policy is shared by the Qt widget and regression tests. An enlarged
    page scrolls internally until its vertical scrollbar reaches an edge. Page
    fit has no inner range and therefore moves directly between pages.
    """
    if ctrl_pressed:
        return "zoom"
    if shift_pressed:
        return "native"
    scroll_range = int(maximum) - int(minimum)
    can_scroll_inside_page = scroll_range > int(epsilon)
    at_top = int(value) <= int(minimum) + int(epsilon)
    at_bottom = int(value) >= int(maximum) - int(epsilon)
    crossing_page_boundary = (int(delta) > 0 and at_top) or (
        int(delta) < 0 and at_bottom
    )
    return "scroll" if can_scroll_inside_page and not crossing_page_boundary else "page"
