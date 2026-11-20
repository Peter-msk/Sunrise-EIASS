# -*- coding: utf-8 -*-
from __future__ import annotations

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QStyledItemDelegate


class CenteredCheckBoxDelegate(QStyledItemDelegate):
    """Paint and toggle an item-view checkbox in the exact cell center."""

    @staticmethod
    def _indicator_rect(option):
        from PyQt5.QtWidgets import QApplication, QStyle, QStyleOptionButton
        style = option.widget.style() if option.widget is not None else QApplication.style()
        indicator = style.subElementRect(QStyle.SE_CheckBoxIndicator, QStyleOptionButton(), option.widget)
        x = option.rect.x() + (option.rect.width() - indicator.width()) // 2
        y = option.rect.y() + (option.rect.height() - indicator.height()) // 2
        return option.rect.__class__(x, y, indicator.width(), indicator.height())

    def paint(self, painter, option, index) -> None:
        from PyQt5.QtWidgets import QApplication, QStyle, QStyleOptionButton, QStyleOptionViewItem
        # QStyledItemDelegate.paint() calls initStyleOption() again and can
        # restore the native left-side indicator. Draw the item control
        # directly after removing HasCheckIndicator, then paint one centered
        # checkbox. This prevents the duplicate-checkbox rendering seen on
        # Windows styles and high-DPI scaling.
        view_option = QStyleOptionViewItem(option)
        self.initStyleOption(view_option, index)
        view_option.features &= ~QStyleOptionViewItem.HasCheckIndicator
        style = option.widget.style() if option.widget is not None else QApplication.style()
        style.drawControl(QStyle.CE_ItemViewItem, view_option, painter, option.widget)

        state = index.data(Qt.CheckStateRole)
        if state is None:
            return
        box = QStyleOptionButton()
        box.rect = self._indicator_rect(option)
        box.state = QStyle.State_Enabled
        if option.state & QStyle.State_MouseOver:
            box.state |= QStyle.State_MouseOver
        box.state |= QStyle.State_On if state == Qt.Checked else QStyle.State_Off
        style.drawControl(QStyle.CE_CheckBox, box, painter, option.widget)

    def editorEvent(self, event, model, option, index) -> bool:
        from PyQt5.QtCore import QEvent
        if not (index.flags() & Qt.ItemIsUserCheckable) or not (index.flags() & Qt.ItemIsEnabled):
            return False
        if event.type() == QEvent.MouseButtonRelease:
            if not self._indicator_rect(option).contains(event.pos()):
                return False
        elif event.type() == QEvent.KeyPress:
            if event.key() not in (Qt.Key_Space, Qt.Key_Select):
                return False
        else:
            return False
        current = index.data(Qt.CheckStateRole)
        next_state = Qt.Unchecked if current == Qt.Checked else Qt.Checked
        return model.setData(index, next_state, Qt.CheckStateRole)


class TableActionDelegate(QStyledItemDelegate):
    """Render table-cell actions as compact, native-looking buttons.

    The controller still owns the click routing through the table cell.  This
    delegate only makes the existing PDF preview and single-download actions
    visually discoverable without creating per-row QWidget instances.
    """

    HORIZONTAL_INSET = 4
    VERTICAL_INSET = 4

    def paint(self, painter, option, index) -> None:
        from PyQt5.QtWidgets import QApplication, QStyle, QStyleOptionButton, QStyleOptionViewItem

        item_option = QStyleOptionViewItem(option)
        self.initStyleOption(item_option, index)
        text = item_option.text
        item_option.text = ""
        style = option.widget.style() if option.widget is not None else QApplication.style()
        style.drawControl(QStyle.CE_ItemViewItem, item_option, painter, option.widget)

        button = QStyleOptionButton()
        button.rect = option.rect.adjusted(
            self.HORIZONTAL_INSET,
            self.VERTICAL_INSET,
            -self.HORIZONTAL_INSET,
            -self.VERTICAL_INSET,
        )
        button.text = text
        enabled = bool(index.flags() & Qt.ItemIsEnabled)
        button.state = QStyle.State_Enabled if enabled else QStyle.State_None
        if enabled and option.state & QStyle.State_MouseOver:
            button.state |= QStyle.State_MouseOver
        if enabled and option.state & QStyle.State_Sunken:
            button.state |= QStyle.State_Sunken
        style.drawControl(QStyle.CE_PushButton, button, painter, option.widget)
