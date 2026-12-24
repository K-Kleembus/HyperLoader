"""Download: one tab for every link.

The link in the field decides which site handles it (``ToolModule.claims_url``): while you type or paste, the
page takes that site's accent color, logo and title, and the options row switches to what fits – video, audio and
subtitles for yt-dlp sites (``ytdlp_base.py``), format and sources for music services (``music_base.py``).
The options panel for yt-dlp sites is in ``download_options.py``.

The sites themselves have no page. They keep their own settings (Settings › Download › <site>), cookies, folders
and synced links, and get their links from here. All downloads share one queue; every site is its own lane with its
own "parallel downloads" limit, so a long playlist of one site never holds up a single video of another.

Video options are shared by every yt-dlp site: pasting a TikTok link after a YouTube link keeps "Audio · MP3".
What a site can't do (e.g. subtitles on TikTok, video on SoundCloud) is hidden while its link is in the field,
and comes back for the next site that can (``YtDlpModule.restrict``).
"""
from __future__ import annotations

from collections import Counter
from urllib.parse import urlparse

from PySide6.QtCore import QObject, QPropertyAnimation, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QGraphicsOpacityEffect, QGridLayout, QLineEdit, QVBoxLayout, QWidget,
)

from ..core import sync, tabs
from . import resume
from ..core import theme as T
from ..core.history import ago
from ..core.jobs import JobAction, JobState
from ..core.links import find_links
from ..core.module import ToolModule
from ..core.paths import OUTPUT_KEY, open_in_explorer, output_root
from ..ui.job_list import JobList
from ..ui.marquee import Marquee
from ..ui.sync_bar import SyncBar
from ..ui.widgets import Banner, Card, IconTile, PageHeader, button, hbox, label, page_container, retain_size
from .music_jobs import FORMATS, SOUNDCLOUD, MusicTrackJob
from .music_base import MusicLinkModule
from .ytdlp_options import DownloadOptions, parse_time
from .ytdlp_base import YtDlpModule
from .ytdlp_info import MediaInfo
from .download_options import VideoOptions

DIMMED = 0.4  # opacity of the options while there is no link
NEUTRAL_TITLE = "Downloader"
NEUTRAL_SUB = "YouTube, TikTok, Spotify, Instagram and 1000+ other sites"


class DownloadModule(ToolModule):
    """The Download tab: the shared queue, and the page that takes any link (``DownloaderView``)."""

    id = "download"
    title = "Download"
    icon = "download"
    accent = T.ACCENT_DOWNLOAD
    category = "download"
    description = "Videos, music and playlists from YouTube, TikTok, Spotify and 1000+ other sites."
    view: "DownloaderView | None" = None

    # ---------------------------------------------------------------- sites
    def sites(self) -> list[ToolModule]:
        return [m for m in self.ctx.modules if m.is_site]

    def site_for(self, url: str) -> ToolModule | None:
        """The site that takes this link: its own, else "Other sites"."""
        own = next((m for m in self.sites() if m.claims_url(url)), None)
        return own or self.ctx.module("web")

    def groups(self, text: str) -> list[tuple[ToolModule, list[str]]]:
        """The links in the text by site, in the order they first appear."""
        out: dict[str, tuple[ToolModule, list[str]]] = {}
        for u in find_links(text):
            s = self.site_for(u)
            if s is not None:
                out.setdefault(s.id, (s, []))[1].append(u)
        return list(out.values())

    def target_for(self, urls: list[str], current: str = "") -> ToolModule:
        """Where links from outside the page go (drop, Ctrl+V, browser): the site tab you are on if they are its
        links, else the Download tab if you are on it, else the site's tab if it's pinned, else Download."""
        owners = {self.site_for(u) for u in urls} - {None}
        cur = self.ctx.module(current) if current else None
        if cur is not None and cur.is_site and owners == {cur}:
            return cur
        if current == self.id or len(owners) != 1:
            return self
        only = next(iter(owners))
        return only if only.id in tabs.pinned_ids(self.ctx.modules) else self

    def current_accent(self) -> T.Accent:
        return self.view._accent_now if self.view is not None else self.accent

    # ---------------------------------------------------------------- links from elsewhere
    def offer_link(self, url: str) -> bool:
        """Links from the browser, a drop or Ctrl+V: filled in (the options are the user's), never started."""
        if not find_links(url):
            return False
        self.page()
        self.view.fill(url)
        return True

    def receive_text(self, text: str) -> bool:
        return False  # command-line links go straight to their site (see AppContext.handle_arguments)

    def views(self) -> list["DownloaderView"]:
        return [m.view for m in [self, *self.sites()] if getattr(m, "view", None) is not None]

    def video_options(self, site: ToolModule | None = None) -> DownloadOptions:
        """Options for a download that comes from outside a page (command line): the site's own tab if it has
        one open, else the Download tab's."""
        self.page()
        v = getattr(site, "view", None) or self.view
        return v.video_options()

    # ---------------------------------------------------------------- synced links of every site (SyncBar)
    def synced_items(self) -> list[dict]:
        ids = {m.id for m in self.sites()}
        return [i for i in sync.items() if i.get("module_id") in ids]

    def sync_all(self) -> None:
        for m in self.sites():
            if m.supports_sync and sync.items(m.id):
                m.sync_all()

    def sync_item(self, item: dict) -> None:
        m = self.ctx.module(item.get("module_id", ""))
        if m is not None:
            m.sync_item(item)

    # ---------------------------------------------------------------- page
    def build_page(self) -> QWidget:
        q = self.make_queue(lane_limit=self._lane_limit)
        for m in self.sites():
            if isinstance(m, MusicLinkModule):
                m.attach(q)
            else:
                m.queue = q
        for m in self.ctx.modules:
            if m.file_extensions():
                q.actions.append(JobAction(
                    f"Send to {m.title}", m.icon,
                    lambda j, m=m: self.ctx.send_files(m.id, [o for o in j.outputs if o.exists()]),
                    lambda j, m=m: any(o.suffix.lower() in m.file_extensions() for o in j.outputs)))
        q.actions.append(JobAction("Choose another version …", "list", lambda j: j.module.choose_version(j),
                                   lambda j: isinstance(j, MusicTrackJob) and j.state.finished
                                   and j.state != JobState.CANCELED,
                                   inline=lambda j: getattr(j, "no_match", False) and j.state == JobState.FAILED,
                                   inline_label="Choose version"))
        self._badges: dict[str, int] = {}
        q.activity_changed.connect(lambda *_: self._site_badges())
        # what is open is written down a moment after each change (a crash keeps the last state)
        self._pending_timer = QTimer(self, singleShot=True, interval=2000, timeout=self._save_pending)
        q.activity_changed.connect(lambda *_: self._pending_timer.start())
        self.view = DownloaderView(self)
        return self.view.page

    # ---------------------------------------------------------------- downloads open at the last close (resume.py)
    _restorable: list[dict] = []  # read at start, until "Continue" or "Discard"

    _closing = False

    def _save_pending(self) -> None:
        if self._closing:  # written for the last time in shutdown(): the canceled jobs must not overwrite it
            return
        resume.save(resume.collect(self.queue.jobs) + self._restorable)

    def offer_resume(self) -> int:
        """At start: downloads that were still open last time? Ask on the Download tab (and say so in a toast)."""
        entries = resume.load()
        if not entries:
            return 0
        self._restorable = entries
        self.page()
        n = len(entries)
        self.view.show_resume(n)
        what = "1 download was" if n == 1 else f"{n} downloads were"
        self.ctx.notify_action.emit(f"{what} still open", "Continue them on the Download tab.", "Show",
                                    lambda: self.ctx.navigate.emit(self.id))
        return n

    def resume_open(self, go: bool) -> None:
        """"Continue": queue them again. "Discard": delete what they had half loaded and forget them."""
        entries, self._restorable = self._restorable, []
        if go:
            resume.requeue(self.ctx, entries)
        else:
            resume.discard(self.ctx, entries)
        self._save_pending()

    def shutdown(self) -> None:
        """Closing: remember what is still open, stop it without deleting half-loaded files, then cancel."""
        if self.queue is not None:
            self._save_pending()
            self._closing = True
            for j in self.queue.active:
                j.keep_partials = True
        super().shutdown()

    def _site_badges(self) -> None:
        """Every site's own count (its pinned tab, its card under More)."""
        counts = Counter(j.module_id for j in self.queue.active)  # one pass, not one per site
        for m in self.sites():
            n = counts.get(m.id, 0)
            if self._badges.get(m.id) != n:
                self._badges[m.id] = n
                m.badge_changed.emit(n)

    def _lane_limit(self, mid: str) -> int:
        m = self.ctx.module(mid)
        return (m.s("parallel") if m is not None and hasattr(m, "s") else None) or 2

class DownloaderView(VideoOptions, QObject):
    """The page of the Download tab (``locked`` None: any link, the page takes each link's site) or of a site's
    own tab (``locked``: that site's accent and options, only its jobs in the list; links of other sites get a
    one-click way to where they belong)."""

    def __init__(self, module: ToolModule, locked: ToolModule | None = None) -> None:
        super().__init__(module)
        self.m, self.locked, self.ctx = module, locked, module.ctx
        self.hub: DownloadModule = module.ctx.module("download")
        self.queue = q = self.hub.queue
        self.site: ToolModule | None = locked  # the site of the (first) link in the field
        self._first_link = ""
        self._keep_site = False  # after a download the emptied field keeps that site (header, color, options)
        self._accent_now = module.accent
        self._build(q)

    def _site_chips(self) -> list[QWidget]:
        """One chip per named site the Download tab takes. Not "Other sites": the page says "1000+" already,
        and a generic chip among the brands breaks the row."""
        chips = []
        for m in self.hub.sites():
            if m.id == "web":
                continue
            c = Card(padding=10, spacing=0)
            c.add(hbox(IconTile(m.icon, 26, m.accent), label(m.title), spacing=10))
            c.setToolTip(m.description)
            chips.append(c)
        return chips

    def _placeholder(self) -> str:
        s = self.locked
        if isinstance(s, MusicLinkModule):
            return f"Paste {s.a_service} link"
        return s.url_placeholder if isinstance(s, YtDlpModule) else "Paste a link …"

    def groups(self, text: str) -> list[tuple[ToolModule, list[str]]]:
        """The links this page takes, by site (a site's tab: only its own)."""
        g = self.hub.groups(text)
        return [x for x in g if x[0] is self.locked] if self.locked else g

    def fill(self, text: str) -> None:
        self.url_edit.setText(text)
        self.url_edit.setFocus()

    def _build(self, q) -> None:
        page, lay = page_container()
        self.page = page
        # header + input card take the accent of the link's site (their own stylesheet: restyled in a blink,
        # the queue below keeps the page's and shows each job in its own site's color)
        self.top = QWidget()
        self.top.setObjectName("Transparent")
        tl = QVBoxLayout(self.top)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.setSpacing(lay.spacing())
        self.head = PageHeader("download", NEUTRAL_TITLE, NEUTRAL_SUB, self.m.accent)
        tl.addWidget(self.head)

        card = Card(padding=18, spacing=14)
        self.url_edit = QLineEdit()
        self.url_edit.setProperty("size", "big")
        self.url_edit.setPlaceholderText(self._placeholder())
        self.url_edit.setClearButtonEnabled(True)
        self.url_edit.returnPressed.connect(self._submit)
        paste = button("Paste", "paste", on_click=self._paste, big=True)
        self.go = button("Download", "download", "primary", on_click=self._submit, big=True,
                         tooltip="Empty field: downloads the copied link")
        card.add(hbox(self.url_edit, paste, self.go))
        # what the chosen options give for the pasted link (read by yt-dlp -J in the background)
        self.size_lbl = label("", "muted")
        self.size_lbl.setAccessibleName("Size and resolution")
        self.size_lbl.hide()
        card.add(self.size_lbl)

        self._build_video_controls()
        self._build_music_controls()
        self.target = button("", "folder", kind="ghost", on_click=self._open_target, tooltip="Open output folder")
        self.more_btn = button("Options", "sliders")
        self.more_btn.setCheckable(True)
        self.more_btn.setFixedWidth(T.OPTIONS_BTN_W)
        self.more_btn.toggled.connect(lambda *_: self._show_more())
        # one row for both kinds of sites: folder and "Options" always at the right edge
        # the choices depend on the link's site: greyed out on the Download tab until there is a link
        self.opts_row = QWidget()
        self.opts_row.setObjectName("Transparent")
        self.opts_row.setLayout(hbox(self.mode, self.vq, self.af, self.aq, self.sf, self.sl, self.al, self.fmt))
        self._opts_fx = QGraphicsOpacityEffect(self.opts_row, opacity=1.0)
        self._opts_fx.setEnabled(False)
        self.opts_row.setGraphicsEffect(self._opts_fx)
        self._opts_anim = QPropertyAnimation(self._opts_fx, b"opacity", self, duration=120)
        self._opts_anim.finished.connect(lambda: self._opts_fx.setEnabled(self._opts_fx.opacity() < 1))
        self._ready: bool | None = None
        card.add(hbox(self.opts_row, "stretch", self.target, self.more_btn))
        self.video_more.setVisible(False)
        self.music_more.setVisible(False)
        card.add(self.video_more, self.music_more)
        tl.addWidget(card)
        lay.addWidget(self.top)

        # links of other sites, synced links, "already downloaded"
        self.foreign_banner = Banner("", "info")  # a site's tab: links of other sites go elsewhere
        self.foreign_banner.setVisible(False)
        lay.addWidget(self.foreign_banner)
        self.resume_banner = Banner("", "info")  # downloads still open when the app closed last time
        self.resume_banner.setVisible(False)
        lay.addWidget(self.resume_banner)
        self.sync_bar = SyncBar(self.locked or self.hub)
        lay.addWidget(self.sync_bar)
        self.dup_banner = Banner("", "info")  # nothing is queued until you decide
        self.dup_banner.setVisible(False)
        lay.addWidget(self.dup_banner)

        # ---- queue
        self.count_lbl = label("", "muted")
        lay.addLayout(hbox(label("Queue", "h2"), self.count_lbl, "stretch"))
        # no link yet: the sites it takes drift by at the bottom (its space is kept: nothing moves when it hides)
        self.marquee = retain_size(Marquee(self._site_chips)) if self.locked is None else None
        lay.addWidget(JobList(q, self.m.icon, "Nothing downloaded yet", "", empty_extra=self.marquee,
                              only=(lambda j: j.module_id == self.locked.id) if self.locked else None), 1)
        # once per event loop pass: removing 1000 finished jobs is one count, not 1000
        self._count_timer = QTimer(self.page, singleShot=True, interval=0, timeout=self._update_count)
        q.activity_changed.connect(lambda *_: self._count_timer.start())
        q.job_removed.connect(lambda *_: self._count_timer.start())
        self._update_count()

        # the pasted link's languages are read in the background (never blocks the Download button)
        self._info: MediaInfo | None = None
        self._info_url = ""
        self._probing = ""
        self._info_cache: dict[str, MediaInfo | None] = {}
        self._probe_timer = QTimer(self, singleShot=True, interval=450, timeout=self._probe_url)
        self.url_edit.textChanged.connect(self._on_text)

        self._load_options()
        self._apply_site(self.locked, force=True)
        self._set_ready(self.locked is not None)
        self.ctx.settings.changed.connect(self._on_setting)

    # ---------------------------------------------------------------- music controls (Spotify, Apple Music)
    def _build_music_controls(self) -> None:
        self.fmt = QComboBox()
        for t, v in FORMATS:
            self.fmt.addItem(t, v)
        self.fmt.setMinimumWidth(330)
        self.fmt.currentIndexChanged.connect(lambda *_: self._music_set("format", self.fmt.currentData()))
        self.fmt.currentIndexChanged.connect(lambda *_: self._sync_rows())
        self.music_more = QWidget()
        self.music_more.setObjectName("Transparent")
        g = QGridLayout(self.music_more)
        g.setContentsMargins(2, 4, 0, 0)
        g.setHorizontalSpacing(32)
        g.setVerticalSpacing(2)
        self._bool_boxes: dict[str, QCheckBox] = {}
        for i, (key, text, tip) in enumerate([
                ("src_ytmusic", "YouTube Music", "Official audio tracks (Opus, ~130 kbit/s)"),
                ("src_youtube", "YouTube videos (fallback)", "When a song isn't on YouTube Music"),
                ("premium", "YouTube Premium cookies (up to 256 kbit/s)",
                 "Premium account only. Sign in under Settings › Download › YouTube."),
                ("skip_existing", "Skip existing", "Don't download songs that are already saved")]):
            cb = QCheckBox(text)
            cb.setToolTip(tip)
            cb.toggled.connect(lambda v, k=key: self._music_set(k, v))
            self._bool_boxes[key] = cb
            g.addWidget(cb, i // 2, i % 2)
        self.sc = QComboBox()
        for t, v in SOUNDCLOUD:
            self.sc.addItem(t, v)
        self.sc.currentIndexChanged.connect(lambda *_: self._music_set("src_soundcloud", self.sc.currentData()))
        g.addWidget(label("SoundCloud", "formlabel"), 2, 0)
        g.addLayout(hbox(self.sc, "stretch"), 2, 1)
        self.cb_music_sync = QCheckBox("Keep in sync")
        self.cb_music_sync.setToolTip("For playlists and artists. Later only new songs are downloaded, on start or with “Sync now”.")
        g.addWidget(self.cb_music_sync, 3, 0)
        g.setColumnStretch(0, 1)
        g.setColumnStretch(1, 1)
        self._binding = False

    def _music_site(self) -> MusicLinkModule | None:
        return self.site if isinstance(self.site, MusicLinkModule) else None

    def _music_set(self, key: str, value) -> None:
        m = self._music_site()
        if m is not None and not self._binding:
            self.ctx.settings.set(f"{m.id}.{key}", value)

    def _bind_music(self) -> None:
        """Show the settings of the music service whose link is in the field (they live in its settings)."""
        m = self._music_site()
        if m is None:
            return
        self._binding = True
        try:
            self.fmt.setCurrentIndex(max(0, self.fmt.findData(m.s("format"))))
            for k, cb in self._bool_boxes.items():
                cb.setChecked(bool(m.s(k)))
            self.sc.setCurrentIndex(max(0, self.sc.findData(m.s("src_soundcloud"))))
        finally:
            self._binding = False

    def _on_setting(self, key: str, _value) -> None:
        m = self._music_site()
        if m is not None and key.startswith(f"{m.id}."):
            self._bind_music()
        if key == OUTPUT_KEY or key.endswith(("_dir", ".dir")):
            self._sync_target()

    # ---------------------------------------------------------------- the site of the link
    def _on_text(self, text: str) -> None:
        links = find_links(text)
        if not links and self._keep_site and self.locked is None:
            self._probe_timer.start()  # forgets the analyzed link, the site stays
            return
        self._keep_site = False
        self._first_link = links[0] if links else ""
        if self.locked is not None:
            self._show_foreign([u for u in links if self.hub.site_for(u) is not self.locked])
            self._set_header(0)
        else:
            groups = self.groups(text)
            self._apply_site(groups[0][0] if groups else None, others=max(0, len(groups) - 1))
            self._set_ready(bool(groups))
        self._name_latest()
        if self._video_site() is not None and self.latest_box.isHidden() != self._hidden("latest"):  # a single video after a playlist of the same site
            self._sync_rows()
        self._probe_timer.start()

    def _set_ready(self, ready: bool) -> None:
        """The options only mean something once the site is known (a site's own tab: always)."""
        if ready == self._ready:
            return
        first = self._ready is None
        self._ready = ready
        self.opts_row.setEnabled(ready)
        if self.marquee is not None:
            self.marquee.setVisible(not ready)
        tip = "" if ready else "Options depend on the site. Paste a link first."
        self.opts_row.setToolTip(tip)
        self._sync_more_btn()
        self._show_more()
        self._opts_anim.stop()
        self._opts_fx.setEnabled(True)
        if first:
            self._opts_fx.setOpacity(1.0 if ready else DIMMED)
            self._opts_fx.setEnabled(not ready)
            return
        self._opts_anim.setStartValue(self._opts_fx.opacity())
        self._opts_anim.setEndValue(1.0 if ready else DIMMED)
        self._opts_anim.start()

    def _show_foreign(self, links: list[str]) -> None:
        """A site's tab got links of other sites: say so right away, one click moves them where they belong."""
        b = self.foreign_banner
        if not links:
            b.setVisible(False)
            return
        other = self.hub.site_for(links[0])
        target = self.hub.target_for(links)
        what = f"{'an' if other.title[:1] in 'AEIOU' else 'a'} {other.title} link" if other.id != "web" else "a link"
        n = len(links)
        b.set((f"That's {what}" if n == 1 else f"{n} of the links aren't from {self.locked.title}")
              + f". {self.locked.title} can't download {'it' if n == 1 else 'them'}.", "info")
        b.clear_actions()

        def move() -> None:
            own = [u for u in find_links(self.url_edit.text()) if u not in links]
            self.url_edit.setText(" ".join(own))
            if target.offer_link(" ".join(links)):
                self.ctx.navigate.emit(target.id)
        b.add_action(f"Open in {target.title}", move, kind="primary")
        b.setVisible(True)

    def _apply_site(self, site: ToolModule | None, others: int = 0, force: bool = False) -> None:
        changed = site is not self.site or force
        self.site = site
        self._set_header(others)
        if not changed:
            return
        a = site.accent if site is not None else self.m.accent
        if a != self._accent_now or force:
            self._accent_now = a
            if self.locked is None:  # a site's tab is styled in its color from the start
                self.top.setStyleSheet(T.theme.stylesheet(a))  # header + card: the site's colors, instantly
            self.mode._accent = a
            self.mode._paint_icons()
            self.head.state = (*self.head.state[:3], a)
            self.head.update()
            if getattr(self, "page", None) is not None and self.page.isVisible():
                T.theme.set_current(a, animate=True)  # glow, top bar, tab: a short smooth shift
        self._bind_music()
        self._sync_rows()

    def _set_header(self, others: int) -> None:
        s = self.site
        if s is None:
            ic, title, sub = "download", NEUTRAL_TITLE, NEUTRAL_SUB
        elif isinstance(s, MusicLinkModule):
            ic, title, sub = s.icon, f"{s.service} Downloader", "Download songs, albums or playlists"
        elif s.id == "web":  # any other site: its name, e.g. "vimeo.com"
            host = (urlparse(self._first_link).hostname or "").removeprefix("www.")
            ic, title, sub = s.icon, host or s.page_title, "Other site · 1000+ sites supported" if host else s.page_subtitle
        else:
            ic, title, sub = s.icon, s.page_title, s.page_subtitle
        if others:
            sub += f" · and links of {others} more {'site' if others == 1 else 'sites'}"
        state = (ic, title, sub, self.head.state[3])
        if state != self.head.state:
            self.head.state = state
            self.head.setMinimumWidth(self.head._content_width())
            self.head.update()

    def _target_dir(self):
        s = self.site
        if isinstance(s, MusicLinkModule):
            return s.base_dir
        if isinstance(s, YtDlpModule):
            return self.ctx.settings.get_path(s.folder_key(self._shown_mode())) or output_root()
        return output_root()  # no link yet: the folder every site saves into

    def _sync_target(self) -> None:
        self.target.setText("Folder")  # "Spotify" next to the options read like a link, "Other sites Video" like a bug
        self.target.setToolTip(f"Open output folder\n{self._target_dir()}")

    def _open_target(self) -> None:
        d = self._target_dir()
        d.mkdir(parents=True, exist_ok=True)
        open_in_explorer(d)

    def _update_count(self) -> None:
        jobs = self.locked.lane_jobs() if self.locked else self.queue.active
        active = len([j for j in jobs if not getattr(j, "is_maintenance", False)])
        self.count_lbl.setText(f"{active} active" if active else "")

    # ---------------------------------------------------------------- actions
    def _paste(self) -> None:
        links = find_links(QGuiApplication.clipboard().text())
        if links:
            self.url_edit.setText(" ".join(links))
            self.url_edit.setFocus()
        else:
            self.ctx.notify.emit("No link in clipboard", "Copy a link first.",
                                 "warning")

    def _submit(self) -> None:
        if not self.url_edit.text().strip():
            # nothing typed: take the copied link (the controls still hold the last settings)
            links = find_links(QGuiApplication.clipboard().text())
            if not links:
                self.ctx.notify.emit("No link to download", "Paste or copy a link, then click Download.",
                                     "warning")
                self.url_edit.setFocus()
                return
            self.url_edit.setText(" ".join(links))  # picks the site's options like a pasted link
            if not self.groups(self.url_edit.text()):
                return  # a site's tab got another site's link: its banner says where it goes
        text = self.url_edit.text()
        groups = self.groups(text)
        if not groups:
            if self.locked is not None and find_links(text):
                self.ctx.notify.emit(f"No {self.locked.title} link",
                                     "Open it with the button above the queue.", "warning")
            elif text.strip():
                self.ctx.notify.emit("That's not a link", "Paste a link like youtube.com/watch?v=…", "warning")
            self.url_edit.setFocus()
            return
        all_links = [u for _, us in groups for u in us]
        o = self.video_options(all_links[0] if len(all_links) == 1 else None)
        if (o.mode == "subtitles" and len(all_links) == 1 and all_links[0] == self._info_url
                and self._info is not None and not self._info.subtitles and not o.playlist):
            self.ctx.notify.emit("This video has no subtitles", "", "warning")
            return
        for t in (o.clip_start, o.clip_end):
            if parse_time(t) is None:
                self.ctx.notify.emit("Enter clip times as 1:23 or 1:02:03", "", "warning")
                return
        if not self._queue(groups, o, keep_in_sync=True):
            return  # nothing queued: the link and the options stay as they are
        foreign = [u for u in find_links(text) if u not in {x for _, us in groups for x in us}]
        self._keep_site = True  # the next link of the same site needs no new look
        self.url_edit.setText(" ".join(foreign))  # links of other sites stay, with their banner
        self.clip_from.clear()
        self.clip_to.clear()
        self.cb_latest.setChecked(False)  # per download, like a clip
        self.cb_sync.setChecked(False)  # per link, not remembered
        self.cb_music_sync.setChecked(False)

    def _queue(self, groups, o: DownloadOptions, keep_in_sync: bool = False) -> bool:
        """Hand each site its links (music services: their own settings; yt-dlp sites: the shown options).
        False: nothing was queued (the question where new synced links start was canceled)."""
        dupes: list[tuple[YtDlpModule, str, DownloadOptions, object]] = []
        waiting = 0
        start = None
        if keep_in_sync and self.cb_sync.isChecked():
            new = [(site, u) for site, urls in groups if isinstance(site, YtDlpModule) and site.supports_sync
                   for u in urls if not site.is_synced(u, site.restrict(o))]
            if new:
                start = self.ask_sync_start(len(new), all(site.is_channel(u) for site, u in new), o.latest)
                if start is None:
                    return False
        for site, urls in groups:
            if isinstance(site, MusicLinkModule):
                if keep_in_sync and self.cb_music_sync.isChecked() and site.current_options().fmt != "cover":
                    for u in urls:
                        sync.add(site.id, u)
                site.add_links(urls)
                continue
            so = site.restrict(o)
            if keep_in_sync and self.cb_sync.isChecked() and site.supports_sync:
                for u in urls:
                    title = self._info.title if u == self._info_url and self._info is not None else ""
                    site.keep_in_sync(u, so, title, start)
                continue
            # the link says whether it's a playlist; a video opened from a playlist: asked once
            for po, part in site.split_by_playlist(urls, so, self.ask_playlist):
                queued = [u for u in part if site.in_queue(u, po)]
                waiting += len(queued)
                part = [u for u in part if u not in queued]
                before = site.downloaded_before(part, po)
                fresh = [u for u in part if u not in before]
                if fresh:
                    site.add_urls(fresh, po)
                dupes += [(site, u, po, e) for u, e in before.items()]
        self._show_dupes(dupes)
        if waiting:
            self.ctx.notify.emit("Already in the queue" if waiting == 1 else f"{waiting} links already in the queue",
                                 "", "info")
        return True

    def ask_sync_start(self, n: int, channels: bool, latest: int = 0):
        from ..ui.sync_start_dialog import ask_sync_start
        return ask_sync_start(self.page, self.ctx.settings, n, channels, latest)

    def show_resume(self, n: int) -> None:
        b = self.resume_banner
        b.set(f"{'1 download was' if n == 1 else f'{n} downloads were'} still open when HyperLoader closed. "
              "Continue where they stopped?", "info")
        b.clear_actions()

        def answer(go: bool) -> None:
            b.setVisible(False)
            self.hub.resume_open(go)
        b.add_action("Continue", lambda: answer(True), kind="primary")
        b.add_action("Discard", lambda: answer(False), kind="ghost")
        b.setVisible(True)

    def ask_playlist(self, n: int) -> bool | None:
        from ..ui.dialogs import ask_playlist
        return ask_playlist(self.page, n)

    def _show_dupes(self, dupes: list) -> None:
        b = self.dup_banner
        if not dupes:
            b.setVisible(False)
            return
        b.clear_actions()

        def again() -> None:
            b.setVisible(False)
            for site, u, so, _e in dupes:
                site.add_urls([u], so)
        if len(dupes) == 1:
            e = dupes[0][3]
            files = [p for p in e.output_paths() if p.exists()]
            b.set(f"Already downloaded {ago(e.time)}: {e.title}", "info")
            b.add_action("Show in folder", lambda: open_in_explorer(files[-1], True))
        else:
            b.set(f"Skipped {len(dupes)} links, already downloaded.", "info")
        b.add_action("Download again", again, kind="primary")
        b.add_action("✕", lambda: b.setVisible(False), kind="ghost")
        b.setVisible(True)
