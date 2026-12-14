"""Reusable UI building blocks. Modules should compose pages from these."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Callable, Iterable

from PySide6.QtCore import QEasingCurve, QRectF, QSize, Qt, Signal, QTimer, QPropertyAnimation
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QFileDialog, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPushButton, QScrollArea, QSizePolicy, QStyle, QStyleOptionComboBox, QStylePainter, QToolButton,
    QVBoxLayout, QWidget,
)

from ..core import theme as T
from ..core.brand_icons import brand_pixmap, is_brand
from ..core.icons import glyph, icon, icon_font, icon_font_family, screen_ratio
from ..core.tasks import run_in_thread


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
        # the selection is one pill under the buttons that glides to the chosen one (like the tab underline)
        self.pill = QFrame(self)
        self.pill.setObjectName("SegmentPill")
        self.pill.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.pill.hide()
        self._pill_anim = QPropertyAnimation(self.pill, b"geometry", self)
        self._pill_anim.setDuration(130)
        self._pill_anim.setEasingCurve(QEasingCurve.OutCubic)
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
        self.group.idToggled.connect(lambda _i, on: on and self._place_pill(True))
        self._paint_icons()

    def _place_pill(self, animate: bool) -> None:
        b = self.group.checkedButton()
        if b is None or b.isHidden():
            self.pill.hide()
            return
        to = b.geometry()
        from . import motion
        if not animate and self._pill_anim.state() == QPropertyAnimation.Running:
            self._pill_anim.setEndValue(to)  # a relayout while gliding: keep gliding, to the new place
            return
        self._pill_anim.stop()
        if animate and self.pill.isVisible() and self.isVisible() and motion.enabled() and motion.on_screen(self):
            self._pill_anim.setStartValue(self.pill.geometry())
            self._pill_anim.setEndValue(to)
            self._pill_anim.start()
        else:
            self.pill.setGeometry(to)
        self.pill.show()
        self.pill.lower()

    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        self._place_pill(False)

    def showEvent(self, e) -> None:  # noqa: N802
        super().showEvent(e)
        QTimer.singleShot(0, self._settle)  # buttons have their places after the layout ran

    def _settle(self) -> None:
        try:
            self._place_pill(False)
        except RuntimeError:  # deleted meanwhile
            pass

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

    def minimumSizeHint(self):  # noqa: N802 - the choices are never squeezed or cut off
        return self.sizeHint()


class ElidedCombo(QComboBox):
    """A dropdown that can give way in a tight row: as wide as its longest entry when there is room,
    otherwise the current entry is shortened with "…" (the open list always shows the full names)."""

    def __init__(self, min_chars: int = 10) -> None:
        super().__init__()
        self.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(min_chars)

    def _full_width(self) -> int:
        fm = self.fontMetrics()
        text = max((fm.horizontalAdvance(self.itemText(i)) for i in range(self.count())), default=0)
        return text + 48  # padding + arrow, as the stylesheet draws them

    def sizeHint(self):  # noqa: N802
        hint = super().sizeHint()
        hint.setWidth(max(hint.width(), self._full_width()))
        return hint

    def minimumSizeHint(self):  # noqa: N802
        return super().sizeHint()  # the minimum-contents length

    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        self.setToolTip(self.currentText() if self.width() < self._full_width() else "")

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QStylePainter(self)
        opt = QStyleOptionComboBox()
        self.initStyleOption(opt)
        p.drawComplexControl(QStyle.CC_ComboBox, opt)
        field = self.style().subControlRect(QStyle.CC_ComboBox, opt, QStyle.SC_ComboBoxEditField, self)
        opt.currentText = self.fontMetrics().elidedText(opt.currentText, Qt.ElideRight, max(0, field.width() - 4))
        p.drawControl(QStyle.CE_ComboBoxLabel, opt)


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

    def __init__(self, title: str, subtitle: str, extensions: Iterable[str], icon_name: str = "add",
                 filter_name: str = "Audio") -> None:
        super().__init__()
        self.extensions = {e.lower() for e in extensions}
        self.filter_name = filter_name
        self.setAcceptDrops(True)
        self._hover = False
        self.setMinimumHeight(150)
        self.setCursor(Qt.PointingHandCursor)
        g = AccentGlyph(icon_name, 30)
        t = label(title, "h3")
        s = label(subtitle, "muted")
        self._sub, self._sub_text = s, subtitle
        if not subtitle:
            s.hide()
        for w in (t, s):
            w.setAlignment(Qt.AlignCenter)
        lay = vbox("stretch", g, t, s, "stretch", spacing=6)
        lay.setAlignment(g, Qt.AlignHCenter)
        self.setLayout(lay)
        T.theme.accent_changed.connect(lambda *_: self.update())

    LIMIT = 5000  # a dropped drive or whole music library: the first ones, not minutes of waiting

    def collect(self, paths: list[Path]) -> list[Path]:
        """The usable files among the dropped ones; folders are searched (in a thread, see ``dropEvent``)."""
        out: list[Path] = []
        for p in paths:
            if p.is_dir():
                found = []
                for root, _dirs, names in os.walk(p):
                    found += [Path(root, n) for n in names if os.path.splitext(n)[1].lower() in self.extensions]
                    if len(out) + len(found) > self.LIMIT:
                        break
                out += sorted(found)
            elif p.suffix.lower() in self.extensions:
                out.append(p)
            if len(out) > self.LIMIT:  # one more than allowed: so we know there really were more
                break
        self.capped = len(out) > self.LIMIT
        return out[:self.LIMIT]

    def _say(self, text: str, ms: int = 0) -> None:
        """A short note in the zone ("Reading folder …"); back to its own subtitle after ``ms``."""
        if not hasattr(self, "_say_timer"):
            self._say_timer = QTimer(self, singleShot=True, timeout=self._said)
        self._say_timer.stop()  # a newer note wins over an older one's timeout
        self._sub.setText(text or self._sub_text)
        self._sub.setVisible(bool(text or self._sub_text))
        if ms:
            self._say_timer.start(ms)

    def _said(self) -> None:
        self._say("Reading folder …" if getattr(self, "_scans", 0) else "")  # another folder is still being read

    def _dropped(self, files: list[Path]) -> None:
        self._scans = max(0, getattr(self, "_scans", 0) - 1)
        if files:
            if getattr(self, "capped", False):
                self._say(f"First {self.LIMIT} files added", 4000)
            elif not self._scans:
                self._say("")
            self.files_dropped.emit(files)
        elif not self._scans:
            self._say(f"No {self.filter_name.lower().replace(' and ', ' or ')} files in there", 3000)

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
        paths = [Path(u.toLocalFile()) for u in e.mimeData().urls() if u.isLocalFile()]
        if any(p.is_dir() for p in paths):  # may take a while: the window stays responsive meanwhile
            self._say("Reading folder …")
            self._scans = getattr(self, "_scans", 0) + 1  # the note stays until the last folder is read
            run_in_thread(lambda: self.collect(paths), self._dropped, lambda _e: self._dropped([]))
        else:
            self._scans = getattr(self, "_scans", 0) + 1
            self._dropped(self.collect(paths))

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.LeftButton:
            exts = " ".join(f"*{x}" for x in sorted(self.extensions))
            paths, _ = QFileDialog.getOpenFileNames(self, "Choose files", "", f"{self.filter_name} ({exts})")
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
        if not text:
            m.hide()  # hide() only: showing a widget before it has a parent opens it as a window of its own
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

    def show(self, title: str, text: str, level: str = "info") -> None:
        staying = [x for x in self.toasts if not getattr(x, "leaving", False)]
        for old in staying[:max(0, len(staying) - self.MAX + 1)]:
            old.dismiss()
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


def confirm_box(parent: QWidget | None, title: str, text: str, yes: str, no: str = "Cancel") -> QMessageBox:
    """A question whose buttons say what they do ("Quit" / "Keep running") instead of Yes / No."""
    box = QMessageBox(QMessageBox.Question, title, text, QMessageBox.NoButton, parent)
    box.setDefaultButton(box.addButton(yes, QMessageBox.AcceptRole))
    box.setEscapeButton(box.addButton(no, QMessageBox.RejectRole))
    return box


def confirm(parent: QWidget | None, title: str, text: str, yes: str, no: str = "Cancel") -> bool:
    box = confirm_box(parent, title, text, yes, no)
    box.exec()
    return box.buttonRole(box.clickedButton()) == QMessageBox.AcceptRole
