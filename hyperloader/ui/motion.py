"""Short, calm motion for state changes – never for typing, text or bulk changes, never blocking input.

- ``crossfade(stack)`` before a page switch: the old page fades out over the new one, which is live at once.
- ``reveal(widget, show)``: grows/shrinks a block (banner, options panel) instead of making the content jump.
- ``smooth_value(bar, value)``: a progress bar glides to its new value.
All of it is skipped when Windows' animation effects are off, the widget isn't on screen, or (``Burst``)
many things change at once.
"""
from __future__ import annotations

import ctypes
import sys
import time

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QRect, Qt, QVariantAnimation
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import QGraphicsOpacityEffect, QWidget

# Spice, not a show: every animation is only a look – the new state is there (and clickable) at once, any new
# action interrupts or retargets what is running, nothing ever waits for an animation to end.
FAST = 100    # fades, things going away
NORMAL = 140  # things that appear or change size
PAGE = 110    # the old page fading out over the new one
WIDGET_MAX = 16777215

_enabled: tuple[float, bool] | None = None


def enabled() -> bool:
    """Windows' "Animation effects" (Settings › Accessibility › Visual effects), checked at most every 5 s."""
    global _enabled
    now = time.monotonic()
    if _enabled is None or now - _enabled[0] > 5:
        on = True
        if sys.platform == "win32":
            flag = ctypes.c_bool(True)
            try:
                ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(flag), 0)  # CLIENTAREAANIMATION
                on = bool(flag.value)
            except (AttributeError, OSError):
                pass
        _enabled = (now, on)
    return _enabled[1]


def on_screen(w: QWidget) -> bool:
    win = w.window()
    return win is not None and win.isVisible() and not win.isMinimized()


class Burst:
    """Lets a few animations through, then nothing for a moment: one new job glides in, a playlist of 200
    or "Clear all" just appears/disappears."""

    def __init__(self, limit: int = 3, window: float = 0.25) -> None:
        self.limit, self.window = limit, window
        self.times: list[float] = []

    def allow(self) -> bool:
        now = time.monotonic()
        self.times = [t for t in self.times if now - t < self.window]
        self.times.append(now)
        return len(self.times) <= self.limit


# ---------------------------------------------------------------- page switch
class _Snapshot(QWidget):
    """The old page as a picture on top of the new one, fading out. Clicks go through to the new page."""

    def __init__(self, host: QWidget, pix: QPixmap, rect: QRect) -> None:
        super().__init__(host)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.pix, self.opacity = pix, 1.0
        self.setGeometry(rect)
        self.anim = QVariantAnimation(self, startValue=1.0, endValue=0.0, duration=PAGE)
        self.anim.setEasingCurve(QEasingCurve.OutCubic)
        self.anim.valueChanged.connect(self._step)
        self.anim.finished.connect(self.deleteLater)
        self.show()
        self.raise_()
        self.anim.start()

    def _step(self, v) -> None:
        self.opacity = float(v)
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setOpacity(self.opacity)
        p.drawPixmap(0, 0, self.pix)


def crossfade(stack: QWidget) -> None:
    """Call right before switching the stack's page."""
    old = getattr(stack, "currentWidget", lambda: None)()
    if old is None or not enabled() or not on_screen(stack) or stack.width() < 2:
        return
    for prev in stack.parentWidget().findChildren(_Snapshot, options=Qt.FindDirectChildrenOnly):
        prev.hide()  # quick clicks: only the latest switch fades
        prev.deleteLater()
    _Snapshot(stack.parentWidget(), stack.grab(), stack.geometry())


# ---------------------------------------------------------------- grow / shrink
def reveal(w: QWidget, show: bool, apply=None) -> None:
    """Show or hide ``w`` by growing/shrinking its height (and fading it). ``apply(visible)`` does the actual
    show/hide (default ``w.setVisible``; a widget that animates its own setVisible passes the base one)."""
    apply = apply or w.setVisible
    anim: QPropertyAnimation | None = getattr(w, "_hl_reveal", None)
    target_hidden = not show
    going = getattr(w, "_hl_target_hidden", None)
    if anim is not None and anim.state() == QPropertyAnimation.Running:
        if going == target_hidden:
            return
        anim.stop()
    elif w.isHidden() == target_hidden:
        apply(show)  # nothing to animate, but the explicit show/hide still counts (layouts respect it)
        return
    parent = w.parentWidget()
    if not enabled() or parent is None or not parent.isVisible() or not on_screen(w):
        _finish(w, apply, show)
        return
    start = w.height() if not w.isHidden() else 0
    if show:
        w.setMaximumHeight(start)
        apply(True)
        end = max(w.sizeHint().height(), w.minimumSizeHint().height())
    else:
        end = 0
    fx = w.graphicsEffect()
    if not isinstance(fx, QGraphicsOpacityEffect) or getattr(w, "_hl_fx", None) is not fx:
        fx = QGraphicsOpacityEffect(w)
        w.setGraphicsEffect(fx)
        w._hl_fx = fx
    fx.setEnabled(True)
    anim = QPropertyAnimation(w, b"maximumHeight", w, duration=NORMAL if show else FAST)
    anim.setEasingCurve(QEasingCurve.OutCubic if show else QEasingCurve.InCubic)
    anim.setStartValue(start)
    anim.setEndValue(end)
    full = max(1, end if show else start)
    anim.valueChanged.connect(lambda v: fx.setOpacity(min(1.0, max(0.0, v / full))))
    anim.finished.connect(lambda: _finish(w, apply, show))
    w._hl_reveal, w._hl_target_hidden = anim, target_hidden
    anim.start()


def _finish(w: QWidget, apply, show: bool) -> None:
    try:
        apply(show)
        w.setMaximumHeight(WIDGET_MAX)
        fx = getattr(w, "_hl_fx", None)
        if fx is not None:
            fx.setOpacity(1.0)
            fx.setEnabled(False)  # no offscreen rendering while nothing moves
    except RuntimeError:  # deleted meanwhile
        pass


# ---------------------------------------------------------------- values
def smooth_value(bar, value: int) -> None:
    """Progress bars glide forward; going back (next item, restart) or off screen it jumps."""
    anim: QPropertyAnimation | None = getattr(bar, "_hl_value", None)
    if anim is None:
        anim = QPropertyAnimation(bar, b"value", bar, duration=180)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        bar._hl_value = anim
    anim.stop()
    if value <= bar.value() or not enabled() or not bar.isVisible() or not on_screen(bar):
        bar.setValue(value)
        return
    anim.setStartValue(bar.value())
    anim.setEndValue(value)
    anim.start()
