"""Idea: no toast for a task whose card is on screen; a toast when you're elsewhere."""
from conftest import pump, pump_until
from hyperloader.core.jobs import Job, JobState


class Fake(Job):
    def _start(self):
        pass

    def _cancel(self):
        pass


def test_no_toast_when_the_card_is_on_screen(hl):
    from hyperloader.ui.job_list import on_screen
    hl.win.activateWindow()
    hl.go("download")
    q = hl.module("download").queue
    j = q.add(Fake("youtube", "Visible one", "MP4"))
    assert pump_until(lambda: on_screen(j), 5)
    shown = []
    hl.ctx.notify.connect(lambda *a: shown.append(a[0]))
    j.state = JobState.RUNNING
    j.succeed("Saved")
    pump(200)
    assert "Visible one" not in shown
    q.remove_many([j])
    pump(200)


def test_toast_when_on_another_tab(hl):
    from hyperloader.ui.job_list import on_screen
    hl.go("download")
    q = hl.module("download").queue
    j = q.add(Fake("youtube", "Elsewhere", "MP4"))
    pump(300)
    hl.go("converter")
    assert not on_screen(j)
    shown = []
    hl.ctx.notify.connect(lambda *a: shown.append(a[0]))
    j.state = JobState.RUNNING
    j.succeed("Saved")
    pump(200)
    assert "Elsewhere" in shown
    q.remove_many([j])
    pump(200)
