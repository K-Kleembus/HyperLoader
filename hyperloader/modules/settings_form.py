"""Building blocks of the settings forms: one editor per setting (with its reset button), the cards that group
them, and the row of tab folders."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QGridLayout, QHBoxLayout, QLineEdit, QSpinBox, QWidget

from ..core import theme as T
from ..core.icons import icon
from ..core.module import ToolModule
from ..core.paths import OUTPUT_KEY
from ..core.settings import Field
from ..ui.widgets import Card, button, hbox, icon_button, label, retain_size, vbox
from ..ui.controls import PathPicker


def tab_folder_fields(modules) -> list[tuple["ToolModule", Field]]:
    """The save folders of all tabs (AI model folders are not output)."""
    return [(m, f) for m in modules if m.id != "settings" for f in m.settings_fields()
            if f.kind == "folder" and "model" not in f.key]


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
            if f.preview is not None and isinstance(w, QLineEdit):
                # placed under the field by form_card; follows every key press, before it is saved
                self.preview_label = label("", "faint", wrap=True)
                self.preview_label.setAccessibleName(f"{f.label} example")
                w.textChanged.connect(lambda *_: self._show_preview())
        self.editor = w
        if getattr(self, "preview_label", None) is not None:
            self._show_preview()
        expand = not isinstance(w, (QSpinBox, QCheckBox, QComboBox))
        lay.addWidget(w, 1 if expand else 0)
        if not expand:
            lay.addStretch(1)
        self.reset_btn = retain_size(icon_button("retry", "Reset to default", self._reset))
        lay.addWidget(self.reset_btn)
        self.reset_btn.setVisible(not s.is_default(f.key))
        s.changed.connect(self._on_changed)

    def _on_changed(self, key, _v) -> None:
        follows = self.f.kind == "folder" and key != self.f.key and self.ctx.settings.is_default(self.f.key)
        if key == OUTPUT_KEY and follows:  # a default folder inside the output folder moved along
            p = self.ctx.settings.get_path(self.f.key)
            self.editor.set_text(str(p) if p else "")
        if key == self.f.key:
            try:
                self.reset_btn.setVisible(not self.ctx.settings.is_default(key))
                # changed somewhere else ("Use the output folder everywhere", a toggle on a page): show it here
                self.editor.blockSignals(True)
                try:
                    self._show_value()
                finally:
                    self.editor.blockSignals(False)
            except RuntimeError:  # the editor is gone already
                pass

    def _show_preview(self) -> None:
        text = self.editor.text().strip() or str(self.f.default or "")
        try:
            example = self.f.preview(text)
        except Exception:  # noqa: BLE001 - a half-typed template must never break the page
            example = ""
        self.preview_label.setText(f"Example: {example}" if example else "")

    def _reset(self) -> None:
        self.ctx.settings.reset(self.f.key)
        self._show_value()

    def _show_value(self) -> None:
        s, f, w = self.ctx.settings, self.f, self.editor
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
            if getattr(self, "preview_label", None) is not None:  # signals may be blocked: update it here
                self._show_preview()


class TabFolders(QWidget):
    """Which tabs save somewhere else than the output folder – and one click to bring them all back."""

    def __init__(self, ctx) -> None:
        super().__init__()
        self.ctx = ctx
        self.text = label("", "muted", wrap=True)
        self.btn = button("Use the output folder everywhere", "retry", on_click=self._reset)
        lay = hbox(self.text, self.btn, spacing=T.GAP)
        lay.setStretch(0, 1)
        self.setLayout(lay)
        ctx.settings.changed.connect(self._on_setting)
        self.refresh()

    def custom(self) -> list[tuple[str, str]]:
        """(key, "YouTube (video)") of every tab folder that was set by hand."""
        out = []
        for m, f in tab_folder_fields(self.ctx.modules):
            if not self.ctx.settings.is_default(f.key):
                kind = f.label.replace(" folder", "").lower()
                out.append((f.key, m.title + (f" ({kind})" if f.label not in ("Folder", "Output folder") else "")))
        return out

    def _on_setting(self, key: str, _v) -> None:
        if key.endswith(("_dir", ".dir")):
            self.refresh()

    def refresh(self) -> None:
        own = self.custom()
        self.text.setText("Own folder: " + ", ".join(n for _, n in own) if own
                          else "All tabs save into the output folder.")
        self.btn.setVisible(bool(own))

    def _reset(self) -> None:
        own = self.custom()
        s = self.ctx.settings
        before = {key: s.get(key) for key, _ in own}
        for key in before:
            s.reset(key)

        def undo() -> None:
            for key, v in before.items():
                s.set(key, v)
        n = len(before)
        self.ctx.undoable.emit("All tabs use the output folder", f"{n} tab{'' if n == 1 else 's'} changed. "
                               "Files already saved stay where they are.", undo)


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
        preview = getattr(widget, "preview_label", None)
        if preview is not None:
            grid.addWidget(preview, r, 1)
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


def hbox_widget(*items) -> QWidget:
    """Row of widgets as one widget, left-aligned (for the control column of a form)."""
    w = QWidget()
    w.setObjectName("Transparent")
    w.setLayout(hbox(*items, "stretch"))
    return w
