"""Short notifications in the window's corner (at most a few at a time)."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, QPropertyAnimation
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QFrame, QGraphicsOpacityEffect, QWidget

from ..core import theme as T
from .widgets import Banner, GlyphLabel, button, hbox, label, vbox


# ====================================================================== toasts
class Toast(QFrame):
    def __init__(self, parent: QWidget, title: str, text: str, level: str, action=None) -> None:
        """``action``: (label, callback) - a button on the toast, e.g. ("Undo", put_it_back)."""
        super().__init__(parent)
        c = QColor(Banner.COLORS.get(level, T.INFO))
        self.setStyleSheet(
            f"Toast {{ background: {T.SURFACE_2}; border: 1px solid {T.BORDER_STRONG}; border-left: 4px solid {c.name()};"
            f" border-radius: {T.RADIUS_CARD}px; }}")
        self.setFixedWidth(360)
        g = GlyphLabel({"success": "check", "error": "error", "warning": "warning"}.get(level, "info"), 16, c.name())
        g.setFixedSize(20, 20)
        t = label(title, "h3")
        m = label(text, "muted", wrap=True)
        text_w = 360 - 14 - 20 - 12 - 16 - 4
        t.setFixedWidth(text_w)
        m.setFixedWidth(text_w)
        t.setText(t.fontMetrics().elidedText(title, Qt.ElideRight, text_w))
        if not text:
            m.hide()  # hide() only: showing a widget before it has a parent opens it as a window of its own
        self.action_btn = None
        if action is not None:
            label_text, callback = action
            text_w -= 80
            t.setFixedWidth(text_w)
            m.setFixedWidth(text_w)
            t.setText(t.fontMetrics().elidedText(title, Qt.ElideRight, text_w))
            self.action_btn = button(label_text, kind="ghost")
            self.action_btn.clicked.connect(lambda: (self.dismiss(), callback()))
            lay = hbox(g, vbox(t, m, spacing=2), "stretch", self.action_btn, spacing=12, margins=(14, 12, 16, 12))
            lay.setAlignment(self.action_btn, Qt.AlignVCenter)
        else:
            lay = hbox(g, vbox(t, m, spacing=2), spacing=12, margins=(14, 12, 16, 12))
        lay.setAlignment(g, Qt.AlignTop)
        self.setLayout(lay)
        self.adjustSize()
        eff = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(eff)
        self._fade = QPropertyAnimation(eff, b"opacity", self)
        self._fade.setDuration(180)
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.start()
        # stays while the mouse is on it (reading a long error), then the rest of its time
        self._life = QTimer(self, singleShot=True, timeout=self.dismiss)
        self._life.start(10000 if action is not None else 8000 if level in ("error", "warning") and text else 4500)

    def enterEvent(self, e) -> None:  # noqa: N802
        super().enterEvent(e)
        if self._life.isActive():
            self._left = self._life.remainingTime()
            self._life.stop()

    def leaveEvent(self, e) -> None:  # noqa: N802
        super().leaveEvent(e)
        if not getattr(self, "leaving", False) and not self._life.isActive():
            self._life.start(max(1500, getattr(self, "_left", 1500)))

    def mousePressEvent(self, _e) -> None:  # noqa: N802
        self.dismiss()

    def dismiss(self) -> None:
        if getattr(self, "leaving", False):
            return
        self.leaving = True
        try:
            self._fade.setDirection(QPropertyAnimation.Backward)
            self._fade.finished.connect(self.deleteLater)
            self._fade.start()
        except RuntimeError:
            pass


class ToastHost:
    """Stacks toasts in the bottom-right corner of a window."""

    def __init__(self, window: QWidget) -> None:
        self.window = window
        self.toasts: list[Toast] = []

    MAX = 4  # 40 links done at once: the newest few, not a tower over the whole window

    def show(self, title: str, text: str, level: str = "info", action=None) -> Toast:
        staying = [x for x in self.toasts if not getattr(x, "leaving", False)]
        for old in staying[:max(0, len(staying) - self.MAX + 1)]:
            old.dismiss()
        t = Toast(self.window, title, text, level, action)
        t.destroyed.connect(lambda *_: self._forget(t))
        self.toasts.append(t)
        t.show()
        t.raise_()
        self.relayout()
        return t

    def _forget(self, t) -> None:
        if t in self.toasts:
            self.toasts.remove(t)
        self.relayout()

    def relayout(self) -> None:
        try:
            y = self.window.height() - 20
        except RuntimeError:  # window already gone (app is quitting)
            return
        for t in reversed(self.toasts):
            try:
                t.adjustSize()
                y -= t.height()
                t.move(self.window.width() - t.width() - 20, y)
                y -= 10
            except RuntimeError:
                pass
