"""Settings › Tab bar: which tools sit in the tab bar (and on the home page), in which order.

Two lists instead of checkboxes: what is pinned (drag a row to sort, Alt+Up/Down for the keyboard, "Unpin" to take
it out) and what is not (one "Pin" button each). The tab bar above updates live, so every change is visible at once.

The pinned rows are a list of our own, not a QListWidget: the dragged row lifts off and follows the mouse, the
others glide aside to show where it lands, and on release it glides into its slot. Nothing is rebuilt after a drop
(no flicker); rows are reused by id when the pinned set changes, so pin/unpin also just glide.
"""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QEvent, QPoint, QPropertyAnimation, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QApplication, QFrame, QGraphicsDropShadowEffect, QScrollArea, QWidget

from ..core import tabs
from ..core import theme as T
from . import motion
from .widgets import Card, EmptyState, GlyphLabel, IconTile, button, hbox, label, retain_size, vbox

# sections of the tools under "More" and in the editor's "Not pinned" list (``ToolModule.category``)
SECTIONS = [("download", "Download"), ("video", "Video & social"), ("music", "Music"),
            ("tools", "Audio & video tools")]
ROW_H = 50       # one slot; the row itself is a little shorter, so lifted rows never touch their neighbours
SLIDE_MS = 120   # rows gliding aside / into their slot


class _PinnedRow(QFrame):
    """One pinned tool. The whole row is the drag handle; the Unpin button keeps its own click."""

    def __init__(self, host: "_PinnedList", m) -> None:
        super().__init__(host)  # parent first: a widget shown without one would flash up as a window of its own
        self.host, self.mid = host, m.id
        self.setObjectName("Transparent")
        self.setCursor(Qt.OpenHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self._hover = self._lifted = False
        self.anim = QPropertyAnimation(self, b"pos", self)
        self.anim.setDuration(SLIDE_MS)
        self.anim.setEasingCurve(QEasingCurve.OutCubic)
        self.unpin = button("Unpin", "pinned", kind="ghost", on_click=lambda: host.editor.unpin(m.id),
                            tooltip="Remove from the tab bar. It stays under “More”.")
        self.unpin.setCursor(Qt.PointingHandCursor)
        self.unpin.installEventFilter(self)  # buttons use the arrow keys for focus: Alt+Up/Down is caught here
        name = label(m.title)
        name.setStyleSheet("font-weight: 600; background: transparent;")
        row = hbox(GlyphLabel("grip", 14, T.TEXT_FAINT), IconTile(m.icon, 28, m.accent), name, "stretch",
                   self.unpin, spacing=10, margins=(10, 0, 8, 0))
        row.setAlignment(Qt.AlignVCenter)
        self.setLayout(row)

    # ---------------------------------------------------------------- look
    def set_lifted(self, on: bool) -> None:
        if on == self._lifted:
            return
        self._lifted = on
        if on:
            fx = QGraphicsDropShadowEffect(self)
            fx.setBlurRadius(28)
            fx.setOffset(0, 6)
            fx.setColor(QColor(0, 0, 0, 150))
            self.setGraphicsEffect(fx)
            self.setCursor(Qt.ClosedHandCursor)
        else:
            self.setGraphicsEffect(None)
            self.setCursor(Qt.OpenHandCursor)
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        if not (self._hover or self._lifted):
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        if self._lifted:
            p.setPen(QPen(QColor(T.BORDER_STRONG), 1))
            p.setBrush(QColor(T.SURFACE_2))
        else:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 10))
        p.drawRoundedRect(r, T.RADIUS, T.RADIUS)

    def enterEvent(self, _e) -> None:  # noqa: N802
        self._hover = True
        self.update()

    def leaveEvent(self, _e) -> None:  # noqa: N802
        self._hover = False
        self.update()

    # ---------------------------------------------------------------- input (handled by the list)
    def mousePressEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.LeftButton:
            self.host.press(self, e.position().toPoint())
        else:
            super().mousePressEvent(e)

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        # global, not relative to this row: the row itself moves under the mouse
        self.host.drag_to(self, self.host.mapFromGlobal(e.globalPosition().toPoint()))

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.LeftButton:
            self.host.release(self)
        else:
            super().mouseReleaseEvent(e)

    def eventFilter(self, obj, e) -> bool:  # noqa: N802 - Alt+Up/Down on the focused Unpin button
        if (e.type() == QEvent.KeyPress and e.modifiers() & Qt.AltModifier
                and e.key() in (Qt.Key_Up, Qt.Key_Down)):
            self.host.step(self, -1 if e.key() == Qt.Key_Up else 1)
            return True
        return False


class _PinnedList(QWidget):
    """Rows at fixed slots (ROW_H apart); sorting moves widgets, it never rebuilds them."""

    def __init__(self, editor: "TabBarEditor") -> None:
        super().__init__()
        self.editor = editor
        self.setObjectName("Transparent")
        self.rows: list[_PinnedRow] = []       # in the current order
        self._drag: _PinnedRow | None = None
        self._press_row: _PinnedRow | None = None
        self._press_y = self._grab_y = 0
        self._scroll_dir = 0
        self._scroll_timer = QTimer(self, interval=16, timeout=self._auto_scroll)
        self._watch = QTimer(self, interval=150, timeout=self._check_drag)  # see _check_drag

    @property
    def ids(self) -> list[str]:
        return [r.mid for r in self.rows]

    # ---------------------------------------------------------------- contents
    def set_modules(self, modules: list) -> None:
        """Reuse the rows of tools that stay, add/drop the others; everything glides to its new slot."""
        if [m.id for m in modules] == self.ids:
            return
        old = {r.mid: r for r in self.rows}
        animate = self.isVisible() and motion.enabled() and bool(old)
        self.rows = []
        for m in modules:
            r = old.pop(m.id, None)
            if r is None:
                r = _PinnedRow(self, m)
                r.setGeometry(0, len(self.rows) * ROW_H + 2, self.width(), ROW_H - 4)
                r.show()
            self.rows.append(r)
        for r in old.values():  # unpinned
            r.hide()
            r.deleteLater()
        self._fit_height()
        self._layout(animate)

    def _fit_height(self) -> None:
        self.setFixedHeight(max(1, len(self.rows)) * ROW_H)

    def resizeEvent(self, e) -> None:  # noqa: N802 - rows follow the width of the card
        super().resizeEvent(e)
        for r in self.rows:
            r.resize(self.width(), ROW_H - 4)

    def _slot(self, i: int) -> QPoint:
        return QPoint(0, i * ROW_H + 2)

    def _layout(self, animate: bool, skip: _PinnedRow | None = None) -> None:
        for i, r in enumerate(self.rows):
            if r is skip:
                continue
            target = self._slot(i)
            if r.anim.state() == QPropertyAnimation.Running and r.anim.endValue() == target:
                continue
            r.anim.stop()
            if animate and r.pos() != target:
                r.anim.setStartValue(r.pos())
                r.anim.setEndValue(target)
                r.anim.start()
            else:
                r.move(target)

    # ---------------------------------------------------------------- dragging
    def press(self, row: _PinnedRow, at: QPoint) -> None:
        self._press_row, self._grab_y = row, at.y()
        self._press_y = row.mapTo(self, at).y()

    def drag_to(self, row: _PinnedRow, at: QPoint) -> None:
        if self._press_row is not row:
            return
        if self._drag is None:
            if abs(at.y() - self._press_y) < QApplication.startDragDistance():
                return
            self._drag = row
            row.anim.stop()
            row.raise_()
            row.set_lifted(True)
            self._watch.start()
        top = min(max(at.y() - self._grab_y, 0), (len(self.rows) - 1) * ROW_H + 2)
        row.move(0, top)
        # the slot under the row's middle is where it would land: the others make room there
        i = min(max(int((top + ROW_H / 2) // ROW_H), 0), len(self.rows) - 1)
        if self.rows.index(row) != i:
            self.rows.remove(row)
            self.rows.insert(i, row)
            self._layout(motion.enabled(), skip=row)
        self._edge_scroll(row)

    def release(self, row: _PinnedRow) -> None:
        self._press_row = None
        self._scroll_timer.stop()
        self._watch.stop()
        if self._drag is not row:
            return
        self._drag = None
        row.set_lifted(False)
        self._layout(motion.enabled())
        self.editor.order_changed(self.ids)

    def step(self, row: _PinnedRow, delta: int) -> None:
        """Keyboard: one slot up or down, gliding like a drag."""
        i = self.rows.index(row)
        j = i + delta
        if not 0 <= j < len(self.rows):
            return
        self.rows[i], self.rows[j] = self.rows[j], self.rows[i]
        self._layout(motion.enabled())
        self.editor.order_changed(self.ids)

    # ---------------------------------------------------------------- the settings page scrolls while dragging at its edge
    def _scroll_area(self) -> QScrollArea | None:
        w = self.parentWidget()
        while w is not None and not isinstance(w, QScrollArea):
            w = w.parentWidget()
        return w

    def _edge_scroll(self, row: _PinnedRow) -> None:
        area = self._scroll_area()
        if area is None:
            return
        vp = area.viewport()
        y = row.mapTo(vp, QPoint(0, row.height() // 2)).y()
        self._scroll_dir = -1 if y < 30 else 1 if y > vp.height() - 30 else 0
        if self._scroll_dir and not self._scroll_timer.isActive():
            self._scroll_timer.start()
        elif not self._scroll_dir:
            self._scroll_timer.stop()

    def _check_drag(self) -> None:
        """The release never came (a dialog popped up mid-drag, the window lost focus, the page was left): put the
        row down where it is instead of leaving it lifted - and the page scrolling - for good."""
        if self._drag is not None and not (self.isVisible() and self.window().isActiveWindow()):
            self.release(self._drag)

    def _auto_scroll(self) -> None:
        area = self._scroll_area()
        if area is None or self._drag is None or not self._scroll_dir:
            self._scroll_timer.stop()
            return
        bar = area.verticalScrollBar()
        before = bar.value()
        bar.setValue(before + self._scroll_dir * 8)
        if bar.value() != before:  # keep the row under the mouse: it moves with the content
            pos = self.mapFromGlobal(self.cursor().pos())
            self.drag_to(self._drag, pos)


class TabBarEditor(QWidget):
    def __init__(self, ctx) -> None:
        super().__init__()
        self.setObjectName("Transparent")
        self.ctx = ctx
        self._pending = False

        self.list = _PinnedList(self)
        self.empty = EmptyState("pin", "Nothing pinned", "Pin a tool below to give it a tab.")
        self.reset_btn = retain_size(button("Reset", "retry", kind="ghost", on_click=self._reset_tabs,
                                            tooltip="Back to the standard tab bar"))
        pinned_card = Card(padding=20, spacing=10)
        head = hbox(label("In the tab bar", "h3"), "stretch", self.reset_btn)
        head.setAlignment(Qt.AlignVCenter)
        pinned_card.add(head,
                        label("Also on the home page, in this order.", "muted", wrap=True),
                        self.list, self.empty)

        self.rest_card = Card(padding=20, spacing=10)
        self.rest_card.add(label("Not pinned", "h3"),
                           label("Still one click away under “More”.", "muted", wrap=True))
        self.rest_host = QWidget()
        self.rest_host.setObjectName("Transparent")
        self.rest_lay = vbox(spacing=4)
        self.rest_host.setLayout(self.rest_lay)
        self.rest_card.add(self.rest_host)
        self._rest_ids: list[str] | None = None

        self.setLayout(vbox(pinned_card, self.rest_card, spacing=T.GAP * 2))
        ctx.settings.changed.connect(self._on_changed)
        self._fill()

    # ------------------------------------------------------------------ actions
    def order_changed(self, ids: list[str]) -> None:
        """A drop or Alt+Up/Down: the rows are already in place, only the setting (and the tab bar) follow."""
        if ids != tabs.pinned_ids(self.ctx.modules):
            tabs.set_pinned(ids)

    def unpin(self, mid: str) -> None:
        before = tabs.pinned_ids(self.ctx.modules)
        tabs.set_pinned([i for i in before if i != mid])
        m = self.ctx.module(mid)
        self.ctx.undoable.emit(f"{m.title if m else mid} unpinned", "", lambda: tabs.set_pinned(before))

    def _reset_tabs(self) -> None:
        before = tabs.pinned_ids(self.ctx.modules)
        self.ctx.settings.reset(tabs.KEY)
        if tabs.pinned_ids(self.ctx.modules) != before:
            self.ctx.undoable.emit("Tab bar reset", "", lambda: tabs.set_pinned(before))

    def pin(self, mid: str) -> None:
        tabs.set_pinned(tabs.pinned_ids(self.ctx.modules) + [mid])

    # ------------------------------------------------------------------ view
    def _on_changed(self, key: str, _v) -> None:
        if key == tabs.KEY:
            self._schedule()

    def _schedule(self) -> None:
        # deferred: a reset may fire more than one change, and a click is still being handled
        if not self._pending:
            self._pending = True
            QTimer.singleShot(0, self._fill)

    def _fill(self) -> None:
        self._pending = False
        try:
            pinned = tabs.pinned(self.ctx.modules)
        except RuntimeError:  # settings page already gone (app closing)
            return
        self.list.set_modules(pinned)
        self.list.setVisible(bool(pinned))
        self.empty.setVisible(not pinned)
        self.reset_btn.setVisible(not self.ctx.settings.is_default(tabs.KEY))

        rest = [m for m in tabs.tools(self.ctx.modules) if m not in pinned]
        if [m.id for m in rest] == self._rest_ids:
            return  # only the order of the pinned ones changed
        self._rest_ids = [m.id for m in rest]
        while self.rest_lay.count():
            w = self.rest_lay.takeAt(0).widget()
            if w is not None:
                w.hide()
                w.deleteLater()
        for cat, title in SECTIONS:
            items = [m for m in rest if m.category == cat]
            if not items:
                continue
            if self.rest_lay.count():
                self.rest_lay.addSpacing(6)
            self.rest_lay.addWidget(label(title, "faint"))
            for m in items:
                pin = button("Pin", "pin", kind="ghost", on_click=lambda m=m: self.pin(m.id),
                             tooltip=f"Add {m.title} to the end of the tab bar")
                text = vbox(label(m.title), label(m.description, "faint"), spacing=0)
                row = QWidget()
                row.setObjectName("Transparent")
                lay = hbox(IconTile(m.icon, 28, m.accent), text, pin, spacing=10, margins=(6, 4, 8, 4))
                lay.setStretch(1, 1)
                lay.setAlignment(Qt.AlignVCenter)
                row.setLayout(lay)
                self.rest_lay.addWidget(row)
        self.rest_card.setVisible(bool(rest))
