"""White text on every accent fill (primary buttons, the chosen segment, ticked boxes) reaches WCAG AA 4.5:1."""
import pytest

from hyperloader.core import theme as T


def _accents():
    from hyperloader.modules import MODULES
    found = {name: a for name, a in vars(T).items() if isinstance(a, T.Accent)}
    found.update({cls.__name__: cls.accent for cls in MODULES if isinstance(getattr(cls, "accent", None), T.Accent)})
    return sorted(found.items())


@pytest.mark.parametrize("name,accent", _accents())
def test_white_text_on_the_accent_fill_is_readable(name, accent):
    f = accent.fill()
    for stop in filter(None, (f.start, f.mid, f.end)):
        assert T.contrast(stop, T.ON_ACCENT) >= 4.5, (name, stop)


def test_fill_keeps_the_hue():
    from PySide6.QtGui import QColor
    a = T.ACCENT_RED
    assert abs(QColor(a.fill().start).hslHue() - QColor(a.start).hslHue()) <= 3


def test_dark_enough_colors_are_left_alone():
    assert T.readable_on_white("#5555AA") == "#5555aa"
