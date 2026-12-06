"""Portable Python runtimes for heavy (AI) features, installed on demand with uv.

The runtime lives in ``engines/<id>/`` inside the app folder, so it stays
portable. The zip you share stays small; on another PC the user clicks
"Install" once. Future AI features can reuse a ``PythonEngine`` by
declaring other packages.
"""
from __future__ import annotations

import hashlib
import re
import shutil
import urllib.parse
from pathlib import Path

from . import net
from .components import Component, components
from .paths import BIN_DIR, CACHE_DIR, ENGINES_DIR
from .process import run_capture, run_streaming
from .settings import settings

PYTHON_VERSION = "3.12"


def has_nvidia_gpu() -> bool:
    return shutil.which("nvidia-smi") is not None


def torch_wheel(index: str, py_tag: str = "cp312") -> tuple[str, str, str] | None:
    """Newest stable Windows x64 torch wheel on a PyTorch index: (url, file name, sha256 or "")."""
    page = index.rstrip("/") + "/torch/"
    best = None
    for m in re.finditer(r'href="([^"#]*?(torch-(\d+(?:\.\d+)*)(?:%2B|\+)[a-z0-9]+-' + py_tag + "-" + py_tag
                         + r'-win_amd64\.whl))(?:#sha256=([0-9a-f]{64}))?"', net.http_text(page)):
        ver = net.version_tuple(m.group(3))
        if best is None or ver > best[0]:
            best = (ver, urllib.parse.urljoin(page, m.group(1)), urllib.parse.unquote(m.group(2)), m.group(4) or "")
    return best[1:] if best else None


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class PythonEngine(Component):
    """A standalone python with a set of pip packages."""

    packages_gpu: list[str] = []
    packages_cpu: list[str] = []
    torch: bool = True          # install PyTorch (CUDA build when an NVIDIA GPU exists)
    main_package = ""            # package used for the version display / update check
    overrides: list[str] = []    # uv overrides (e.g. to drop deps that don't build on Windows)
    custom_python_key = ""       # settings key for "use my own python" override

    @property
    def root(self) -> Path:
        return ENGINES_DIR / self.id

    @property
    def ready_marker(self) -> Path:
        return self.root / ".ready"

    def managed_python(self) -> Path | None:
        # asked often on the UI thread (home page, Settings › Updates): look in the folder only when the ready
        # marker changed (installed, updated or removed)
        try:
            stamp = self.ready_marker.stat().st_mtime_ns
        except OSError:
            return None
        cached = getattr(self, "_py_cache", None)
        if cached and cached[0] == stamp and cached[1] and cached[1].is_file():
            return cached[1]
        py = next(iter(sorted(self.root.glob("cpython-*.*.*/python.exe"))), None)
        self._py_cache = (stamp, py)
        return py

    def custom_python(self) -> Path | None:
        if not self.custom_python_key:
            return None
        p = settings.get_path(self.custom_python_key)
        return p if p and p.is_file() else None

    def locate(self) -> Path | None:
        return self.custom_python() or self.managed_python()

    def read_version(self) -> str | None:
        py = self.locate()
        if not py:
            return None
        code, out = run_capture([py, "-c", f"import importlib.metadata as m; print(m.version('{self.main_package}'))"])
        return out.strip().splitlines()[-1] if code == 0 and out.strip() else None

    def fetch_latest(self) -> str | None:
        return net.http_json(f"https://pypi.org/pypi/{self.main_package}/json")["info"]["version"]

    def can_update(self) -> bool:
        return self.managed_python() is not None and self.custom_python() is None

    def can_install(self) -> bool:
        return True

    def install_size_hint(self) -> str:
        return "approx. 4–5 GB" if has_nvidia_gpu() else "approx. 1.5 GB"

    # ---------------------------------------------------------------- install / update
    def _uv(self) -> Path:
        uv = components.get("uv").locate()
        if not uv:
            raise RuntimeError("uv.exe is missing from the bin folder. Can't install the engine.")
        return uv

    def _env(self) -> dict[str, str]:
        return {
            "UV_PYTHON_INSTALL_DIR": str(self.root),
            "UV_CACHE_DIR": str(CACHE_DIR / "uv"),
            "UV_PYTHON_INSTALL_BIN": "0",        # don't put python.exe shims on the user's PATH
            "UV_PYTHON_INSTALL_REGISTRY": "0",   # don't register in the Windows registry
            "UV_PYTHON_PREFERENCE": "only-managed",
            "UV_LINK_MODE": "copy",
        }

    def _run(self, job, args: list, what: str) -> None:
        job.log.section(what)

        def on_line(line: str) -> None:
            job.log.write(line)
            if line.strip():
                job.update_from_thread(..., f"{what} · {line.strip()[:90]}")  # ... = keep the progress

        code = run_streaming([self._uv(), *args], on_line, env=self._env(),
                             should_cancel=lambda: job.cancel_requested)
        if job.cancel_requested:
            raise RuntimeError("Canceled")
        if code != 0:
            raise RuntimeError(f"{what} failed (see log)")

    def _pip(self, job, py: Path, packages: list[str], what: str, extra: list[str] | None = None) -> None:
        args = ["pip", "install", "--python", str(py), "--break-system-packages", *(extra or [])]
        if self.overrides:
            ovr = self.root / "overrides.txt"
            ovr.write_text("\n".join(self.overrides) + "\n", encoding="utf-8")
            args += ["--override", str(ovr)]
        self._run(job, args + packages, what)

    def do_install(self, job) -> str:
        gpu = has_nvidia_gpu()
        self.root.mkdir(parents=True, exist_ok=True)
        self.ready_marker.unlink(missing_ok=True)
        job.log.write(f"Target: {self.root}")
        job.log.write(f"NVIDIA GPU detected: {'yes' if gpu else 'no'}")
        steps = 3 if self.torch else 2

        job.update_from_thread(0, f"1/{steps}: Downloading Python {PYTHON_VERSION} …")
        try:
            self._run(job, ["python", "install", PYTHON_VERSION], f"1/{steps}: Python")
        except RuntimeError:
            # On FAT32/exFAT drives (USB sticks) uv can't create a junction and reports an error
            # although python was installed fine - only give up if python.exe is really missing.
            if job.cancel_requested:
                raise
        py = next(iter(sorted(self.root.glob("cpython-*.*.*/python.exe"))), None)
        if not py:
            raise RuntimeError("Python could not be installed (see log)")
        for marker in py.parent.rglob("EXTERNALLY-MANAGED"):
            marker.unlink(missing_ok=True)

        step = 2
        if self.torch:
            self._install_torch(job, py, gpu, f"2/{steps}", 100 / steps, 100 / steps)
            step = 3
        job.update_from_thread((step - 1) * 100 / steps, f"{step}/{steps}: Installing packages …")
        self._pip(job, py, self.packages_gpu if gpu else self.packages_cpu, f"{step}/{steps}: Packages")

        job.update_from_thread(None, "Cleaning up …")
        run_streaming([self._uv(), "cache", "clean"], job.log.write, env=self._env())
        self.ready_marker.write_text("ok", encoding="utf-8")
        return f"Installed ({'GPU' if gpu else 'CPU'})"

    def _install_torch(self, job, py: Path, gpu: bool, step: str, start: float, span: float) -> None:
        """PyTorch is by far the biggest download (up to ~3 GB). uv shows no progress when it isn't
        running in a terminal, so the wheel is downloaded here (with percent) and then installed from disk."""
        kind = "CUDA" if gpu else "CPU"
        index = "https://download.pytorch.org/whl/" + ("cu128" if gpu else "cpu")
        job.log.section(f"{step}: PyTorch ({kind})")
        job.update_from_thread(start, f"{step}: Downloading PyTorch ({kind}) …")
        try:
            wheel = torch_wheel(index)
        except Exception as e:  # noqa: BLE001
            job.log.write(f"Couldn't read the PyTorch index ({e}) - letting uv download it")
            wheel = None
        if not wheel:
            self._pip(job, py, ["torch"], f"{step}: PyTorch ({kind})", ["--index-url", index])
            return
        url, name, sha = wheel
        job.log.write(f"Wheel: {url}")
        dest = CACHE_DIR / "downloads" / name

        shown = [-1]

        def progress(pct: float | None, text: str) -> None:
            if pct is not None and int(pct) != shown[0]:  # one UI update per percent is plenty
                shown[0] = int(pct)
                job.update_from_thread(start + span * 0.85 * pct / 100,
                                       f"{step}: Downloading PyTorch ({kind}) · {pct:.0f}% · {text}")
        try:
            net.download(url, dest, progress, lambda: job.cancel_requested, accept="*/*")
            if sha and sha256_of(dest) != sha:
                raise RuntimeError("The PyTorch download is damaged. Please try again.")
            job.update_from_thread(start + span * 0.85, f"{step}: Installing PyTorch ({kind}) …")
            self._pip(job, py, [str(dest)], f"{step}: Installing PyTorch ({kind})", ["--index-url", index])
        finally:
            dest.unlink(missing_ok=True)
            dest.with_suffix(dest.suffix + ".part").unlink(missing_ok=True)

    def do_update(self, job) -> str:
        py = self.managed_python()
        if not py:
            return self.do_install(job)
        gpu = has_nvidia_gpu()
        self._pip(job, py, self.packages_gpu if gpu else self.packages_cpu, "Update",
                  ["--upgrade-package", self.main_package])
        run_streaming([self._uv(), "cache", "clean"], job.log.write, env=self._env())
        return f"{self.name} is up to date ({self.read_version()})"

    def uninstall(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)


def engine_env() -> dict[str, str]:
    """Environment for processes running inside an engine (ffmpeg on PATH etc.)."""
    import os
    return {"PATH": str(BIN_DIR) + os.pathsep + os.environ.get("PATH", "")}
