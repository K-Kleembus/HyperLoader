"""Icons rendered from the Windows 11 'Segoe Fluent Icons' font (MDL2 fallback).

No image files needed: ``icon("download", "#fff")``. Service logos (``icon("youtube")``)
come from ``brand_icons.py`` and keep their own colors.
"""
from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import (
    QBrush, QColor, QFont, QFontDatabase, QGuiApplication, QIcon, QLinearGradient, QPainter, QPainterPath, QPixmap,
)

from .brand_icons import brand_pixmap, is_brand

GLYPHS = {
    "home": "", "settings": "", "download": "", "music": "",
    "folder": "", "paste": "", "cancel": "", "retry": "",
    "delete": "", "video": "", "audio": "", "log": "",
    "add": "", "check": "", "error": "", "info": "",
    "clock": "", "open": "", "link": "", "mic": "",
    "clear": "", "update": "", "more": "", "search": "",
    "file": "", "play": "", "send": "", "warning": "",
    "chevron_down": "", "chevron_right": "", "package": "",
    "puzzle": "", "bolt": "", "history": "", "globe": "",
    "album": "", "cut": "", "list": "", "sliders": "",
    "eye": "\ue890", "eye_off": "\ued1a", "phone": "\ue8ea", "notes": "\ue8d6",
    "subtitles": "\ue7f0", "speaker": "\ue767",
    "apps": "\ue8a9", "pin": "\ue718", "pinned": "\ue842", "power": "\ue7e8", "copy": "\ue8c8",
    "convert": "\ue8ab", "shrink": "\ue73f", "grip": "\ue76f", "back": "\ue72b", "account": "\ue77b", "chevron_up": "\ue70e",
    "image": "\ue8b9",
}


@lru_cache(maxsize=1)
def icon_font_family() -> str:
    families = set(QFontDatabase.families())
    for name in ("Segoe Fluent Icons", "Segoe MDL2 Assets"):
        if name in families:
            return name
    return "Segoe UI Symbol"


def glyph(name: str) -> str:
    return GLYPHS.get(name, "?")


def icon_font(px: int = 16) -> QFont:
    f = QFont(icon_font_family())
    f.setPixelSize(px)
    return f


def screen_ratio() -> float:
    screen = QGuiApplication.primaryScreen()
    return screen.devicePixelRatio() if screen else 1.0


@lru_cache(maxsize=512)
def icon(name: str, color: str = "#EEEEEE", size: int = 32) -> QIcon:
    pm = QPixmap(size, size)
    if is_brand(name):  # same padding as the font glyphs
        pm.fill(Qt.transparent)
        logo = brand_pixmap(name, int(size * 0.9))
        p = QPainter(pm)
        p.drawPixmap((size - logo.width()) // 2, (size - logo.height()) // 2, logo)
        p.end()
        return QIcon(pm)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)
    p.setFont(icon_font(int(size * 0.72)))
    p.setPen(QColor(color))
    p.drawText(QRectF(0, 0, size, size), Qt.AlignCenter, glyph(name))
    p.end()
    ic = QIcon(pm)
    return ic


# the logo's default colors = the app's default accent (ACCENT_BLUE, the home tab)
LOGO_START, LOGO_END = "#5555AA", "#6A6AC8"


def app_icon_pixmap(size: int = 256, start: str = LOGO_START, end: str = LOGO_END, mid: str | None = None) -> QPixmap:
    """The HyperLoader logo: a rounded square with a gradient and a lightning bolt."""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    g = QLinearGradient(0, 0, size, size)
    g.setColorAt(0, QColor(start))
    if mid:
        g.setColorAt(0.5, QColor(mid))
    g.setColorAt(1, QColor(end))
    r = size * 0.22
    path = QPainterPath()
    path.addRoundedRect(QRectF(size * 0.04, size * 0.04, size * 0.92, size * 0.92), r, r)
    p.fillPath(path, QBrush(g))
    # lightning bolt
    s = size / 100
    bolt = QPainterPath()
    pts = [(56, 14), (26, 56), (47, 56), (40, 86), (74, 40), (52, 40), (60, 14)]
    bolt.moveTo(pts[0][0] * s, pts[0][1] * s)
    for x, y in pts[1:]:
        bolt.lineTo(x * s, y * s)
    bolt.closeSubpath()
    p.fillPath(bolt, QColor("#FFFFFF"))
    p.end()
    return pm


def app_icon(start: str = LOGO_START, end: str = LOGO_END, mid: str | None = None,
             sizes: tuple[int, ...] = (16, 24, 32, 48, 64, 128, 256)) -> QIcon:
    ic = QIcon()
    for s in sizes:
        ic.addPixmap(app_icon_pixmap(s, start, end, mid))
    return ic
