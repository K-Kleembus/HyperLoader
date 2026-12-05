"""Reusable UI building blocks. Modules should compose pages from these."""
from __future__ import annotations

import math
from pathlib import Path
from typing import Callable, Iterable

from PySide6.QtCore import QEasingCurve, QRectF, QSize, Qt, Signal, QTimer, QPropertyAnimation, QVariantAnimation
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QButtonGroup, QFileDialog, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget,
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


class Segmented(QFrame):
    """Segmented control: a rounded track (CONTROL_H high) with rounded pills inside."""

    changed = Signal(object)

    def __init__(self, options: list[tuple[str, object, str | None]]) -> None:
        super().__init__()
        self.setObjectName("Segmented")
        self.setFixedHeight(T.CONTROL_H)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(2)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self._values: list[object] = []
        self._icons: list[str | None] = []
        self._accent = T.theme.accent
        for i, (text, value, ic) in enumerate(options):
            b = QPushButton(text)
            b.setCheckable(True)
            b.setProperty("kind", "segment")
            b.setCursor(Qt.PointingHandCursor)
            b.setIconSize(QSize(15, 15))
            self.group.addButton(b, i)
            lay.addWidget(b)
            self._values.append(value)
            self._icons.append(ic)
        self.group.idClicked.connect(lambda i: self.changed.emit(self._values[i]))
        self.group.idToggled.connect(lambda *_: self._paint_icons())
        self._paint_icons()

    def _paint_icons(self) -> None:
        for i, ic in enumerate(self._icons):
            if ic:
                b = self.group.button(i)
                b.setIcon(icon(ic, self._accent.on_accent if b.isChecked() else T.TEXT_MUTED, 36))

    def value(self):
        i = self.group.checkedId()
        return self._values[i] if i >= 0 else None

    def set_value(self, v) -> None:
        if v in self._values:
            self.group.button(self._values.index(v)).setChecked(True)


class PathPicker(QWidget):
    """Line edit + browse button for folders or files."""

    changed = Signal(str)

    def __init__(self, mode: str = "folder", file_filter: str = "All files (*.*)", placeholder: str = "") -> None:
        super().__init__()
        self.mode, self.file_filter = mode, file_filter
        self.edit = QLineEdit()
        self.edit.setPlaceholderText(placeholder)
        self.edit.editingFinished.connect(lambda: self.changed.emit(self.edit.text().strip()))
        browse = button("Browse", "folder", on_click=self._browse)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(T.GAP)
        lay.addWidget(self.edit, 1)
        lay.addWidget(browse)

    def text(self) -> str:
        return self.edit.text().strip()

    def set_text(self, t: str) -> None:
        self.edit.setText(t or "")

    def _browse(self) -> None:
        start = self.text()
        if self.mode == "folder":
            p = QFileDialog.getExistingDirectory(self, "Choose folder", start)
        else:
            p, _ = QFileDialog.getOpenFileName(self, "Choose file", start, self.file_filter)
        if p:
            self.edit.setText(str(Path(p)))
            self.changed.emit(str(Path(p)))


class DropZone(QFrame):
    """Dashed drop area for files/folders."""

    files_dropped = Signal(list)

    def __init__(self, title: str, subtitle: str, extensions: Iterable[str], icon_name: str = "add") -> None:
        super().__init__()
        self.extensions = {e.lower() for e in extensions}
        self.setAcceptDrops(True)
        self._hover = False
        self.setMinimumHeight(150)
        self.setCursor(Qt.PointingHandCursor)
        g = AccentGlyph(icon_name, 30)
        t = label(title, "h3")
        s = label(subtitle, "muted")
        if not subtitle:
            s.hide()
        for w in (t, s):
            w.setAlignment(Qt.AlignCenter)
        lay = vbox("stretch", g, t, s, "stretch", spacing=6)
        lay.setAlignment(g, Qt.AlignHCenter)
        self.setLayout(lay)
        T.theme.accent_changed.connect(lambda *_: self.update())

    def collect(self, urls) -> list[Path]:
        out: list[Path] = []
        for u in urls:
            p = Path(u.toLocalFile())
            if p.is_dir():
                out += sorted(x for x in p.rglob("*") if x.suffix.lower() in self.extensions)
            elif p.suffix.lower() in self.extensions:
                out.append(p)
        return out

    def dragEnterEvent(self, e) -> None:  # noqa: N802
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
            self._hover = True
            self.update()

    def dragLeaveEvent(self, _e) -> None:  # noqa: N802
        self._hover = False
        self.update()

    def dropEvent(self, e) -> None:  # noqa: N802
        self._hover = False
        self.update()
        files = self.collect(e.mimeData().urls())
        if files:
            self.files_dropped.emit(files)

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.LeftButton:
            exts = " ".join(f"*{x}" for x in sorted(self.extensions))
            paths, _ = QFileDialog.getOpenFileNames(self, "Choose files", "", f"Audio ({exts})")
            if paths:
                self.files_dropped.emit([Path(p) for p in paths])

    def paintEvent(self, e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        a = T.theme.accent
        r = self.rect().adjusted(1, 1, -1, -1)
        fill = QColor(a.start)
        fill.setAlpha(28 if self._hover else 10)
        p.setBrush(fill)
        pen = QPen()
        pen.setBrush(a.gradient(0, 0, self.width(), self.height()) if self._hover else QColor(T.BORDER_STRONG))
        pen.setWidthF(1.6)
        pen.setStyle(Qt.DashLine)
        p.setPen(pen)
        p.drawRoundedRect(r, T.RADIUS_CARD, T.RADIUS_CARD)
        super().paintEvent(e)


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
    def __init__(self, icon_name: str, title: str, text: str) -> None:
        super().__init__()
        g = GlyphLabel(icon_name, 34, T.TEXT_FAINT)
        t = label(title, "h3")
        s = label(text, "muted", wrap=True)
        if not text:
            s.hide()
        for w in (t, s):
            w.setAlignment(Qt.AlignCenter)
        lay = vbox("stretch", g, t, s, "stretch", spacing=6, margins=(20, 30, 20, 30))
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
    """A page's icon, title and subtitle, painted as one block.

    When its tab is opened, ``play_from`` swaps the previous page's header for this one:
    a rounded, slanted bar ("/") in the accent colors sweeps in from the left; left of it
    the new header is already there, right of it the old one is still visible.
    """

    ICON = 52
    GAP = 14
    PAD = 6
    TILT = 24       # degrees from vertical (like a "/", slightly more slanted than in most fonts)
    BAR_W = 11      # horizontal thickness of the slash
    SWEEP_MS = 520

    def __init__(self, icon_name: str, title: str, subtitle: str, accent: T.Accent | None = None) -> None:
        super().__init__()
        self.state = (icon_name, title, subtitle, accent or T.theme.accent)
        self.f_title, self.f_sub = self._role_font("h1"), self._role_font("muted")
        block = QFontMetrics(self.f_title).height() + QFontMetrics(self.f_sub).height()
        self.setFixedHeight(max(self.ICON, block) + 2 * self.PAD)
        self.setMinimumWidth(self._content_width(self.state))
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._old = None
        self._t = 1.0
        self._anim = QVariantAnimation(self, startValue=0.0, endValue=1.0, duration=self.SWEEP_MS)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)  # starts right away, settles smoothly
        self._anim.valueChanged.connect(self._step)
        self._anim.finished.connect(self._done)

    @staticmethod
    def _role_font(role: str) -> QFont:
        """The font a label with this role gets from the stylesheet (same look as before)."""
        lb = label("x", role)
        lb.ensurePolished()
        f = QFont(lb.font())
        lb.deleteLater()
        return f

    # ---------------------------------------------------------------- animation
    def play_from(self, old) -> None:
        if old == self.state:
            return
        self._old = old
        self._t = 0.0
        self._anim.stop()
        self._anim.start()
        self.update()

    def _step(self, t) -> None:
        self._t = float(t)
        self.update()

    def _done(self) -> None:
        self._old = None
        self._t = 1.0
        self.update()

    # ---------------------------------------------------------------- painting
    def _content_width(self, state) -> int:
        _icon, title, sub, _a = state
        w = max(QFontMetrics(self.f_title).horizontalAdvance(title), QFontMetrics(self.f_sub).horizontalAdvance(sub))
        return self.ICON + self.GAP + w + 8

    def _paint_state(self, p: QPainter, state) -> None:
        icon_name, title, sub, a = state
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

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        if self._t >= 1:
            self._paint_state(p, self.state)
            return
        h = self.height()
        slope = math.tan(math.radians(self.TILT))
        reach = h / 2 * slope + self.BAR_W  # how far the slash sticks out left/right of its center
        span = max(self._content_width(self.state), self._content_width(self._old) if self._old else 0)
        cx = -reach + (span + 2 * reach) * self._t
        # left of the slash: the new header, right of it: the old one
        left = QPainterPath()
        left.moveTo(-10, -1)
        left.lineTo(cx + (h / 2 + 1) * slope, -1)
        left.lineTo(cx - (h / 2 + 1) * slope, h + 1)
        left.lineTo(-10, h + 1)
        left.closeSubpath()
        whole = QPainterPath()
        whole.addRect(QRectF(-10, -1, self.width() + 20, h + 2))
        p.save()
        p.setClipPath(left)
        self._paint_state(p, self.state)
        p.restore()
        if self._old is not None:
            p.save()
            p.setClipPath(whole.subtracted(left))
            self._paint_state(p, self._old)
            p.restore()
        # the slash: a parallelogram like a "/" (flat top and bottom, slightly rounded corners)
        a = self.state[3]
        r = 2.0  # corner radius: the shape is drawn inset by r and stroked with a round join
        y0, y1 = 3 + r, h - 3 - r
        half = self.BAR_W / 2 - r

        def x_at(y: float) -> float:
            return cx + (h / 2 - y) * slope

        shape = QPainterPath()
        shape.moveTo(x_at(y0) - half, y0)
        shape.lineTo(x_at(y0) + half, y0)
        shape.lineTo(x_at(y1) + half, y1)
        shape.lineTo(x_at(y1) - half, y1)
        shape.closeSubpath()
        glow = QColor(a.start)
        glow.setAlpha(55)
        p.setPen(QPen(glow, 2 * r + 6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(glow)
        p.drawPath(shape)
        g = QLinearGradient(0, y1, 0, y0)
        g.setColorAt(0, QColor(a.start))
        if a.mid:
            g.setColorAt(0.5, QColor(a.mid))
        g.setColorAt(1, QColor(a.stop))
        p.setPen(QPen(QBrush(g), 2 * r, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(QBrush(g))
        p.drawPath(shape)


def page_header(icon_name: str, title: str, subtitle: str, extra: QWidget | None = None,
                accent: T.Accent | None = None) -> QHBoxLayout:
    """Icon + title/subtitle (animated on tab switches), optional widget on the right."""
    row = hbox(PageHeader(icon_name, title, subtitle, accent), extra, spacing=14)
    row.setAlignment(Qt.AlignVCenter)
    return row


# ====================================================================== toasts
class Toast(QFrame):
    def __init__(self, parent: QWidget, title: str, text: str, level: str) -> None:
        super().__init__(parent)
        c = QColor(Banner.COLORS.get(level, "#5B8DEF"))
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
        m.setVisible(bool(text))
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
        QTimer.singleShot(8000 if level in ("error", "warning") and text else 4500, self.dismiss)

    def mousePressEvent(self, _e) -> None:  # noqa: N802
        self.dismiss()

    def dismiss(self) -> None:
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

    def show(self, title: str, text: str, level: str = "info") -> None:
        t = Toast(self.window, title, text, level)
        t.destroyed.connect(lambda *_: self._forget(t))
        self.toasts.append(t)
        t.show()
        t.raise_()
        self.relayout()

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
