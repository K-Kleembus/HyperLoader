from ..core.theme import ACCENT_RED
from .ytdlp_base import YtDlpModule


class YouTubeModule(YtDlpModule):
    id = "youtube"
    title = "YouTube"
    icon = "download"
    accent = ACCENT_RED
    description = "Download videos and music from YouTube as MP4 or MP3."
    url_regex = r"(youtube\.com/|youtu\.be/|music\.youtube\.com/)"
    url_placeholder = "Paste a YouTube link"
    page_title = "YouTube Downloader"
    page_subtitle = "Download videos & music – Shorts, playlists, clips"
