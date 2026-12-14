"""Start migration (old 1.1 layout → System/): only folders that are clearly HyperLoader's are moved or deleted."""
from pathlib import Path


def _setup(monkeypatch, root: Path):
    from hyperloader.core import paths
    (root / "System" / "runtime").mkdir(parents=True)
    monkeypatch.setattr(paths, "PORTABLE", True)
    monkeypatch.setattr(paths, "APP_DIR", root)
    monkeypatch.setattr(paths, "SYSTEM_DIR", root / "System")
    return paths


def test_foreign_folders_next_to_the_app_stay(monkeypatch, tmp_path):
    paths = _setup(monkeypatch, tmp_path)
    for d, f in (("bin", "git.exe"), ("app", "index.html"), ("runtime", "node.exe"), ("data", "budget.xlsx"),
                 ("models", "car.blend"), ("engines", "v8.dll")):
        (tmp_path / d).mkdir()
        (tmp_path / d / f).write_text("mine")
    paths.migrate_old_layout()
    for d, f in (("bin", "git.exe"), ("app", "index.html"), ("runtime", "node.exe"), ("data", "budget.xlsx"),
                 ("models", "car.blend"), ("engines", "v8.dll")):
        assert (tmp_path / d / f).read_text() == "mine", d
    assert not (tmp_path / "System" / "data").exists()


def test_old_hyperloader_layout_is_still_migrated(monkeypatch, tmp_path):
    paths = _setup(monkeypatch, tmp_path)
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "settings.json").write_text("{}")
    (tmp_path / "app" / "hyperloader").mkdir(parents=True)
    (tmp_path / "app" / "hyperloader" / "__init__.py").write_text("")
    (tmp_path / "bin").mkdir()
    for x in ("yt-dlp.exe", "ffmpeg.exe", "deno.old.exe"):
        (tmp_path / "bin" / x).write_text("")
    paths.migrate_old_layout()
    assert (tmp_path / "System" / "data" / "settings.json").exists()
    assert not (tmp_path / "app").exists() and not (tmp_path / "bin").exists()
