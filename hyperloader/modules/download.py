"""Download: one tab for every link.

The link in the field decides which site handles it (``ToolModule.claims_url``): while you type or paste, the
page takes that site's accent color, logo and title, and the options row switches to what fits – video, audio and
subtitles for yt-dlp sites (``ytdlp_base.py``), format and sources for music services (``music_base.py``).

The sites themselves have no page. They keep their own settings (Settings › Download › <site>), cookies, folders
and synced links, and get their links from here. All downloads share one queue; every site is its own lane with its
own "parallel downloads" limit, so a long playlist of one site never holds up a single video of another.

Video options are shared by every yt-dlp site: pasting a TikTok link after a YouTube link keeps "Audio · MP3".
What a site can't do (e.g. subtitles on TikTok, video on SoundCloud) is hidden while its link is in the field,
and comes back for the next site that can (``YtDlpModule.restrict``).
"""
from __future__ import annotations

import logging
import re
from collections import Counter
from dataclasses import asdict
from urllib.parse import urlparse

from PySide6.QtCore import QObject, QPropertyAnimation, QSize, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QGraphicsOpacityEffect, QGridLayout, QLineEdit, QVBoxLayout, QWidget,
)

from ..core import sync, tabs
from ..core import theme as T
from ..core.context import LINK_RE
from ..core.history import ago
from ..core.icons import icon
from ..core.jobs import JobAction, JobState
from ..core.module import ToolModule
from ..core.paths import OUTPUT_KEY, open_in_explorer, output_root
from ..core.tasks import run_in_thread
from ..ui.job_list import JobList
from ..ui.sync_bar import SyncBar
from ..ui import motion
from ..ui.marquee import Marquee
from ..ui.widgets import (
    Banner, Card, IconTile, PageHeader, Segmented, button, hbox, label, page_container, retain_size,
)
from .music_base import FORMATS, SOUNDCLOUD, MusicLinkModule, MusicTrackJob
from .ytdlp_base import (
    AUDIO_FORMATS, AUDIO_QUALITIES, COMMON_LANGS, SUBTITLE_FORMATS, VIDEO_QUALITIES, DownloadOptions, YtDlpModule,
    parse_time, system_lang,
)
from .ytdlp_info import MediaInfo, base_lang, language_name, pick_subtitle, probe

log = logging.getLogger("hyperloader.download")

OPTIONS_KEY = "download.video_options"
DIMMED = 0.4  # opacity of the options while there is no link
NEUTRAL_TITLE = "Downloader"
NEUTRAL_SUB = "YouTube, TikTok, Spotify, Instagram and 1000+ other sites"
# a link typed without "https://" ("youtu.be/…", "www.tiktok.com/@…") still counts
BARE_LINK_RE = re.compile(r"(?<![\w/@.])((?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}/\S+)", re.I)
# per download, not remembered
PER_DOWNLOAD = ("clip_start", "clip_end", "audio_lang", "audio_name", "sub_lang", "sub_kind", "sub_name", "sync_id")


def find_links(text: str) -> list[str]:
    """Every link in the text, in order, without duplicates (trailing punctuation dropped)."""
    text = text or ""
    found = [m.group(0) for m in LINK_RE.finditer(text)]
    rest = LINK_RE.sub(" ", text)
    found += ["https://" + m.group(1) for m in BARE_LINK_RE.finditer(rest)]
    return list(dict.fromkeys(u.rstrip(".,;:!?)]}>'\"") for u in found))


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
        self.view = DownloaderView(self)
        return self.view.page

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

class DownloaderView(QObject):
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
        """One chip per site the Download tab takes ("Other sites" last, as "1000+ more sites")."""
        sites = self.hub.sites()
        sites = [m for m in sites if m.id != "web"] + [m for m in sites if m.id == "web"]
        chips = []
        for m in sites:
            c = Card(padding=10, spacing=0)
            c.add(hbox(IconTile(m.icon, 26, m.accent), label("1000+ more sites" if m.id == "web" else m.title),
                       spacing=10))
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

        self._build_video_controls()
        self._build_music_controls()
        self.target = button("", "folder", kind="ghost", on_click=self._open_target, tooltip="Open target folder")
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

    # ---------------------------------------------------------------- video controls (yt-dlp sites)
    def _build_video_controls(self) -> None:
        self.mode = Segmented([("Video", "video", "video"), ("Audio", "audio", "audio"),
                               ("Subtitles", "subtitles", "subtitles"), ("Thumbnail", "thumbnail", "image")])
        self.mode.changed.connect(self._mode_clicked)
        self.vq = QComboBox()
        for t, v in VIDEO_QUALITIES:
            self.vq.addItem(t, v)
        self.vq.setMinimumWidth(170)
        self.af = QComboBox()
        for t, v in AUDIO_FORMATS:
            self.af.addItem(t, v)
        self.af.setMinimumWidth(190)
        self.aq = QComboBox()
        for t, v in AUDIO_QUALITIES:
            self.aq.addItem(t, v)
        self.aq.setMinimumWidth(150)
        self.af.currentIndexChanged.connect(lambda *_: self._sync_rows())
        self.sf = QComboBox()
        for t, v in SUBTITLE_FORMATS:
            self.sf.addItem(t, v)
        self.sf.setItemData(0, "Subtitles for every video player", Qt.ToolTipRole)
        self.sf.setItemData(1, "Subtitles for web players", Qt.ToolTipRole)
        self.sf.setItemData(2, "Spoken text only, as a transcript", Qt.ToolTipRole)
        self.sf.setMinimumWidth(150)
        self.sl = QComboBox()
        self.sl.setToolTip("Subtitle language")
        self.sl.setMinimumWidth(250)
        self.sl.setMaxVisibleItems(18)
        self.sl.activated.connect(self._sub_picked)
        # audio track: only shown when the pasted video has several languages
        self.al = QComboBox()
        self.al.setToolTip("Audio track (language)")
        self.al.setMinimumWidth(200)
        self.al.setMaxVisibleItems(18)
        self.al.activated.connect(self._audio_picked)
        self.al.hide()
        for c in (self.sl, self.al):
            c.setIconSize(QSize(16, 16))

        # advanced options (only the ones that matter for the mode and the site are shown)
        self.video_more = QWidget()
        self.video_more.setObjectName("Transparent")
        self.more_grid = g = QGridLayout(self.video_more)
        g.setContentsMargins(2, 4, 0, 0)
        g.setHorizontalSpacing(32)
        g.setVerticalSpacing(2)
        self.cb_thumb = QCheckBox("Embed thumbnail")
        self.cb_meta = QCheckBox("Embed metadata")
        self.cb_chap = QCheckBox("Embed chapters")
        self.cb_subs = QCheckBox("Embed subtitles")
        self.cb_compat = QCheckBox("Maximum compatibility (H.264)")
        self.cb_compat.setToolTip("Plays everywhere (Windows, phones, video editors). Off = sometimes higher quality (VP9/AV1).")
        self.cb_playlist = QCheckBox("Download whole playlist")
        self.cb_sponsor = QCheckBox("Remove sponsor segments")
        self.cb_sponsor.setToolTip("Removes sponsors, self-promotion and “subscribe” reminders through SponsorBlock.")
        self.cb_split = QCheckBox("Split by chapters")
        self.cb_split.setToolTip("One file per chapter, in a folder named after the video. Videos without chapters stay one file.")
        self.cb_thumbfile = QCheckBox("Save thumbnail as image")
        self.cb_thumbfile.setToolTip("As a .jpg next to the file.")
        self.cb_norm = QCheckBox("Normalize volume")
        self.cb_norm.setToolTip("All downloads play equally loud. Re-encodes files that are too quiet or too loud.")
        self.cb_sync = QCheckBox("Keep in sync")
        self.cb_sync.setToolTip("For playlists, channels and profiles. Later only what's new is downloaded, on start or with “Sync now”.")
        self.clip_from = QLineEdit()
        self.clip_from.setPlaceholderText("from  0:00")
        self.clip_to = QLineEdit()
        self.clip_to.setPlaceholderText("to  end")
        for e in (self.clip_from, self.clip_to):
            e.setFixedWidth(120)
        self.clip_lbl = label("Clip only", "formlabel")
        self.clip_fields = QWidget()
        self.clip_fields.setObjectName("Transparent")
        cl = hbox(self.clip_from, label("–", "muted"), self.clip_to, "stretch")
        cl.setContentsMargins(0, 0, 0, 0)
        self.clip_fields.setLayout(cl)
        # name -> (checkbox, modes it applies to); related boxes sit next to each other (3 per row)
        self._opt_boxes = [
            ("thumb", self.cb_thumb, ("video", "audio")), ("thumbfile", self.cb_thumbfile, ("video", "audio")),
            ("meta", self.cb_meta, ("video", "audio")), ("chapters", self.cb_chap, ("video", "audio")),
            ("split", self.cb_split, ("video", "audio")), ("sponsor", self.cb_sponsor, ("video", "audio")),
            ("compat", self.cb_compat, ("video",)), ("subs", self.cb_subs, ("video",)),
            ("normalize", self.cb_norm, ("audio",)), ("playlist", self.cb_playlist, ("video", "audio", "subtitles", "thumbnail")),
            ("sync", self.cb_sync, ("video", "audio")),
        ]
        for col in range(3):
            g.setColumnStretch(col, 1)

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
              + f" – {self.locked.title} can't download {'it' if n == 1 else 'them'}.", "info")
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
            ic, title, sub = s.icon, f"{s.service} Downloader", "Songs, albums & playlists"
        elif s.id == "web":  # any other site: its name, e.g. "vimeo.com"
            host = (urlparse(self._first_link).hostname or "").removeprefix("www.")
            ic, title, sub = s.icon, host or s.page_title, "Other site · 1000+ sites supported"
        else:
            ic, title, sub = s.icon, s.page_title, s.page_subtitle
        if others:
            sub += f" · and links of {others} more {'site' if others == 1 else 'sites'}"
        state = (ic, title, sub, self.head.state[3])
        if state != self.head.state:
            self.head.state = state
            self.head.setMinimumWidth(self.head._content_width())
            self.head.update()

    def _video_site(self) -> YtDlpModule | None:
        return self.site if isinstance(self.site, YtDlpModule) else None

    def _modes(self) -> list[str]:
        v = self._video_site()
        return v.modes() if v is not None else ["video", "audio", "subtitles", "thumbnail"]

    def _shown_mode(self) -> str:
        modes = self._modes()
        return self._mode_pref if self._mode_pref in modes else modes[0]

    def _hidden(self, name: str) -> bool:
        v = self._video_site()
        if name == "sync":
            return v is not None and not v.supports_sync
        return v is not None and v.option_hidden(name)

    def _sync_rows(self) -> None:
        """Show the controls that fit the site of the link (no link: everything a video site can do)."""
        music = self._music_site() is not None
        mode = self._shown_mode()
        modes = self._modes()
        site = self._video_site()
        for i, v in enumerate(self.mode._values):
            b = self.mode.group.button(i)
            b.setVisible(v in modes)
            if v == "thumbnail":  # audio-only sites (SoundCloud, Bandcamp) have a cover, not a thumbnail
                b.setText("Cover" if site is not None and not site.supports_video else "Thumbnail")
        self.mode.set_value(mode)
        self.mode.setVisible(not music and len(modes) > 1)
        self.vq.setVisible(not music and mode == "video")
        self.af.setVisible(not music and mode == "audio")
        self.aq.setVisible(not music and mode == "audio" and self.af.currentData() in ("mp3", "m4a", "opus"))
        self.sf.setVisible(not music and mode == "subtitles")
        self.sl.setVisible(not music and mode == "subtitles")
        self.al.setVisible(not music and mode in ("video", "audio") and self.al.count() > 1)
        self.fmt.setVisible(music)
        self._sync_more_btn()
        self._layout_options(mode)
        self._show_more()
        self._sync_target()

    def _sync_more_btn(self) -> None:
        """Options need a known site; a music link set to "Cover only" has none."""
        cover = self._music_site() is not None and self.fmt.currentData() == "cover"
        self.more_btn.setEnabled(bool(self._ready) and not cover)
        self.more_btn.setToolTip("Options depend on the site. Paste a link first." if not self._ready
                                 else "Covers have no options" if cover else "")

    def _show_more(self) -> None:
        on = self.more_btn.isChecked() and self.more_btn.isEnabled()
        music = self._music_site() is not None
        motion.reveal(self.video_more, on and not music)
        motion.reveal(self.music_more, on and music)

    def _layout_options(self, mode: str) -> None:
        """Lays out the checkboxes that matter for this mode and site without gaps."""
        g = self.more_grid
        for _, w, _ in self._opt_boxes:
            g.removeWidget(w)
        g.removeWidget(self.clip_lbl)
        g.removeWidget(self.clip_fields)
        shown = [w for n, w, modes in self._opt_boxes if mode in modes and not self._hidden(n)]
        for i, w in enumerate(shown):
            g.addWidget(w, i // 3, i % 3)
        for _, w, _ in self._opt_boxes:
            w.setVisible(w in shown)
        clip = mode in ("video", "audio") and not self._hidden("clip")
        if clip:
            row = (len(shown) + 2) // 3
            g.addWidget(self.clip_lbl, row, 0)
            g.addWidget(self.clip_fields, row, 1, 1, 2)
        self.clip_lbl.setVisible(clip)
        self.clip_fields.setVisible(clip)

    def _target_dir(self):
        s = self.site
        if isinstance(s, MusicLinkModule):
            return s.base_dir
        if isinstance(s, YtDlpModule):
            return self.ctx.settings.get_path(s.folder_key(self._shown_mode())) or output_root()
        return output_root()  # no link yet: the folder every site saves into

    def _sync_target(self) -> None:
        self.target.setText(self._target_dir().name)

    def _open_target(self) -> None:
        d = self._target_dir()
        d.mkdir(parents=True, exist_ok=True)
        open_in_explorer(d)

    # ---------------------------------------------------------------- video options (shared by every yt-dlp site)
    def _load_options(self) -> None:
        raw = self.ctx.settings.get(self._options_key())
        if not raw and self.locked is None:  # before the Download tab: the YouTube tab's choices
            raw = self.ctx.settings.get("youtube.last_options") or {}
        raw = raw or {}
        o = DownloadOptions(**{k: v for k, v in raw.items() if k in DownloadOptions.__dataclass_fields__})
        self._mode_pref = o.mode
        self._audio_pref = raw.get("audio_pref") or ""
        self._sub_pref = raw.get("sub_pref") or system_lang()
        self.vq.setCurrentIndex(max(0, self.vq.findData(o.video_quality)))
        self.af.setCurrentIndex(max(0, self.af.findData(o.audio_format)))
        self.aq.setCurrentIndex(max(0, self.aq.findData(o.audio_quality)))
        self.sf.setCurrentIndex(max(0, self.sf.findData(o.sub_format)))
        for cb, v in ((self.cb_thumb, o.embed_thumbnail), (self.cb_meta, o.embed_metadata),
                      (self.cb_chap, o.embed_chapters), (self.cb_subs, o.embed_subs), (self.cb_compat, o.compat),
                      (self.cb_playlist, o.playlist), (self.cb_sponsor, o.sponsorblock),
                      (self.cb_split, o.split_chapters), (self.cb_thumbfile, o.save_thumbnail),
                      (self.cb_norm, o.normalize)):
            cb.setChecked(v)
        self._fill_languages()
        for w in (self.vq, self.af, self.aq, self.sf):
            w.currentIndexChanged.connect(lambda *_: self._save_options())
        for _, b, _ in self._opt_boxes:
            if b is not self.cb_sync:
                b.toggled.connect(lambda *_: self._save_options())

    def _mode_clicked(self, mode: str) -> None:
        self._mode_pref = mode
        self._save_options()
        self._sync_rows()

    def video_options(self, url: str | None = None) -> DownloadOptions:
        """The options as shown (``restrict`` per site still applies). Track choices only count for the analyzed
        link (``url``); other links get the original audio and the preferred subtitle language."""
        mode = self._shown_mode()
        o = DownloadOptions(
            mode=mode, video_quality=self.vq.currentData(), compat=self.cb_compat.isChecked(),
            audio_format=self.af.currentData(), audio_quality=self.aq.currentData(),
            embed_thumbnail=self.cb_thumb.isChecked(), embed_metadata=self.cb_meta.isChecked(),
            embed_chapters=self.cb_chap.isChecked(), embed_subs=self.cb_subs.isChecked(),
            playlist=self.cb_playlist.isChecked(), sponsorblock=self.cb_sponsor.isChecked(),
            split_chapters=self.cb_split.isChecked(), save_thumbnail=self.cb_thumbfile.isChecked(),
            normalize=self.cb_norm.isChecked(),
            clip_start=self.clip_from.text().strip(), clip_end=self.clip_to.text().strip(),
            sub_format=self.sf.currentData() or "srt")
        analyzed = url is not None and url == self._info_url and self._info is not None
        if analyzed and mode in ("video", "audio") and not self.al.isHidden():
            code, original, name = self.al.currentData() or ("", True, "")
            if not original:
                o.audio_lang, o.audio_name = code, name
        if mode == "subtitles":
            data = self.sl.currentData() if analyzed else None
            if data:
                o.sub_lang, o.sub_kind, o.sub_name = data
            else:
                o.sub_lang, o.sub_name = self._sub_pref, language_name(self._sub_pref)
        return o

    def _save_options(self) -> None:
        o = asdict(self.video_options())
        for k in PER_DOWNLOAD:
            o.pop(k)
        o["mode"] = self._mode_pref  # the choice, not what this site shows (SoundCloud: audio only)
        o["audio_pref"], o["sub_pref"] = self._audio_pref, self._sub_pref
        self.ctx.settings.set(self._options_key(), o)

    def _options_key(self) -> str:
        """The Download tab's video options are shared by every site; a site's own tab keeps its own (as before)."""
        return f"{self.locked.id}.last_options" if self.locked is not None else OPTIONS_KEY

    # ---------------------------------------------------------------- languages of the pasted link
    def _probe_url(self) -> None:
        groups = self.groups(self.url_edit.text())
        site, urls = groups[0] if len(groups) == 1 else (None, [])
        url = urls[0] if len(urls) == 1 and isinstance(site, YtDlpModule) else ""
        if url == self._info_url and (self._info is not None or url == self._probing):
            return
        if not url:
            self._set_info("", None)
            return
        if url in self._info_cache:
            self._set_info(url, self._info_cache[url])
            return
        exe = self.ctx.components.get("ytdlp").locate()
        if not exe:
            return
        extra = []
        deno = self.ctx.components.get("deno").locate()
        if deno:
            extra += ["--js-runtimes", f"deno:{deno}"]
        extra += site.cookie_args(force=False)
        self._probing = url
        self._set_info(url, None)
        run_in_thread(lambda: probe(exe, url, extra),
                      lambda info: self._probed(url, info), lambda e: self._probed(url, None, e))

    def _probed(self, url: str, info: MediaInfo | None, error: Exception | None = None) -> None:
        if error:
            log.info("could not read the languages of %s: %s", url, error)
        if len(self._info_cache) > 30:
            self._info_cache.pop(next(iter(self._info_cache)))
        self._info_cache[url] = info
        if url == self._probing:
            self._probing = ""
        if url == self._info_url:
            self._set_info(url, info)

    def _set_info(self, url: str, info: MediaInfo | None) -> None:
        self._info_url, self._info = url, info
        self._fill_languages()
        self._sync_rows()

    def _fill_languages(self) -> None:
        info, loading = self._info, bool(self._info_url) and self._probing == self._info_url
        sub_icon = icon("subtitles", T.TEXT_MUTED, 32)
        # ---- audio tracks
        self.al.clear()
        if info and len(info.audio) > 1:
            spk = icon("speaker", T.TEXT_MUTED, 32)
            for t in info.audio:
                self.al.addItem(spk, f"{t.name} (original)" if t.original else t.name, (t.code, t.original, t.name))
            pref = [i for i, t in enumerate(info.audio) if self._audio_pref and base_lang(t.code) == self._audio_pref]
            self.al.setCurrentIndex(pref[0] if pref else 0)
        # ---- subtitle languages
        self.sl.clear()
        self.sl.setEnabled(True)
        if loading:
            self.sl.addItem(sub_icon, "Checking languages …")
            self.sl.setEnabled(False)
        elif info is not None and not info.subtitles:
            self.sl.addItem(sub_icon, "No subtitles available")
            self.sl.setEnabled(False)
        elif info is not None:
            translated = False
            for s in info.subtitles:
                if s.kind == "translated" and not translated:
                    translated = True
                    self.sl.insertSeparator(self.sl.count())
                self.sl.addItem(sub_icon, s.label, (s.key, s.kind, s.label))
            best = pick_subtitle(info.subtitles, self._sub_pref, info.language)
            for i in range(self.sl.count()):
                if best and (self.sl.itemData(i) or ("",))[0] == best.key and self.sl.itemData(i)[1] == best.kind:
                    self.sl.setCurrentIndex(i)
                    break
        else:  # nothing analyzed (no link, several links, or it failed): languages to prefer
            codes = sorted({self._sub_pref, system_lang(), *COMMON_LANGS}, key=lambda c: language_name(c).lower())
            for c in codes:
                self.sl.addItem(sub_icon, language_name(c), None)
                self.sl.setItemData(self.sl.count() - 1, c, Qt.UserRole + 1)
            self.sl.setCurrentIndex(max(0, codes.index(self._sub_pref) if self._sub_pref in codes else 0))

    def _sub_picked(self, index: int) -> None:
        data = self.sl.itemData(index)
        code = data[0] if data else self.sl.itemData(index, Qt.UserRole + 1)
        if code:
            self._sub_pref = base_lang(code)
            self._save_options()

    def _audio_picked(self, index: int) -> None:
        code, original, _ = self.al.itemData(index) or ("", True, "")
        self._audio_pref = "" if original else base_lang(code)
        self._save_options()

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
                self.ctx.notify.emit("That's not a link", "Paste the full address, starting with https://", "warning")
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
        self._queue(groups, o, keep_in_sync=True)
        foreign = [u for u in find_links(text) if u not in {x for _, us in groups for x in us}]
        self._keep_site = True  # the next link of the same site needs no new look
        self.url_edit.setText(" ".join(foreign))  # links of other sites stay, with their banner
        self.clip_from.clear()
        self.clip_to.clear()
        self.cb_sync.setChecked(False)  # per link, not remembered
        self.cb_music_sync.setChecked(False)

    def _queue(self, groups, o: DownloadOptions, keep_in_sync: bool = False) -> None:
        """Hand each site its links (music services: their own settings; yt-dlp sites: the shown options)."""
        dupes: list[tuple[YtDlpModule, str, DownloadOptions, object]] = []
        waiting = 0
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
                    site.keep_in_sync(u, so, title)
                continue
            queued = [u for u in urls if site.in_queue(u, so)]
            waiting += len(queued)
            urls = [u for u in urls if u not in queued]
            before = site.downloaded_before(urls, so)
            fresh = [u for u in urls if u not in before]
            if fresh:
                site.add_urls(fresh, so)
            dupes += [(site, u, so, e) for u, e in before.items()]
        self._show_dupes(dupes)
        if waiting:
            self.ctx.notify.emit("Already in the queue" if waiting == 1 else f"{waiting} links already in the queue",
                                 "", "info")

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
            b.add_action("Show file", lambda: open_in_explorer(files[-1], True))
        else:
            b.set(f"{len(dupes)} of the links were downloaded before – they were skipped.", "info")
        b.add_action("Download again", again, kind="primary")
        b.add_action("✕", lambda: b.setVisible(False), kind="ghost")
        b.setVisible(True)
