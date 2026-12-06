""""More": every tool and site in one place. Pin the ones you use to the tab bar (and home page)."""
from __future__ import annotations

from PySide6.QtWidgets import QGridLayout, QWidget

from ..core import tabs
from ..core.module import ToolModule
from ..core.theme import ACCENT_BLUE
from ..ui.tool_tile import ToolTile
from ..ui.widgets import button, label, page_container, page_header, scroll

SECTIONS = [("video", "Video & social"), ("music", "Music"), ("tools", "Tools")]
COLUMNS = 3


class MoreModule(ToolModule):
    id = "more"
    title = "More"
    icon = "apps"
    accent = ACCENT_BLUE
    description = "Every tool and site – pin your favorites to the tab bar."

    def build_page(self) -> QWidget:
        inner, lay = page_container(spacing=14)
        customize = button("Edit tab bar", "pin", kind="ghost",
                           on_click=lambda: self.ctx.navigate.emit("settings:tabbar"))
        lay.addLayout(page_header(self.icon, "All tools",
                                  "Click to open · pin the ones you use to the tab bar and home page",
                                  extra=customize, accent=self.accent))
        all_tools = tabs.tools(self.ctx.modules)
        for cat, title in SECTIONS:
            items = [m for m in all_tools if m.category == cat]
            if not items:
                continue
            lay.addSpacing(6)
            lay.addWidget(label(title, "h3"))
            grid = QGridLayout()
            grid.setSpacing(16)
            for i, m in enumerate(items):
                grid.addWidget(ToolTile(self.ctx, m, pin=True, min_height=118), i // COLUMNS, i % COLUMNS)
            for col in range(COLUMNS):
                grid.setColumnStretch(col, 1)
            lay.addLayout(grid)
        lay.addStretch(1)
        return scroll(inner)
