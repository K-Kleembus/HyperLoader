"""A row of chips that drifts from right to left in an endless loop (e.g. the sites the Download tab takes).

Two copies of the chips side by side: when the first copy has scrolled out, the strip jumps back by exactly
its width, which looks the same, so the loop has no seam. Hovering pauses it (time to read a tooltip),
it only runs while it's on screen, and stands still when Windows' animation effects are off.
The edges fade out instead of cutting chips off.
"""
from __future__ import annotations

import ctypes
import sys
from typing import Callable

from PySide6.QtCore import QElapsedTimer, QPointF, Qt, QTimer
from PySide6.QtGui import QBrush, QLinearGradient
from PySide6.QtWidgets import QGraphicsOpacityEffect, QHBoxLayout, QWidget

FADE = 64  # px of fade at each edge


def animations_enabled() -> bool:
    """Windows' "Animation effects" (Settings › Accessibility › Visual effects)."""
    if sys.platform != "win32":
        return True
    on = ctypes.c_bool(True)
    try:
        ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0)  # SPI_GETCLIENTAREAANIMATION
    except (AttributeError, OSError):
        return True
    return bool(on.value)


class Marquee(QWidget):
    def __init__(self, make_chips: Callable[[], list[QWidget]], speed: float = 38, gap: int = 10) -> None:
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
        self.paused = False
        self.moving = animations_enabled()
        self._clock = QElapsedTimer()
        self._timer = QTimer(self, interval=16, timerType=Qt.PreciseTimer, timeout=self._tick)
        self._fx = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self._fx)

    def loop_width(self) -> float:
        """Width of one copy of the chips (incl. the gap to the next copy)."""
        return (self.strip.sizeHint().width() + self.gap) / 2

    # ---------------------------------------------------------------- motion
    def _tick(self) -> None:
        dt = self._clock.restart() / 1000
        win = self.window()
        if self.paused or not self.moving or (win is not None and win.isMinimized()):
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

    def enterEvent(self, e) -> None:  # noqa: N802
        self.paused = True
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:  # noqa: N802
        self.paused = False
        super().leaveEvent(e)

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
