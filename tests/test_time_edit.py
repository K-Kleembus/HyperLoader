"""The "Only a part" times: type only digits, the colons come by themselves."""
import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QFocusEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication


@pytest.fixture
def field(hl):
    from hyperloader.ui.controls import TimeEdit
    e = TimeEdit("to  end")
    e.setParent(hl.win)
    yield e
    e.setParent(None)
    e.deleteLater()


def test_digits_fill_up_from_the_right(field):
    seen = []
    for key in "11000":
        QTest.keyClicks(field, key)
        seen.append(field.text())
    assert seen == ["0:01", "0:11", "1:10", "11:00", "1:10:00"]
    seen = []
    for _ in range(5):
        QTest.keyClick(field, Qt.Key_Backspace)
        seen.append(field.text())
    assert seen == ["11:00", "1:10", "0:11", "0:01", ""]  # empty again = until the end


@pytest.mark.parametrize("typed, shown, value", [
    ("", "", ""), ("0", "0:00", "0:00"), ("0:00", "0:00", "0:00"), ("10:00", "10:00", "10:00"),
    ("1:02:03", "1:02:03", "1:02:03"), ("90", "0:90", "1:30"), ("7500", "75:00", "1:15:00"),
    ("102.5", "1:02.5", "1:02.5"), ("102,5", "1:02.5", "1:02.5"), ("102.", "1:02.", "1:02"),
    ("1234567", "12:34:56", "12:34:56"), ("a1b2", "0:12", "0:12"),
])
def test_what_is_typed_and_what_it_means(field, typed, shown, value):
    QTest.keyClicks(field, typed)
    assert (field.text(), field.value()) == (shown, value)


def test_editing_in_the_middle_keeps_the_cursor(field):
    QTest.keyClicks(field, "123")
    field.setCursorPosition(3)  # 1:2|3
    QTest.keyClicks(field, "4")
    assert field.text() == "12:43" and field.cursorPosition() == 4
    field.selectAll()
    QTest.keyClicks(field, "5")
    assert field.text() == "0:05"


def test_pasted_time_is_taken(field):
    QApplication.clipboard().setText(" 1:23:45 ")
    field.paste()
    assert field.value() == "1:23:45"


def test_focus_shows_the_colon_and_leaving_tidies_up(field):
    QApplication.sendEvent(field, QFocusEvent(QEvent.FocusIn))
    assert field.placeholderText() == "0:00" and field.text() == ""
    QApplication.sendEvent(field, QFocusEvent(QEvent.FocusOut))
    assert field.placeholderText() == "to  end" and field.text() == ""  # just looked: still "until the end"
    QTest.keyClicks(field, "90")
    QApplication.sendEvent(field, QFocusEvent(QEvent.FocusOut))
    assert field.text() == "1:30"


def test_download_and_converter_use_the_typed_times(hl, tmp_path):
    hl.go("download")
    view = hl.module("download").view
    QTest.keyClicks(view.clip_to, "1000")
    try:
        o = view.video_options()
        assert (o.clip_start, o.clip_end) == ("", "10:00")
    finally:
        view.clip_to.clear()
    args = hl.module("youtube").build_args("https://www.youtube.com/watch?v=x", o, tmp_path)
    assert "*0-10:00" in args
    hl.go("converter")
    conv = hl.module("converter")
    QTest.keyClicks(conv.t_from, "130")
    try:
        assert conv.t_from.value() == "1:30"
    finally:
        conv.t_from.clear()
