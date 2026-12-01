"""Start page: module overview, component status and recent activity."""
from __future__ import annotations

import time

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QFont, QPen
from PySide6.QtWidgets import QGridLayout, QVBoxLayout, QWidget

from ..core import theme as T
from ..core.jobs import JobState
from ..core.module import ToolModule
from ..core.paths import open_file, open_in_explorer, from_portable
from ..core.theme import ACCENT_BLUE
from ..ui.widgets import (
    IconTile, Banner, Card, ClickableCard, Divider, GlyphLabel, button, hbox, icon_button, label,
    page_container, scroll, vbox,
)
from ..version import VERSION


class GradientTitle(QWidget):
    """Big app name painted with the current accent gradient."""

    def __init__(self, text: str) -> None:
        super().__init__()
        self.text = text
        self.font_ = QFont("Segoe UI Variable Display", 30, QFont.Bold)
        self.setFixedHeight(60)
        T.theme.accent_changed.connect(lambda *_: self.update())

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setFont(self.font_)
        w = p.fontMetrics().horizontalAdvance(self.text)
        a = T.theme.accent
        g = QLinearGradient(0, 0, w, 0)
        g.setColorAt(0, QColor("#FFFFFF"))
        g.setColorAt(0.45, QColor(a.start).lighter(135))
        g.setColorAt(1, QColor(a.stop))
        pen = QPen()
        pen.setBrush(g)
        p.setPen(pen)
        p.drawText(self.rect(), Qt.AlignLeft | Qt.AlignVCenter, self.text)


def ago(ts: float) -> str:
    d = time.time() - ts
    if d < 60:
        return "gerade eben"
    if d < 3600:
        return f"vor {int(d // 60)} min"
    if d < 86400:
        return f"vor {int(d // 3600)} h"
    return time.strftime("%d.%m.%Y", time.localtime(ts))


class HomeModule(ToolModule):
    id = "home"
    title = "Home"
    icon = "home"
    accent = ACCENT_BLUE
    description = "Übersicht"

    def build_page(self) -> QWidget:
        inner, lay = page_container(spacing=18)
        lay.addWidget(GradientTitle("HyperLoader"))
        lay.addWidget(label("Deine Werkzeugkiste für Downloads und Audio. Wähle oben ein Werkzeug oder starte hier.",
                            "muted", wrap=True))

        self.update_banner = Banner("", "info")
        self.update_banner.setVisible(False)
        lay.addWidget(self.update_banner)

        # module cards
        grid = QGridLayout()
        grid.setSpacing(16)
        tools = [m for m in self.ctx.modules if m.show_in_tabs and m is not self]
        self.badges = {}
        for i, m in enumerate(tools):
            c = ClickableCard(padding=20, spacing=12)
            c.clicked.connect(lambda m=m: self.ctx.navigate.emit(m.id))
            badge = label("", "faint")
            self.badges[m.id] = badge
            m.badge_changed.connect(lambda n, b=badge: b.setText(f"{n} aktiv" if n else ""))
            head = hbox(IconTile(m.icon, 44, m.accent), label(m.title, "h2"), "stretch", badge, spacing=14)
            head.setAlignment(Qt.AlignVCenter)
            desc = label(m.description, "muted", wrap=True)
            desc.setAlignment(Qt.AlignTop | Qt.AlignLeft)
            c.add(head, desc)
            c.setMinimumHeight(140)
            grid.addWidget(c, i // 3, i % 3)
        for col in range(3):
            grid.setColumnStretch(col, 1)
        lay.addLayout(grid)

        # bottom: recent + components
        cols = hbox(spacing=16)
        self.recent_card = Card(spacing=6)
        self.comp_card = Card(spacing=8)
        cols.addWidget(self.recent_card, 3)
        cols.addWidget(self.comp_card, 2)
        cols.setAlignment(self.comp_card, Qt.AlignTop)
        cols.setAlignment(self.recent_card, Qt.AlignTop)
        lay.addLayout(cols)
        lay.addStretch(1)
        lay.addWidget(label(f"HyperLoader {VERSION}", "faint"), 0, Qt.AlignRight)

        self.ctx.history.changed.connect(self._fill_recent)
        self.ctx.components.changed.connect(self._fill_components)
        self._fill_recent()
        self._fill_components()
        return scroll(inner)

    @staticmethod
    def _clear(card: Card) -> None:
        while card.body.count():
            item = card.body.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
            elif item.layout():
                HomeModule._clear_layout(item.layout())

    @staticmethod
    def _clear_layout(lay) -> None:
        while lay.count():
            it = lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
            elif it.layout():
                HomeModule._clear_layout(it.layout())

    def _fill_recent(self) -> None:
        c = self.recent_card
        self._clear(c)
        c.add(hbox(label("Zuletzt", "h2"), "stretch",
                   button("Verlauf leeren", kind="ghost", on_click=self.ctx.history.clear)))
        entries = self.ctx.history.entries[:8]
        if not entries:
            c.add(label("Noch keine Aktivität. Fertige Downloads und Instrumentals erscheinen hier.", "muted", wrap=True))
            return
        for e in entries:
            m = self.ctx.module(e.module_id)
            ok = e.state == JobState.DONE.value
            g = GlyphLabel("check" if ok else "error", 14, T.SUCCESS if ok else T.DANGER)
            g.setFixedWidth(22)
            title = label(e.title)
            title.setToolTip(e.title)
            title.setText(title.fontMetrics().elidedText(e.title, Qt.ElideRight, 380))
            meta = label(f"{m.title if m else e.module_id} · {ago(e.time)}" + ("" if ok else f" · {e.detail}"), "faint")
            outs = e.output_paths()
            row = hbox(g, vbox(title, meta, spacing=0), "stretch", spacing=8)
            if outs and outs[-1].exists():
                row.addWidget(icon_button("play", "Öffnen", lambda p=outs[-1]: open_file(p)))
                row.addWidget(icon_button("folder", "Im Ordner anzeigen", lambda p=outs[-1]: open_in_explorer(p, True)))
            lp = from_portable(e.log)
            if lp and lp.exists():
                row.addWidget(icon_button("log", "Log öffnen", lambda p=lp: open_file(p)))
            c.add(row)

    def _fill_components(self) -> None:
        c = self.comp_card
        self._clear(c)
        c.add(hbox(label("Komponenten", "h2"), "stretch",
                   icon_button("settings", "Verwalten", lambda: self.ctx.navigate.emit("settings:components"))))
        for comp in self.ctx.components.items:
            if comp.id == "app":
                continue
            if comp.checking:
                dot, color, txt = "clock", T.TEXT_FAINT, "prüfe …"
            elif not comp.installed:
                dot, color, txt = "warning", T.WARNING, "nicht installiert"
            elif comp.update_available:
                dot, color, txt = "update", "#5B8DEF", f"{comp.installed_version} → {comp.latest_version}"
            else:
                dot, color, txt = "check", T.SUCCESS, comp.installed_version or "bereit"
            c.add(hbox(GlyphLabel(dot, 13, color), label(comp.name), "stretch", label(txt, "faint"), spacing=8))
        ups = self.ctx.components.updates
        if ups:
            self.update_banner.set(f"Updates verfügbar: {', '.join(u.name for u in ups)}", "info")
            self.update_banner.clear_actions()
            self.update_banner.add_action("Alle aktualisieren", self._update_all, kind="primary")
            self.update_banner.setVisible(True)
        else:
            self.update_banner.setVisible(False)

    def _update_all(self) -> None:
        for comp in self.ctx.components.updates:
            self.ctx.run_component_job(comp)
        self.ctx.navigate.emit("settings:components")
