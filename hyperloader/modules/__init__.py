"""Module registry. Order here = order of the tabs.

To add a feature: write a ToolModule subclass and append it to MODULES.
"""
from .home import HomeModule
from .instrumentler import InstrumentlerModule
from .settings_page import SettingsModule
from .spotify import SpotifyModule
from .youtube import YouTubeModule

MODULES = [
    HomeModule,
    YouTubeModule,
    SpotifyModule,
    InstrumentlerModule,
    SettingsModule,  # keep last (not a tab, opened via the gear button)
]
