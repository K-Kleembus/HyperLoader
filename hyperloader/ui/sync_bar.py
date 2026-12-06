"""The "synced links" row on a download page: how many, when last synced, "Sync now" and a menu to manage them."""
from __future__ import annotations

from PySide6.QtGui import QDesktopServices
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QFrame, QMenu

from ..core import sync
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
        self.refresh()

    def _on_setting(self, key: str, _v) -> None:
        if key == sync.KEY:
            self.refresh()

    def refresh(self) -> None:
        its = sync.items(self.module.id)
        if not its:
            self.hide()
            return
        last = max(i.get("last_sync") or 0 for i in its)
        n = len(its)
        what = f"{n} synced {'link' if n == 1 else 'links'}"
        self.text.setText(f"{what} · new videos come in on start or with “Sync now”"
                          + (f" · last synced {ago(last)}" if last else ""))
        self.show()

    def _menu(self) -> None:
        m = QMenu(self)
        for it in sync.items(self.module.id):
            title = it.get("title") or it["url"]
            sub = m.addMenu(title if len(title) < 60 else title[:57] + "…")
            sub.addAction(icon("retry", T.TEXT_MUTED), "Sync now", lambda i=it: self.module.sync_item(i))
            sub.addAction(icon("link", T.TEXT_MUTED), "Open link", lambda i=it: QDesktopServices.openUrl(QUrl(i["url"])))
            sub.addSeparator()
            sub.addAction(icon("delete", T.TEXT_MUTED), "Stop syncing", lambda i=it: sync.remove(i["id"]))
        m.exec(self.manage_btn.mapToGlobal(self.manage_btn.rect().bottomLeft()))
