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


def ask_playlist(parent: QWidget | None, n: int) -> bool | None:
    """A video opened from a playlist (watch?v=…&list=…): the whole playlist, or only this video?
    True = playlist, False = only the video, None = canceled."""
    what = "This link is a video in a playlist." if n == 1 else f"{n} links are videos in a playlist."
    box = QMessageBox(QMessageBox.Question, "Video or whole playlist?", what, QMessageBox.NoButton, parent)
    video = box.addButton("Only the video" if n == 1 else "Only the videos", QMessageBox.AcceptRole)
    whole = box.addButton("Whole playlist" if n == 1 else "Whole playlists", QMessageBox.AcceptRole)
    cancel = box.addButton("Cancel", QMessageBox.RejectRole)
    box.setDefaultButton(video)
    box.setEscapeButton(cancel)
    box.exec()
    clicked = box.clickedButton()
    return True if clicked is whole else False if clicked is video else None
