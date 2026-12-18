"""Download tab: the strip of sites under "Nothing downloaded yet"."""
from PySide6.QtCore import QPointF
from PySide6.QtGui import QEnterEvent
from PySide6.QtWidgets import QApplication, QLabel

from conftest import pump


def test_strip_keeps_running_under_the_mouse(hl):
    from hyperloader.ui.marquee import Marquee
    m = Marquee(lambda: [QLabel(f"Site {i}") for i in range(8)])
    m.setParent(hl.win)  # a child, not a window of its own
    m.resize(300, m.height())
    m.moving = True
    m.show()
    try:
        QApplication.sendEvent(m, QEnterEvent(QPointF(5, 5), QPointF(5, 5), QPointF(5, 5)))
        before = m.offset
        pump(400)
        assert m.offset != before  # a strip that stops on hover looks stuck
    finally:
        m.close()
        m.deleteLater()


def test_no_generic_more_sites_chip(hl):
    hl.go("download")
    pump(100)
    chips = hl.module("download").view._site_chips()
    texts = [w.text() for c in chips for w in c.findChildren(QLabel) if w.text()]
    for c in chips:
        c.deleteLater()
    assert "YouTube" in texts and not any("1000+" in t or "Other sites" in t for t in texts)
