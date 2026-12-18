"""Reusable UI building blocks. Modules should compose pages from these."""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget,
)

from ..core import theme as T
from ..core.brand_icons import brand_pixmap, is_brand
from ..core.icons import glyph, icon, icon_font, icon_font_family, screen_ratio


def label(text: str = "", role: str | None = None, wrap: bool = False, selectable: bool = False) -> QLabel:
    lb = QLabel(text)
    if role:
        lb.setProperty("role", role)
    lb.setWordWrap(wrap)
    if selectable:
        lb.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return lb


def restyle(w: QWidget) -> None:
    w.style().unpolish(w)
    w.style().polish(w)


def button(text: str = "", icon_name: str | None = None, kind: str | None = None,
           on_click: Callable | None = None, tooltip: str = "", big: bool = False) -> QPushButton:
    """Standard button. Height always CONTROL_H (or CONTROL_H_BIG with big=True).

    Pages are built while ``theme.accent`` is the page's accent, so primary
    buttons get the matching icon color.
    """
    b = QPushButton(text)
    if kind:
        b.setProperty("kind", kind)
    if big:
        b.setProperty("size", "big")
    if icon_name:
        color = T.theme.accent.on_accent if kind == "primary" else T.TEXT
        b.setIcon(icon(icon_name, color, 36))
        b.setIconSize(QSize(16, 16))
    if on_click:
        b.clicked.connect(lambda *_: on_click())
    if tooltip:
        b.setToolTip(tooltip)
    b.setCursor(Qt.PointingHandCursor)
    return b


def icon_button(icon_name: str, tooltip: str, on_click: Callable | None = None, size: int = T.ICON_BTN,
                color: str = T.TEXT_MUTED) -> QToolButton:
    """Square icon-only button, same height as all other controls."""
    b = QToolButton()
    b.setIcon(icon(icon_name, color, 40))
    b.setIconSize(QSize(20, 20))
    b.setToolTip(tooltip)
    b.setFixedSize(size, size)
    b.setCursor(Qt.PointingHandCursor)
    if on_click:
        b.clicked.connect(lambda *_: on_click())
    return b


def retain_size(w: QWidget) -> QWidget:
    """Keep the widget's space when hidden (prevents rows from jumping)."""
    sp = w.sizePolicy()
    sp.setRetainSizeWhenHidden(True)
    w.setSizePolicy(sp)
    return w


def hbox(*items, spacing: int = T.GAP, margins=(0, 0, 0, 0)) -> QHBoxLayout:
    lay = QHBoxLayout()
    lay.setSpacing(spacing)
    lay.setContentsMargins(*margins)
    for it in items:
        _add(lay, it)
    return lay


def vbox(*items, spacing: int = T.GAP, margins=(0, 0, 0, 0)) -> QVBoxLayout:
    lay = QVBoxLayout()
    lay.setSpacing(spacing)
    lay.setContentsMargins(*margins)
    for it in items:
        _add(lay, it)
    return lay


def _add(lay, it) -> None:
    if it is None:
        return
    if it == "stretch":
        lay.addStretch(1)
    elif isinstance(it, int):
        lay.addSpacing(it)
    elif isinstance(it, QWidget):
        lay.addWidget(it)
    else:
        lay.addLayout(it)


class Card(QFrame):
    def __init__(self, hover: bool = False, padding: int = 18, spacing: int = 10) -> None:
        super().__init__()
        self.setObjectName("CardHover" if hover else "Card")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(padding, padding, padding, padding)
        self.body.setSpacing(spacing)

    def add(self, *items) -> "Card":
        for it in items:
            _add(self.body, it)
        return self


class ClickableCard(Card):
    clicked = Signal()

    def __init__(self, **kw) -> None:
        super().__init__(hover=True, **kw)
        self.setCursor(Qt.PointingHandCursor)

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(e)


class Divider(QFrame):
    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("Divider")


class GlyphLabel(QLabel):
    """A single icon glyph as a label (inherits stylesheet color, or fixed color)."""

    def __init__(self, name: str, px: int = 18, color: str | None = None) -> None:
        super().__init__()
        self._px = px
        self._color = color
        self.setAlignment(Qt.AlignCenter)
        self.set_glyph(name)
        self._style()

    def _style(self) -> None:
        # font must be set via stylesheet: the global "* { font-size }" rule would override setFont()
        color = f"color: {self._color};" if self._color else ""
        self.setStyleSheet(f"font-family: '{icon_font_family()}'; font-size: {self._px}px; {color}")

    def set_glyph(self, name: str, color: str | None = None) -> None:
        if is_brand(name):  # service logo in its own colors
            self.setPixmap(brand_pixmap(name, round(self._px * 1.1), screen_ratio()))
            return
        self.setText(glyph(name))
        if color and color != self._color:
            self._color = color
            self._style()


class AccentGlyph(QWidget):
    """Glyph painted with the current accent gradient (follows tab switches)."""

    def __init__(self, name: str, px: int = 26, accent: T.Accent | None = None) -> None:
        super().__init__()
        self._glyph = glyph(name)
        self._px = px
        self._fixed = accent
        self.setFixedSize(px + 8, px + 8)
        if accent is None:
            T.theme.accent_changed.connect(lambda *_: self.update())

    def paintEvent(self, _e) -> None:  # noqa: N802
        a = self._fixed or T.theme.accent
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setFont(icon_font(self._px))
        pen = QPen()
        pen.setBrush(a.gradient(0, 0, self.width(), self.height()))
        p.setPen(pen)
        p.drawText(self.rect(), Qt.AlignCenter, self._glyph)


class Banner(QFrame):
    """A colored info strip with optional action buttons."""

    COLORS = {"info": "#5B8DEF", "success": T.SUCCESS, "warning": T.WARNING, "error": T.DANGER}

    def __init__(self, text: str = "", level: str = "info") -> None:
        super().__init__()
        self.glyph = GlyphLabel("info", 16)
        self.text = label(text, wrap=True)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(6)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 10, 10)
        lay.setSpacing(10)
        lay.addWidget(self.glyph)
        lay.addWidget(self.text, 1)
        lay.addLayout(self.actions)
        self.set(text, level)

    def setVisible(self, visible: bool) -> None:  # noqa: N802 - grows in / folds away instead of jumping
        from . import motion
        motion.reveal(self, visible, apply=lambda v: QFrame.setVisible(self, v))

    def set(self, text: str, level: str = "info") -> None:
        c = QColor(self.COLORS.get(level, "#5B8DEF"))
        self.text.setText(text)
        self.glyph.set_glyph({"info": "info", "success": "check", "warning": "warning", "error": "error"}[level],
                             c.name())
        self.setStyleSheet(
            f"Banner {{ background: rgba({c.red()},{c.green()},{c.blue()},28); "
            f"border: 1px solid rgba({c.red()},{c.green()},{c.blue()},90); border-radius: {T.RADIUS_CARD}px; }}")

    def clear_actions(self) -> None:
        while self.actions.count():
            w = self.actions.takeAt(0).widget()
            if w:
                w.deleteLater()

    def add_action(self, text: str, cb: Callable, kind: str | None = None) -> QPushButton:
        b = button(text, kind=kind, on_click=cb)
        self.actions.addWidget(b)
        return b


class EmptyState(QWidget):
    def __init__(self, icon_name: str, title: str, text: str, extra: QWidget | None = None) -> None:
        super().__init__()
        g = GlyphLabel(icon_name, 34, T.TEXT_FAINT)
        t = label(title, "h3")
        s = label(text, "muted", wrap=True)
        if not text:
            s.hide()
        for w in (t, s):
            w.setAlignment(Qt.AlignCenter)
        # extra (e.g. a marquee) sits at the bottom edge, the icon and title stay centered above it
        lay = vbox("stretch", g, t, s, "stretch", extra, spacing=6, margins=(20, 30, 20, 30 if extra is None else 8))
        self.setLayout(lay)


def scroll(widget: QWidget) -> QScrollArea:
    sa = QScrollArea()
    sa.setWidgetResizable(True)
    sa.setFrameShape(QFrame.NoFrame)
    sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    sa.setWidget(widget)
    return sa


def page_container(margins=None, spacing: int = 16) -> tuple[QWidget, QVBoxLayout]:
    m = T.PAGE_MARGIN
    w = QWidget()
    w.setObjectName("Page")
    lay = QVBoxLayout(w)
    lay.setContentsMargins(*(margins or (m, 24, m, m)))
    lay.setSpacing(spacing)
    return w, lay


class IconTile(QFrame):
    """A module's icon, big and without a frame - used in page headers and cards.

    Service logos keep their own colors, font glyphs take the (module's) accent color."""

    def __init__(self, icon_name: str, size: int = 52, accent: T.Accent | None = None) -> None:
        super().__init__()
        self.setObjectName("IconTile")
        self.setFixedSize(size, size)
        a = accent or T.theme.accent
        # GlyphLabel draws logos at 1.1x px; font glyphs look smaller at the same px
        g = GlyphLabel(icon_name, int(size * (0.8 if is_brand(icon_name) else 0.72)), a.light())
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(g)


class PageHeader(QWidget):
    """A page's icon, title and subtitle, painted as one block."""

    ICON = 52
    GAP = 14
    PAD = 6

    def __init__(self, icon_name: str, title: str, subtitle: str, accent: T.Accent | None = None) -> None:
        super().__init__()
        self.state = (icon_name, title, subtitle, accent or T.theme.accent)
        self.f_title, self.f_sub = self._role_font("h1"), self._role_font("muted")
        block = QFontMetrics(self.f_title).height() + QFontMetrics(self.f_sub).height()
        self.setFixedHeight(max(self.ICON, block) + 2 * self.PAD)
        self.setMinimumWidth(self._content_width())
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    @staticmethod
    def _role_font(role: str) -> QFont:
        """The font a label with this role gets from the stylesheet."""
        lb = label("x", role)
        lb.ensurePolished()
        f = QFont(lb.font())
        lb.deleteLater()
        return f

    def _content_width(self) -> int:
        _icon, title, sub, _a = self.state
        w = max(QFontMetrics(self.f_title).horizontalAdvance(title), QFontMetrics(self.f_sub).horizontalAdvance(sub))
        return self.ICON + self.GAP + w + 8

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        icon_name, title, sub, a = self.state
        h = self.height()
        box = QRectF(0, (h - self.ICON) / 2, self.ICON, self.ICON)
        if is_brand(icon_name):
            px = round(self.ICON * 0.85)
            pm = brand_pixmap(icon_name, px, screen_ratio())
            p.drawPixmap(QRectF(box.center().x() - px / 2, box.center().y() - px / 2, px, px), pm, QRectF(pm.rect()))
        else:
            p.setFont(icon_font(int(self.ICON * 0.72)))
            p.setPen(QColor(a.light()))
            p.drawText(box, Qt.AlignCenter, glyph(icon_name))
        ft, fs = QFontMetrics(self.f_title), QFontMetrics(self.f_sub)
        top = (h - ft.height() - (fs.height() if sub else 0)) / 2
        x = self.ICON + self.GAP
        p.setFont(self.f_title)
        p.setPen(QColor(T.TEXT))
        p.drawText(QRectF(x, top, self.width() - x, ft.height()), Qt.AlignLeft | Qt.AlignVCenter, title)
        if sub:
            p.setFont(self.f_sub)
            p.setPen(QColor(T.TEXT_MUTED))
            p.drawText(QRectF(x, top + ft.height(), self.width() - x, fs.height()), Qt.AlignLeft | Qt.AlignVCenter, sub)


def page_header(icon_name: str, title: str, subtitle: str, extra: QWidget | None = None,
                accent: T.Accent | None = None) -> QHBoxLayout:
    """Icon + title/subtitle, optional widget on the right."""
    row = hbox(PageHeader(icon_name, title, subtitle, accent), extra, spacing=14)
    row.setAlignment(Qt.AlignVCenter)
    return row
