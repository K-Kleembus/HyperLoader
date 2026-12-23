"""Converter, Instrumentler, Transcribe, settings and smaller core fixes."""
import shutil
import subprocess
from pathlib import Path

import pytest

from conftest import pump

FFMPEG = shutil.which("ffmpeg")


# ---------------------------------------------------------------- Converter (#28-#30)
@pytest.mark.skipif(not FFMPEG, reason="needs FFmpeg on PATH")
@pytest.mark.parametrize("fmt,height", [("mp4", 0), ("mkv", 0), ("mp4", 480)])
def test_odd_sized_video_converts(tmp_path, fmt, height):
    from hyperloader.modules.converter import ConvOptions, MediaFacts, build_args
    src = tmp_path / "odd.mp4"
    subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "testsrc=size=321x241:rate=10", "-t", "1",
                    "-c:v", "libx264rgb", str(src)], check=True)  # a screen recording with odd sizes
    dst = tmp_path / f"out.{fmt}"
    args = build_args(src, dst, ConvOptions(mode="video", vformat=fmt, height=height),
                      MediaFacts(duration=1, has_video=True))
    r = subprocess.run([FFMPEG, *args], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-500:]
    assert dst.stat().st_size > 0


def test_h264_always_gets_even_sizes():
    from hyperloader.modules.converter import ConvOptions, MediaFacts, build_args
    facts = MediaFacts(duration=60, has_video=True, has_audio=True)
    for o in (ConvOptions(mode="video", vformat="mp4"), ConvOptions(mode="video", vformat="mkv", height=720),
              ConvOptions(mode="shrink", size_mb=10)):
        args = build_args(Path("a.mp4"), Path("b.mp4"), o, facts)
        assert "2*trunc" in args[args.index("-vf") + 1]


def test_audio_too_long_to_shrink_says_so():
    from hyperloader.modules.converter import shrink_audio_kbps
    assert shrink_audio_kbps(8, 3 * 3600) is None  # a 3 h podcast in 8 MB: 5 kbit/s
    assert shrink_audio_kbps(8, 600) == 102


def _shrink_job(hl, tmp_path, size_bytes):
    from hyperloader.modules.converter import ConvertJob, ConvOptions
    j = ConvertJob(hl.module("converter"), tmp_path / "a.mp4", ConvOptions(mode="shrink", size_mb=8))
    j.state = type(j.state).RUNNING
    j.dst, j.part, j.factor = tmp_path / "a (small).mp4", tmp_path / "a (small).hl-part.mp4", 0.5  # second try
    j.part.write_bytes(b"x" * size_bytes)
    return j


def test_shrink_still_too_big_is_a_warning(hl, tmp_path):
    j = _shrink_job(hl, tmp_path, 9_000_000)
    j._done(0)
    assert j.state.value == "done" and "Still over 8 MB" in j.warning


def test_shrink_that_fits_is_plain_done(hl, tmp_path):
    j = _shrink_job(hl, tmp_path, 7_000_000)
    j._done(0)
    assert j.state.value == "done" and not j.warning


def test_trim_end_before_start_is_refused():
    from hyperloader.modules.converter import check_trim
    assert check_trim("1:00", "0:30") == "The end must come after the start."
    assert check_trim("x", "") and not check_trim("0:10", "1:00") and not check_trim("", "")


def test_trim_only_counts_while_the_options_are_open(hl):
    m = hl.module("converter")
    m.page()
    m.t_from.setText("0:10")
    m.more_btn.setChecked(True)
    assert m.current_options().start == "0:10"
    m.more_btn.setChecked(False)  # closed: the next file is converted whole
    assert m.current_options().start == ""
    m.t_from.clear()


# ---------------------------------------------------------------- Instrumentler (#31, #32)
def test_instrumentler_never_overwrites_an_earlier_result(tmp_path):
    from hyperloader.workers.separate import free_path
    first = tmp_path / "Song (Instrumental).mp3"
    first.write_bytes(b"old")
    assert free_path(first) == tmp_path / "Song (Instrumental) (2).mp3"
    assert free_path(tmp_path / "New (Instrumental).mp3") == tmp_path / "New (Instrumental).mp3"


def test_tempo_key_result_gets_its_own_name(tmp_path):
    from hyperloader.core.audio_fx import free_path
    p = tmp_path / "Song [+2 st].mp3"
    p.write_bytes(b"old")
    assert free_path(p).name == "Song [+2 st] (2).mp3"


def test_separation_without_any_file_is_a_failure(hl):
    from hyperloader.modules.instrumentler import SeparationJob
    j = SeparationJob.__new__(SeparationJob)
    assert j.result_problem([]) and not j.result_problem([Path("a.mp3")])


# ---------------------------------------------------------------- Transcribe (#33)
def test_translation_never_uses_turbo():
    from hyperloader.workers.transcribe import pick_model
    assert pick_model("auto", gpu=True, task="transcribe") == "large-v3-turbo"
    assert pick_model("auto", gpu=True, task="translate") == "large-v3"
    assert pick_model("auto", gpu=False, task="translate") == "small"
    assert pick_model("large-v3-turbo", gpu=True, task="translate") == "large-v3"
    assert pick_model("medium", gpu=True, task="translate") == "medium"


# ---------------------------------------------------------------- tooltips, settings (#35, #36, #37)
def test_elided_combo_keeps_its_own_tooltip(hl):
    from hyperloader.ui.controls import ElidedCombo
    c = ElidedCombo(5)
    c.addItem("A very long entry in this list", 1)
    c.setToolTip("Longer videos get a lower resolution.")
    c.resize(30, 30)
    from PySide6.QtGui import QResizeEvent
    c.resizeEvent(QResizeEvent(c.size(), c.size()))
    assert "Longer videos get a lower resolution." in c.toolTip()
    c.deleteLater()


def test_settings_field_follows_a_change_made_elsewhere(hl):
    from PySide6.QtWidgets import QLineEdit
    from hyperloader.core.settings import Field
    from hyperloader.modules.settings_form import FieldEditor
    s = hl.ctx.settings
    f = Field("test.follow", "Name", "text", "a")
    s.register([f])
    ed = FieldEditor(hl.ctx, f)
    edit = ed.findChild(QLineEdit)
    s.set("test.follow", "changed elsewhere")
    pump(50)
    assert edit.text() == "changed elsewhere"
    s.reset("test.follow")
    pump(50)
    assert edit.text() == "a" or edit.text() == ""
    ed.deleteLater()


def test_settings_file_locked_for_a_moment_is_not_thrown_away(tmp_path, monkeypatch):
    from hyperloader.core import settings as st
    f = tmp_path / "settings.json"
    f.write_text('{"x": 1}', encoding="utf-8")
    real = Path.read_text
    tries = []

    def flaky(self, *a, **k):
        if self == f and len(tries) < 2:
            tries.append(1)
            raise PermissionError(13, "being used by another process")  # OneDrive / a virus scanner
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "read_text", flaky)
    monkeypatch.setattr(st.time, "sleep", lambda _s: None)
    assert st.read_json_retrying(f) == {"x": 1}


# ---------------------------------------------------------------- versions (#41)
def test_versions_with_and_without_trailing_zero_are_equal():
    from hyperloader.core.net import is_newer
    assert not is_newer("1.10", "1.10.0") and not is_newer("1.10.0", "1.10")
    assert is_newer("1.10.1", "1.10") and is_newer("1.10", "1.9.5")


# ---------------------------------------------------------------- cover size (Lukas: original stays the default)
def test_cover_stays_original_unless_asked(hl):
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QColor, QImage
    from hyperloader.modules.music_jobs import shrink_cover
    img = QImage(3000, 3000, QImage.Format_RGB32)
    img.fill(QColor("#336699"))
    buf = QByteArray()
    dev = QBuffer(buf)
    dev.open(QIODevice.WriteOnly)
    img.save(dev, "PNG")
    dev.close()
    data = bytes(buf)
    small = shrink_cover(data, 1400)
    out = QImage()
    assert out.loadFromData(small) and max(out.width(), out.height()) == 1400
    assert shrink_cover(data, 4000) is data  # already small enough: untouched
    assert hl.ctx.settings.get("spotify.cover_size") == 0  # the default: the original
