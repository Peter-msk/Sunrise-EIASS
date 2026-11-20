# -*- coding: utf-8 -*-
from __future__ import annotations

from typing import List, Tuple

from PyQt5.QtWidgets import QComboBox

def combo_add_options(combo: QComboBox, options: List[Tuple[str, str]]) -> None:
    combo.clear()
    for label, value in options:
        combo.addItem(label, value)

def combo_set_data(combo: QComboBox, value: str) -> None:
    for idx in range(combo.count()):
        if combo.itemData(idx) == value:
            combo.setCurrentIndex(idx)
            return
    combo.setCurrentIndex(0)
