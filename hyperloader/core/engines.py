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


def parse_gpus(csv: str) -> list[tuple[tuple[int, ...], float]]:
    """``nvidia-smi --query-gpu=driver_version,compute_cap --format=csv,noheader`` -> [(driver, compute cap)]."""
    out = []
    for line in csv.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 2:
            continue
        try:
            out.append((net.version_tuple(parts[0]), float(parts[1])))
        except ValueError:
            continue
    return out


_gpu_cache: list | None = None


def nvidia_gpus() -> list[tuple[tuple[int, ...], float]]:
    """Driver version and compute capability of each NVIDIA graphics card (asked once per run)."""
    global _gpu_cache
    if _gpu_cache is None:
        smi = shutil.which("nvidia-smi")
        _gpu_cache = []
        if smi:
            try:
                code, out = run_capture([smi, "--query-gpu=driver_version,compute_cap", "--format=csv,noheader"],
                                        timeout=15)
                _gpu_cache = parse_gpus(out) if code == 0 else []
            except OSError:
                _gpu_cache = []
    return _gpu_cache


def gpu_problem(gpus: list[tuple[tuple[int, ...], float]], min_driver: int, min_cc: float) -> str:
    """"" if one of the cards can run the GPU version, else why not (said to the user, the CPU is used)."""
    if not gpus:
        return "No NVIDIA graphics card found."
    if any(d and d[0] >= min_driver and cc >= min_cc for d, cc in gpus):
        return ""
    if all(cc < min_cc for _d, cc in gpus):
        return f"The graphics card is too old for the GPU version (needs compute capability {min_cc} or newer)."
    return (f"The NVIDIA driver is too old for the GPU version (needs version {min_driver} or newer). "
            "Update it, then install the engine again.")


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
    device_key = ""              # settings key "Compute on": "cpu" installs the (much smaller) CPU version
    gpu_min_driver = 570         # PyTorch's CUDA 12.8 build needs this NVIDIA driver …
    gpu_min_cc = 7.5             # … and a Turing card or newer (older cards: the CPU version)
    size_gpu, size_cpu = "approx. 4–5 GB", "approx. 1.5 GB"
    space_gpu_gb, space_cpu_gb = 9.0, 3.5  # free space the install needs (download + cache + unpacked)

    def use_gpu(self, log=None) -> bool:
        """Install/run the GPU version? Not with "Compute on: CPU only", nor when card or driver can't run it."""
        if self.device_key and settings.get(self.device_key) == "cpu":
            if log:
                log("Compute on: CPU only - installing the CPU version")
            return False
        problem = gpu_problem(nvidia_gpus(), self.gpu_min_driver, self.gpu_min_cc)
        if problem and log and has_nvidia_gpu():
            log(f"{problem} Installing the CPU version.")
        return not problem

    def check_space(self, gpu: bool) -> None:
        """Refuse up front instead of failing after gigabytes when the drive is too full."""
        need = self.space_gpu_gb if gpu else self.space_cpu_gb
        where = self.root
        while not where.exists() and where.parent != where:
            where = where.parent
        try:
            free = shutil.disk_usage(where).free / 1e9
        except OSError:
            return
        if free < need:
            raise RuntimeError(f"Not enough space on the drive: {free:.1f} GB free, about {need:.0f} GB needed. "
                               "Free up some space and try again.")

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
        return self.size_gpu if self.use_gpu() else self.size_cpu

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
        job.log.write(f"Target: {self.root}")
        job.log.write(f"NVIDIA graphics cards (driver, compute capability): {nvidia_gpus() or 'none'}")
        gpu = self.use_gpu(job.log.write)
        self.check_space(gpu)
        self.root.mkdir(parents=True, exist_ok=True)
        self.ready_marker.unlink(missing_ok=True)
        job.log.write(f"Version: {'GPU' if gpu else 'CPU'}")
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
        self.ready_marker.write_text("gpu" if gpu else "cpu", encoding="utf-8")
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
                raise RuntimeError("The PyTorch download is damaged. Try again.")
            job.update_from_thread(start + span * 0.85, f"{step}: Installing PyTorch ({kind}) …")
            self._pip(job, py, [str(dest)], f"{step}: Installing PyTorch ({kind})", ["--index-url", index])
        finally:
            dest.unlink(missing_ok=True)
            dest.with_suffix(dest.suffix + ".part").unlink(missing_ok=True)

    def do_update(self, job) -> str:
        py = self.managed_python()
        if not py:
            return self.do_install(job)
        gpu = self.installed_variant() != "cpu"  # the version that is installed, not another one on top
        self._pip(job, py, self.packages_gpu if gpu else self.packages_cpu, "Update",
                  ["--upgrade-package", self.main_package])
        run_streaming([self._uv(), "cache", "clean"], job.log.write, env=self._env())
        return f"{self.name} is up to date ({self.read_version()})"

    def installed_variant(self) -> str:
        """"gpu" / "cpu" as installed ("" for installs before 1.10, which wrote "ok": GPU if there was a card)."""
        try:
            v = self.ready_marker.read_text(encoding="utf-8").strip()
        except OSError:
            return ""
        return v if v in ("gpu", "cpu") else ("gpu" if has_nvidia_gpu() else "cpu")

    def uninstall(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)


def engine_env() -> dict[str, str]:
    """Environment for processes running inside an engine (ffmpeg on PATH etc.)."""
    import os
    return {"PATH": str(BIN_DIR) + os.pathsep + os.environ.get("PATH", "")}
