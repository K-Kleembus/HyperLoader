"""Files that several tools can take (e.g. a song: Instrumentler, Converter, Transcribe): pick one."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QDialog

from .tool_tile import ToolTile
from .widgets import button, hbox, label, vbox


class ToolChooser(QDialog):
    def __init__(self, ctx, paths: list[Path], module_ids: list[str], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Open with")
        self.setFixedWidth(500)
        self.chosen = ""
        what = f"“{paths[0].name}”" if len(paths) == 1 else f"these {len(paths)} files"
        lay = vbox(spacing=12, margins=(20, 18, 20, 18))
        self.setLayout(lay)
        lay.addWidget(label(f"What should HyperLoader do with {what}?", "h3", wrap=True))
        for mid in module_ids:
            m = ctx.module(mid)
            tile = ToolTile(ctx, m, min_height=112)  # room for a two-line description
            tile.clicked.disconnect()  # a tile normally opens its tab – here it picks the tool
            tile.clicked.connect(lambda mid=mid: self._pick(mid))
            lay.addWidget(tile)
        lay.addLayout(hbox("stretch", button("Cancel", kind="ghost", on_click=self.reject)))

    def _pick(self, mid: str) -> None:
        self.chosen = mid
        self.accept()
