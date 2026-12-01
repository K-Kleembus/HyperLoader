"""Portable Python runtimes for heavy (AI) features, installed on demand with uv.

The runtime lives in ``engines/<id>/`` inside the app folder, so it stays
portable. The zip you share stays small; on another PC the user clicks
"Installieren" once. Future AI features can reuse a ``PythonEngine`` by
declaring other packages.
"""
from __future__ import annotations

import shutil
from pathlib import Path

from . import net
from .components import Component, components
from .paths import BIN_DIR, CACHE_DIR, ENGINES_DIR
from .process import run_capture, run_streaming
from .settings import settings

PYTHON_VERSION = "3.12"


def has_nvidia_gpu() -> bool:
    return shutil.which("nvidia-smi") is not None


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
        if not self.ready_marker.exists():
            return None
        return next(iter(sorted(self.root.glob("cpython-*.*.*/python.exe"))), None)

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
        return "ca. 4–5 GB (NVIDIA-GPU)" if has_nvidia_gpu() else "ca. 1,5 GB (CPU)"

    # ---------------------------------------------------------------- install / update
    def _uv(self) -> Path:
        uv = components.get("uv").locate()
        if not uv:
            raise RuntimeError("uv.exe fehlt im bin-Ordner – kann die Engine nicht installieren.")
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
                job.update_from_thread(None, f"{what} · {line.strip()[:90]}")

        code = run_streaming([self._uv(), *args], on_line, env=self._env(),
                             should_cancel=lambda: job.cancel_requested)
        if job.cancel_requested:
            raise RuntimeError("Abgebrochen")
        if code != 0:
            raise RuntimeError(f"{what} fehlgeschlagen (siehe Log)")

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
        job.log.write(f"Ziel: {self.root}")
        job.log.write(f"NVIDIA-GPU erkannt: {'ja' if gpu else 'nein'}")
        steps = 3 if self.torch else 2

        job.update_from_thread(0, f"Schritt 1/{steps}: Python {PYTHON_VERSION} herunterladen …")
        try:
            self._run(job, ["python", "install", PYTHON_VERSION], f"Schritt 1/{steps}: Python")
        except RuntimeError:
            # On FAT32/exFAT drives (USB sticks) uv can't create a junction and reports an error
            # although python was installed fine - only give up if python.exe is really missing.
            if job.cancel_requested:
                raise
        py = next(iter(sorted(self.root.glob("cpython-*.*.*/python.exe"))), None)
        if not py:
            raise RuntimeError("Python konnte nicht installiert werden (siehe Log)")
        for marker in py.parent.rglob("EXTERNALLY-MANAGED"):
            marker.unlink(missing_ok=True)

        step = 2
        if self.torch:
            job.update_from_thread(100 / steps, f"Schritt 2/{steps}: PyTorch ({'CUDA' if gpu else 'CPU'}) – das dauert …")
            index = "https://download.pytorch.org/whl/" + ("cu128" if gpu else "cpu")
            self._pip(job, py, ["torch"], f"Schritt 2/{steps}: PyTorch", ["--index-url", index])
            step = 3
        job.update_from_thread((step - 1) * 100 / steps, f"Schritt {step}/{steps}: Pakete …")
        self._pip(job, py, self.packages_gpu if gpu else self.packages_cpu, f"Schritt {step}/{steps}: Pakete")

        job.update_from_thread(None, "Räume auf …")
        run_streaming([self._uv(), "cache", "clean"], job.log.write, env=self._env())
        self.ready_marker.write_text("ok", encoding="utf-8")
        return f"Installiert ({'GPU' if gpu else 'CPU'})"

    def do_update(self, job) -> str:
        py = self.managed_python()
        if not py:
            return self.do_install(job)
        gpu = has_nvidia_gpu()
        self._pip(job, py, self.packages_gpu if gpu else self.packages_cpu, "Update",
                  ["--upgrade-package", self.main_package])
        run_streaming([self._uv(), "cache", "clean"], job.log.write, env=self._env())
        return f"{self.name} ist aktuell ({self.read_version()})"

    def uninstall(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)


def engine_env() -> dict[str, str]:
    """Environment for processes running inside an engine (ffmpeg on PATH etc.)."""
    import os
    return {"PATH": str(BIN_DIR) + os.pathsep + os.environ.get("PATH", "")}
