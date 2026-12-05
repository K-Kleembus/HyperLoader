"""Start page: module overview, component status and recent activity."""
from __future__ import annotations

import time

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QFont, QPen
from PySide6.QtWidgets import QFrame, QGridLayout, QWidget

from ..core import theme as T
from ..core.jobs import JobState
from ..core.module import ToolModule
from ..core.paths import open_file, open_in_explorer, from_portable
from ..core.theme import ACCENT_BLUE
from ..ui.component_progress import ComponentProgress
from ..ui.widgets import (
    IconTile, Banner, Card, ClickableCard, GlyphLabel, hbox, icon_button, label,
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
        return "just now"
    if d < 3600:
        return f"{int(d // 60)} min ago"
    if d < 86400:
        return f"{int(d // 3600)} h ago"
    return time.strftime("%d.%m.%Y", time.localtime(ts))


class RecentRow(QFrame):
    """One entry under "Recent": the whole row is clickable."""

    def __init__(self, on_click) -> None:
        super().__init__()
        self.setObjectName("RecentRow")
        self.on_click = on_click
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet(f"QFrame#RecentRow {{ border-radius: {T.RADIUS}px; }}"
                           "QFrame#RecentRow:hover { background: rgba(255, 255, 255, 12); }")

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.on_click()
        super().mouseReleaseEvent(e)


class HomeModule(ToolModule):
    id = "home"
    title = "Home"
    icon = "home"
    accent = ACCENT_BLUE
    description = "Overview"

    def build_page(self) -> QWidget:
        inner, lay = page_container(spacing=18)
        lay.addWidget(GradientTitle("HyperLoader"))
        lay.addWidget(label("Your download toolbox.",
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
            m.badge_changed.connect(lambda n, b=badge: b.setText(f"{n} active" if n else ""))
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
        self.ctx.component_jobs_changed.connect(self._fill_components)
        self._recent_rows = 3
        self._fill_recent()
        self._fill_components()
        self._scroll = scroll(inner)
        self._scroll.viewport().installEventFilter(self)  # Recent shows as many entries as fit
        self._inner = inner
        return self._scroll

    # ---------------------------------------------------------------- recent: fill the free space
    ROW_H = 46  # one recent entry incl. spacing

    def eventFilter(self, obj, e) -> bool:  # noqa: N802
        if e.type() == QEvent.Resize:
            QTimer.singleShot(0, self._fit_recent)
        return False

    def _fit_recent(self) -> None:
        if self._page is None:
            return
        view_h = self._scroll.viewport().height()
        top = self.recent_card.mapTo(self._inner, self.recent_card.rect().topLeft()).y()
        # below the card: page margin + version line; inside: padding + "Recent" header
        free = view_h - top - 70 - 70
        rows = max(3, min(50, free // self.ROW_H))
        if rows != self._recent_rows:
            self._recent_rows = rows
            self._fill_recent()

    @staticmethod
    def _clear(card: Card) -> None:
        while card.body.count():
            item = card.body.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
            elif item.layout():
                HomeModule._clear_layout(item.layout())

    @staticmethod
    def _clear_layout(lay) -> None:
        while lay.count():
            it = lay.takeAt(0)
            if it.widget():
                it.widget().hide()
                it.widget().deleteLater()
            elif it.layout():
                HomeModule._clear_layout(it.layout())

    def _fill_recent(self) -> None:
        c = self.recent_card
        self._clear(c)
        c.add(label("Recent", "h2"))
        entries = self.ctx.history.entries[:self._recent_rows]
        if not entries:
            c.add(label("No recent activity.", "muted", wrap=True))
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
            outs = [o for o in e.output_paths() if o.exists()]
            lp = from_portable(e.log)
            # click the entry: open the file (or the log when it failed); one button for the folder
            target = outs[-1] if outs else (lp if lp and lp.exists() else None)
            row = RecentRow(lambda p=target: open_file(p) if p else None)
            row.setToolTip("Open" if outs else ("Open log" if target else ""))
            r = hbox(g, vbox(title, meta, spacing=0), "stretch", spacing=8)
            if outs:
                r.addWidget(icon_button("folder", "Show in folder", lambda p=outs[-1]: open_in_explorer(p, True)))
            r.setContentsMargins(6, 2, 4, 2)
            row.setLayout(r)
            c.add(row)

    def _fill_components(self) -> None:
        c = self.comp_card
        self._clear(c)
        c.add(hbox(label("Components", "h2"), "stretch",
                   icon_button("settings", "Manage", lambda: self.ctx.navigate.emit("settings:components"))))
        for comp in self.ctx.components.items:
            if comp.id == "app":
                continue
            job = self.ctx.component_jobs.get(comp.id)
            if job is not None:  # installing/updating right now: progress instead of the version
                c.add(hbox(GlyphLabel("update", 13, T.INFO), label(comp.name), "stretch",
                           ComponentProgress(job, compact=True), spacing=8))
                continue
            if comp.id in self.ctx.component_failures:
                dot, color, txt = "error", T.DANGER, "update failed"
            elif comp.checking:
                dot, color, txt = "clock", T.TEXT_FAINT, "checking …"
            elif not comp.installed:
                dot, color, txt = "warning", T.WARNING, "not installed"
            elif comp.update_available:
                dot, color, txt = "update", T.INFO, f"{comp.installed_version} → {comp.latest_version}"
            else:
                dot, color, txt = "check", T.SUCCESS, comp.installed_version or "ready"
            c.add(hbox(GlyphLabel(dot, 13, color), label(comp.name), "stretch", label(txt, "faint"), spacing=8))
        ups = [u for u in self.ctx.components.updates if u.id not in self.ctx.component_jobs]
        app = self.ctx.components.get("app")
        if app is not None and app.has_pending:  # downloaded: one click to finish
            name = f"HyperLoader {app.ready_version}" if app.ready_version else "The HyperLoader update"
            self.update_banner.set(f"{name} is ready – restart to install it.", "info")
            self.update_banner.clear_actions()
            self.update_banner.add_action("Restart now", self.ctx.restart_for_update, kind="primary")
            self.update_banner.setVisible(True)
        elif ups:
            self.update_banner.set(f"Updates available: {', '.join(u.name for u in ups)}", "info")
            self.update_banner.clear_actions()
            self.update_banner.add_action("Update all", self._update_all, kind="primary")
            self.update_banner.setVisible(True)
        else:
            self.update_banner.setVisible(False)

    def _update_all(self) -> None:
        for comp in self.ctx.components.updates:
            self.ctx.run_component_job(comp)  # progress shows up right in the components card
