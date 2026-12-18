"""Nothing may open as a window of its own – every page, section, toast and job card stays inside the main window.
(The autouse check in conftest.py fails a test as soon as a stray window shows up.)"""
from conftest import pump


def test_toasts_stay_inside_the_window(hl):
    hl.win.toasts.show("Saved", "To YouTube Video", "success")
    hl.win.toasts.show("Only a title", "", "info")
    hl.win.toasts.show("Couldn't download", "The site is limiting downloads. Wait a few minutes and try again.",
                       "error")
    pump(300)


def test_every_page_and_settings_section(hl):
    for m in hl.ctx.modules:
        if m.id != "settings":
            hl.go(m.id)
    hl.go("settings")
    st = hl.module("settings")
    for sid in ["general", "tabbar", "components", "about", "more-tools", *st.tool_modules]:
        st.show_section(getattr(sid, "id", sid))
        pump(150)


def test_job_cards_and_finish_toasts(hl):
    from hyperloader.core.jobs import JobState, ThreadJob
    jobs = []
    for mid in ("instrumentler", "transcribe", "converter", "download"):
        hl.go(mid)
        q = hl.module(mid).queue
        j = ThreadJob(q.module_id, "Test task", lambda job: "Done", icon="download")
        q.add(j)
        jobs.append(j)
    from conftest import pump_until
    assert pump_until(lambda: all(j.state == JobState.DONE for j in jobs), timeout=10)
    pump(300)


def test_at_most_four_toasts_at_a_time(hl):
    host = hl.win.toasts
    for t in list(host.toasts):
        t.dismiss()
    pump(400)
    for n in range(12):
        host.show(f"Done {n}", "Saved", "success")
    pump(500)
    staying = [t for t in host.toasts if not getattr(t, "leaving", False)]
    assert len(staying) == 4
    assert all(t.y() >= 0 for t in host.toasts)  # none pushed above the window


def _drop(zone, paths):
    from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
    from PySide6.QtGui import QDropEvent
    md = QMimeData()
    md.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
    zone.dropEvent(QDropEvent(QPointF(10, 10), Qt.CopyAction, md, Qt.LeftButton, Qt.NoModifier))


def test_dropped_folder_is_read_without_blocking(hl, tmp_path):
    from conftest import pump_until
    from hyperloader.ui.drop_zone import DropZone
    (tmp_path / "a" / "b").mkdir(parents=True)
    for n in ("a/one.mp3", "a/b/two.flac", "a/notes.txt"):
        (tmp_path / n).write_bytes(b"x")
    zone = DropZone("Drop songs here", "", {".mp3", ".flac"}, "music")
    got = []
    zone.files_dropped.connect(got.append)
    _drop(zone, [tmp_path / "a"])
    assert got == []  # not yet: the folder is read in the background
    assert pump_until(lambda: got, 5)
    assert sorted(p.name for p in got[0]) == ["one.mp3", "two.flac"]  # (order: by path, as before)


def test_drop_without_usable_files_says_so(hl, tmp_path):
    from hyperloader.ui.drop_zone import DropZone
    f = tmp_path / "notes.txt"
    f.write_text("x")
    zone = DropZone("Drop songs here", "", {".mp3"}, "music")
    got = []
    zone.files_dropped.connect(got.append)
    _drop(zone, [f])
    assert got == [] and zone._sub.text() == "No audio files in there"
    pump(3200)
    assert zone._sub.isHidden()
