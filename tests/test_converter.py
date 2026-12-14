"""Converter: two files with the same name, converted at the same time, never write the same target."""
from pathlib import Path

PROBE = ["Duration: 00:00:05.00, start: 0.000000, bitrate: 128 kb/s",
         "  Stream #0:0: Audio: mp3, 44100 Hz, stereo, fltp, 128 kb/s"]


def _job(hl, src: Path):
    from hyperloader.modules.converter import ConvertJob, ConvOptions
    j = ConvertJob(hl.module("converter"), src, ConvOptions(mode="audio", aformat="mp3"))
    j._encode = lambda: None  # no FFmpeg: only where it would write
    j.probe_out = list(PROBE)
    j.state = type(j.state).RUNNING
    return j


def test_same_name_from_two_folders_gets_two_targets(hl, tmp_path, monkeypatch):
    out = tmp_path / "Converted"
    s = hl.ctx.settings
    monkeypatch.setattr(s, "get_path", lambda key, *a, **k: out if key == "converter.output_dir" else None)
    real_get = s.get
    monkeypatch.setattr(s, "get", lambda key, *a, **k: False if key == "converter.next_to_source" else real_get(key, *a, **k))
    for d in ("a", "b", "c"):
        (tmp_path / d).mkdir()
        (tmp_path / d / "song.wav").write_bytes(b"x")
    a, b = _job(hl, tmp_path / "a" / "song.wav"), _job(hl, tmp_path / "b" / "song.wav")
    a._probed(0)
    b._probed(0)
    assert a.dst.name == "song.mp3" and b.dst.name == "song (2).mp3"
    assert a.part != b.part
    a.fail("stopped")  # a is over: its name is free again
    c = _job(hl, tmp_path / "c" / "song.wav")
    c._probed(0)
    assert c.dst.name == "song.mp3"
    b.fail("stopped")
    c.fail("stopped")
