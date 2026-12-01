"""Settings tab: auto-generated forms for every module + components and about."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QGridLayout, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
    QSpinBox, QStackedWidget, QWidget,
)

from ..core import theme as T
from ..core.components import AppComponent
from ..core.icons import icon
from ..core.logs import cleanup_old_logs
from ..core.module import ToolModule
from ..core.paths import APP_DIR, DATA_DIR, LOG_DIR, open_in_explorer
from ..core.settings import Field
from ..core.theme import ACCENT_BLUE
from ..ui.job_list import JobList
from ..ui.widgets import Card, PathPicker, button, hbox, icon_button, label, page_container, retain_size, scroll, vbox
from ..version import APP_NAME, VERSION

GENERAL_FIELDS = [
    Field("general.start_tab", "Beim Start öffnen", "choice", "home", section="Programm",
          choices=[("Home", "home"), ("Zuletzt benutzten Tab", "last")]),
    Field("general.confirm_close", "Warnen beim Schließen", "bool", True, section="Programm",
          help="Nachfragen, wenn beim Beenden noch Downloads oder andere Aufgaben laufen."),
    Field("general.notifications", "Benachrichtigungen", "choice", "smart", section="Programm",
          choices=[("Im Programm + Windows, wenn im Hintergrund", "smart"), ("Nur im Programm", "app"), ("Aus", "off")]),
    Field("updates.check_on_start", "Beim Start nach Updates suchen", "bool", True, section="Updates"),
    Field("updates.repo", "Update-Kanal", "text", "", section="Updates",
          help="GitHub »owner/repo«, von dem HyperLoader selbst Updates bezieht. Leer = Standard."),
    Field("updates.token", "GitHub-Token", "text", "", section="Updates",
          help="Nur für private Update-Kanäle nötig. Leer = automatisch vom angemeldeten GitHub CLI (gh)."),
    Field("general.log_days", "Logs aufbewahren (Tage)", "int", 30, minimum=1, maximum=365, section="Logs",
          help="Ältere Logdateien werden beim Start automatisch gelöscht."),
]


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
        elif f.kind == "choice":
            w = QComboBox()
            for t, val in f.choices:
                w.addItem(t, val)
            w.setCurrentIndex(max(0, w.findData(v)))
            w.setMinimumWidth(320)
            w.currentIndexChanged.connect(lambda *_: s.set(f.key, w.currentData()))
        elif f.kind in ("folder", "file", "exe"):
            w = PathPicker("folder" if f.kind == "folder" else "file", f.file_filter,
                           placeholder="Standard verwenden" if not f.default_factory else "")
            p = s.get_path(f.key)
            w.set_text(str(p) if p else "")
            w.changed.connect(lambda t: s.set(f.key, t) if t else s.reset(f.key))
        else:
            w = QLineEdit(str(v or ""))
            w.setPlaceholderText(str(f.default or ""))
            if f.kind == "secret":
                w.setEchoMode(QLineEdit.PasswordEchoOnEdit)
            w.editingFinished.connect(lambda: s.set(f.key, w.text().strip()))
        self.editor = w
        expand = not isinstance(w, (QSpinBox, QCheckBox, QComboBox))
        lay.addWidget(w, 1 if expand else 0)
        if not expand:
            lay.addStretch(1)
        self.reset_btn = retain_size(icon_button("retry", "Auf Standard zurücksetzen", self._reset))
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
        sections.setdefault(f.section or "Allgemein", []).append(f)
    for name, fs in sections.items():
        lay.addWidget(form_card(name, [(f.label, FieldEditor(ctx, f), f.help) for f in fs]))
    lay.addStretch(1)
    return host


class SettingsModule(ToolModule):
    id = "settings"
    title = "Einstellungen"
    icon = "settings"
    accent = ACCENT_BLUE
    show_in_tabs = False

    def settings_fields(self) -> list[Field]:
        return GENERAL_FIELDS

    def build_page(self) -> QWidget:
        page, lay = page_container(margins=(0, 0, 0, 0), spacing=0)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        lay.addLayout(row)

        self.nav = QListWidget()
        self.nav.setFixedWidth(240)
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.nav.setStyleSheet(f"QListWidget {{ background: {T.BG_DEEP}; padding: 20px 12px; }}")
        self.stack = QStackedWidget()
        row.addWidget(self.nav)
        row.addWidget(self.stack, 1)
        self.sections: dict[str, int] = {}

        self._add("general", "Allgemein", "settings", self._general_page())
        for m in self.ctx.modules:
            if m is not self and m.settings_fields():
                self._add(m.id, m.title, m.icon, self._wrap(m.title, build_form(self.ctx, m.settings_fields())))
        self._add("components", "Komponenten & Updates", "package", self._components_page())
        self._add("about", "Über", "info", self._about_page())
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
        folders = form_card("Ordner", [
            ("Programmordner", hbox_widget(button("Öffnen", "folder", on_click=lambda: open_in_explorer(APP_DIR))), ""),
            ("Einstellungen & Verlauf", hbox_widget(button("Öffnen", "folder", on_click=lambda: open_in_explorer(DATA_DIR))),
             "Persönliche Daten. Beim Weitergeben des Programms einfach weglassen."),
            ("Logs", hbox_widget(button("Öffnen", "folder", on_click=lambda: open_in_explorer(LOG_DIR)),
                                 button("Alte jetzt löschen", "delete", on_click=self._cleanup_logs)),
             "Jede Aufgabe schreibt eine eigene Logdatei, dazu das Programm-Log hyperloader.log."),
        ])
        body.layout().insertWidget(body.layout().count() - 1, folders)
        return self._wrap("Allgemein", body)

    def _cleanup_logs(self) -> None:
        days = int(self.ctx.settings.get("general.log_days") or 30)
        if QMessageBox.question(self._page, "Logs löschen", f"Alle Logs löschen, die älter als {days} Tage sind?") \
                == QMessageBox.Yes:
            n = cleanup_old_logs(days)
            self.ctx.notify.emit("Logs aufgeräumt", f"{n} alte Logdateien gelöscht.", "success")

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
        lay.addSpacing(8)
        lay.addWidget(label("Aufgaben", "h2"))
        jl = JobList(self.ctx.system_queue, "update", "Keine laufenden Updates", "Updates und Installationen erscheinen hier.")
        jl.setMinimumHeight(200)
        lay.addWidget(jl)
        self.ctx.components.changed.connect(self._fill_components)
        self._fill_components()
        check = button("Nach Updates suchen", "retry", on_click=lambda: self.ctx.components.refresh_all(True))
        return self._wrap("Komponenten & Updates", host, check)

    def _fill_components(self) -> None:
        lay = self.comp_cards_lay
        while lay.count():
            w = lay.takeAt(0).widget()
            if w:
                w.deleteLater()
        for c in self.ctx.components.items:
            if c.checking:
                status, role = "Prüfe …", "faint"
            elif not c.installed:
                status, role = "Nicht installiert", "warning"
            elif c.update_available:
                status, role = f"Update: {c.installed_version} → {c.latest_version}", "accent"
            else:
                status, role = f"{c.installed_version or '?'}" + (" · aktuell" if c.checked and c.latest_version else ""), "success"

            actions = QWidget()
            actions.setObjectName("Transparent")
            actions.setFixedHeight(T.CONTROL_H)  # same header height whether or not there are buttons
            a_lay = hbox(spacing=T.GAP)
            actions.setLayout(a_lay)
            if c.can_update() and not isinstance(c, AppComponent):
                auto = QCheckBox("Automatisch")
                auto.setToolTip("Beim Start automatisch aktualisieren, wenn eine neue Version da ist")
                auto.setChecked(c.auto_update)
                auto.toggled.connect(lambda x, c=c: self.ctx.settings.set(f"components.{c.id}.auto_update", x))
                a_lay.addWidget(auto)
            if not c.installed and c.can_install():
                hint = c.install_size_hint()
                a_lay.addWidget(button(f"Installieren · {hint}" if hint else "Installieren", "download", "primary",
                                       on_click=lambda c=c: self.ctx.run_component_job(c, install=True)))
            elif c.update_available:
                a_lay.addWidget(button("Aktualisieren", "update", "primary", on_click=lambda c=c: self.ctx.run_component_job(c)))
            elif c.installed and c.can_update() and not isinstance(c, AppComponent):
                a_lay.addWidget(button("Aktualisieren", "retry", on_click=lambda c=c: self.ctx.run_component_job(c)))

            card = Card(padding=18, spacing=4)
            head = hbox(label(c.name, "h3"), label(status, role), "stretch", actions, spacing=12)
            head.setAlignment(Qt.AlignVCenter)
            card.add(head)
            card.add(label(c.description, "muted", wrap=True))
            path = c.locate()
            if isinstance(c, AppComponent) and not c.can_update():
                card.add(label("Programm-Updates gibt es nur in der weitergegebenen Version mit eingetragenem Update-Kanal.",
                               "faint", wrap=True))
            elif path and not isinstance(c, AppComponent):
                card.add(label(str(path), "faint", selectable=True))
            if c.error:
                card.add(label(c.error, "faint" if isinstance(c, AppComponent) else "danger", wrap=True))
            lay.addWidget(card)

    # ---------------------------------------------------------------- about
    def _about_page(self) -> QWidget:
        body = Card(padding=20, spacing=10).add(
            label(f"{APP_NAME} {VERSION}", "h2"),
            label("Ein Programm für YouTube-Downloads, KI-Instrumentals und mehr. "
                  "Alles liegt im Programmordner – zum Weitergeben einfach den Ordner zippen.", "muted", wrap=True),
            label("Verwendet: yt-dlp · FFmpeg · Deno · uv · audio-separator · PyTorch · Qt (PySide6)", "faint", wrap=True),
            label(f"Programmordner: {APP_DIR}", "faint", selectable=True),
        )
        host = QWidget()
        host.setObjectName("Transparent")
        host.setLayout(vbox(body, "stretch"))
        return self._wrap("Über", host)


def hbox_widget(*items) -> QWidget:
    """Row of widgets as one widget, left-aligned (for the control column of a form)."""
    w = QWidget()
    w.setObjectName("Transparent")
    w.setLayout(hbox(*items, "stretch"))
    return w
