"""A row of chips that drifts from right to left in an endless loop (e.g. the sites the Download tab takes).

Two copies of the chips side by side: when the first copy has scrolled out, the strip jumps back by exactly
its width, which looks the same, so the loop has no seam. It keeps running under the mouse (a strip that
stops on hover looks stuck); it only runs while it's on screen, and stands still when Windows' animation
effects are off.
The edges fade out instead of cutting chips off.
"""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QElapsedTimer, QPointF, Qt, QTimer
from PySide6.QtGui import QBrush, QLinearGradient
from PySide6.QtWidgets import QGraphicsOpacityEffect, QHBoxLayout, QWidget

from . import motion

FADE = 64  # px of fade at each edge


class Marquee(QWidget):
    def __init__(self, make_chips: Callable[[], list[QWidget]], speed: float = 19, gap: int = 10) -> None:
        super().__init__()
        self.speed, self.gap = speed, gap
        self.strip = QWidget(self)
        self.strip.setObjectName("Transparent")
        lay = QHBoxLayout(self.strip)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(gap)
        for w in make_chips() + make_chips():  # two copies: the seamless loop
            lay.addWidget(w)
        self.strip.adjustSize()
        self.setFixedHeight(self.strip.sizeHint().height())
        self.offset = 0.0
        self.moving = motion.enabled()
        self._clock = QElapsedTimer()
        self._timer = QTimer(self, interval=16, timerType=Qt.PreciseTimer, timeout=self._tick)
        self._fx = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self._fx)

    def loop_width(self) -> float:
        """Width of one copy of the chips (incl. the gap to the next copy)."""
        return (self.strip.sizeHint().width() + self.gap) / 2

    # ---------------------------------------------------------------- motion
    FRAME_MS, IDLE_MS = 16, 1000  # while it drifts / while it stands (window minimized, animations off)

    def _tick(self) -> None:
        dt = self._clock.restart() / 1000
        win = self.window()
        if not self.moving:  # standing because animations were off: they may have been switched on meanwhile
            self.moving = motion.enabled()
        idle = not self.moving or (win is not None and win.isMinimized())
        # standing still: a check once a second instead of 60 frames a second for nothing (battery)
        want = self.IDLE_MS if idle else self.FRAME_MS
        if self._timer.interval() != want:
            self._timer.setInterval(want)
        if idle:
            return
        self.offset = (self.offset + self.speed * min(dt, 0.1)) % self.loop_width()
        self.strip.move(-round(self.offset), 0)

    def showEvent(self, e) -> None:  # noqa: N802
        super().showEvent(e)
        self._clock.start()
        self._timer.start()

    def hideEvent(self, e) -> None:  # noqa: N802
        super().hideEvent(e)
        self._timer.stop()

    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        self.strip.resize(self.strip.sizeHint().width(), self.height())
        w = max(1, self.width())
        g = QLinearGradient(QPointF(0, 0), QPointF(w, 0))
        f = min(0.45, FADE / w)
        g.setColorAt(0, Qt.transparent)
        g.setColorAt(f, Qt.black)
        g.setColorAt(1 - f, Qt.black)
        g.setColorAt(1, Qt.transparent)
        self._fx.setOpacityMask(QBrush(g))
