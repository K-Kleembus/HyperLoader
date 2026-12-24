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

from PySide6.QtCore import QEasingCurve, QObject, QVariantAnimation, Signal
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
BORDER_STRONG = "#44454C" # scrollbar handles
BORDER_CHECK = "#6B7080"  # an empty checkbox: >= 3:1 on inputs, so it doesn't look disabled
TEXT = "#ECEEF3"
TEXT_MUTED = "#9CA2AF"
TEXT_FAINT = "#80869A"    # help texts, meta lines: still >= 4.5:1 on cards
TEXT_DISABLED = "#666C7A"
SUCCESS = "#3DD68C"
WARNING = "#F0B44C"
DANGER = "#F0565B"
INFO = "#5B8DEF"
FOCUS_RING = TEXT  # keyboard focus: light on every dark surface and every accent (ui/focus.py)

FONT_FAMILY = "Segoe UI Variable Text, Segoe UI, sans-serif"

# ---------------------------------------------------------------- sizing system
CONTROL_H = 34
CONTROL_H_BIG = 40
ICON_BTN = 36            # square icon buttons (job actions etc.)
RADIUS = 5
RADIUS_CARD = 8
GAP = 8
PAGE_MARGIN = 28
OPTIONS_BTN_W = 112      # the "Options" button on the download pages
LABEL_COL = 220          # width of the label column in forms


@dataclass(frozen=True)
class Accent:
    start: str
    end: str | None = None      # None = solid color
    on_accent: str = "#FFFFFF"  # text color on top of the accent
    mid: str | None = None      # optional middle stop (keeps two far-apart colors from blending to gray)

    @property
    def stop(self) -> str:
        return self.end or self.start

    def qss_brush(self) -> str:
        if not self.end or self.end == self.start:
            return self.start
        mid = f"stop:0.5 {self.mid}, " if self.mid else ""
        return f"qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {self.start}, {mid}stop:1 {self.end})"

    def gradient(self, x1: float, y1: float, x2: float, y2: float) -> QBrush:
        g = QLinearGradient(x1, y1, x2, y2)
        g.setColorAt(0, QColor(self.start))
        if self.mid:
            g.setColorAt(0.5, QColor(self.mid))
        g.setColorAt(1, QColor(self.stop))
        return QBrush(g)

    def light(self) -> str:
        """A lighter variant for text/icons on dark background."""
        return QColor(self.start).lighter(130).name()

    def fill(self) -> "Accent":
        """The accent as a background for white text (primary buttons, the chosen segment, ticked boxes): each
        color stop darkened just enough for WCAG AA (4.5:1) - same hue, so the brand stays recognizable. The
        bright brand colors themselves stay for glow, lines and icons."""
        return Accent(readable_on_white(self.start), readable_on_white(self.end) if self.end else None,
                      ON_ACCENT, readable_on_white(self.mid) if self.mid else None)


ON_ACCENT = "#FFFFFF"  # text and icons on an accent fill (Accent.fill)
MIN_CONTRAST = 4.6     # a bit over WCAG AA's 4.5, so rounding never drops below it


def luminance(color: str) -> float:
    """WCAG relative luminance (0 = black, 1 = white)."""
    c = QColor(color)

    def ch(v: int) -> float:
        v = v / 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * ch(c.red()) + 0.7152 * ch(c.green()) + 0.0722 * ch(c.blue())


def contrast(a: str, b: str) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def readable_on_white(color: str, target: float = MIN_CONTRAST) -> str:
    """``color`` darkened (HSL lightness down, hue and saturation kept) until white text on it reaches ``target``."""
    c = QColor(color)
    h, s, l, a = c.getHslF()
    while contrast(c.name(), ON_ACCENT) < target and l > 0:
        l = max(0.0, l - 0.01)
        c = QColor.fromHslF(max(h, 0.0), s, l, a)
    return c.name()


# Predefined accents. New modules can define their own.
ACCENT_BLUE = Accent("#5555AA", "#6A6AC8")
ACCENT_RED = Accent("#D93636", "#F05A4A")
ACCENT_PINK_YELLOW = Accent("#EE5A9C", "#F5C24F", on_accent="#1C1C1C")
ACCENT_GREEN = Accent("#1ED760", "#7AD66B", on_accent="#121212")
ACCENT_APPLE_MUSIC = Accent("#FA233B", "#FB5C74")      # the Apple Music app icon
ACCENT_TIKTOK = Accent("#FE2C55", "#25F4EE", mid="#9D4EDD")  # TikTok's neon pink and cyan
ACCENT_INSTAGRAM = Accent("#D62976", "#FA7E1E", mid="#E9465B")
ACCENT_X = Accent("#1D9BF0", "#6CC2F7")
ACCENT_TWITCH = Accent("#9146FF", "#B98CFF")
ACCENT_REDDIT = Accent("#FF4500", "#FF8717")
ACCENT_FACEBOOK = Accent("#0866FF", "#4D93FF")
ACCENT_SOUNDCLOUD = Accent("#FF5500", "#FF8C1A")
ACCENT_BANDCAMP = Accent("#3F8C9E", "#62B3C4")
ACCENT_WEB = Accent("#2E9E8F", "#4ACFA0")  # any other site
ACCENT_DOWNLOAD = Accent("#4F6BED", "#22B8E0")  # the Download tab while no link is in the field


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
    fill = a.fill().qss_brush()  # under white text: dark enough for 4.5:1
    on = ON_ACCENT
    sel = readable_on_white(a.start)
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
QPushButton:disabled {{ color: {TEXT_DISABLED}; background: {SURFACE}; }}
QPushButton:checked {{ background: {soft}; border: 1px solid {a.start}; }}
QPushButton[size="big"] {{ min-height: {hb}px; max-height: {hb}px; padding: 0px 18px; }}
QPushButton[kind="primary"] {{ background: {fill}; color: {on}; border: 1px solid transparent; font-weight: 600; }}
QPushButton[kind="primary"]:hover {{ border: 1px solid rgba(255,255,255,70); }}
QPushButton[kind="primary"]:disabled {{ background: {HOVER}; color: {TEXT_DISABLED}; }}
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
QPushButton[kind="segment"]:checked, QPushButton[kind="segment"]:checked:hover {{ background: transparent; color: {on}; }}
QFrame#SegmentPill {{ background: {fill}; border: none; border-radius: {RADIUS - 1}px; }}

/* ---------- inputs ---------- */
QLineEdit, QSpinBox, QComboBox {{
    background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: {RADIUS}px; padding: 0px 10px;
    min-height: {h}px; max-height: {h}px;
    selection-background-color: {sel}; selection-color: {on};
}}
QPlainTextEdit, QTextEdit {{
    background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: {RADIUS}px; padding: 6px 8px;
    selection-background-color: {sel}; selection-color: {on};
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
QCheckBox::indicator {{ width: 18px; height: 18px; border-radius: 4px; border: 1px solid {BORDER_CHECK}; background: {SURFACE_2}; }}
QCheckBox::indicator:hover {{ border-color: {a.start}; }}
QCheckBox::indicator:checked {{ background: {fill}; border-color: transparent; image: url({_check_icon(on)}); }}
QRadioButton {{ spacing: 10px; background: transparent; min-height: {CONTROL_H}px; }}
QRadioButton::indicator {{ width: 18px; height: 18px; border-radius: 10px; border: 1px solid {BORDER_CHECK}; background: {SURFACE_2}; }}
QRadioButton::indicator:hover {{ border-color: {a.start}; }}
QRadioButton::indicator:checked {{ width: 10px; height: 10px; border: 5px solid {a.start}; background: {ON_ACCENT}; }}
QListWidget::indicator {{ width: 18px; height: 18px; border-radius: 4px; border: 1px solid {BORDER_CHECK}; background: {SURFACE_2}; }}
QListWidget::indicator:checked {{ background: {fill}; border-color: transparent; image: url({_check_icon(on)}); }}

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

/* ---------- keyboard focus (ui/focus.py marks a widget focused by Tab; a click gives no ring) ---------- */
QPushButton[kbfocus="true"], QToolButton[kbfocus="true"], QLineEdit[kbfocus="true"], QComboBox[kbfocus="true"],
QSpinBox[kbfocus="true"], QFrame[kbfocus="true"] {{ border: 2px solid {FOCUS_RING}; }}
QPushButton[kind="segment"][kbfocus="true"] {{ border: 2px solid {FOCUS_RING}; }}
QCheckBox[kbfocus="true"] {{ color: {FOCUS_RING}; }}
QCheckBox[kbfocus="true"]::indicator {{ border: 2px solid {FOCUS_RING}; }}
QRadioButton[kbfocus="true"] {{ color: {FOCUS_RING}; text-decoration: underline; }}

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


def _mix_hex(a: str, b: str, t: float) -> str:
    ca, cb = QColor(a), QColor(b)
    return QColor.fromRgbF(ca.redF() + (cb.redF() - ca.redF()) * t, ca.greenF() + (cb.greenF() - ca.greenF()) * t,
                           ca.blueF() + (cb.blueF() - ca.blueF()) * t).name()


def _mix_hue(a: str, b: str, t: float) -> str:
    """Like _mix_hex, but around the color wheel (shortest way): blue → violet → pink instead of blue → gray → pink,
    so a color shift never passes through a washed-out gray."""
    ha, sa, va, _ = QColor(a).getHsvF()
    hb, sb, vb, _ = QColor(b).getHsvF()
    if ha < 0 or sa < 0.08:  # gray has no hue: take the other one's
        ha = hb
    if hb < 0 or sb < 0.08:
        hb = ha
    ha, hb = max(ha, 0.0), max(hb, 0.0)
    d = (hb - ha + 0.5) % 1.0 - 0.5
    return QColor.fromHsvF((ha + d * t) % 1.0, sa + (sb - sa) * t, va + (vb - va) * t).name()


def mix_accents(a: Accent, b: Accent, t: float) -> Accent:
    """Accent between a (t=0) and b (t=1) - used for the color shift between tabs."""
    if t <= 0:
        return a
    if t >= 1:
        return b
    a_mid = a.mid or _mix_hex(a.start, a.stop, 0.5)
    b_mid = b.mid or _mix_hex(b.start, b.stop, 0.5)
    mid = _mix_hue(a_mid, b_mid, t) if (a.mid or b.mid) else None
    return Accent(_mix_hue(a.start, b.start, t), _mix_hue(a.stop, b.stop, t),
                  b.on_accent if t >= 0.5 else a.on_accent, mid)


class ThemeManager(QObject):
    """Tracks the accent of the visible tab.

    Pages carry their own stylesheet (see ``style_page``), so their content switches
    instantly with the page. Everything around the pages (background, top bar, logo,
    tab indicator, taskbar icon) follows ``accent_frame``: a short, smooth color shift
    from the old to the new accent. Nothing waits for it - clicks work at any time.
    """

    accent_changed = Signal(object)  # Accent: the new target, emitted once
    accent_frame = Signal(object)    # Accent: the color shown right now, emitted every animation frame
    SHIFT_MS = 140

    def __init__(self) -> None:
        super().__init__()
        self.accent: Accent = ACCENT_BLUE   # target
        self.shown: Accent = ACCENT_BLUE    # currently displayed (mid-animation: a mix)
        self._from: Accent = ACCENT_BLUE
        self._anim = None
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
        self.set_current(accent, animate=False)

    def style_page(self, page, accent: Accent) -> None:
        page.setStyleSheet(self.stylesheet(accent))

    def set_current(self, accent: Accent, animate: bool = True) -> None:
        if accent == self.accent:
            return
        self.accent = accent
        self.accent_changed.emit(accent)
        if self._anim is None:
            self._anim = QVariantAnimation(self, startValue=0.0, endValue=1.0, duration=self.SHIFT_MS)
            self._anim.setEasingCurve(QEasingCurve.OutCubic)
            self._anim.valueChanged.connect(self._frame)
        self._anim.stop()
        if not animate:
            self._from = self.shown = accent
            self.accent_frame.emit(accent)
            return
        self._from = self.shown  # mid-animation switches continue from what is on screen
        self._anim.start()

    def _frame(self, t) -> None:
        self.shown = mix_accents(self._from, self.accent, float(t))
        self.accent_frame.emit(self.shown)


theme = ThemeManager()
