"""Settings › Tab bar: which tools sit in the tab bar (and on the home page), in which order.

Two lists instead of checkboxes: what is pinned (drag, arrows or Alt+Up/Down to sort, "Unpin" to take it out) and
what is not (one "Pin" button each). The tab bar above updates live, so every change is visible right away.
"""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtWidgets import QAbstractItemView, QListView, QListWidget, QListWidgetItem, QWidget

from ..core import tabs
from ..core import theme as T
from .widgets import Card, GlyphLabel, IconTile, button, hbox, icon_button, label, retain_size, vbox

# sections of the tools under "More" and in the editor's "Not pinned" list (``ToolModule.category``)
SECTIONS = [("download", "Download"), ("video", "Video & social"), ("music", "Music"),
            ("tools", "Audio & video tools")]
ROW_H = 50


class _PinnedRow(QWidget):
    def __init__(self, editor: "TabBarEditor", m, index: int, count: int) -> None:
        super().__init__()
        self.setObjectName("Transparent")
        self.setCursor(Qt.OpenHandCursor)  # the whole row is the drag handle; the buttons keep their own cursor
        self.mid = m.id
        self.up = retain_size(icon_button("chevron_up", "Move left (Alt+Up)", lambda: editor.move(m.id, -1), size=30))
        self.down = retain_size(icon_button("chevron_down", "Move right (Alt+Down)", lambda: editor.move(m.id, 1),
                                            size=30))
        self.up.setVisible(index > 0)
        self.down.setVisible(index < count - 1)
        self.unpin = button("Unpin", "pinned", kind="ghost", on_click=lambda: editor.unpin(m.id),
                            tooltip="Take it out of the tab bar – it stays under “More”")
        name = label(m.title)
        name.setStyleSheet("font-weight: 600;")
        row = hbox(GlyphLabel("grip", 14, T.TEXT_FAINT), IconTile(m.icon, 28, m.accent), name, "stretch",
                   self.up, self.down, self.unpin, spacing=10, margins=(6, 0, 8, 0))
        row.setAlignment(Qt.AlignVCenter)
        self.setLayout(row)


class _PinList(QListWidget):
    """Drag-sortable list; Alt+Up/Down moves the selected tool."""

    def __init__(self, editor: "TabBarEditor") -> None:
        super().__init__()
        self.editor = editor
        self.setObjectName("PinList")
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.setDefaultDropAction(Qt.MoveAction)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setResizeMode(QListView.Adjust)  # rows follow the window width
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        # a selected row only matters while it is dragged: look like hover, not like a lasting choice
        self.setStyleSheet(f"QListWidget#PinList::item {{ padding: 0px; min-height: {ROW_H}px; }}"
                           f"QListWidget#PinList::item:selected {{ background: {T.SURFACE_2}; }}")

    def keyPressEvent(self, e) -> None:  # noqa: N802
        item = self.currentItem()
        if item is not None and e.modifiers() & Qt.AltModifier and e.key() in (Qt.Key_Up, Qt.Key_Down):
            self.editor.move(item.data(Qt.UserRole), -1 if e.key() == Qt.Key_Up else 1)
            return
        super().keyPressEvent(e)


class TabBarEditor(QWidget):
    def __init__(self, ctx) -> None:
        super().__init__()
        self.setObjectName("Transparent")
        self.ctx = ctx
        self._focus: tuple[str, str] | None = None  # keep keyboard focus on the moved row after a refill
        self._pending = False

        self.list = _PinList(self)
        self.list.model().rowsMoved.connect(self._dropped)
        self.empty = label("Nothing pinned – the tab bar only shows Home, More and Settings.", "faint", wrap=True)
        self.reset_btn = retain_size(button("Reset", "retry", kind="ghost", on_click=lambda: ctx.settings.reset(tabs.KEY),
                                            tooltip="Back to the standard tab bar"))
        pinned_card = Card(padding=20, spacing=10)
        head = hbox(label("In the tab bar", "h3"), "stretch", self.reset_btn)
        head.setAlignment(Qt.AlignVCenter)
        pinned_card.add(head,
                        label("Also on the home page, in this order. Drag a row or use the arrows to sort. "
                              "Home, More and Settings are always there.", "muted", wrap=True),
                        self.list, self.empty)

        self.rest_card = Card(padding=20, spacing=10)
        self.rest_card.add(label("Not pinned", "h3"),
                           label("Still one click away under “More”.", "muted", wrap=True))
        self.rest_host = QWidget()
        self.rest_host.setObjectName("Transparent")
        self.rest_lay = vbox(spacing=4)
        self.rest_host.setLayout(self.rest_lay)
        self.rest_card.add(self.rest_host)

        self.setLayout(vbox(pinned_card, self.rest_card, spacing=T.GAP * 2))
        ctx.settings.changed.connect(self._on_changed)
        self._fill()

    # ------------------------------------------------------------------ actions
    def move(self, mid: str, step: int) -> None:
        ids = tabs.pinned_ids(self.ctx.modules)
        if mid not in ids:
            return
        i = ids.index(mid)
        j = i + step
        if not 0 <= j < len(ids):
            return
        ids[i], ids[j] = ids[j], ids[i]
        edge = j == 0 or j == len(ids) - 1  # the button pressed disappears at the ends: use the other one
        self._focus = (mid, ("down" if step < 0 else "up") if edge else ("up" if step < 0 else "down"))
        tabs.set_pinned(ids)

    def unpin(self, mid: str) -> None:
        self._focus = None
        tabs.set_pinned([i for i in tabs.pinned_ids(self.ctx.modules) if i != mid])

    def pin(self, mid: str) -> None:
        self._focus = (mid, "unpin")
        tabs.set_pinned(tabs.pinned_ids(self.ctx.modules) + [mid])

    def _dropped(self, *_a) -> None:
        ids = [self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())]
        self._focus = None
        tabs.set_pinned(ids)
        self._schedule()  # the dragged row lost its widget: rebuild even if the order didn't change

    # ------------------------------------------------------------------ view
    def _on_changed(self, key: str, _v) -> None:
        if key == tabs.KEY:
            self._schedule()

    def _schedule(self) -> None:
        # deferred: a drop is still being handled, and a reset may fire more than one change
        if not self._pending:
            self._pending = True
            QTimer.singleShot(0, self._fill)

    def _fill(self) -> None:
        self._pending = False
        try:
            self.list.clear()
        except RuntimeError:  # settings page already gone (app closing)
            return
        pinned = tabs.pinned(self.ctx.modules)
        rows: dict[str, _PinnedRow] = {}
        for i, m in enumerate(pinned):
            it = QListWidgetItem()
            it.setData(Qt.UserRole, m.id)
            it.setSizeHint(QSize(0, ROW_H))
            it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsDragEnabled)
            self.list.addItem(it)
            rows[m.id] = _PinnedRow(self, m, i, len(pinned))
            self.list.setItemWidget(it, rows[m.id])
        self.list.setFixedHeight(len(pinned) * ROW_H + 6)
        self.list.setVisible(bool(pinned))
        self.empty.setVisible(not pinned)
        self.reset_btn.setVisible(not self.ctx.settings.is_default(tabs.KEY))

        while self.rest_lay.count():
            w = self.rest_lay.takeAt(0).widget()
            if w is not None:
                w.hide()
                w.deleteLater()
        rest = [m for m in tabs.tools(self.ctx.modules) if m not in pinned]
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

        if self._focus:
            mid, which = self._focus
            self._focus = None
            r = rows.get(mid)
            target = {"up": r.up, "down": r.down}.get(which, r.unpin) if r else None
            if target is not None and not target.isHidden():  # the new row is shown with the next event loop pass
                QTimer.singleShot(0, lambda: target.setFocus(Qt.OtherFocusReason))
