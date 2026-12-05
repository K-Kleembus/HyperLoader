"""Window background: dark base with a soft glow in the current tab's accent.

The glow fades over when the tab (and so the accent) changes. Pages are transparent
and cards slightly see-through, so the glow shows behind everything.
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QVariantAnimation, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QRadialGradient
from PySide6.QtWidgets import QWidget

from ..core import theme as T


def _mix(a: QColor, b: QColor, t: float) -> QColor:
    return QColor.fromRgbF(a.redF() + (b.redF() - a.redF()) * t, a.greenF() + (b.greenF() - a.greenF()) * t,
                           a.blueF() + (b.blueF() - a.blueF()) * t)


class Backdrop(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("Backdrop")
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        a = T.theme.accent
        self._from = self._to = (QColor(a.start), QColor(a.stop))
        self._t = 1.0
        self._anim = QVariantAnimation(self, startValue=0.0, endValue=1.0, duration=420)
        self._anim.valueChanged.connect(self._step)
        T.theme.accent_changed.connect(self._set)

    def _colors(self) -> tuple[QColor, QColor]:
        return (_mix(self._from[0], self._to[0], self._t), _mix(self._from[1], self._to[1], self._t))

    def _set(self, a: T.Accent) -> None:
        self._from = self._colors()
        self._to = (QColor(a.start), QColor(a.stop))
        self._anim.stop()
        self._anim.start()

    def _step(self, v) -> None:
        self._t = float(v)
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        # base: a touch lighter at the top than at the bottom
        base = QLinearGradient(0, 0, 0, h)
        base.setColorAt(0, QColor("#14151B"))
        base.setColorAt(1, QColor(T.BG))
        p.fillRect(self.rect(), base)
        c1, c2 = self._colors()
        # two soft glows near the top: accent start on the left, accent end on the right
        for color, cx, cy, radius, alpha in ((c1, 0.12, -0.05, 0.75, 46), (c2, 0.92, 0.02, 0.6, 30)):
            g = QRadialGradient(QPointF(w * cx, h * cy), max(w, h) * radius)
            inner = QColor(color)
            inner.setAlpha(alpha)
            mid = QColor(color)
            mid.setAlpha(alpha // 4)
            outer = QColor(color)
            outer.setAlpha(0)
            g.setColorAt(0, inner)
            g.setColorAt(0.45, mid)
            g.setColorAt(1, outer)
            p.fillRect(self.rect(), g)
