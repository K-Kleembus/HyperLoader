"""The "File name" template gets a grey "Example: …" line, worked out offline with a fixed example video (1.11)."""
import pytest
from conftest import pump

from hyperloader.modules.ytdlp_options import preview_filename


@pytest.mark.parametrize("template, expected", [
    ("%(title)s.%(ext)s", "Big Buck Bunny 60fps 4K - Official Blender Foundation Short Film.mp4"),
    ("%(uploader)s - %(title).14B [%(id)s].%(ext)s", "Blender - Big Buck Bunny [aqz-KE-bpKQ].mp4"),
    ("%(playlist_title|Playlist)s/%(playlist_index|0)02d - %(title).8s.%(ext)s", "Open Movies\\01 - Big Buck.mp4"),
    ("%(upload_date>%Y-%m-%d)s %(series|No series)s.%(ext)s", "2014-01-10 No series.mp4"),
    ("%(missing)s 100%%.%(ext)s", "NA 100%.mp4"),
    ("%(artist,uploader)s", "Blender"),
    ("%(title", "%(title"),  # half typed: shown as it is, never an error
])
def test_preview_of_templates(template, expected):
    assert preview_filename(template) == expected


def test_settings_show_the_example_as_you_type(hl):
    hl.go("settings:youtube")
    pump(300)
    from hyperloader.modules.settings_form import FieldEditor
    eds = [e for e in hl.win.findChildren(FieldEditor) if e.f.key == "youtube.filename"]
    assert eds
    ed = eds[0]
    assert ed.preview_label.text() == "Example: " + preview_filename(ed.f.default)
    assert not ed.preview_label.isHidden() and ed.preview_label.parent() is not None
    ed.editor.setText("%(uploader)s - %(title).3s.%(ext)s")  # not saved yet: the example follows anyway
    assert ed.preview_label.text() == "Example: Blender - Big.mp4"
    assert hl.settings.is_default("youtube.filename")
    ed.editor.setText("")
    assert ed.preview_label.text() == "Example: " + preview_filename(ed.f.default)


def test_audio_sites_show_an_audio_file(hl):
    f = next(f for f in hl.module("soundcloud").settings_fields() if f.key == "soundcloud.filename")
    assert f.preview(f.default).endswith(".mp3")
