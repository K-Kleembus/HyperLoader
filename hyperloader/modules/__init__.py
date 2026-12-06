"""Module registry. Order here = order under "More" (and of the default tab bar, see ``core/tabs.py``).

To add a feature: write a ToolModule subclass and add it to MODULES.
"""
from .apple_music import AppleMusicModule
from .converter import ConverterModule
from .home import HomeModule
from .instrumentler import InstrumentlerModule
from .more import MoreModule
from .settings_page import SettingsModule
from .sites import (
    BandcampModule, FacebookModule, InstagramModule, OtherSitesModule, RedditModule, SoundCloudModule,
    TwitchModule, XModule,
)
from .spotify import SpotifyModule
from .tiktok import TikTokModule
from .transcribe import TranscribeModule
from .youtube import YouTubeModule

MODULES = [
    HomeModule,
    YouTubeModule,
    TikTokModule,
    InstagramModule,
    XModule,
    TwitchModule,
    RedditModule,
    FacebookModule,
    SpotifyModule,
    AppleMusicModule,
    SoundCloudModule,
    BandcampModule,
    InstrumentlerModule,
    ConverterModule,
    TranscribeModule,
    OtherSitesModule,  # takes any link, so it comes after every site with its own tab
    MoreModule,
    SettingsModule,  # keep last (not a tab, opened via the gear button)
]
