"""A visible focus ring, but only for the keyboard.

The stylesheet has ``outline: none`` everywhere (Qt's dotted focus rectangle looks broken on rounded controls), so
someone who works with Tab/Shift+Tab couldn't see where they are. This filter marks a widget that got the focus
from the keyboard with the property ``kbfocus``; the stylesheet draws a ring for it (theme.build_stylesheet). A
click gives no ring: a button that stays outlined after every click looks stuck.
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QWidget

KEYBOARD_REASONS = (Qt.TabFocusReason, Qt.BacktabFocusReason, Qt.ShortcutFocusReason)


def _mark(w: QWidget, on: bool) -> None:
    if bool(w.property("kbfocus")) == on:
        return
    w.setProperty("kbfocus", on)
    st = w.style()
    st.unpolish(w)
    st.polish(w)
    w.update()


class KeyboardFocus(QObject):
    def eventFilter(self, obj, ev):  # noqa: N802
        t = ev.type()
        if t in (QEvent.FocusIn, QEvent.FocusOut) and isinstance(obj, QWidget):
            _mark(obj, t == QEvent.FocusIn and ev.reason() in KEYBOARD_REASONS)
        return False


_filter: KeyboardFocus | None = None


def install(app) -> None:
    global _filter
    if _filter is None:
        _filter = KeyboardFocus(app)
        app.installEventFilter(_filter)
