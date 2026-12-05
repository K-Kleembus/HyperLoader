"""Top bar: logo, one tab per module, settings button and the accent line."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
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
        self._hover = False
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(title if icon_only else "")
        self.font_ = QFont("Segoe UI Variable Text", 10)
        self.font_.setWeight(QFont.DemiBold)
        self._resize()

    def _resize(self) -> None:
        if self.icon_only:
            self.setFixedSize(44, 46)
            return
        text_w = QFontMetrics(self.font_).horizontalAdvance(self.title)
        self.setFixedSize(44 + text_w + 16, 46)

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
        if self._hover or on:
            bg = QColor(255, 255, 255, 14 if on else 9)
            p.setPen(Qt.NoPen)
            p.setBrush(bg)
            p.drawRoundedRect(QRectF(r).adjusted(2, 6, -2, -6), T.RADIUS, T.RADIUS)
        color = QColor(self.accent.start).lighter(130) if on else QColor(T.TEXT if self._hover else T.TEXT_MUTED)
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
        if on:
            p.setPen(Qt.NoPen)
            p.setBrush(self.accent.gradient(10, 0, r.width() - 10, 0))
            p.drawRoundedRect(QRectF(12, r.height() - 3, r.width() - 24, 3), 1.5, 1.5)
        if self.badge:
            # small dot in the tab's top-right corner
            c = QPointF(r.width() - 8, 12)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(self.accent.start).lighter(140))
            p.drawEllipse(c, 3.5, 3.5)


class AccentLine(QWidget):
    """Thin gradient line under the header, animates with the theme."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(2)
        self.accent = T.theme.accent
        T.theme.accent_changed.connect(self._set)

    def _set(self, a) -> None:
        self.accent = a
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), self.accent.gradient(0, 0, self.width(), 0))


class Logo(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setFixedSize(180, 46)
        self.accent = T.theme.accent
        T.theme.accent_changed.connect(self._set)

    def _set(self, a) -> None:
        self.accent = a
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        pm = app_icon_pixmap(56, self.accent.start, self.accent.stop)
        p.drawPixmap(QRectF(4, 10, 26, 26), pm, QRectF(pm.rect()))
        f = QFont("Segoe UI Variable Display", 12)
        f.setWeight(QFont.Bold)
        p.setFont(f)
        p.setPen(QColor(T.TEXT))
        p.drawText(QRectF(38, 0, 140, 46), Qt.AlignVCenter | Qt.AlignLeft, "HyperLoader")


class Header(QWidget):
    tab_clicked = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(54)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(f"Header {{ background: {T.HEADER_BG}; }}")
        self.tabs: dict[str, TabButton] = {}
        self.lay = QHBoxLayout(self)
        self.lay.setContentsMargins(14, 4, 12, 4)
        self.lay.setSpacing(2)
        self.lay.addWidget(Logo())
        self.lay.addSpacing(18)
        self.tab_lay = QHBoxLayout()
        self.tab_lay.setSpacing(2)
        self.lay.addLayout(self.tab_lay)
        self.lay.addStretch(1)
        self.right_lay = QHBoxLayout()
        self.lay.addLayout(self.right_lay)

    def add_tab(self, mid: str, title: str, icon_name: str, accent, right: bool = False) -> TabButton:
        b = TabButton(mid, title, icon_name, accent, icon_only=right)
        b.clicked.connect(lambda: self.tab_clicked.emit(mid))
        (self.right_lay if right else self.tab_lay).addWidget(b)
        self.tabs[mid] = b
        return b

    def set_current(self, mid: str) -> None:
        for k, b in self.tabs.items():
            b.setChecked(k == mid)
