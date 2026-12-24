"""Shared base for every site yt-dlp downloads from.

Sites have no page of their own: the Download tab (``download.py``) recognizes the link, shows the options and
hands the link to the site. A new site (SoundCloud, Twitch, Instagram ...) is a ~15 line subclass:

    class SoundCloudModule(YtDlpModule):
        id = "soundcloud"; title = "SoundCloud"; accent = Accent("#FF5500", "#FF8800")
        url_regex = r"soundcloud\\.com/"
        supports_video = False

Everything else - options, queue, cookies, logs, error messages - is shared.
Options that make no sense for a site are listed in ``hidden_options``.
The options themselves are in ``ytdlp_options.py``, one running download in ``ytdlp_job.py``.
"""
from __future__ import annotations

import os
import re
from dataclasses import asdict, replace
from pathlib import Path

from PySide6.QtWidgets import QWidget

from ..core import sync
from ..core.components import ytdlp_speed_args
from ..core.history import url_key
from ..core.module import ToolModule
from ..core.paths import APP_DIR, CACHE_DIR, output_root
from ..core.settings import Field
from .ytdlp_info import base_lang
from .sync_start import ALL, SyncStart, SyncStartJob
from .ytdlp_job import YtDlpJob
from .ytdlp_options import (
    DownloadOptions, SPONSOR_CATEGORIES, SUB_PART, _plain, dir_key, download_variant, preview_filename, split_args, system_lang,
)

URL_RE = re.compile(r"https?://\S+", re.I)


def firefox_installed() -> bool:
    return (Path(os.environ.get("APPDATA", "")) / "Mozilla" / "Firefox" / "Profiles").is_dir()


# ====================================================================== module
# option name on the Download tab -> field of DownloadOptions (see YtDlpModule.restrict)
OPTION_ATTRS = {"thumb": "embed_thumbnail", "thumbfile": "save_thumbnail", "meta": "embed_metadata",
                "chapters": "embed_chapters", "split": "split_chapters", "sponsor": "sponsorblock",
                "compat": "compat", "subs": "embed_subs", "normalize": "normalize", "playlist": "playlist"}

# a scheduled stream: seconds between checks whether it started (yt-dlp waits for the announced time first)
LIVE_RETRY = "30-300"

# channels and profiles: "newest first", so a position in the list says nothing (see is_channel)
CHANNEL_RE = re.compile(r"youtube\.com/(@|channel/|c/|user/)", re.I)


class YtDlpModule(ToolModule):
    """One site yt-dlp downloads from. The Download tab takes its links (``hub``); pinned, it has a tab of its own."""

    is_site = True
    view = None  # its own tab's page (DownloaderView), once opened
    icon = "download"
    url_regex = r"https?://"
    url_placeholder = "Paste a link …"
    supports_video = True
    page_title = "Downloader"
    page_subtitle = "Download video & audio"
    default_filename = "%(title)s.%(ext)s"
    # options hidden on this tab: thumb, meta, chapters, subs, compat, playlist, sponsor, clip
    hidden_options: tuple[str, ...] = ()
    # links matching this (e.g. a profile) always download all of it, into a subfolder
    collection_regex = ""
    # "maximum compatibility" wins over resolution (sites whose top resolution is only HEVC)
    compat_before_res = False

    @property
    def supports_subtitles(self) -> bool:
        return self.supports_video and "subs" not in self.hidden_options

    # ---------------------------------------------------------------- settings
    def settings_fields(self) -> list[Field]:
        p = self.id
        subs = [Field(f"{p}.subs_dir", "Subtitle folder", "folder", section="Save locations",
                      default_factory=lambda: str(output_root() / f"{self.title} Subtitles"))
                ] if self.supports_subtitles else []
        return [
            Field(f"{p}.video_dir", "Video folder", "folder", section="Save locations",
                  default_factory=lambda: str(output_root() / f"{self.title} Video")),
            Field(f"{p}.audio_dir", "Audio folder", "folder", section="Save locations",
                  default_factory=lambda: str(output_root() / f"{self.title} Audio")),
            *subs,
            Field(f"{p}.filename", "File name", "text", self.default_filename, section="Save locations",
                  help="yt-dlp output template, e.g. %(uploader)s - %(title)s.%(ext)s",
                  preview=lambda t: preview_filename(t, "mp4" if self.supports_video else "mp3")),
            Field(f"{p}.parallel", "Max parallel downloads", "int", 2, minimum=1, maximum=6, section="Downloads"),
            Field(f"{p}.rate_limit", "Max. download speed", "text", "", section="Downloads",
                  help="Empty = unlimited. Example: 5M (5 MB/s) or 500K"),
            Field(f"{p}.sub_langs", "Subtitle languages", "text", "de.*,en.*", section="Downloads",
                  help="Used by “Embed subtitles” in video downloads"),
            Field(f"{p}.cookies_mode", "Use cookies", "choice", "on_error", section="Cookies",
                  choices=self.cookie_choices(), help="For age-restricted and private videos."),
            Field(f"{p}.cookies_file", "cookies.txt", "file", section="Cookies",
                  default_factory=lambda: str(APP_DIR / "cookies.txt"), file_filter="Cookies (*.txt)"),
            Field(f"{p}.extra_args", "Extra yt-dlp arguments", "text", "", section="Advanced"),
        ]

    def s(self, name: str, default=None):
        return self.ctx.settings.get(f"{self.id}.{name}", default)

    # ---------------------------------------------------------------- cookies
    def cookie_choices(self) -> list[tuple[str, str]]:
        """Only what works here: Chrome, Edge, Opera & co. lock their cookies away from other programs, so reading
        them straight from a browser only works with Firefox, and is offered only when it's installed."""
        out = [("Never", "never"), ("Only when a download fails", "on_error"), ("Always (cookies.txt)", "always")]
        return out + [("Always, from Firefox", "browser")] if firefox_installed() else out
    def _cookie_file(self) -> Path | None:
        p = self.ctx.settings.get_path(f"{self.id}.cookies_file")
        return p if p and p.is_file() else None

    def cookies_on_error(self) -> bool:
        mode = self.s("cookies_mode")
        return mode == "on_error" and self._cookie_file() is not None

    def cookie_args(self, force: bool) -> list[str]:
        mode = self.s("cookies_mode")
        if mode == "browser":
            return ["--cookies-from-browser", "firefox"]
        if mode == "always" or (force and mode == "on_error"):
            f = self._cookie_file()
            return ["--cookies", str(f)] if f else []
        return []

    # ---------------------------------------------------------------- command line
    def build_args(self, url: str, o: DownloadOptions, out_dir: Path, part_tag: str = SUB_PART) -> list[str]:
        comps = self.ctx.components
        template = self.s("filename") or self.default_filename
        collection = self.is_collection(url)
        if collection:
            template = "%(playlist_title)s/" + template
        elif o.playlist and self.is_channel(url):
            template = "%(playlist_title|Playlist)s/%(upload_date>%Y-%m-%d|)s - " + template
        elif o.playlist:
            template = "%(playlist_title|Playlist)s/%(playlist_index|0)02d - " + template
        subs_only = o.mode == "subtitles"
        if subs_only:  # raw file first, cleaned + converted when yt-dlp is done (see _finish_subtitles)
            template = (template.replace(".%(ext)s", part_tag + ".%(ext)s") if ".%(ext)s" in template
                        else template + part_tag)
        elif o.clip_start or o.clip_end:
            stamp = f"{o.clip_start or '0'}-{o.clip_end or 'end'}".replace(":", ".")
            template = template.replace(".%(ext)s", f" [{stamp}].%(ext)s")
        a = ["--ignore-config", "--newline", "--no-colors", "--encoding", "utf-8",
             "--no-quiet", "--progress", "--no-simulate",
             "--cache-dir", str(CACHE_DIR / "yt-dlp"),
             # JSON (j): a title is text from the site – escaped, a line break in it can't forge our own lines
             "--print", "before_dl:[HL:T]%(.{playlist_index,n_entries,format_id,playlist_title,title,live_status})j",
             "--print", "after_move:[HL:F]%(filepath)s",
             "--progress-template", "download:[HL:P]%(progress._percent_str)s|%(progress._speed_str)s|%(progress._eta_str)s"
             "|%(progress.downloaded_bytes)s|%(progress.elapsed)s",
             "-P", str(out_dir), "-o", template,
             "--no-mtime",  # files dated now: "written by this download" (cleanup, chapters) relies on it
             # names short enough that folder + (playlist folder +) name stay under Windows' 260 characters
             "--trim-filenames", str(max(40, min(180, 240 - len(str(out_dir)) - (90 if "/" in template else 0)))),
             "--yes-playlist" if o.playlist or collection else "--no-playlist"]
        ff = comps.get("ffmpeg").locate()
        if ff:
            a += ["--ffmpeg-location", str(ff)]
        deno = comps.get("deno").locate()
        if deno:
            a += ["--js-runtimes", f"deno:{deno}"]
        a += ytdlp_speed_args()
        if o.latest and (o.playlist or collection) and not o.sync_id:
            # the first N items yt-dlp gets to (channels and profiles list the newest first); counts across a
            # channel's tabs, unlike --playlist-items. yt-dlp ends with 101 when it stops there (see YtDlpJob)
            a += ["--max-downloads", str(o.latest)]

        if o.mode == "thumbnail":  # the picture only: the best one the site has, as a .jpg
            a += ["--skip-download", "--write-thumbnail", "--convert-thumbnails", "jpg", "--force-overwrites",
                  "--no-write-playlist-metafiles"]
            a += self._extra_args()
            return a + ["--", url]

        # audio track: the chosen language, else the same language in another region, else the original
        langs = []
        if o.audio_lang:
            langs = [f"[language={o.audio_lang}]"]
            if base_lang(o.audio_lang) != o.audio_lang:
                langs.append(f"[language^={base_lang(o.audio_lang)}]")
        if subs_only:
            if o.sub_kind == "manual":
                a += ["--write-subs"]
            elif o.sub_kind:
                a += ["--write-auto-subs"]
            else:  # a preferred language: real subtitles if there are any, else auto captions
                a += ["--write-subs", "--write-auto-subs"]
            a += ["--skip-download", "--force-overwrites", "--sub-langs", o.sub_lang or system_lang(),
                  "--sub-format", "srt/vtt/best", "--convert-subs", "srt"]
            a += self._extra_args()
            return a + ["--", url]
        if o.mode == "audio":
            a += ["-f", "/".join([f"ba{x}" for x in langs] + ["bestaudio/best"]),
                  "-x", "--audio-format", o.audio_format]
            if o.audio_format in ("mp3", "m4a", "opus"):
                a += ["--audio-quality", o.audio_quality]
        else:
            sort = [f"res:{o.video_quality}"] if o.video_quality else ["res"]
            if o.compat:
                sort = ["vcodec:h264", *sort] if self.compat_before_res else sort + ["vcodec:h264"]
                sort += ["acodec:m4a"]
            a += ["-f", "/".join([f"bv*+ba{x}" for x in langs] + ["bv*+ba/b"]), "-S", ",".join(sort),
                  "--merge-output-format", "mp4"]
            if o.embed_subs:
                a += ["--embed-subs", "--sub-langs", self.s("sub_langs") or "de.*,en.*"]
        if o.embed_thumbnail and not (o.mode == "audio" and o.audio_format == "wav"):
            a += ["--embed-thumbnail"]
        if o.embed_metadata:
            a += ["--embed-metadata"]
        if o.embed_chapters:
            a += ["--embed-chapters"]
        # live streams only (yt-dlp ignores both for normal videos): from the beginning, and waiting for the start
        if o.live_from_start:
            a += ["--live-from-start"]
        if o.live_wait and not (o.playlist or collection or o.sync_id):  # a playlist would wait for one premiere
            a += ["--wait-for-video", LIVE_RETRY]
        if o.split_chapters and not (o.clip_start or o.clip_end):
            folder = template.rsplit("/", 1)[0] + "/" if "/" in template else ""
            a += ["--split-chapters", "-o", f"chapter:{folder}%(title)s/%(section_number)02d - %(section_title)s.%(ext)s"]
        if o.save_thumbnail:
            a += ["--write-thumbnail", "--convert-thumbnails", "jpg"]
        if o.sponsorblock == "remove":
            a += ["--sponsorblock-remove", SPONSOR_CATEGORIES]
        elif o.sponsorblock == "mark":  # chapters named after the segment ("Sponsor"), the video stays whole
            a += ["--sponsorblock-mark", SPONSOR_CATEGORIES]
            if "--embed-chapters" not in a:
                a += ["--embed-chapters"]
        if o.sync_id:
            a += ["--download-archive", str(sync.archive(o.sync_id))]
        if o.clip_start or o.clip_end:
            a += ["--download-sections", f"*{o.clip_start or '0'}-{o.clip_end or 'inf'}", "--force-keyframes-at-cuts"]
        a += self._extra_args()
        return a + ["--", url]

    def _extra_args(self) -> list[str]:
        a = ["--limit-rate", self.s("rate_limit")] if self.s("rate_limit") else []
        extra = (self.s("extra_args") or "").strip()
        if extra:
            a += split_args(extra)
        return a

    # ---------------------------------------------------------------- options for this site
    def option_hidden(self, name: str) -> bool:
        """Hidden for this site – "split" goes with "chapters", "thumbfile" with "thumb"."""
        parent = {"split": "chapters", "thumbfile": "thumb"}.get(name, name)
        return name in self.hidden_options or parent in self.hidden_options

    def modes(self) -> list[str]:
        if not self.supports_video:
            return ["audio", "thumbnail"]
        return ["video", "audio"] + (["subtitles"] if self.supports_subtitles else []) + ["thumbnail"]

    def folder_key(self, mode: str) -> str:
        """Where a mode saves: the picture goes with the videos (audio-only sites: with the audio)."""
        if mode == "thumbnail" and not self.supports_video:
            mode = "audio"
        return f"{self.id}.{dir_key(mode)}"

    def restrict(self, o: DownloadOptions) -> DownloadOptions:
        """The options as this site can use them: what it can't do is switched off (the choice itself is kept on
        the Download tab, so the next link of another site gets it again)."""
        o = replace(o)
        if o.mode not in self.modes():
            o.mode = self.modes()[0]
        for name, attr in OPTION_ATTRS.items():
            if self.option_hidden(name):
                setattr(o, attr, "" if attr == "sponsorblock" else False)
        if self.option_hidden("clip") or o.mode in ("subtitles", "thumbnail"):
            o.clip_start = o.clip_end = ""
        if not self.supports_sync:  # no playlists here
            o.latest = 0
        return o

    def is_collection(self, url: str) -> bool:
        return bool(self.collection_regex and re.search(self.collection_regex, url, re.I))

    def playlist_kind(self, url: str) -> str | None:
        """What the link itself says: "list" (playlist/channel: everything), "single" (one video), "both" (a
        video inside a playlist: ask) or None (can't tell: the "Download whole playlist" box decides)."""
        return None

    def is_channel(self, url: str) -> bool:
        """A channel or profile ("newest first"): its items are named by date, not by a position that changes
        with every new upload (a synced channel got "01 - …" again on every sync)."""
        return bool(CHANNEL_RE.search(url)) or self.is_collection(url)

    def split_by_playlist(self, urls: list[str], o: DownloadOptions, ask=None) -> list[tuple[DownloadOptions, list[str]]]:
        """The links with the playlist choice each of them needs. ``ask(n)`` is asked once for the links that are
        a video inside a playlist: True = whole playlist, False = only the video, None = don't download them."""
        out: dict[bool, list[str]] = {}
        both = []
        for u in urls:
            kind = self.playlist_kind(u)
            if kind == "both":
                both.append(u)
            else:
                out.setdefault(o.playlist if kind is None else kind == "list", []).append(u)
        if both:
            answer = ask(len(both)) if ask else o.playlist
            if answer is not None:
                out.setdefault(bool(answer), []).extend(both)
        return [(replace(o, playlist=flag), us) for flag, us in out.items() if us]

    # ---------------------------------------------------------------- routing
    @property
    def hub(self):
        """The Download tab: the queue every site shares."""
        return self.ctx.module("download")

    def build_page(self) -> QWidget:
        """This site's own tab (when pinned or opened under More): the Download page, just for this site."""
        from .download import DownloaderView
        self.hub.page()  # the shared queue
        self.view = DownloaderView(self, locked=self)
        return self.view.page

    def offer_link(self, url: str) -> bool:
        self.page()
        self.view.fill(url)
        return True

    def receive_text(self, text: str) -> bool:
        urls = self.extract_urls(text)
        if urls:
            self.add_urls(urls)
            return True
        return False

    def extract_urls(self, text: str) -> list[str]:
        return [u.rstrip(").,;\"'") for u in URL_RE.findall(text or "") if re.search(self.url_regex, u, re.I)]

    def claims_url(self, url: str) -> bool:
        return bool(re.search(self.url_regex, url, re.I))

    # ---------------------------------------------------------------- synced links
    @property
    def supports_sync(self) -> bool:  # playlists/channels/profiles exist on this site
        return "playlist" not in self.hidden_options or bool(self.collection_regex)

    @staticmethod
    def sync_options(o: DownloadOptions) -> dict:
        """What a synced link remembers of the options (not what belongs to one video or one download)."""
        return {k: v for k, v in asdict(o).items() if k not in (
            "clip_start", "clip_end", "sync_id", "sub_lang", "sub_kind", "sub_name", "audio_lang", "audio_name",
            "latest")}

    def is_synced(self, url: str, o: DownloadOptions) -> bool:
        """This link is already kept in sync this way: it continues where it is, nothing to ask."""
        return sync.find(self.id, url, self.sync_options(o)) is not None

    def keep_in_sync(self, url: str, o: DownloadOptions, title: str = "", start: SyncStart | None = None) -> None:
        """Remember the link and download it now (``start``: everything, the latest N, or nothing older than today);
        later syncs only fetch what's new. A link that is already synced just syncs."""
        known = self.is_synced(url, o)
        item = sync.add(self.id, url, title or url, self.sync_options(o))
        if known or start is None or start.mode == ALL:
            self.sync_item(item)
            return
        self.hub.page()
        self.hub.queue.add(SyncStartJob(self, item, start))

    def sync_item(self, item: dict) -> None:
        if any(getattr(getattr(j, "opts", None), "sync_id", "") == item["id"] for j in self.lane_jobs()):
            return  # still running (e.g. "Sync now" during the sync on start): two runs would write the same files
        raw = item.get("options") or {}
        o = DownloadOptions(**{k: v for k, v in raw.items() if k in DownloadOptions.__dataclass_fields__})
        o = replace(o, playlist=True, sync_id=item["id"], clip_start="", clip_end="", latest=0)
        self.add_urls([item["url"]], o)

    def in_queue(self, url: str, o: DownloadOptions) -> bool:
        """The same link, downloaded the same way, is already waiting or running (double click, Enter + click):
        a second run would write the very same files at the same time."""
        key = url_key(url)  # same options in every respect (playlist, format, quality, …): else it's another file

        def same(a) -> bool:  # a sync run counts whatever its options: it writes into the same folder
            return a is not None and (bool(a.sync_id) or _plain(a) == _plain(o))
        return any(getattr(j, "source", None) == key and same(getattr(j, "opts", None)) and not j.state.finished
                   for j in self.lane_jobs())

    def downloaded_before(self, urls: list[str], o: DownloadOptions) -> dict[str, object]:
        """Single videos that were downloaded the same way before and whose files still exist."""
        if o.playlist or not self.ctx.settings.get("general.warn_duplicates"):
            return {}
        out = {}
        for u in urls:
            if self.is_collection(u):
                continue
            e = self.ctx.history.find(url_key(u), download_variant(o))
            if e is not None:
                out[u] = e
        return out

    def add_urls(self, urls: list[str], opts: DownloadOptions | None = None) -> None:
        """Queue downloads (``opts`` None: the options shown on the Download tab, as this site can use them)."""
        hub = self.hub
        hub.page()  # makes sure the queue exists
        o = self.restrict(opts if opts is not None else hub.video_options(self))
        for u in urls:
            hub.queue.add(YtDlpJob(self, u, o))
