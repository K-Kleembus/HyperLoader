"""Round 2 re-audit: things the night's fixes got wrong or missed (pages and widgets)."""
import os

from conftest import pump, pump_until
from hyperloader.core.jobs import Job, JobState


class Fake(Job):
    def _start(self):
        pass

    def _cancel(self):
        pass


def test_own_output_folders_from_settings_count_as_ours(tmp_path):
    from hyperloader.modules.ytdlp_options import output_roots
    root = tmp_path / "Output" / "YouTube"
    args = ["-P", str(root), "-o", "%(title)s.%(ext)s", "-o", "E:/Archive/%(uploader)s/%(title)s.%(ext)s",
            "-P", "temp:D:/Temp", "--paths", "home:F:/Videos", "-o", "../Shared/%(title)s.%(ext)s"]
    found = {os.path.normcase(str(p)) for p in output_roots(args, root)}
    for want in ("E:/Archive", "D:/Temp", "F:/Videos", str(tmp_path / "Output" / "Shared")):
        assert os.path.normcase(os.path.normpath(want)) in found, want


def test_same_link_other_options_is_not_a_duplicate(hl):
    from dataclasses import replace
    from hyperloader.modules.ytdlp_options import DownloadOptions
    yt = hl.module("youtube")
    o = DownloadOptions(mode="audio", audio_format="mp3")
    j = hl.module("download").queue.add(Fake("youtube", "Song", "MP3"))
    j.source, j.opts = __import__("hyperloader.modules.ytdlp_base", fromlist=["url_key"]).url_key(
        "https://www.youtube.com/watch?v=abc"), o
    try:
        assert yt.in_queue("https://www.youtube.com/watch?v=abc", o)
        assert not yt.in_queue("https://www.youtube.com/watch?v=abc", replace(o, audio_format="flac"))
        assert not yt.in_queue("https://www.youtube.com/watch?v=abc", replace(o, playlist=True))
    finally:
        j.succeed("ok")
        hl.module("download").queue.remove_many([j])
        pump(100)


def test_drop_note_is_not_cut_short_by_an_older_one(hl, tmp_path):
    from hyperloader.ui.drop_zone import DropZone
    zone = DropZone("Drop songs here", "", {".mp3"}, "music")
    zone._say("No audio files in there", 200)
    zone._say("Reading folder …")
    pump(400)
    assert zone._sub.text() == "Reading folder …"


def test_open_on_a_moved_file_says_so(hl, tmp_path):
    from hyperloader.ui.job_list import JobCard
    f = tmp_path / "song.mp3"
    f.write_bytes(b"x")
    q = hl.module("download").queue
    hl.go("download")
    j = q.add(Fake("youtube", "Moved", "MP3"))
    j.outputs = [f]
    j.state = JobState.RUNNING
    j.succeed("Saved")
    assert pump_until(lambda: any(c.job is j for c in hl.win.findChildren(JobCard)), 5)
    card = next(c for c in hl.win.findChildren(JobCard) if c.job is j)
    pump(200)
    f.unlink()
    said = []
    hl.ctx.notify.connect(lambda *a: said.append(a[0]))
    card._open()
    pump(100)
    assert "File not found" in said and not card.btn_open.isVisible()
    q.remove_many([j])
    pump(100)


def test_canceled_conversion_keeps_its_name_until_ffmpeg_is_gone(hl, tmp_path):
    from hyperloader.modules import converter as C
    j = C.ConvertJob(hl.module("converter"), tmp_path / "a.wav", C.ConvOptions())
    j.dst = tmp_path / "a.mp4"
    C.CLAIMED.add(C._key(j.dst))
    j.proc = object()  # FFmpeg still being killed
    j.state = JobState.CANCELED
    j._end()
    assert C._key(j.dst) in C.CLAIMED
    j._cleanup()  # after the kill
    assert C._key(j.dst) not in C.CLAIMED
