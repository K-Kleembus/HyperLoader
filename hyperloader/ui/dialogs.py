"""Questions whose buttons say what they do ("Quit" / "Keep running") instead of Yes / No."""
from __future__ import annotations

from PySide6.QtWidgets import QMessageBox, QWidget


def confirm_box(parent: QWidget | None, title: str, text: str, yes: str, no: str = "Cancel") -> QMessageBox:
    """A question whose buttons say what they do ("Quit" / "Keep running") instead of Yes / No."""
    box = QMessageBox(QMessageBox.Question, title, text, QMessageBox.NoButton, parent)
    box.setDefaultButton(box.addButton(yes, QMessageBox.AcceptRole))
    box.setEscapeButton(box.addButton(no, QMessageBox.RejectRole))
    return box


def confirm(parent: QWidget | None, title: str, text: str, yes: str, no: str = "Cancel") -> bool:
    box = confirm_box(parent, title, text, yes, no)
    box.exec()
    return box.buttonRole(box.clickedButton()) == QMessageBox.AcceptRole
