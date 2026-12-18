"""Top bar: logo, one tab per module, settings button and the accent line."""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPoint, QPointF, QRectF, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import QAbstractButton, QHBoxLayout, QWidget

from ..core import theme as T
from ..core.brand_icons import brand_pixmap, is_brand
from ..core.icons import app_icon_pixmap, glyph, icon_font, screen_ratio


class TabButton(QAbstractButton):
    def __init__(self, mid: str, title: str, icon_name: str, accent: T.Accent, icon_only: bool = False) -> None:
        super().__init__()
        self.mid, self.title, self.icon_name, self.accent = mid, title, icon_name, accent
        self.icon_only = icon_only
        self.badge = 0
        self.shortcut = ""
        self._hover = False
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self._tip()
        self.font_ = QFont("Segoe UI Variable Text", 10)
        self.font_.setWeight(QFont.DemiBold)
        self._resize()
        # the selected tab's icon follows the window's accent (the Download tab takes the color of each link's site)
        T.theme.accent_frame.connect(self._on_accent)  # bound method: dropped when the tab is deleted

    def _on_accent(self, _a) -> None:
        if self.isChecked():
            self.update()

    def nextCheckState(self) -> None:  # noqa: N802
        """A tab is selected by a click, never deselected (a second click on the open tab used to uncheck it:
        its icon went grey while the page stayed)."""
        self.setChecked(True)

    def set_shortcut(self, keys: str) -> None:
        self.shortcut = keys
        self._tip()

    def _tip(self) -> None:
        if self.shortcut:
            self.setToolTip(f"{self.title} ({self.shortcut})")
        else:
            self.setToolTip(self.title if self.icon_only else "")

    def full_width(self) -> int:
        return 44 + QFontMetrics(self.font_).horizontalAdvance(self.title) + 16

    def _resize(self) -> None:
        self.setFixedSize(44 if self.icon_only else self.full_width(), 46)

    def set_icon_only(self, on: bool) -> None:
        if on != self.icon_only:
            self.icon_only = on
            self._tip()
            self._resize()
            self.update()

    def set_badge(self, n: int) -> None:
        """Something is going on in this tab (running jobs, updates): a small dot, no number."""
        if n != self.badge:
            self.badge = n
            self.update()

    def enterEvent(self, _e) -> None:  # noqa: N802
        self._hover = True
        self.update()

    def leaveEvent(self, _e) -> None:  # noqa: N802
        self._hover = False
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.rect()
        on = self.isChecked()
        if self._hover and not on:  # the selected tab's pill + underline come from the sliding TabIndicator
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 9))
            p.drawRoundedRect(QRectF(r).adjusted(2, 6, -2, -6), T.RADIUS, T.RADIUS)
        color = QColor(T.theme.shown.start).lighter(130) if on else QColor(T.TEXT if self._hover else T.TEXT_MUTED)
        icon_rect = QRectF(13 if not self.icon_only else 0, 0, 24 if not self.icon_only else r.width(), r.height())
        if is_brand(self.icon_name):  # service logo in its own colors, a bit dimmed when not selected
            pm = brand_pixmap(self.icon_name, 22, screen_ratio())
            p.setOpacity(1.0 if on or self._hover else 0.72)
            p.drawPixmap(QRectF(icon_rect.center().x() - 11, icon_rect.center().y() - 11, 22, 22), pm, QRectF(pm.rect()))
            p.setOpacity(1.0)
        else:
            p.setFont(icon_font(19))
            p.setPen(color)
            p.drawText(icon_rect, Qt.AlignCenter, glyph(self.icon_name))
        if not self.icon_only:
            p.setFont(self.font_)
            p.setPen(QColor(T.TEXT) if on or self._hover else QColor(T.TEXT_MUTED))
            p.drawText(QRectF(44, 0, r.width() - 44, r.height()), Qt.AlignVCenter | Qt.AlignLeft, self.title)
        if self.badge:
            # small dot in the tab's top-right corner
            c = QPointF(r.width() - 8, 12)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(self.accent.start).lighter(140))
            p.drawEllipse(c, 3.5, 3.5)


class TabIndicator(QWidget):
    """The selected tab's pill and underline. Slides to the new tab (and shifts color with
    the theme) instead of jumping; it ignores the mouse, so tabs stay clickable meanwhile."""

    SLIDE_MS = 150

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.tab: QWidget | None = None
        self.accent = T.theme.shown
        self._from: QRectF | None = None
        self._t = 1.0
        self._anim = QVariantAnimation(self, startValue=0.0, endValue=1.0, duration=self.SLIDE_MS)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._step)
        T.theme.accent_frame.connect(self._color)

    def _color(self, a) -> None:
        self.accent = a
        self.update()

    def _step(self, t) -> None:
        self._t = float(t)
        self.update()

    def current_rect(self) -> QRectF | None:
        if self.tab is None:
            return None
        to = QRectF(self.tab.geometry())
        if self._from is None or self._t >= 1:
            return to
        t, f = self._t, self._from
        return QRectF(f.x() + (to.x() - f.x()) * t, f.y() + (to.y() - f.y()) * t,
                      f.width() + (to.width() - f.width()) * t, f.height() + (to.height() - f.height()) * t)

    def move_to(self, tab: QWidget | None, animate: bool) -> None:
        start = self.current_rect() if animate and self.window().isVisible() else None
        self.tab = tab
        self._anim.stop()
        self._from, self._t = start, (0.0 if start is not None else 1.0)
        if start is not None:
            self._anim.start()
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        r = self.current_rect()
        if r is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 14))
        p.drawRoundedRect(r.adjusted(2, 6, -2, -6), T.RADIUS, T.RADIUS)
        line = QRectF(r.left() + 12, r.top() + r.height() - 3, r.width() - 24, 3)
        p.setBrush(self.accent.gradient(line.left(), 0, line.right(), 0))
        p.drawRoundedRect(line, 1.5, 1.5)


class AccentLine(QWidget):
    """Thin gradient line under the header, shifts color with the theme."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(2)
        self.accent = T.theme.shown
        T.theme.accent_frame.connect(self._set)

    def _set(self, a) -> None:
        self.accent = a
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), self.accent.gradient(0, 0, self.width(), 0))


class Logo(QWidget):
    FULL_W, COMPACT_W = 180, 40

    def __init__(self) -> None:
        super().__init__()
        self.compact = False
        self.setFixedSize(self.FULL_W, 46)
        self.accent = T.theme.shown
        T.theme.accent_frame.connect(self._set)

    def _set(self, a) -> None:
        self.accent = a
        self.update()

    def set_compact(self, on: bool) -> None:
        """Only the icon, when the tab bar needs the room."""
        if on != self.compact:
            self.compact = on
            self.setFixedWidth(self.COMPACT_W if on else self.FULL_W)
            self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        pm = app_icon_pixmap(56, self.accent.start, self.accent.stop, self.accent.mid)
        p.drawPixmap(QRectF(4, 10, 26, 26), pm, QRectF(pm.rect()))
        if self.compact:
            return
        f = QFont("Segoe UI Variable Display", 12)
        f.setWeight(QFont.Bold)
        p.setFont(f)
        p.setPen(QColor(T.TEXT))
        p.drawText(QRectF(38, 0, 140, 46), Qt.AlignVCenter | Qt.AlignLeft, "HyperLoader")


class Header(QWidget):
    tab_clicked = Signal(str)
    tab_menu = Signal(str, QPoint)  # right-click on a tab: module id, global position

    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(54)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(f"Header {{ background: {T.HEADER_BG}; }}")
        self.tabs: dict[str, TabButton] = {}
        self.lay = QHBoxLayout(self)
        self.lay.setContentsMargins(14, 4, 12, 4)
        self.lay.setSpacing(2)
        self.logo = Logo()
        self.lay.addWidget(self.logo)
        self.lay.addSpacing(18)
        self.tab_lay = QHBoxLayout()
        self.tab_lay.setSpacing(2)
        self.lay.addLayout(self.tab_lay)
        self.lay.addStretch(1)
        self.right_lay = QHBoxLayout()
        self.right_lay.setSpacing(6)
        self.lay.addLayout(self.right_lay)
        self._extras: list[QWidget] = []
        self.indicator = TabIndicator(self)
        self.indicator.lower()  # under the tabs' icons and text

    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        self.indicator.setGeometry(self.rect())
        self._fit()

    def add_tab(self, mid: str, title: str, icon_name: str, accent, right: bool = False) -> TabButton:
        b = TabButton(mid, title, icon_name, accent, icon_only=right)
        b.clicked.connect(lambda: self.tab_clicked.emit(mid))
        b.setContextMenuPolicy(Qt.CustomContextMenu)
        b.customContextMenuRequested.connect(lambda pos: self.tab_menu.emit(mid, b.mapToGlobal(pos)))
        (self.right_lay if right else self.tab_lay).addWidget(b)
        self.tabs[mid] = b
        return b

    def add_right_widget(self, w: QWidget) -> None:
        """A button left of the right-hand tabs (e.g. "when all tasks are done"); counted when the tabs are fitted."""
        self.right_lay.insertWidget(0, w, 0, Qt.AlignVCenter)
        self._extras.append(w)

    def _left_tabs(self) -> list[TabButton]:
        return [b for b in self.tabs.values() if self.tab_lay.indexOf(b) >= 0]

    def clear_tabs(self) -> None:
        """Remove the left tabs (the right-hand ones, e.g. settings, stay)."""
        for b in self._left_tabs():
            self.tab_lay.removeWidget(b)
            del self.tabs[b.mid]
            b.hide()
            b.deleteLater()
        if self.indicator.tab not in self.tabs.values():
            self.indicator.tab = None

    def tabs_changed(self) -> None:
        """Call after adding/removing tabs."""
        self._fit()

    def _fit(self) -> None:
        """Names next to the icons while they fit; icons only (name as tooltip) when the bar gets too full."""
        left = self._left_tabs()
        if not left:
            return
        m = self.lay.contentsMargins()
        right = sum(b.width() for b in self.tabs.values() if b not in left)
        right += sum(w.width() + self.right_lay.spacing() for w in self._extras if not w.isHidden())
        free = self.width() - m.left() - m.right() - 18 - right - 4 * self.lay.spacing()  # minus the logo
        gaps = self.tab_lay.spacing() * (len(left) - 1)
        need = sum(b.full_width() for b in left) + gaps
        compact = need > free - Logo.FULL_W
        # step 1: icons only; step 2 (lots of pinned tools, small window): the logo drops its name too
        self.logo.set_compact(compact and 44 * len(left) + gaps > free - Logo.FULL_W)
        for b in left:
            b.set_icon_only(compact)
        self.lay.activate()  # tab geometry is final now, so the indicator lands on the right spot
        self.indicator.update()

    def set_current(self, mid: str, animate: bool = True) -> None:
        for k, b in self.tabs.items():
            b.setChecked(k == mid)
        self.indicator.move_to(self.tabs.get(mid), animate)
