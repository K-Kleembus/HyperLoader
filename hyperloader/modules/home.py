"""Start page: module overview, component status and recent activity."""
from __future__ import annotations

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QFrame, QGridLayout, QLineEdit, QWidget

from ..core import tabs
from ..core import theme as T
from ..core.history import ago
from ..core.jobs import JobState
from ..core.module import ToolModule
from ..core.paths import open_file, open_in_explorer, from_portable
from ..core.tasks import run_in_thread
from ..core.theme import ACCENT_BLUE
from ..ui.component_progress import ComponentProgress
from ..ui.tool_tile import ToolTile
from ..ui.widgets import Banner, Card, EmptyState, GlyphLabel, button, hbox, icon_button, label, page_container, scroll, vbox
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

        # one place for any link: it opens on the Download tab, filled in (Download and options stay there)
        self.link_edit = QLineEdit()
        self.link_edit.setPlaceholderText("Link from YouTube, Spotify, TikTok, Instagram …")
        self.link_edit.setClearButtonEnabled(True)
        self.link_edit.returnPressed.connect(self._open_link)
        link_bar = Card(padding=14, spacing=0).add(hbox(
            self.link_edit,
            button("Paste", "paste", tooltip="Paste and open (Ctrl+V)",
                   on_click=self._paste_link),
            button("Open", "open", kind="primary", on_click=self._open_link), spacing=T.GAP))
        lay.addWidget(link_bar)

        self.update_banner = Banner("", "info")
        self.update_banner.setVisible(False)
        lay.addWidget(self.update_banner)

        # tool cards: the tools in the tab bar, then "More"
        self.tiles = QGridLayout()
        self.tiles.setSpacing(16)
        for col in range(3):
            self.tiles.setColumnStretch(col, 1)
        lay.addLayout(self.tiles)
        self._fill_tiles()
        self.ctx.settings.changed.connect(lambda key, _v: self._fill_tiles() if key == tabs.KEY else None)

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

        self.ctx.history.changed.connect(self._recent_changed)
        self._recent_dirty = False
        self._recent_gen = 0  # newer fill started: an older disk check's answer is dropped
        self._recent_timer = QTimer(inner, singleShot=True, interval=150, timeout=self._fill_recent)
        # at start every tool reports its version and its update check separately (14 signals in 3 s): one redo
        # per burst, and only while Home is on screen
        self._comp_dirty = False
        self._comp_timer = QTimer(inner, singleShot=True, interval=400, timeout=self._fill_components)
        self.ctx.components.changed.connect(self._components_changed)
        self.ctx.component_jobs_changed.connect(self._components_changed)
        self._recent_rows = 3
        self.recent_card.add(label("Recent", "h2"))  # the entries follow a moment later (see _fill_recent)
        self._fill_recent()
        self._fill_components()
        self._scroll = scroll(inner)
        self._scroll.viewport().installEventFilter(self)  # Recent shows as many entries as fit
        self._inner = inner
        return self._scroll

    def _open_link(self) -> None:
        text = self.link_edit.text().strip()
        if not text:
            self.link_edit.setFocus()
            return
        if self.ctx.window is not None and self.ctx.window.take_links(text):
            self.link_edit.clear()
        else:
            self.ctx.notify.emit("That's not a link", "Paste a link like youtube.com/watch?v=…", "warning")

    def _paste_link(self) -> None:
        if self.ctx.window is not None:
            self.ctx.window.paste_anywhere()

    def _fill_tiles(self) -> None:
        self._clear_layout(self.tiles)
        items = [*tabs.pinned(self.ctx.modules), self.ctx.module("more")]
        for i, m in enumerate(items):
            self.tiles.addWidget(ToolTile(self.ctx, m), i // 3, i % 3)
        QTimer.singleShot(0, self._fit_recent)  # fewer rows of tiles -> room for more recent entries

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

    def _recent_changed(self) -> None:
        """A task finished: redo the list soon if Home is on screen (30 single videos: one redo, not 30),
        else when it is opened next."""
        self._recent_dirty = True
        if self._page is not None and self._scroll.isVisible():
            self._recent_timer.start()

    def on_activated(self) -> None:
        super().on_activated()
        if self._recent_dirty and self._page is not None:
            self._fill_recent()
        if self._comp_dirty and self._page is not None:
            self._fill_components()

    def _components_changed(self) -> None:
        self._comp_dirty = True
        if self._page is not None and self._scroll.isVisible():
            self._comp_timer.start()

    def _fill_recent(self) -> None:
        """Which files still exist is asked off the UI thread: a sleeping USB disk or a network folder can take
        seconds per question."""
        self._recent_dirty = False
        self._recent_gen += 1
        gen, entries = self._recent_gen, list(self.ctx.history.entries[:self._recent_rows])

        def check():
            out = []
            for e in entries:
                lp = from_portable(e.log)
                out.append((e, [o for o in e.output_paths() if o.exists()], lp if lp and lp.exists() else None))
            return out
        run_in_thread(check, lambda res: gen == self._recent_gen and self._show_recent(res))

    def _show_recent(self, rows: list) -> None:
        c = self.recent_card
        self._clear(c)
        c.add(label("Recent", "h2"))
        if not rows:
            c.add(EmptyState("history", "No recent activity", "Finished downloads and conversions show up here."))
            return
        for e, outs, log_file in rows:
            m = self.ctx.module(e.module_id)
            ok = e.state == JobState.DONE.value
            g = GlyphLabel("check" if ok else "error", 14, T.SUCCESS if ok else T.DANGER)
            g.setFixedWidth(22)
            title = label(e.title)
            title.setToolTip(e.title)
            title.setText(title.fontMetrics().elidedText(e.title, Qt.ElideRight, 380))
            meta = label(f"{m.title if m else e.module_id} · {ago(e.time)}" + ("" if ok else f" · {e.detail}"), "faint")
            # click the entry: open the file (or the log when it failed); one button for the folder
            target = outs[-1] if outs else log_file
            row = RecentRow(lambda p=target: open_file(p) if p else None)
            row.setToolTip("Open" if outs else ("Open log" if target else ""))
            r = hbox(g, vbox(title, meta, spacing=0), "stretch", spacing=8)
            if outs:
                r.addWidget(icon_button("folder", "Show in folder", lambda p=outs[-1]: open_in_explorer(p, True)))
            r.setContentsMargins(6, 2, 4, 2)
            row.setLayout(r)
            c.add(row)

    def _fill_components(self) -> None:
        self._comp_dirty = False
        c = self.comp_card
        self._clear(c)
        c.add(hbox(label("Updates", "h2"), "stretch",
                   icon_button("settings", "Open Settings › Updates", lambda: self.ctx.navigate.emit("settings:components"))))
        tools = [x for x in self.ctx.components.items if x.id != "app"]
        if all(x.installed and not x.update_available and not x.checking and x.id not in self.ctx.component_jobs
               and x.id not in self.ctx.component_failures for x in tools):
            # nothing to do: one line instead of four technical names (the list is under Settings › Updates)
            c.add(hbox(GlyphLabel("check", 13, T.SUCCESS), label("All up to date"), "stretch", spacing=8))
            tools = []
        for comp in tools:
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
            name = f"HyperLoader {app.ready_version}" if app.ready_version else "The update"
            self.update_banner.set(f"{name} is ready.", "info")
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
