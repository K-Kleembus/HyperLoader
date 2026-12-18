"""The "Choose another version" dialog: other sources for a song, or your own link."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHeaderView, QLineEdit, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget

from ..core import errors
from ..core import theme as T
from ..core.links import find_links
from ..core.tasks import run_in_thread
from ..music.sources import Candidate, find
from ..ui.widgets import button, hbox, label
from .music_jobs import MusicTrackJob


# ====================================================================== "choose another version"
class VersionDialog(QDialog):
    def __init__(self, parent: QWidget, job: MusicTrackJob) -> None:
        super().__init__(parent)
        self.job, self.result_cand = job, None
        self.setWindowTitle("Choose another version")
        self.resize(900, 460)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(12)
        lay.addWidget(label(job.meta.display, "h2"))
        if job.meta.duration:
            lay.addWidget(label(f"Length on {job.module.service}: {int(job.meta.duration // 60)}:{int(job.meta.duration % 60):02d}",
                                "muted"))
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Source", "Title", "Artist", "Length", "Quality", "Match"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(False)
        hdr = self.tree.header()
        hdr.setSectionResizeMode(QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.Stretch)
        self.tree.itemDoubleClicked.connect(lambda *_: self._accept())
        lay.addWidget(self.tree, 1)
        self.status = label("", "faint")
        self.status.setVisible(False)
        lay.addWidget(self.status)
        self._closed = False
        self.finished.connect(lambda *_: setattr(self, "_closed", True))
        if job.candidates:
            self._fill(job.candidates)
        else:
            self._search()
        self.custom = QLineEdit()
        self.custom.setPlaceholderText("Or paste your own link: YouTube, SoundCloud, Bandcamp …")
        self.custom.setClearButtonEnabled(True)
        lay.addWidget(self.custom)
        lay.addLayout(hbox("stretch", button("Cancel", on_click=self.reject),
                           button("Download this version", "download", "primary", on_click=self._accept)))
        T.theme.style_page(self, job.module.accent)

    def _fill(self, cands: list[Candidate]) -> None:
        job = self.job
        self.tree.clear()
        for c in sorted(cands, key=lambda c: (c is not job.chosen, -c.score)):
            d = f"{int(c.duration // 60)}:{int(c.duration % 60):02d}" if c.duration else "–"
            it = QTreeWidgetItem([c.source_label, c.title, ", ".join(c.artists), d, c.quality_label,
                                  f"{c.score:.0%}" + (" · current" if c is job.chosen else "")])
            it.setToolTip(1, c.url + ("\n" + ", ".join(c.reasons) if c.reasons else ""))
            it.setData(0, Qt.UserRole, c)
            self.tree.addTopLevelItem(it)
        if self.tree.topLevelItemCount():
            self.tree.setCurrentItem(self.tree.topLevelItem(0))

    def _search(self) -> None:
        """The song was never searched (e.g. skipped as existing): search now instead of showing an empty list."""
        job = self.job
        self.status.setText("Searching for versions …")
        self.status.setVisible(True)
        ytdlp = job.module.ctx.components.get("ytdlp").locate()

        def done(found: list[Candidate]) -> None:
            if found and not job.candidates:
                job.candidates = found
            if self._closed:
                return
            self._fill(found)
            self.status.setText("" if found else "No versions found. Paste your own link below.")
            self.status.setVisible(not found)

        def failed(e: Exception) -> None:
            if not self._closed:
                job.log.write(f"Version search failed: {e}")
                self.status.setText(f"Search failed. {errors.friendly(e)} Or paste your own link below.")

        run_in_thread(lambda: find(job.meta, ytdlp, job.opts.search, job.log.write, lambda: self._closed),
                      done, failed)

    def _accept(self) -> None:
        url = self.custom.text().strip()
        if url:
            found = find_links(url)  # "youtu.be/…" without https:// counts, like everywhere else
            if not found:
                self.status.setText("That's not a link. Paste one like youtube.com/watch?v=…")  # in place, no popup
                self.custom.setFocus()
                return
            url = found[0]
            self.result_cand = Candidate("custom", url, url, [], "", 0, quality_label="as source", score=1.0)
        else:
            it = self.tree.currentItem()
            if it is None:
                return
            self.result_cand = it.data(0, Qt.UserRole)
        self.accept()
