"""Short, calm motion for state changes – never for typing, text or bulk changes, never blocking input.

- ``reveal(widget, show)``: grows/shrinks a block (banner, options panel) instead of making the content jump.
- ``smooth_value(bar, value)``: a progress bar glides to its new value.
All of it is skipped when Windows' animation effects are off, the widget isn't on screen, or (``Burst``)
many things change at once.
"""
from __future__ import annotations

import ctypes
import sys
import time

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QRect
from PySide6.QtWidgets import QGraphicsOpacityEffect, QWidget

# Spice, not a show: every animation is only a look – the new state is there (and clickable) at once, any new
# action interrupts or retargets what is running, nothing ever waits for an animation to end.
FAST = 100    # fades, things going away
NORMAL = 140  # things that appear or change size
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


# Page switches (tabs, Settings sections) are never animated: a fading picture of the old page over the new one
# reads as flicker, so pages simply switch.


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
        _settle(w)  # its width is the real one now (a hidden widget keeps an old one)
    else:
        end = 0
    _freeze(w, max(start, end))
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
    def frame(v) -> None:
        fx.setOpacity(min(1.0, max(0.0, v / full)))
        _settle(w)  # the card around grows in the same frame, not one later (that squeezed the rows above)
    anim.valueChanged.connect(frame)
    anim.finished.connect(lambda: _finish(w, apply, show))
    w._hl_reveal, w._hl_target_hidden = anim, target_hidden
    anim.start()


def _freeze(w: QWidget, height: int) -> None:
    """While it grows or shrinks, the content keeps its full size and is only cut off at the bottom, like a
    curtain. Squeezed into the changing height every frame, rows overlapped and jumped."""
    lay = w.layout()
    if lay is None:
        return
    lay.setEnabled(True)
    lay.setGeometry(QRect(0, 0, w.width(), height))
    lay.setEnabled(False)


def _settle(w: QWidget) -> None:
    """Lay out the widgets around ``w`` right now instead of with the next event round."""
    p = w.parentWidget()
    while p is not None:
        if p.layout() is not None:
            p.layout().activate()
        if p.isWindow():
            break
        p = p.parentWidget()


def _finish(w: QWidget, apply, show: bool) -> None:
    try:
        lay = w.layout()
        if lay is not None and not lay.isEnabled():
            lay.setEnabled(True)
        apply(show)
        w.setMaximumHeight(WIDGET_MAX)
        if lay is not None:
            lay.activate()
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
