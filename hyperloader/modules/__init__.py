"""Module registry. Order here = order of the tabs.

To add a feature: write a ToolModule subclass and append it to MODULES.
"""
from .apple_music import AppleMusicModule
from .home import HomeModule
from .instrumentler import InstrumentlerModule
from .settings_page import SettingsModule
from .spotify import SpotifyModule
from .tiktok import TikTokModule
from .youtube import YouTubeModule

MODULES = [
    HomeModule,
    YouTubeModule,
    TikTokModule,
    SpotifyModule,
    AppleMusicModule,
    InstrumentlerModule,
    SettingsModule,  # keep last (not a tab, opened via the gear button)
]
