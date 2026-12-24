"""The "synced links" row on a download page: how many, when last synced, "Sync now" and a menu to manage them.

``module`` is a module with synced links, or the Download tab (``synced_items()``: the links of every site)."""
from __future__ import annotations

from PySide6.QtGui import QDesktopServices
from PySide6.QtCore import QTimer, QUrl
from PySide6.QtWidgets import QFrame, QMenu

from ..core import sync
from ..core.auto_sync import INTERVAL_KEY, interval_hours
from ..core import theme as T
from ..core.history import ago
from ..core.icons import icon
from .widgets import GlyphLabel, button, hbox, label


class SyncBar(QFrame):
    def __init__(self, module) -> None:
        super().__init__()
        self.setObjectName("Card")
        self.module = module
        self.text = label("", "muted")
        self.sync_btn = button("Sync now", "retry", on_click=module.sync_all,
                               tooltip="Download what's new in the synced links")
        self.manage_btn = button("Manage", "list", kind="ghost", on_click=self._menu)
        lay = hbox(GlyphLabel("retry", 15, T.TEXT_MUTED), self.text, "stretch", self.manage_btn, self.sync_btn,
                   spacing=10, margins=(14, 6, 8, 6))
        self.setLayout(lay)
        module.ctx.settings.changed.connect(self._on_setting)
        self.hide()
        QTimer.singleShot(0, self.refresh)  # once it sits in the page (shown before that, it'd flash as a window)

    def _on_setting(self, key: str, _v) -> None:
        if key in (sync.KEY, INTERVAL_KEY):
            self.refresh()

    def _items(self) -> list[dict]:
        own = getattr(self.module, "synced_items", None)
        return own() if own is not None else sync.items(self.module.id)

    def refresh(self) -> None:
        its = self._items()
        if not its:
            self.hide()
            return
        last = max(i.get("last_sync") or 0 for i in its)
        n = len(its)
        what = f"{n} synced {'link' if n == 1 else 'links'}"
        hours = interval_hours()
        when = "every hour" if hours == 1 else f"every {hours} hours" if hours else "on start"
        self.text.setText(f"{what} · new items come in {when} or with “Sync now”"
                          + (f" · last synced {ago(last)}" if last else ""))
        self.show()

    def _stop(self, it: dict) -> None:
        removed = sync.remove(it["id"])
        self.module.ctx.undoable.emit("Stopped syncing", it.get("title") or it["url"], lambda: sync.restore(removed))

    def _menu(self) -> None:
        m = QMenu(self)
        for it in self._items():
            title = it.get("title") or it["url"]
            title = title if len(title) < 60 else title[:57] + "…"
            kind = sync.variant_label(it.get("variant") or "")
            sub = m.addMenu(f"{title}  ({kind})" if kind else title)
            sub.addAction(icon("retry", T.TEXT_MUTED), "Sync now", lambda i=it: self.module.sync_item(i))
            sub.addAction(icon("link", T.TEXT_MUTED), "Open link", lambda i=it: QDesktopServices.openUrl(QUrl(i["url"])))
            sub.addSeparator()
            sub.addAction(icon("delete", T.TEXT_MUTED), "Stop syncing", lambda i=it: self._stop(i))
        m.exec(self.manage_btn.mapToGlobal(self.manage_btn.rect().bottomLeft()))
