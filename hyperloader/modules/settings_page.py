"""Settings tab: General, Tab bar, Updates, About, then the settings of each tool (pinned ones listed, the rest under
"More tools") – forms are generated from the modules' fields (building blocks: ``settings_form.py``)."""
from __future__ import annotations

import subprocess

from PySide6.QtCore import QEvent, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QListWidget, QListWidgetItem, QStackedWidget, QWidget

from ..core import integration, sync, tabs
from ..core import theme as T
from ..core.auto_sync import INTERVAL_FIELD
from ..core.components import AppComponent
from ..core.errors import friendly
from ..core.icons import icon
from ..core.module import ToolModule
from ..core.paths import (
    APP_DIR, DATA_DIR, DEFAULT_OUTPUT_DIR, LOG_DIR, OUTPUT_KEY, UNINSTALLER, open_in_explorer, output_root,
)
from ..core.settings import Field
from ..core.theme import ACCENT_BLUE
from ..ui.component_progress import ComponentProgress
from ..ui.job_list import open_log
from ..ui.tab_bar_editor import SECTIONS as TOOL_SECTIONS, TabBarEditor
from ..ui.widgets import Card, ClickableCard, GlyphLabel, IconTile, button, hbox, label, page_container, scroll, vbox
from ..ui.dialogs import confirm
from ..version import APP_NAME, VERSION
from .settings_form import FieldEditor, TabFolders, build_form, form_card, hbox_widget


def general_fields(modules) -> list[Field]:
    starts = [("Home", "home"), *[(m.title, m.id) for m in tabs.tools(modules)], ("Last used tab", "last")]
    return [
        Field("general.start_tab", "Open on start", "choice", "home", section="App", choices=starts),
        Field("general.confirm_close", "Warn on close", "bool", True, section="App",
              help="Ask before quitting while downloads are still running."),
        Field("general.sync_on_start", "Sync on start", "bool", True, section="App",
              help="Downloads what's new in synced links."),
        INTERVAL_FIELD,
        Field("general.warn_duplicates", "Warn about repeat downloads", "bool", True, section="App",
              help="Asks before downloading a video that's already saved."),
        Field("general.notifications", "Notifications", "choice", "smart", section="App",
              choices=[("In the app + Windows when in background", "smart"), ("In the app only", "app"), ("Off", "off")]),
        Field("general.log_days", "Keep logs for", "int", 30, minimum=1, maximum=365, section="Logs", unit="day"),
    ]


# top of the "Folders" card: every tab's default folder is a subfolder of this one
OUTPUT_FIELD = Field(OUTPUT_KEY, "Output folder", "folder", section="Folders",
                     default_factory=lambda: str(DEFAULT_OUTPUT_DIR))


# "Windows integration" card on the General page (applied by app.py when they change)
INTEGRATION_FIELDS = [
    Field(integration.PROTOCOL_KEY, "Links from the browser", "bool", False, section="Windows integration",
          help="Lets your browser send links to HyperLoader. They're only filled in, not downloaded."),
    Field(integration.SEND_TO_KEY, "“Send to” menu", "bool", False, section="Windows integration",
          help="Adds HyperLoader to “Send to” in Explorer's right-click menu."),
]


# shown on the "Updates" page under the component cards
UPDATE_FIELDS = [
    Field("updates.check_on_start", "Check for updates on start", "bool", True, section="Update settings"),
    Field("updates.repo", "Update channel", "text", "", section="Update settings",
          help="GitHub “owner/repo” that HyperLoader gets its own updates from. Empty = default."),
    Field("updates.token", "GitHub token", "secret", "", section="Update settings",
          help="Only needed for private update channels."),
]


class SettingsModule(ToolModule):
    id = "settings"
    title = "Settings"
    icon = "settings"
    accent = ACCENT_BLUE
    show_in_tabs = False

    def settings_fields(self) -> list[Field]:
        self.general = general_fields(self.ctx.modules)
        return self.general + [OUTPUT_FIELD] + INTEGRATION_FIELDS + UPDATE_FIELDS + [tabs.FIELD, sync.FIELD]

    # Navigation: the app's own pages first (fixed places), then the tools – only the ones in the tab bar, in the same
    # order, plus one "More tools" entry for the rest (same split as the tab bar and its "More" tab).
    FIXED_SECTIONS = [("general", "General", "settings"), ("tabbar", "Tab bar", "pin"),
                      ("components", "Updates", "package"), ("about", "About", "info")]
    MORE_TOOLS = "more-tools"

    def build_page(self) -> QWidget:
        page, lay = page_container(margins=(0, 0, 0, 0), spacing=0)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        lay.addLayout(row)

        self.nav = QListWidget()
        self.nav.setFixedWidth(240)
        self.nav.setIconSize(QSize(22, 22))
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.nav.setStyleSheet(f"QListWidget {{ background: {T.SIDEBAR_BG}; padding: 20px 12px; }}")
        self.stack = QStackedWidget()
        row.addWidget(self.nav)
        row.addWidget(self.stack, 1)

        self.tool_modules = {m.id: m for m in self.ctx.modules
                             if m is not self and not m.is_site and (m.settings_fields() or m.id == "download")}
        # sites (YouTube, Spotify …) are listed on the Download page, each with a page of its own below it
        self.site_modules = {m.id: m for m in self.ctx.modules if m.is_site and m.settings_fields()}
        self.pages: dict[str, QWidget] = {}         # built on first visit: opening Settings stays fast
        self.back_buttons: dict[str, QWidget] = {}  # "‹ More tools" on pages of tools that aren't pinned
        self.current = "general"
        self._fill_nav()
        self.nav.currentItemChanged.connect(self._on_nav)
        self.ctx.settings.changed.connect(self._on_setting)
        self._open("general")
        return page

    # ---------------------------------------------------------------- navigation
    def _nav_tools(self) -> tuple[list[ToolModule], list[ToolModule]]:
        """(tools and sites with settings in the tab bar – in its order, the other tools with settings – catalog order;
        sites that aren't pinned are listed on the Download page)"""
        pinned = [m for m in tabs.pinned(self.ctx.modules) if m.id in self.tool_modules or m.id in self.site_modules]
        listed = {m.id for m in tabs.tools(self.ctx.modules)}
        pinned += [m for m in self.tool_modules.values() if m.id not in listed]  # not pinnable: always listed
        rest = [m for m in self.tool_modules.values() if m not in pinned]
        return pinned, rest

    def _fill_nav(self) -> None:
        self.nav.blockSignals(True)
        self.nav.clear()
        for sid, title, ic in self.FIXED_SECTIONS:
            self._nav_item(sid, title, ic)
        pinned, rest = self._nav_tools()
        head = QListWidgetItem("TOOLS")
        head.setFlags(Qt.NoItemFlags)  # a heading: not selectable, skipped by the arrow keys
        f = head.font()
        f.setPointSizeF(f.pointSizeF() * 0.8)
        f.setBold(True)
        f.setLetterSpacing(f.SpacingType.PercentageSpacing, 110)
        head.setFont(f)
        head.setForeground(QColor(T.TEXT_FAINT))
        self.nav.addItem(head)
        for m in pinned:
            self._nav_item(m.id, m.title, m.icon)
        if rest:
            self._nav_item(self.MORE_TOOLS, "More tools", "apps")
        self._select_nav()
        self.nav.blockSignals(False)

    def _nav_item(self, sid: str, title: str, ic: str) -> None:
        it = QListWidgetItem(icon(ic, T.TEXT_MUTED, 36), "  " + title)
        it.setData(Qt.UserRole, sid)
        self.nav.addItem(it)

    def _nav_id(self, sid: str) -> str:
        """The navigation entry a page belongs to: tools that aren't pinned live under "More tools",
        sites under Download."""
        pinned = {m.id for m in self._nav_tools()[0]}
        if sid in self.site_modules and sid not in pinned:
            sid = "download"
        if sid in self.tool_modules and sid not in pinned:
            return self.MORE_TOOLS
        return sid

    def _update_back(self, sid: str) -> None:
        """The breadcrumb above a page shows while the page has no navigation entry of its own."""
        b = self.back_buttons.get(sid)
        if b is not None:
            b.setVisible(self._nav_id(sid) != sid)

    def _select_nav(self) -> None:
        want = self._nav_id(self.current)
        for i in range(self.nav.count()):
            if self.nav.item(i).data(Qt.UserRole) == want:
                blocked = self.nav.blockSignals(True)
                self.nav.setCurrentRow(i)
                self.nav.blockSignals(blocked)
                return
        blocked = self.nav.blockSignals(True)
        self.nav.setCurrentRow(-1)  # no entry of its own: mark none rather than the one before
        self.nav.blockSignals(blocked)

    def _on_nav(self, item: QListWidgetItem | None, _prev=None) -> None:
        if item is not None and item.data(Qt.UserRole):
            self._open(item.data(Qt.UserRole))

    def _open(self, sid: str) -> None:
        if sid == self.MORE_TOOLS and not self._nav_tools()[1]:  # every tool pinned: nothing would be listed
            sid = "tabbar"
        w = self.pages.get(sid)
        if w is None:
            w = self._build_section(sid)
            if w is None:
                return
            self.pages[sid] = w
            self.stack.addWidget(w)
        self.current = sid
        self._update_back(sid)
        self.stack.setCurrentWidget(w)
        self._select_nav()

    def _build_section(self, sid: str) -> QWidget | None:
        builders = {"general": self._general_page, "tabbar": self._tabbar_page, "components": self._components_page,
                    "about": self._about_page, self.MORE_TOOLS: self._more_tools_page}
        if sid in builders:
            return builders[sid]()
        if sid == "download" and sid in self.tool_modules:
            return self._download_page(self.tool_modules[sid])
        if sid in self.site_modules:
            return self._site_page(self.site_modules[sid])
        m = self.tool_modules.get(sid)
        return self._tool_page(m) if m else None

    def _on_setting(self, key: str, _v) -> None:
        if key != tabs.KEY:
            return
        try:
            self._fill_nav()
        except RuntimeError:  # app closing
            return
        old = self.pages.pop(self.MORE_TOOLS, None)  # its list of tools changed: rebuild on the next visit
        if old is not None:
            if self.current == self.MORE_TOOLS:
                self.stack.removeWidget(old)
                old.deleteLater()
                if self._nav_tools()[1]:
                    self._open(self.MORE_TOOLS)
                else:  # everything pinned now: nothing left to show here
                    self._open("tabbar")
            else:
                self.stack.removeWidget(old)
                old.deleteLater()
        self._update_back(self.current)

    def show_section(self, sid: str) -> None:
        self.page()
        self._open(sid)

    def _wrap(self, title: str, body: QWidget, extra: QWidget | None = None, back: QWidget | None = None) -> QWidget:
        inner, lay = page_container(spacing=18)
        head = hbox(label(title, "h1"), "stretch", extra)
        head.setAlignment(Qt.AlignVCenter)
        if back is not None:  # breadcrumb right above the title: where this page sits, one click back up
            lay.addLayout(vbox(hbox(back, "stretch"), head, spacing=2))
        else:
            lay.addLayout(head)
        lay.addWidget(body, 1)
        return scroll(inner)

    # ---------------------------------------------------------------- tab bar and tools
    def _tabbar_page(self) -> QWidget:
        return self._wrap("Tab bar", TabBarEditor(self.ctx))

    def _tool_page(self, m: ToolModule) -> QWidget:
        back = button("More tools", "back", kind="ghost", on_click=lambda: self._open(self.MORE_TOOLS))
        self.back_buttons[m.id] = back
        open_btn = button(f"Open {m.title}", "open", kind="ghost", on_click=lambda: self.ctx.navigate.emit(m.id))
        return self._wrap(m.title, self._form(m), open_btn, back=back)

    def _form(self, m: ToolModule) -> QWidget:
        """The module's settings, below its own header widget if it has one."""
        form = build_form(self.ctx, m.settings_fields())
        head = m.settings_header()
        if head is None:
            return form
        host = QWidget()
        host.setObjectName("Transparent")
        host.setLayout(vbox(head, form, spacing=16))
        return host

    def _download_page(self, m: ToolModule) -> QWidget:
        """The sites the Download tab hands links to – each with its own folders, cookies and options."""
        back = button("More tools", "back", kind="ghost", on_click=lambda: self._open(self.MORE_TOOLS))
        self.back_buttons[m.id] = back
        open_btn = button(f"Open {m.title}", "open", kind="ghost", on_click=lambda: self.ctx.navigate.emit(m.id))
        host = QWidget()
        host.setObjectName("Transparent")
        lay = vbox(spacing=T.GAP)
        host.setLayout(lay)
        lay.addWidget(label("Every site has its own folders, cookies and download settings.", "muted", wrap=True))
        sites = list(self.site_modules.values())
        for cat, title in (("video", "Video & social"), ("music", "Music")):
            items = [s for s in sites if s.category == cat and s.id != "web"]
            if items:
                lay.addSpacing(8)
                lay.addWidget(label(title, "h3"))
                for s in items:
                    lay.addWidget(self._tool_row(s))
        if "web" in self.site_modules:
            lay.addSpacing(8)
            lay.addWidget(label("Everything else", "h3"))
            lay.addWidget(self._tool_row(self.site_modules["web"]))
        lay.addStretch(1)
        return self._wrap(m.title, host, open_btn, back=back)

    def _site_page(self, m: ToolModule) -> QWidget:
        back = button("Download", "back", kind="ghost", on_click=lambda: self._open("download"))
        self.back_buttons[m.id] = back
        open_btn = button(f"Open {m.title}", "open", kind="ghost", on_click=lambda: self.ctx.navigate.emit(m.id))
        return self._wrap(m.title, self._form(m), open_btn, back=back)

    def _more_tools_page(self) -> QWidget:
        host = QWidget()
        host.setObjectName("Transparent")
        lay = vbox(spacing=T.GAP)
        host.setLayout(lay)
        lay.addWidget(label("Tools that aren't in the tab bar.", "muted", wrap=True))
        rest = self._nav_tools()[1]
        for cat, title in TOOL_SECTIONS:
            items = [m for m in rest if m.category == cat]
            if not items:
                continue
            lay.addSpacing(8)
            lay.addWidget(label(title, "h3"))
            for m in items:
                lay.addWidget(self._tool_row(m))
        lay.addStretch(1)
        edit = button("Edit tab bar", "pin", kind="ghost", on_click=lambda: self._open("tabbar"))
        return self._wrap("More tools", host, edit)

    def _tool_row(self, m: ToolModule) -> QWidget:
        card = ClickableCard(padding=16, spacing=0)
        card.setToolTip(f"Settings for {m.title}")
        desc = label(m.description, "muted", wrap=True)
        text = vbox(label(m.title, "h3"), desc, spacing=2)
        row = hbox(IconTile(m.icon, 36, m.accent), text, GlyphLabel("chevron_right", 16, T.TEXT_FAINT), spacing=14)
        row.setStretch(1, 1)
        row.setAlignment(Qt.AlignVCenter)
        card.add(row)
        card.clicked.connect(lambda: self._open(m.id))
        return card

    # ---------------------------------------------------------------- general
    def _general_page(self) -> QWidget:
        body = build_form(self.ctx, self.general)
        folders = form_card("Folders", [
            ("Output folder", FieldEditor(self.ctx, OUTPUT_FIELD),
             "Every tab saves into its own subfolder."),
            ("Tab folders", TabFolders(self.ctx), ""),
            ("App folder", hbox_widget(button("Open", "folder", on_click=lambda: open_in_explorer(APP_DIR))), ""),
            ("Settings & history", hbox_widget(button("Open", "folder", on_click=lambda: open_in_explorer(DATA_DIR)),
                                               button("Clear history", "clear", on_click=self._clear_history)),
             "Personal data. Leave it out when you share the app."),
            ("Logs", hbox_widget(button("Open", "folder", on_click=lambda: open_in_explorer(LOG_DIR))),
             "Every task writes its own log file, plus the app log hyperloader.log."),
        ])
        body.layout().insertWidget(1, folders)  # right under "App": where things are saved is asked most
        body.layout().insertWidget(body.layout().count() - 1, self._integration_card())
        return self._wrap("General", body)

    def _integration_card(self) -> Card:
        browser, send_to = INTEGRATION_FIELDS
        self.copy_btn = button("Copy address", "copy", on_click=self._copy_bookmarklet)
        card = form_card("Windows integration", [
            (browser.label, FieldEditor(self.ctx, browser), browser.help),
            ("Bookmark button", hbox_widget(self.copy_btn),
             "Paste this as a bookmark's address. Clicking the bookmark sends the current page to HyperLoader."),
            (send_to.label, FieldEditor(self.ctx, send_to), send_to.help),
        ])
        self.ctx.settings.changed.connect(self._on_integration)
        self._on_integration(browser.key, self.ctx.settings.get(browser.key))
        return card

    def _on_integration(self, key: str, value) -> None:
        if key == integration.PROTOCOL_KEY:
            self.copy_btn.setEnabled(bool(value))
            self.copy_btn.setToolTip("" if value else "Switch on “Links from the browser” first")

    def _copy_bookmarklet(self) -> None:
        QGuiApplication.clipboard().setText(integration.BOOKMARKLET)
        self.ctx.notify.emit("Bookmark address copied", "Paste it as the address of a new bookmark.", "success")

    def _clear_history(self) -> None:
        old = self.ctx.history.clear()
        if old:  # no "Are you sure?": undone with one click instead
            self.ctx.undoable.emit("History cleared", "Your files stay.", lambda: self.ctx.history.restore(old))

    # ---------------------------------------------------------------- components
    def _components_page(self) -> QWidget:
        host = QWidget()
        host.setObjectName("Transparent")
        lay = vbox(spacing=16)
        host.setLayout(lay)
        self.comp_cards = QWidget()
        self.comp_cards.setObjectName("Transparent")
        self.comp_cards_lay = vbox(spacing=T.GAP)
        self.comp_cards.setLayout(self.comp_cards_lay)
        lay.addWidget(self.comp_cards)
        form = build_form(self.ctx, UPDATE_FIELDS)
        form.layout().takeAt(form.layout().count() - 1)  # drop the trailing stretch
        lay.addWidget(form)
        lay.addStretch(1)
        # many signals in a row (start-up checks every component): rebuilt once, and only while it can be seen
        self._comp_timer = QTimer(host, singleShot=True, interval=80, timeout=self._fill_components_if_shown)
        self.ctx.components.changed.connect(self._comp_timer.start)
        self.ctx.component_jobs_changed.connect(self._comp_timer.start)
        self._comp_dirty = False
        self._fill_components()
        check = button("Check for updates", "retry", on_click=lambda: self.ctx.components.refresh_all(True))
        return self._wrap("Updates", host, check)

    def _fill_components_if_shown(self) -> None:
        if self.comp_cards.isVisible():
            self._fill_components()
        else:
            self._comp_dirty = True  # rebuilt when it is shown again (see showEvent filter below)
            self.comp_cards.installEventFilter(self)

    def eventFilter(self, obj, ev):  # noqa: N802
        if obj is getattr(self, "comp_cards", None) and ev.type() == QEvent.Show and self._comp_dirty:
            self._comp_dirty = False
            obj.removeEventFilter(self)
            QTimer.singleShot(0, self._fill_components)
        return super().eventFilter(obj, ev)

    def _fill_components(self) -> None:
        lay = self.comp_cards_lay
        while lay.count():
            w = lay.takeAt(0).widget()
            if w:
                w.hide()
                w.deleteLater()
        for c in self.ctx.components.items:
            job = self.ctx.component_jobs.get(c.id)
            failed = self.ctx.component_failures.get(c.id)
            ready = c.ready_version if isinstance(c, AppComponent) else None
            if job is not None:
                status, role = job.title.split(" ")[0] + " …", "accent"
            elif isinstance(c, AppComponent) and c.has_pending:
                status, role = f"Version {ready or 'update'} downloaded. Restart required", "accent"
            elif c.checking:
                status, role = "Checking …", "faint"
            elif not c.installed:
                status, role = "Not installed", "warning"
            elif c.update_available:
                status, role = f"Update: {c.installed_version} → {c.latest_version}", "accent"
            else:
                status, role = (c.installed_version or "Installed") + (" · up to date" if c.checked and c.latest_version else ""), "success"

            actions = QWidget()
            actions.setObjectName("Transparent")
            actions.setFixedHeight(T.CONTROL_H)  # same header height whether or not there are buttons
            a_lay = hbox(spacing=T.GAP)
            actions.setLayout(a_lay)
            if job is not None:  # step text, bar and cancel right in the header row
                a_lay.addWidget(ComponentProgress(job))
            elif c.can_update() and not isinstance(c, AppComponent):
                auto = QCheckBox("Automatic")
                auto.setToolTip("Update automatically when a new version is released")
                auto.setChecked(c.auto_update)
                auto.toggled.connect(lambda x, c=c: self.ctx.settings.set(f"components.{c.id}.auto_update", x))
                a_lay.addWidget(auto)
            if job is not None:
                pass
            elif isinstance(c, AppComponent) and c.has_pending:
                a_lay.addWidget(button("Restart now", "retry", "primary", on_click=self.ctx.restart_for_update))
            elif not c.installed and c.can_install():
                hint = c.install_size_hint()
                a_lay.addWidget(button(f"Install · {hint}" if hint else "Install", "download", "primary",
                                       on_click=lambda c=c: self.ctx.run_component_job(c, install=True)))
            elif c.update_available:
                a_lay.addWidget(button("Update", "update", "primary", on_click=lambda c=c: self.ctx.run_component_job(c)))

            card = Card(padding=18, spacing=4)
            head = hbox(label(c.name, "h3"), label(status, role), "stretch", actions, spacing=12)
            head.setAlignment(Qt.AlignVCenter)
            card.add(head)
            if job is None and failed is not None:
                card.add(hbox(label(f"{'Install' if failed.title.startswith('Install') else 'Update'} failed: {failed.error}",
                                    "danger", wrap=True),
                              "stretch", button("Open log", "log", kind="ghost", on_click=lambda j=failed: open_log(j)),
                              spacing=8))
            if c.description:
                card.add(label(c.description, "muted", wrap=True))
            path = c.locate()
            if path and not isinstance(c, AppComponent):
                card.add(label(str(path), "faint", selectable=True))
            if c.error:
                card.add(label(c.error, "faint" if isinstance(c, AppComponent) else "danger", wrap=True))
            lay.addWidget(card)

    # ---------------------------------------------------------------- about
    def _about_page(self) -> QWidget:
        body = Card(padding=20, spacing=10).add(
            label(f"{APP_NAME} {VERSION}", "h2"),
            label("Downloads from 1000+ sites, plus AI tools for audio and video.", "muted", wrap=True),
            label("Uses: yt-dlp · FFmpeg · Deno · uv · audio-separator · PyTorch · Qt (PySide6)", "faint", wrap=True),
        )
        items = [body]
        if UNINSTALLER.is_file():  # release builds only (installed or portable)
            row = hbox(vbox(label("Uninstall", "h3"),
                            label("Removes HyperLoader from this computer. Your downloads stay.", "muted"),
                            spacing=4),
                       "stretch", button("Uninstall", "delete", "danger", on_click=self._uninstall), spacing=12)
            row.setAlignment(Qt.AlignVCenter)
            items.append(Card(padding=20, spacing=10).add(row))
        host = QWidget()
        host.setObjectName("Transparent")
        host.setLayout(vbox(*items, "stretch"))
        return self._wrap("About", host)

    def _uninstall(self) -> None:
        busy = self.ctx.busy()
        text = (f"{busy} task{'' if busy == 1 else 's'} still running. {'It' if busy == 1 else 'They'}'ll be canceled.\n\n"
                if busy else "") + f"HyperLoader closes and is removed. Your downloads stay in {output_root()}."
        if not confirm(self.page(), "Uninstall HyperLoader?", text, "Uninstall", "Cancel"):
            return
        try:  # waits for this app to close, then removes only HyperLoader's own files
            subprocess.Popen([str(UNINSTALLER), "/uninstall", str(APP_DIR), "/confirmed"], close_fds=True,
                             creationflags=0x00000008 | 0x00000200)  # detached: it outlives this app
        except OSError as e:
            self.ctx.notify.emit("Couldn't start the uninstaller", friendly(e), "error")
            return
        self.ctx.uninstalling = True
        self.ctx.window.close()
