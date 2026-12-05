"""Colors, sizes and the stylesheet.

The base palette is a deep, slightly cool charcoal. Behind every page the window
paints a soft glow in the current tab's accent (``ui/backdrop.py``), and cards are
slightly see-through so it shows. Every tab brings its own *accent* (a solid color or a two-stop gradient). Each page gets its own
stylesheet built once at startup, so switching tabs swaps colors instantly
(nothing has to be re-styled at switch time).

Sizing system - use these instead of ad-hoc numbers so everything lines up:
    CONTROL_H      height of every button / input / combo / segmented control
    CONTROL_H_BIG  the one big input row (e.g. the URL field)
    RADIUS         corner radius of controls
    RADIUS_CARD    corner radius of cards / banners
    GAP            spacing between controls in a row
"""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QBrush, QColor, QLinearGradient
from PySide6.QtWidgets import QApplication

from .paths import ASSETS_DIR, CACHE_DIR

# ---------------------------------------------------------------- base palette
BG = "#111217"           # window background (under the accent glow)
BG_DEEP = "#0C0D11"      # dialogs' darker areas
SURFACE = "#1B1C21"      # cards (solid variant)
CARD_BG = "rgba(255, 255, 255, 0.035)"    # cards: frosted glass, the background glow tints them
CARD_BG_HOVER = "rgba(255, 255, 255, 0.06)"
CARD_BORDER = "rgba(255, 255, 255, 0.07)"
HEADER_BG = "rgba(10, 11, 14, 0.72)"      # top bar
SIDEBAR_BG = "rgba(10, 11, 14, 0.38)"     # settings navigation
SURFACE_2 = "#232429"    # inputs, buttons
HOVER = "#2E2F35"
PRESSED = "#28292E"
BORDER = "#2C2D33"
BORDER_STRONG = "#44454C" # checkbox frames, scrollbar handles
TEXT = "#ECEEF3"
TEXT_MUTED = "#9CA2AF"
TEXT_FAINT = "#666C7A"
SUCCESS = "#3DD68C"
WARNING = "#F0B44C"
DANGER = "#F0565B"
INFO = "#5B8DEF"

FONT_FAMILY = "Segoe UI Variable Text, Segoe UI, sans-serif"

# ---------------------------------------------------------------- sizing system
CONTROL_H = 34
CONTROL_H_BIG = 40
ICON_BTN = 36            # square icon buttons (job actions etc.)
RADIUS = 5
RADIUS_CARD = 8
GAP = 8
PAGE_MARGIN = 28
LABEL_COL = 220          # width of the label column in forms


@dataclass(frozen=True)
class Accent:
    start: str
    end: str | None = None      # None = solid color
    on_accent: str = "#FFFFFF"  # text color on top of the accent

    @property
    def stop(self) -> str:
        return self.end or self.start

    def qss_brush(self) -> str:
        if not self.end or self.end == self.start:
            return self.start
        return f"qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {self.start}, stop:1 {self.end})"

    def gradient(self, x1: float, y1: float, x2: float, y2: float) -> QBrush:
        g = QLinearGradient(x1, y1, x2, y2)
        g.setColorAt(0, QColor(self.start))
        g.setColorAt(1, QColor(self.stop))
        return QBrush(g)

    def light(self) -> str:
        """A lighter variant for text/icons on dark background."""
        return QColor(self.start).lighter(130).name()


# Predefined accents. New modules can define their own.
ACCENT_BLUE = Accent("#5555AA", "#6A6AC8")
ACCENT_RED = Accent("#D93636", "#F05A4A")
ACCENT_PINK_YELLOW = Accent("#EE5A9C", "#F5C24F", on_accent="#1C1C1C")
ACCENT_GREEN = Accent("#1ED760", "#7AD66B", on_accent="#121212")
ACCENT_APPLE_MUSIC = Accent("#FA233B", "#FB5C74")      # the Apple Music app icon
ACCENT_TIKTOK = Accent("#FE2C55", "#FF4D6D")           # TikTok red (the cyan is in the logo)


def with_alpha(color: str, alpha: int) -> str:
    c = QColor(color)
    return f"rgba({c.red()}, {c.green()}, {c.blue()}, {alpha})"


def _check_icon(color: str) -> str:
    """Checkbox tick in the given color (QSS can only reference files)."""
    target = CACHE_DIR / f"check_{color.lstrip('#')}.svg"
    if not target.exists():
        svg = (ASSETS_DIR / "check.svg").read_text(encoding="utf-8").replace("#1C1C1C", color)
        target.write_text(svg, encoding="utf-8")
    return target.as_posix()


def build_stylesheet(a: Accent) -> str:
    brush = a.qss_brush()
    hl = a.light()
    soft = with_alpha(a.start, 45)
    h = CONTROL_H - 2          # content height (QSS min-height excludes the 1px border)
    hb = CONTROL_H_BIG - 2
    return f"""
* {{ font-family: {FONT_FAMILY}; font-size: 10pt; color: {TEXT}; outline: none; }}
QMainWindow, QDialog {{ background: {BG}; }}
#Page {{ background: transparent; }}
QWidget#Transparent, QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; }}
QToolTip {{ background: {SURFACE_2}; color: {TEXT}; border: 1px solid {BORDER}; padding: 5px 8px; border-radius: {RADIUS}px; }}

/* ---------- typography ---------- */
QLabel {{ background: transparent; }}
QLabel[role="h1"] {{ font-size: 20pt; font-weight: 600; }}
QLabel[role="h2"] {{ font-size: 13pt; font-weight: 600; }}
QLabel[role="h3"] {{ font-size: 10.5pt; font-weight: 600; }}
QLabel[role="muted"] {{ color: {TEXT_MUTED}; }}
QLabel[role="faint"] {{ color: {TEXT_FAINT}; font-size: 9pt; }}
QLabel[role="accent"] {{ color: {hl}; font-weight: 600; }}
QLabel[role="success"] {{ color: {SUCCESS}; }}
QLabel[role="warning"] {{ color: {WARNING}; }}
QLabel[role="danger"] {{ color: {DANGER}; }}
QLabel[role="formlabel"] {{ color: {TEXT}; min-height: {CONTROL_H}px; max-height: {CONTROL_H}px; }}

/* ---------- cards ---------- */
QFrame#Card, QFrame#CardHover {{ background: {CARD_BG}; border: 1px solid {CARD_BORDER}; border-radius: {RADIUS_CARD}px; }}
QFrame#CardHover:hover {{ border: 1px solid {a.start}; background: {CARD_BG_HOVER}; }}
QFrame#Divider {{ background: {BORDER}; max-height: 1px; min-height: 1px; border: none; }}
QFrame#IconTile {{ background: transparent; border: none; }}

/* ---------- buttons (all exactly CONTROL_H high) ---------- */
QPushButton {{
    background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: {RADIUS}px;
    padding: 0px 14px; min-height: {h}px; max-height: {h}px; color: {TEXT};
}}
QPushButton:hover {{ background: {HOVER}; }}
QPushButton:pressed {{ background: {PRESSED}; }}
QPushButton:disabled {{ color: {TEXT_FAINT}; background: {SURFACE}; }}
QPushButton:checked {{ background: {soft}; border: 1px solid {a.start}; }}
QPushButton[size="big"] {{ min-height: {hb}px; max-height: {hb}px; padding: 0px 18px; }}
QPushButton[kind="primary"] {{ background: {brush}; color: {a.on_accent}; border: 1px solid transparent; font-weight: 600; }}
QPushButton[kind="primary"]:hover {{ border: 1px solid rgba(255,255,255,70); }}
QPushButton[kind="primary"]:disabled {{ background: {HOVER}; color: {TEXT_FAINT}; }}
QPushButton[kind="ghost"] {{ background: transparent; border: 1px solid transparent; }}
QPushButton[kind="ghost"]:hover {{ background: {HOVER}; }}
QPushButton[kind="danger"] {{ background: transparent; border: 1px solid {DANGER}; color: {DANGER}; }}
QPushButton[kind="danger"]:hover {{ background: {with_alpha(DANGER, 40)}; }}

QToolButton {{ background: transparent; border: 1px solid transparent; border-radius: {RADIUS}px; padding: 0px; }}
QToolButton:hover {{ background: {HOVER}; }}
QToolButton:pressed {{ background: {PRESSED}; }}

/* segmented control: a rounded track with rounded pills inside */
QFrame#Segmented {{ background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: {RADIUS}px; }}
QPushButton[kind="segment"] {{
    background: transparent; border: none; border-radius: {RADIUS - 1}px; padding: 0px 14px;
    min-height: {CONTROL_H - 8}px; max-height: {CONTROL_H - 8}px; color: {TEXT_MUTED};
}}
QPushButton[kind="segment"]:hover {{ background: {HOVER}; color: {TEXT}; }}
QPushButton[kind="segment"]:checked {{ background: {brush}; color: {a.on_accent}; }}

/* ---------- inputs ---------- */
QLineEdit, QSpinBox, QComboBox {{
    background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: {RADIUS}px; padding: 0px 10px;
    min-height: {h}px; max-height: {h}px;
    selection-background-color: {a.start}; selection-color: {a.on_accent};
}}
QPlainTextEdit, QTextEdit {{
    background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: {RADIUS}px; padding: 6px 8px;
    selection-background-color: {a.start}; selection-color: {a.on_accent};
}}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus {{ border: 1px solid {a.start}; }}
QLineEdit[size="big"] {{ font-size: 11pt; padding: 0px 14px; min-height: {hb}px; max-height: {hb}px; }}
QComboBox::drop-down {{ border: none; width: 26px; }}
QComboBox::down-arrow {{ image: url({_chevron_icon()}); width: 10px; height: 10px; }}
QComboBox QAbstractItemView {{
    background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: {RADIUS}px; padding: 4px;
    selection-background-color: {soft}; selection-color: {TEXT}; outline: none;
}}
QComboBox QAbstractItemView::item {{ min-height: 28px; padding: 0px 8px; border-radius: {RADIUS - 1}px; }}
QSpinBox::up-button, QSpinBox::down-button {{ width: 0px; border: none; }}

QCheckBox {{ spacing: 10px; background: transparent; min-height: {CONTROL_H}px; }}
QCheckBox::indicator {{ width: 18px; height: 18px; border-radius: 4px; border: 1px solid {BORDER_STRONG}; background: {SURFACE_2}; }}
QCheckBox::indicator:hover {{ border-color: {a.start}; }}
QCheckBox::indicator:checked {{ background: {brush}; border-color: transparent; image: url({_check_icon(a.on_accent)}); }}

/* ---------- progress ---------- */
QProgressBar {{ background: {SURFACE_2}; border: none; border-radius: 2px; max-height: 4px; min-height: 4px; color: transparent; }}
QProgressBar::chunk {{ background: {brush}; border-radius: 2px; }}

/* ---------- lists ---------- */
QListWidget {{ background: transparent; border: none; }}
QListWidget::item {{ padding: 0px 12px; min-height: {CONTROL_H + 4}px; border-radius: {RADIUS}px; margin: 1px 0px; }}
QListWidget::item:hover {{ background: {SURFACE_2}; }}
QListWidget::item:selected {{ background: {soft}; color: {TEXT}; }}
QTreeWidget {{ background: {CARD_BG}; border: 1px solid {CARD_BORDER}; border-radius: {RADIUS_CARD}px; padding: 4px;
              outline: none; }}
QTreeWidget::item {{ min-height: {CONTROL_H}px; padding: 0px 6px; border: none; }}
QTreeWidget::item:hover {{ background: {SURFACE_2}; }}
QTreeWidget::item:selected {{ background: {soft}; color: {TEXT}; }}
QHeaderView {{ background: transparent; border: none; }}
QHeaderView::section {{ background: transparent; color: {TEXT_MUTED}; border: none; border-bottom: 1px solid {BORDER};
                        padding: 6px 6px; font-weight: 600; }}

/* ---------- scrollbars ---------- */
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {BORDER_STRONG}; border-radius: 3px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: {TEXT_FAINT}; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {BORDER_STRONG}; border-radius: 3px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: none; border: none; width: 0px; height: 0px; }}

QMenu {{ background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: {RADIUS}px; padding: 4px; }}
QMenu::item {{ padding: 7px 22px 7px 10px; border-radius: {RADIUS - 1}px; }}
QMenu::item:selected {{ background: {soft}; }}
QMenu::icon {{ padding-left: 8px; }}
QMenu::separator {{ height: 1px; background: {BORDER}; margin: 4px 6px; }}
"""


def _chevron_icon() -> str:
    target = CACHE_DIR / "chevron_down.svg"
    if not target.exists():
        target.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10" viewBox="0 0 10 10">'
            f'<path d="M1.5 3.5l3.5 3.5 3.5-3.5" fill="none" stroke="{TEXT_MUTED}" stroke-width="1.4" '
            'stroke-linecap="round" stroke-linejoin="round"/></svg>', encoding="utf-8")
    return target.as_posix()


class ThemeManager(QObject):
    """Tracks the accent of the visible tab.

    Pages carry their own stylesheet (see ``style_page``); switching tabs only
    repaints the few custom-painted widgets (header line, logo), so it is instant.
    """

    accent_changed = Signal(object)  # Accent

    def __init__(self) -> None:
        super().__init__()
        self.accent: Accent = ACCENT_BLUE
        self._cache: dict[Accent, str] = {}

    def stylesheet(self, accent: Accent) -> str:
        if accent not in self._cache:
            self._cache[accent] = build_stylesheet(accent)
        return self._cache[accent]

    def apply_app(self, accent: Accent) -> None:
        """Base stylesheet for the whole app (dialogs, toasts, header)."""
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(self.stylesheet(accent))
        self.set_current(accent)

    def style_page(self, page, accent: Accent) -> None:
        page.setStyleSheet(self.stylesheet(accent))

    def set_current(self, accent: Accent) -> None:
        if accent != self.accent:
            self.accent = accent
            self.accent_changed.emit(accent)


theme = ThemeManager()
