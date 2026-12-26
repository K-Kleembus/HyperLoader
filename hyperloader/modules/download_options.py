"""The options panel of the Download page for yt-dlp sites: mode, quality, format, clip, subtitle and audio
languages of the pasted link, and remembering what was picked. A part of ``DownloaderView`` (download.py)."""
from __future__ import annotations

import logging
from dataclasses import asdict

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QGridLayout, QLineEdit, QSpinBox, QWidget

from ..core import theme as T
from ..core.icons import icon
from ..core.tasks import run_in_thread
from ..ui import motion
from ..ui.widgets import hbox, label
from ..ui.controls import Segmented
from .ytdlp_options import (
    AUDIO_FORMATS, AUDIO_QUALITIES, COMMON_LANGS, SPONSORBLOCK, SUBTITLE_FORMATS, VIDEO_QUALITIES, DownloadOptions, system_lang,
)
from .ytdlp_base import YtDlpModule
from .ytdlp_info import MediaInfo, base_lang, estimate, language_name, pick_subtitle, probe

log = logging.getLogger("hyperloader.download")

OPTIONS_KEY = "download.video_options"
# per download, not remembered
PER_DOWNLOAD = ("clip_start", "clip_end", "audio_lang", "audio_name", "sub_lang", "sub_kind", "sub_name",
                "sync_id", "latest")
LATEST_TIP = ("Channels and profiles list the newest first: these are the newest. Playlists keep their own order: "
              "these are the first entries in the playlist, not always the newest.")


class VideoOptions:
    """Mixed into ``DownloaderView``: uses its fields (``site``, ``url_edit``, ``hub`` …)."""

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
        self.cb_playlist.setToolTip("For sites whose links don't say it. YouTube links decide themselves: a playlist or channel "
                                    "downloads everything, a video in a playlist asks.")
        # SponsorBlock: sponsors, self-promotion and "subscribe" reminders kept, marked as chapters or cut out
        self.sponsor = QComboBox()
        for t, v in SPONSORBLOCK:
            self.sponsor.addItem(t, v)
        self.sponsor.setItemData(0, "The video stays as it is", Qt.ToolTipRole)
        self.sponsor.setItemData(1, "Chapters show where they are; you can skip them in the player", Qt.ToolTipRole)
        self.sponsor.setItemData(2, "The segments are removed from the file", Qt.ToolTipRole)
        self.sponsor.setAccessibleName("Sponsor segments (SponsorBlock)")
        self.sponsor.setToolTip("Sponsors, self-promotion and “subscribe” reminders, found by SponsorBlock")
        self.sponsor_box = QWidget()
        self.sponsor_box.setObjectName("Transparent")
        sl = hbox(label("Sponsor segments"), self.sponsor, "stretch")
        sl.setContentsMargins(0, 0, 0, 0)
        self.sponsor_box.setLayout(sl)
        self.cb_split = QCheckBox("Split by chapters")
        self.cb_split.setToolTip("One file per chapter, in a folder named after the video. Videos without chapters stay one file.")
        self.cb_thumbfile = QCheckBox("Save thumbnail as image")
        self.cb_thumbfile.setToolTip("As a .jpg next to the file.")
        self.cb_norm = QCheckBox("Normalize volume")
        self.cb_norm.setToolTip("All downloads play equally loud. Re-encodes files that are too quiet or too loud.")
        self.cb_sync = QCheckBox("Keep in sync")
        self.cb_sync.setToolTip("For playlists, channels and profiles. Later only what's new is downloaded, on start or with “Sync now”.")
        # live streams (shown when the pasted link is one; the choice applies to every live link)
        self.cb_live_start = QCheckBox("Record from the start")
        self.cb_live_start.setToolTip("A running live stream is recorded from its beginning, not from now.")
        self.cb_live_wait = QCheckBox("Wait until it starts")
        self.cb_live_wait.setToolTip("A scheduled live stream: the download waits and starts recording when it begins.")
        # only the first N of a playlist/channel (the newest of a channel): per download, like a clip
        self.cb_latest = QCheckBox("Only the newest")
        self.cb_latest.setToolTip(LATEST_TIP)
        self.sp_latest = QSpinBox()
        self.sp_latest.setRange(1, 999)
        self.sp_latest.setValue(10)
        self.sp_latest.setFixedWidth(70)
        self.sp_latest.setAccessibleName("How many")
        self.sp_latest.setToolTip(LATEST_TIP)
        self.sp_latest.valueChanged.connect(lambda *_: self.cb_latest.setChecked(True))
        self.latest_box = QWidget()
        self.latest_box.setObjectName("Transparent")
        ll = hbox(self.cb_latest, self.sp_latest, "stretch")
        ll.setContentsMargins(0, 0, 0, 0)
        self.latest_box.setLayout(ll)
        self.clip_from = QLineEdit()
        self.clip_from.setPlaceholderText("from  0:00")
        self.clip_to = QLineEdit()
        self.clip_to.setPlaceholderText("to  end")
        for e in (self.clip_from, self.clip_to):
            e.setFixedWidth(120)
        self.clip_lbl = label("Only a part", "formlabel")
        self.clip_fields = QWidget()
        self.clip_fields.setObjectName("Transparent")
        cl = hbox(self.clip_from, label("–", "muted"), self.clip_to, "stretch")
        cl.setContentsMargins(0, 0, 0, 0)
        self.clip_fields.setLayout(cl)
        # name -> (checkbox, modes it applies to); related boxes sit next to each other (3 per row)
        self._opt_boxes = [
            ("thumb", self.cb_thumb, ("video", "audio")), ("thumbfile", self.cb_thumbfile, ("video", "audio")),
            ("meta", self.cb_meta, ("video", "audio")), ("chapters", self.cb_chap, ("video", "audio")),
            ("split", self.cb_split, ("video", "audio")), ("sponsor", self.sponsor_box, ("video", "audio")),
            ("compat", self.cb_compat, ("video",)), ("subs", self.cb_subs, ("video",)),
            ("normalize", self.cb_norm, ("audio",)), ("playlist", self.cb_playlist, ("video", "audio", "subtitles", "thumbnail")),
            ("latest", self.latest_box, ("video", "audio", "subtitles", "thumbnail")),
            ("sync", self.cb_sync, ("video", "audio")),
            ("live_start", self.cb_live_start, ("video", "audio")), ("live_wait", self.cb_live_wait, ("video", "audio")),
        ]
        for col in range(3):
            g.setColumnStretch(col, 1)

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
        if name == "latest" and v is not None and self._first_link and v.playlist_kind(self._first_link) == "single":
            return True  # one video: nothing to limit
        if name == "live_start":  # only for a stream that is running or about to
            return self._info is None or not self._info.live
        if name == "live_wait":
            return self._info is None or self._info.live_status != "is_upcoming"
        if name in ("sync", "latest"):  # sites with playlists, channels or profiles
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
        self._name_latest()
        self._update_estimate()
        self._sync_more_btn()
        self._layout_options(mode)
        self._show_more()
        self._sync_target()

    def _name_latest(self) -> None:
        """Honest about what "only N" gets: the newest of a channel, the first entries of a playlist."""
        site, url = self._video_site(), self._first_link
        playlist = site is not None and bool(url) and not site.is_channel(url)
        self.cb_latest.setText("Only the first" if playlist else "Only the newest")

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
                      (self.cb_playlist, o.playlist),
                      (self.cb_split, o.split_chapters), (self.cb_thumbfile, o.save_thumbnail),
                      (self.cb_norm, o.normalize), (self.cb_live_start, o.live_from_start),
                      (self.cb_live_wait, o.live_wait)):
            cb.setChecked(v)
        self.sponsor.setCurrentIndex(max(0, self.sponsor.findData(o.sponsorblock)))
        self._fill_languages()
        for w in (self.vq, self.af, self.aq, self.sf, self.sponsor):
            w.currentIndexChanged.connect(lambda *_: self._save_options())
        for w in (self.vq, self.aq):
            w.currentIndexChanged.connect(lambda *_: self._update_estimate())
        self.cb_compat.toggled.connect(lambda *_: self._update_estimate())
        self.al.activated.connect(lambda *_: self._update_estimate())
        for e in (self.clip_from, self.clip_to):
            e.textChanged.connect(lambda *_: self._update_estimate())
        for _, b, _ in self._opt_boxes:
            if isinstance(b, QCheckBox) and b is not self.cb_sync:  # not "Keep in sync"/"Only N": per download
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
            playlist=self.cb_playlist.isChecked(), sponsorblock=self.sponsor.currentData() or "",
            split_chapters=self.cb_split.isChecked(), save_thumbnail=self.cb_thumbfile.isChecked(),
            normalize=self.cb_norm.isChecked(),
            live_from_start=self.cb_live_start.isChecked(), live_wait=False,
            latest=self.sp_latest.value() if self.cb_latest.isChecked() and not self.latest_box.isHidden() else 0,
            clip_start=self.clip_from.text().strip(), clip_end=self.clip_to.text().strip(),
            sub_format=self.sf.currentData() or "srt")
        analyzed = url is not None and url == self._info_url and self._info is not None
        # waiting only for a link known to be a scheduled stream: --wait-for-video makes yt-dlp retry a deleted,
        # private or ended video forever ("Waiting for the live stream to start") instead of failing
        o.live_wait = self.cb_live_wait.isChecked() and analyzed and self._info.live_status == "is_upcoming"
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
        o["live_wait"] = self.cb_live_wait.isChecked()  # the box, not whether this link waits
        o["mode"] = self._mode_pref  # the choice, not what this site shows (SoundCloud: audio only)
        o["audio_pref"], o["sub_pref"] = self._audio_pref, self._sub_pref
        self.ctx.settings.set(self._options_key(), o)

    def _options_key(self) -> str:
        """The Download tab's video options are shared by every site; a site's own tab keeps its own (as before)."""
        return f"{self.locked.id}.last_options" if self.locked is not None else OPTIONS_KEY

    # ---------------------------------------------------------------- size and resolution of the pasted link
    def _update_estimate(self) -> None:
        """The line under the link: "1080p · approx. 245 MB" for what is chosen now; nothing when the site names
        neither, for several links, playlists, subtitles and pictures."""
        site, text = self._video_site(), ""
        if site is not None and self._info_url:
            if self._probing == self._info_url:
                text = "Checking size and resolution …" if self._shown_mode() in ("video", "audio") else ""
            elif self._info is not None:
                text = estimate(self._info, site.restrict(self.video_options(self._info_url)), site.compat_before_res)
        if text != self.size_lbl.text() or self.size_lbl.isHidden() == bool(text):
            if text:
                self.size_lbl.setText(text)
            motion.reveal(self.size_lbl, bool(text))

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
