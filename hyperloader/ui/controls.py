"""Input controls: segmented switch, combo boxes that cut their text nicely, folder picker."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEasingCurve, QSize, Qt, Signal, QTimer, QPropertyAnimation
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QFileDialog, QFrame, QHBoxLayout, QLineEdit, QPushButton, QStyle, QStyleOptionComboBox,
    QStylePainter, QWidget,
)

from ..core import theme as T
from ..core.icons import icon
from .widgets import button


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
        self._hint = ""  # the tooltip set from outside ("Longer videos get a lower resolution.")
        self.currentIndexChanged.connect(lambda _i: self._update_tip())

    def setToolTip(self, text: str) -> None:  # noqa: N802 - the explanation stays; the full entry is added
        self._hint = text or ""
        self._update_tip()

    def _update_tip(self) -> None:
        cut = self.width() < self._full_width()
        parts = ([self.currentText()] if cut and self.currentText() else []) + ([self._hint] if self._hint else [])
        super().setToolTip("\n".join(parts))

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
        self._update_tip()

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
