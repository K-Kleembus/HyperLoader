"""TikTok tab: single videos and whole profiles via yt-dlp (everything else: ``ytdlp_base.py``)."""
from ..core.theme import ACCENT_TIKTOK
from .ytdlp_base import YtDlpModule


class TikTokModule(YtDlpModule):
    id = "tiktok"
    title = "TikTok"
    icon = "tiktok"
    accent = ACCENT_TIKTOK
    category = "video"
    description = "Download TikTok videos, sounds and whole profiles."
    url_regex = r"tiktok\.com/"
    url_placeholder = "www.tiktok.com/@name/video/…"
    page_title = "TikTok Downloader"
    page_subtitle = "Download videos or whole profiles"
    default_filename = "%(uploader)s - %(title).80B [%(id)s].%(ext)s"
    hidden_options = ("chapters", "subs", "sponsor", "clip", "playlist")
    collection_regex = r"tiktok\.com/@[^/?#\s]+/?(?:[?#]|$)"  # a profile: all its videos
    compat_before_res = True  # the top resolution is often HEVC only
