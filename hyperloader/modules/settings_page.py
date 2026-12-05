"""Settings tab: auto-generated forms for every module + components and about."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QGridLayout, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
    QSpinBox, QStackedWidget, QWidget,
)

from ..core import theme as T
from ..core.components import AppComponent
from ..core.icons import icon
from ..core.module import ToolModule
from ..core.paths import APP_DIR, DATA_DIR, LOG_DIR, open_in_explorer
from ..core.settings import Field
from ..core.theme import ACCENT_BLUE
from ..ui.component_progress import ComponentProgress
from ..ui.job_list import open_log
from ..ui.widgets import Card, PathPicker, button, hbox, icon_button, label, page_container, retain_size, scroll, vbox
from ..version import APP_NAME, VERSION

GENERAL_FIELDS = [
    Field("general.start_tab", "Open on start", "choice", "home", section="App",
          choices=[("Home", "home"), ("YouTube", "youtube"), ("TikTok", "tiktok"), ("Spotify", "spotify"),
                   ("Apple Music", "applemusic"), ("Instrumentler", "instrumentler"), ("Last used tab", "last")]),
    Field("general.confirm_close", "Warn on close", "bool", True, section="App",
          help="Ask before quitting while downloads are still running."),
    Field("general.notifications", "Notifications", "choice", "smart", section="App",
          choices=[("In the app + Windows when in background", "smart"), ("In the app only", "app"), ("Off", "off")]),
    Field("general.log_days", "Keep logs for", "int", 30, minimum=1, maximum=365, section="Logs", unit="day"),
]

# shown on the "Updates" page under the component cards
UPDATE_FIELDS = [
    Field("updates.check_on_start", "Check for updates on start", "bool", True, section="Update settings"),
    Field("updates.repo", "Update channel", "text", "", section="Update settings",
          help="GitHub »owner/repo« that HyperLoader gets its own updates from. Empty = default."),
    Field("updates.token", "GitHub token", "secret", "", section="Update settings",
          help="Only needed for private update channels. Empty = taken from the signed-in GitHub CLI (gh)."),
]


def secret_edit(text: str = "") -> QLineEdit:
    """Line edit for confidential values: hidden, with an eye button to show/hide them."""
    w = QLineEdit(text)
    w.setEchoMode(QLineEdit.Password)
    act = w.addAction(icon("eye", T.TEXT_MUTED), QLineEdit.TrailingPosition)
    act.setToolTip("Show")

    def toggle() -> None:
        hidden = w.echoMode() == QLineEdit.Password
        w.setEchoMode(QLineEdit.Normal if hidden else QLineEdit.Password)
        act.setIcon(icon("eye_off" if hidden else "eye", T.TEXT_MUTED))
        act.setToolTip("Hide" if hidden else "Show")
    act.triggered.connect(toggle)
    return w


class FieldEditor(QWidget):
    """The control for one Field + a reset button (space is always reserved, so rows line up)."""

    def __init__(self, ctx, f: Field) -> None:
        super().__init__()
        self.ctx, self.f = ctx, f
        s = ctx.settings
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(T.GAP)
        v = s.get(f.key)
        if f.kind == "bool":
            w = QCheckBox()
            w.setChecked(bool(v))
            w.toggled.connect(lambda x: s.set(f.key, x))
        elif f.kind == "int":
            w = QSpinBox()
            w.setRange(f.minimum, f.maximum)
            w.setValue(int(v or 0))
            w.setFixedWidth(110)
            w.valueChanged.connect(lambda x: s.set(f.key, x))
            if f.unit:  # "30 days" / "1 day"
                def set_suffix(x: int, w=w, unit=f.unit) -> None:
                    w.setSuffix(f" {unit}" + ("" if x == 1 else "s"))
                set_suffix(w.value())
                w.valueChanged.connect(set_suffix)
        elif f.kind == "choice":
            w = QComboBox()
            for t, val in f.choices:
                w.addItem(t, val)
            w.setCurrentIndex(max(0, w.findData(v)))
            w.setMinimumWidth(320)
            w.currentIndexChanged.connect(lambda *_: s.set(f.key, w.currentData()))
        elif f.kind in ("folder", "file", "exe"):
            w = PathPicker("folder" if f.kind == "folder" else "file", f.file_filter,
                           placeholder="Use default" if not f.default_factory else "")
            p = s.get_path(f.key)
            w.set_text(str(p) if p else "")
            w.changed.connect(lambda t: s.set(f.key, t) if t else s.reset(f.key))
        else:
            w = secret_edit(str(v or "")) if f.kind == "secret" else QLineEdit(str(v or ""))
            w.setPlaceholderText(str(f.default or ""))
            w.editingFinished.connect(lambda: s.set(f.key, w.text().strip()))
        self.editor = w
        expand = not isinstance(w, (QSpinBox, QCheckBox, QComboBox))
        lay.addWidget(w, 1 if expand else 0)
        if not expand:
            lay.addStretch(1)
        self.reset_btn = retain_size(icon_button("retry", "Reset to default", self._reset))
        lay.addWidget(self.reset_btn)
        self.reset_btn.setVisible(not s.is_default(f.key))
        s.changed.connect(self._on_changed)

    def _on_changed(self, key, _v) -> None:
        if key == self.f.key:
            try:
                self.reset_btn.setVisible(not self.ctx.settings.is_default(key))
            except RuntimeError:
                pass

    def _reset(self) -> None:
        s, f, w = self.ctx.settings, self.f, self.editor
        s.reset(f.key)
        v = s.get(f.key)
        if isinstance(w, QCheckBox):
            w.setChecked(bool(v))
        elif isinstance(w, QSpinBox):
            w.setValue(int(v or 0))
        elif isinstance(w, QComboBox):
            w.setCurrentIndex(max(0, w.findData(v)))
        elif isinstance(w, PathPicker):
            p = s.get_path(f.key)
            w.set_text(str(p) if p else "")
        else:
            w.setText(str(v or ""))


def form_card(title: str, rows: list[tuple[str, QWidget, str]]) -> Card:
    """A card with a 2-column grid: fixed-width label column | control column. Help text sits under the control."""
    card = Card(padding=20, spacing=14)
    card.add(label(title, "h3"))
    grid = QGridLayout()
    grid.setHorizontalSpacing(16)
    grid.setVerticalSpacing(4)
    grid.setColumnMinimumWidth(0, T.LABEL_COL)
    grid.setColumnStretch(1, 1)
    r = 0
    for i, (text, widget, help_text) in enumerate(rows):
        if i:
            grid.setRowMinimumHeight(r, 10)  # gap between fields
            r += 1
        lb = label(text, "formlabel", wrap=True)
        lb.setFixedWidth(T.LABEL_COL)
        lb.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        grid.addWidget(lb, r, 0, Qt.AlignTop)
        grid.addWidget(widget, r, 1)
        r += 1
        if help_text:
            grid.addWidget(label(help_text, "faint", wrap=True), r, 1)
            r += 1
    card.body.addLayout(grid)
    return card


def build_form(ctx, fields: list[Field]) -> QWidget:
    """Render a list of fields grouped by section into cards."""
    host = QWidget()
    host.setObjectName("Transparent")
    lay = vbox(spacing=16)
    host.setLayout(lay)
    sections: dict[str, list[Field]] = {}
    for f in fields:
        sections.setdefault(f.section or "General", []).append(f)
    for name, fs in sections.items():
        lay.addWidget(form_card(name, [(f.label, FieldEditor(ctx, f), f.help) for f in fs]))
    lay.addStretch(1)
    return host


class SettingsModule(ToolModule):
    id = "settings"
    title = "Settings"
    icon = "settings"
    accent = ACCENT_BLUE
    show_in_tabs = False

    def settings_fields(self) -> list[Field]:
        return GENERAL_FIELDS + UPDATE_FIELDS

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
        self.sections: dict[str, int] = {}

        self._add("general", "General", "settings", self._general_page())
        for m in self.ctx.modules:
            if m is not self and m.settings_fields():
                self._add(m.id, m.title, m.icon, self._wrap(m.title, build_form(self.ctx, m.settings_fields())))
        self._add("components", "Updates", "package", self._components_page())
        self._add("about", "About", "info", self._about_page())
        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.nav.setCurrentRow(0)
        return page

    def _add(self, sid: str, title: str, ic: str, w: QWidget) -> None:
        it = QListWidgetItem(icon(ic, T.TEXT_MUTED, 36), "  " + title)
        self.nav.addItem(it)
        self.sections[sid] = self.stack.addWidget(w)

    def show_section(self, sid: str) -> None:
        self.page()
        if sid in self.sections:
            self.nav.setCurrentRow(self.sections[sid])

    def _wrap(self, title: str, body: QWidget, extra: QWidget | None = None) -> QWidget:
        inner, lay = page_container(spacing=18)
        head = hbox(label(title, "h1"), "stretch", extra)
        head.setAlignment(Qt.AlignVCenter)
        lay.addLayout(head)
        lay.addWidget(body, 1)
        return scroll(inner)

    # ---------------------------------------------------------------- general
    def _general_page(self) -> QWidget:
        body = build_form(self.ctx, GENERAL_FIELDS)
        folders = form_card("Folders", [
            ("App folder", hbox_widget(button("Open", "folder", on_click=lambda: open_in_explorer(APP_DIR))), ""),
            ("Settings & history", hbox_widget(button("Open", "folder", on_click=lambda: open_in_explorer(DATA_DIR)),
                                               button("Clear history", "clear", on_click=self._clear_history)),
             "Personal data. Leave it out when you share the app."),
            ("Logs", hbox_widget(button("Open", "folder", on_click=lambda: open_in_explorer(LOG_DIR))),
             "Every task writes its own log file, plus the app log hyperloader.log."),
        ])
        body.layout().insertWidget(body.layout().count() - 1, folders)
        return self._wrap("General", body)

    def _clear_history(self) -> None:
        if QMessageBox.question(self.page(), "Clear history",
                                "Remove all entries under “Recent” on the home page? Your files stay.") == QMessageBox.Yes:
            self.ctx.history.clear()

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
        self.ctx.components.changed.connect(self._fill_components)
        self.ctx.component_jobs_changed.connect(self._fill_components)
        self._fill_components()
        check = button("Check for updates", "retry", on_click=lambda: self.ctx.components.refresh_all(True))
        return self._wrap("Updates", host, check)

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
                status, role = f"Version {ready or 'update'} downloaded – restart to install", "accent"
            elif c.checking:
                status, role = "Checking …", "faint"
            elif not c.installed:
                status, role = "Not installed", "warning"
            elif c.update_available:
                status, role = f"Update: {c.installed_version} → {c.latest_version}", "accent"
            else:
                status, role = f"{c.installed_version or '?'}" + (" · up to date" if c.checked and c.latest_version else ""), "success"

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
            label("An app for YouTube and Spotify downloads, AI instrumentals and more.", "muted", wrap=True),
            label("Uses: yt-dlp · FFmpeg · Deno · uv · audio-separator · PyTorch · Qt (PySide6)", "faint", wrap=True),
        )
        host = QWidget()
        host.setObjectName("Transparent")
        host.setLayout(vbox(body, "stretch"))
        return self._wrap("About", host)


def hbox_widget(*items) -> QWidget:
    """Row of widgets as one widget, left-aligned (for the control column of a form)."""
    w = QWidget()
    w.setObjectName("Transparent")
    w.setLayout(hbox(*items, "stretch"))
    return w
