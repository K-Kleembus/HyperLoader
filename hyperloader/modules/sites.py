"""More yt-dlp sites. Each one is a small subclass - UI, options, cookies and errors come from ``ytdlp_base.py``.

They are listed under "More" and can be pinned to the tab bar like any other tool.
"""
from __future__ import annotations


from ..core import theme as T
from .ytdlp_base import YtDlpModule

SOCIAL_FILENAME = "%(uploader)s - %(title).80B [%(id)s].%(ext)s"
# SponsorBlock only knows YouTube; most sites have neither subtitles nor chapters
NO_EXTRAS = ("chapters", "subs", "sponsor")


class InstagramModule(YtDlpModule):
    id = "instagram"
    title = "Instagram"
    icon = "instagram"
    accent = T.ACCENT_INSTAGRAM
    category = "video"
    description = "Reels, videos and posts from Instagram."
    url_regex = r"instagram\.com/"
    url_placeholder = "www.instagram.com/reel/…"
    page_title = "Instagram Downloader"
    page_subtitle = "Download reels and posts"
    default_filename = SOCIAL_FILENAME
    hidden_options = NO_EXTRAS


class XModule(YtDlpModule):
    id = "x"
    title = "X"
    icon = "x"
    accent = T.ACCENT_X
    category = "video"
    description = "Videos and GIFs from posts on X (Twitter)."
    url_regex = r"(?:^|//|\.)(?:x|twitter)\.com/"
    url_placeholder = "x.com/name/status/…"
    page_title = "X Downloader"
    page_subtitle = "Download videos from posts"
    default_filename = SOCIAL_FILENAME
    hidden_options = NO_EXTRAS


class TwitchModule(YtDlpModule):
    id = "twitch"
    title = "Twitch"
    icon = "twitch"
    accent = T.ACCENT_TWITCH
    category = "video"
    description = "Past broadcasts, highlights and clips from Twitch."
    url_regex = r"twitch\.tv/"
    url_placeholder = "www.twitch.tv/videos/…"
    page_title = "Twitch Downloader"
    page_subtitle = "Download broadcasts and clips"
    default_filename = SOCIAL_FILENAME
    hidden_options = ("subs", "sponsor")


class RedditModule(YtDlpModule):
    id = "reddit"
    title = "Reddit"
    icon = "reddit"
    accent = T.ACCENT_REDDIT
    category = "video"
    description = "Videos and GIFs from Reddit posts."
    url_regex = r"(?:reddit\.com/|redd\.it/)"
    url_placeholder = "www.reddit.com/r/…/comments/…"
    page_title = "Reddit Downloader"
    page_subtitle = "Download videos from posts"
    default_filename = "%(title).80B [%(id)s].%(ext)s"
    hidden_options = NO_EXTRAS


class FacebookModule(YtDlpModule):
    id = "facebook"
    title = "Facebook"
    icon = "facebook"
    accent = T.ACCENT_FACEBOOK
    category = "video"
    description = "Videos and reels from Facebook."
    url_regex = r"(?:facebook\.com/|fb\.watch/)"
    url_placeholder = "www.facebook.com/watch/?v=…"
    page_title = "Facebook Downloader"
    page_subtitle = "Download videos and reels"
    default_filename = SOCIAL_FILENAME
    hidden_options = NO_EXTRAS


class SoundCloudModule(YtDlpModule):
    id = "soundcloud"
    title = "SoundCloud"
    icon = "soundcloud"
    accent = T.ACCENT_SOUNDCLOUD
    category = "music"
    description = "Tracks, sets and playlists from SoundCloud."
    url_regex = r"soundcloud\.com/"
    url_placeholder = "soundcloud.com/artist/track"
    page_title = "SoundCloud Downloader"
    page_subtitle = "Download tracks and sets"
    default_filename = "%(uploader)s - %(title)s.%(ext)s"
    supports_video = False
    hidden_options = NO_EXTRAS


class BandcampModule(YtDlpModule):
    id = "bandcamp"
    title = "Bandcamp"
    icon = "bandcamp"
    accent = T.ACCENT_BANDCAMP
    category = "music"
    description = "Tracks and albums from Bandcamp – what the free player streams."
    url_regex = r"bandcamp\.com/"
    url_placeholder = "artist.bandcamp.com/album/…"
    page_title = "Bandcamp Downloader"
    page_subtitle = "Download tracks and albums"
    supports_video = False  # the title already reads "Artist - Track"
    hidden_options = NO_EXTRAS


class OtherSitesModule(YtDlpModule):
    """Every other site yt-dlp supports. Keep it last in MODULES: links go to a site's own tab first."""

    id = "web"
    title = "Other sites"
    icon = "globe"
    accent = T.ACCENT_WEB
    category = "video"
    description = "Links from more than 1000 other sites – news, sports, podcasts, video platforms."
    url_regex = r"https?://"
    url_placeholder = "Paste a link from any site …"
    page_title = "Other sites"
    page_subtitle = "Download from more than 1000 sites"
    hidden_options = ("sponsor",)

    def claims_url(self, url: str) -> bool:
        return False  # the fallback, never "the" place for a link

    def extract_urls(self, text: str) -> list[str]:
        # the clipboard suggestion leaves links that have their own tab to that tab
        return [u for u in super().extract_urls(text)
                if not any(m is not self and m.claims_url(u) for m in self.ctx.modules)]
