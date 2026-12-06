"""A tool as a clickable card (home page and "More"): icon, name, activity, description, optional pin button."""
from __future__ import annotations

from PySide6.QtCore import Qt

from ..core import tabs
from ..core import theme as T
from ..core.icons import icon
from .widgets import ClickableCard, IconTile, hbox, icon_button, label


class ToolTile(ClickableCard):
    def __init__(self, ctx, m, pin: bool = False, min_height: int = 140) -> None:
        super().__init__(padding=20, spacing=12)
        self.ctx, self.m = ctx, m
        self.clicked.connect(lambda: ctx.navigate.emit(m.id))
        self.badge = label("", "faint")
        self.pin_btn = icon_button("pin", "", self._toggle_pin) if pin else None
        head = hbox(IconTile(m.icon, 44, m.accent), label(m.title, "h2"), "stretch", self.badge, self.pin_btn, spacing=14)
        head.setAlignment(Qt.AlignVCenter)
        desc = label(m.description, "muted", wrap=True)
        desc.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.add(head, desc)
        self.setMinimumHeight(min_height)
        # bound methods: Qt drops these connections when the tile is deleted (home rebuilds its tiles)
        m.badge_changed.connect(self._set_badge)
        self._set_badge(m.busy_jobs())
        if self.pin_btn is not None:
            ctx.settings.changed.connect(self._on_setting)
            self._show_pin()

    def _set_badge(self, n: int) -> None:
        self.badge.setText(f"{n} active" if n else "")

    def _toggle_pin(self) -> None:
        tabs.toggle(self.ctx.modules, self.m.id)

    def _on_setting(self, key: str, _v) -> None:
        if key == tabs.KEY:
            self._show_pin()

    def _show_pin(self) -> None:
        on = tabs.is_pinned(self.ctx.modules, self.m.id)
        self.pin_btn.setIcon(icon("pinned" if on else "pin", self.m.accent.light() if on else T.TEXT_FAINT, 40))
        self.pin_btn.setToolTip("Unpin from the tab bar" if on else "Pin to the tab bar")
