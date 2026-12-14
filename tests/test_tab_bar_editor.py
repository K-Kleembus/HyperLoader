"""Settings › Tab bar: sorting by dragging (no arrow buttons), rows glide, nothing is rebuilt after a drop."""
import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QAbstractButton, QApplication

from conftest import pump


@pytest.fixture
def editor(hl):
    from hyperloader.core import tabs
    from hyperloader.ui.tab_bar_editor import TabBarEditor
    hl.settings.reset(tabs.KEY)
    hl.go("settings:tabbar")
    eds = hl.win.findChildren(TabBarEditor)
    assert eds, "tab bar editor not built"
    pump(200)
    yield eds[0]
    hl.settings.reset(tabs.KEY)
    pump(100)


def _mouse(widget, kind, pos, buttons=Qt.LeftButton):
    p = QPointF(pos)
    ev = QMouseEvent(kind, p, widget.mapToGlobal(p), Qt.LeftButton if kind != QEvent.MouseMove else Qt.NoButton,
                     buttons, Qt.NoModifier)
    QApplication.sendEvent(widget, ev)


def _drag(row, dy, steps=8):
    """Like a real mouse: the pointer moves over the list while the row it grabbed moves along under it."""
    lst = row.parentWidget()
    start = row.mapTo(lst, row.rect().center())

    def send(kind, at, buttons=Qt.LeftButton):
        p = QPointF(at - row.pos())  # Qt reports positions relative to the grabbed row, wherever it is now
        ev = QMouseEvent(kind, p, QPointF(lst.mapToGlobal(at)),
                         Qt.LeftButton if kind != QEvent.MouseMove else Qt.NoButton, buttons, Qt.NoModifier)
        QApplication.sendEvent(row, ev)

    send(QEvent.MouseButtonPress, start)
    for i in range(1, steps + 1):
        send(QEvent.MouseMove, start + QPoint(0, round(dy * i / steps)))
        pump(15)
    send(QEvent.MouseButtonRelease, start + QPoint(0, dy), buttons=Qt.NoButton)
    pump(300)


def _pinned_ids(hl):
    from hyperloader.core import tabs
    return tabs.pinned_ids(hl.ctx.modules)


def test_no_arrow_buttons(editor):
    tips = [b.toolTip() for b in editor.findChildren(QAbstractButton)]
    assert not [t for t in tips if t.startswith("Move ")], tips


def test_drag_first_row_to_the_end(hl, editor):
    lst = editor.list
    before = _pinned_ids(hl)
    assert len(before) >= 3
    rows_before = list(lst.rows)
    first = lst.rows[0]
    _drag(first, (len(lst.rows) - 1) * 50 + 10)
    after = _pinned_ids(hl)
    assert after == before[1:] + before[:1]
    assert lst.ids == after
    assert set(map(id, lst.rows)) == set(map(id, rows_before)), "rows were rebuilt after the drop"
    for i, r in enumerate(lst.rows):  # every row ended in its slot
        assert r.y() == i * 50 + 2
    # the tab bar in the window follows
    header_order = [k for k in hl.win.header.tabs if k in after]
    assert header_order == after


def test_drag_one_slot_down(hl, editor):
    before = _pinned_ids(hl)
    _drag(editor.list.rows[0], 60)
    assert _pinned_ids(hl) == [before[1], before[0], *before[2:]]
    for i, r in enumerate(editor.list.rows):
        assert r.y() == i * 50 + 2


def _rows_in_slots(editor):
    return all(r.y() == i * 50 + 2 for i, r in enumerate(editor.list.rows))


def test_drag_last_row_to_the_top(hl, editor):
    before = _pinned_ids(hl)
    _drag(editor.list.rows[-1], -(len(before) - 1) * 50 - 20)
    assert _pinned_ids(hl) == before[-1:] + before[:-1]
    assert _rows_in_slots(editor)


def test_click_without_moving_changes_nothing(hl, editor):
    before = _pinned_ids(hl)
    row = editor.list.rows[1]
    _mouse(row, QEvent.MouseButtonPress, row.rect().center())
    _mouse(row, QEvent.MouseButtonRelease, row.rect().center(), buttons=Qt.NoButton)
    pump(100)
    assert _pinned_ids(hl) == before


def test_keyboard_alt_down_moves_the_row(hl, editor):
    before = _pinned_ids(hl)
    row = editor.list.rows[0]
    row.unpin.setFocus()
    from PySide6.QtGui import QKeyEvent
    QApplication.sendEvent(row.unpin, QKeyEvent(QEvent.KeyPress, Qt.Key_Down, Qt.AltModifier))
    pump(300)
    assert _pinned_ids(hl) == [before[1], before[0], *before[2:]]


def test_unpin_and_pin_keep_the_other_rows(hl, editor):
    lst = editor.list
    before = _pinned_ids(hl)
    keep = {r.mid: r for r in lst.rows}
    lst.rows[0].unpin.click()
    pump(400)
    assert _pinned_ids(hl) == before[1:]
    assert all(keep[r.mid] is r for r in lst.rows), "rows of tools that stayed pinned were rebuilt"
    editor.pin(before[0])
    pump(400)
    assert _pinned_ids(hl) == before[1:] + before[:1]
    assert lst.height() == len(lst.rows) * 50


def test_a_drag_whose_release_never_comes_is_put_down(hl, editor):
    """A dialog popped up mid-drag or the page was left: the row doesn't stay lifted (and the page scrolling)."""
    lst = editor.list
    row = lst.rows[0]
    start = row.mapTo(lst, row.rect().center())
    for kind, at in ((QEvent.MouseButtonPress, start), (QEvent.MouseMove, start + QPoint(0, 30))):
        p = QPointF(at - row.pos())
        ev = QMouseEvent(kind, p, QPointF(lst.mapToGlobal(at)), Qt.LeftButton if kind != QEvent.MouseMove else Qt.NoButton,
                         Qt.LeftButton, Qt.NoModifier)
        QApplication.sendEvent(row, ev)
    pump(50)
    assert lst._drag is row
    hl.go("converter")  # no release: the page is simply gone
    pump(400)
    assert lst._drag is None and not lst._scroll_timer.isActive()
