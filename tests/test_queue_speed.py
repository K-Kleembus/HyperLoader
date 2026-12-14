"""A long queue (1000-song playlist) stays light: progress lines don't fan out, batches are one pass."""
from conftest import pump, pump_until
from hyperloader.core.jobs import Job, JobState


class Fake(Job):
    def _start(self):
        pass

    def _cancel(self):
        pass


def test_progress_does_not_ring_the_activity_chain(hl):
    q = hl.module("download").queue
    jobs = [q.add(Fake("youtube", f"Song {i}", "MP3")) for i in range(40)]
    pump(300)
    running = [j for j in jobs if j.state == JobState.RUNNING]
    assert running
    rings = []
    q.activity_changed.connect(lambda n: rings.append(n))
    for k in range(50):
        running[0].update(k, f"Downloading … {k}%")
    pump(100)
    assert rings == []  # the count didn't change: badges, header and "after done" stay untouched
    running[0].succeed("Saved")
    pump(100)
    assert rings and rings[-1] == len(q.active)
    q.remove_many(list(q.jobs))
    pump(200)
    assert q.jobs == [] and q.active == []


def test_clear_all_finished_is_one_pass(hl):
    q = hl.module("download").queue
    jobs = [q.add(Fake("youtube", f"Song {i}", "MP3")) for i in range(30)]
    pump(200)
    for j in jobs:
        if j.state == JobState.QUEUED:
            j.state = JobState.RUNNING
        j.succeed("Saved")
    pump(100)
    rings = []
    q.activity_changed.connect(lambda n: rings.append(n))
    q.remove_many([j for j in q.jobs if j.state.finished])
    pump(300)
    assert q.jobs == [] and len(rings) <= 1


def test_cards_build_only_buttons_they_can_show(hl):
    from hyperloader.ui.job_list import JobCard
    q = hl.module("download").queue
    j = q.add(Fake("youtube", "One", "MP4"))
    pump_until(lambda: any(c.job is j for c in hl.win.findChildren(JobCard)), 5)
    card = next(c for c in hl.win.findChildren(JobCard) if c.job is j)
    assert [a.label for a, _b in card.inline_btns] == ["Choose another version …"]
    q.remove_many([j])
    pump(200)


def test_finished_song_lets_go_of_its_cover(hl):
    from hyperloader.modules.music_base import MusicTrackJob
    job = MusicTrackJob.__new__(MusicTrackJob)
    Job.__init__(job, "spotify", "Song", "")
    job.cover = b"x" * 1000
    job.state = JobState.RUNNING
    job.succeed("Saved")
    assert job.cover is None


def test_failed_task_shows_its_whole_message_in_a_wide_window(hl):
    from hyperloader.ui.job_list import JobCard
    hl.win.resize(1400, 820)
    hl.go("download")
    q = hl.module("download").queue
    j = q.add(Fake("youtube", "Short clip", "MP4"))
    # the one on screen (a site's tab, built earlier, has a hidden card of its own for the same task)
    pump_until(lambda: any(c.job is j and c.isVisible() for c in hl.win.findChildren(JobCard)), 5)
    card = next(c for c in hl.win.findChildren(JobCard) if c.job is j and c.isVisible())
    pump(200)
    msg = "The site is limiting downloads. Wait a few minutes and try again."
    j.state = JobState.RUNNING
    j.fail(msg)
    pump(300)
    assert card.detail.text() == msg
    q.remove_many([j])
    pump(200)
