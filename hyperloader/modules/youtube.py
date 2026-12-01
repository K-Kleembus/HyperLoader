from ..core.theme import ACCENT_RED
from .ytdlp_base import YtDlpModule


class YouTubeModule(YtDlpModule):
    id = "youtube"
    title = "YouTube"
    icon = "download"
    accent = ACCENT_RED
    description = "Videos und Musik von YouTube als MP4 oder MP3 herunterladen."
    url_regex = r"(youtube\.com/|youtu\.be/|music\.youtube\.com/)"
    url_placeholder = "YouTube-Link einfügen"
    page_title = "YouTube Downloader"
    page_subtitle = "Videos & Musik herunterladen – Shorts, Playlists, Ausschnitte"
