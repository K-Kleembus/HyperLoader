"""Transcribe engine worker (faster-whisper).

Runs inside the speech engine's python (NOT inside HyperLoader). One job per process:
  argv[1]: path of a JSON file with the job  {"file", "ffmpeg", "model", "model_dir", "language", "task", "device", "out"}
  stdout : lines starting with "@@HL " followed by a JSON event (status, progress, info, done, error)
Everything else is plain log output. The segments (with word timings) are written to job["out"] as JSON.
"""
import glob
import json
import os
import re
import subprocess
import sys
import traceback

REAL_STDOUT = sys.stdout
PCT_RE = re.compile(r"(\d{1,3})%\|")


def emit(event, **data):
    data["event"] = event
    REAL_STDOUT.write("@@HL " + json.dumps(data, ensure_ascii=False) + "\n")
    REAL_STDOUT.flush()


class DownloadSniffer:
    """Replaces sys.stderr while the model downloads: tqdm bars become progress events."""

    def __init__(self, real):
        self.real = real
        self.last = -1

    def write(self, s):
        m = None
        for m in PCT_RE.finditer(s):  # noqa: B007 - only the last match is wanted
            pass
        if m:
            pct = int(m.group(1))
            if pct != self.last:
                self.last = pct
                emit("download", pct=pct)
            return len(s)
        return self.real.write(s)

    def flush(self):
        self.real.flush()

    def isatty(self):
        return False

    def __getattr__(self, name):
        return getattr(self.real, name)


def add_cuda_dlls():
    """The CUDA libraries come as pip packages (nvidia-cublas-cu12, nvidia-cudnn-cu12): make their DLLs findable."""
    for base in sys.path:
        for d in glob.glob(os.path.join(base, "nvidia", "*", "bin")):
            try:
                os.add_dll_directory(d)
            except OSError:
                pass
            os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")


def pick_model(name: str, gpu: bool, task: str) -> str:
    """The Whisper model to load. "large-v3-turbo" was never trained to translate: asked to, it mostly writes the
    original language (saved as .en.srt) - so a translation gets large-v3 instead."""
    if name == "auto":
        name = "large-v3-turbo" if gpu else "small"
    if task == "translate" and name == "large-v3-turbo":
        name = "large-v3"
    return name


def load_model(job, force_cpu: bool = False):
    from faster_whisper import WhisperModel
    import ctranslate2

    want_gpu = not force_cpu and job.get("device") != "cpu" and ctranslate2.get_cuda_device_count() > 0
    name = pick_model(job["model"], want_gpu, job.get("task", "transcribe"))
    emit("status", text="Loading speech model …")
    sys.stderr = DownloadSniffer(sys.__stderr__)
    try:
        if want_gpu:
            try:
                return WhisperModel(name, device="cuda", compute_type="float16", download_root=job["model_dir"]), name, "GPU"
            except Exception as e:  # noqa: BLE001 - missing CUDA DLLs, old driver ...
                print(f"GPU not usable ({e}) - using the CPU", flush=True)
        return WhisperModel(name, device="cpu", compute_type="int8", download_root=job["model_dir"]), name, "CPU"
    finally:
        sys.stderr = sys.__stderr__


def decode_audio(job):
    """16 kHz mono float samples via HyperLoader's FFmpeg (any audio/video file). faster-whisper's own decoder
    depends on the PyAV version that happens to be installed, so it is only the fallback without FFmpeg."""
    ff = job.get("ffmpeg")
    if not ff:
        return job["file"]
    import numpy as np
    emit("status", text="Reading audio …")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    r = subprocess.run([ff, "-nostdin", "-hide_banner", "-loglevel", "error", "-i", job["file"], "-vn", "-sn", "-dn",
                        "-ac", "1", "-ar", "16000", "-f", "f32le", "-"], capture_output=True, creationflags=flags)
    if r.returncode != 0 or not r.stdout:
        msg = r.stderr.decode("utf-8", "replace").strip().splitlines()
        raise RuntimeError("FFmpeg could not read the file" + (f": {msg[-1]}" if msg else ""))
    return np.frombuffer(r.stdout, dtype=np.float32)


def listen(job, audio, model, name, device):
    """Transcribes; returns (segments as dicts, faster-whisper's info)."""
    emit("status", text=f"Listening … ({device})")
    print(f"Model: {name} on {device}", flush=True)
    segments, info = model.transcribe(audio, language=job.get("language") or None, task=job.get("task", "transcribe"),
                                      vad_filter=True, word_timestamps=True, beam_size=5)
    emit("info", language=info.language, probability=round(info.language_probability, 3), duration=info.duration,
         device=device, model=name)
    out = []
    last = -1
    for seg in segments:
        words = [[round(w.start, 3), round(w.end, 3), w.word] for w in (seg.words or [])]
        out.append({"start": round(seg.start, 3), "end": round(seg.end, 3), "text": seg.text.strip(), "words": words})
        pct = int(min(99, seg.end / max(info.duration, 0.1) * 100))
        if pct != last:
            last = pct
            emit("progress", pct=pct, text=seg.text.strip()[:80])
    return out, info


def main():
    with open(sys.argv[1], encoding="utf-8") as fh:
        job = json.load(fh)
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    add_cuda_dlls()
    try:
        audio = decode_audio(job)
        model, name, device = load_model(job)
        try:
            out, info = listen(job, audio, model, name, device)
        except Exception as e:  # noqa: BLE001
            # CUDA libraries that load fine but fail on first use (cublas64_12.dll missing, old driver): once
            # more on the CPU instead of failing the whole file
            if device != "GPU" or not re.search(r"cublas|cudnn|cuda", str(e), re.I):
                raise
            print(f"GPU failed while transcribing ({e}) - using the CPU", flush=True)
            model, name, device = load_model(job, force_cpu=True)
            out, info = listen(job, audio, model, name, device)
        with open(job["out"], "w", encoding="utf-8") as fh:
            json.dump({"language": info.language, "segments": out}, fh, ensure_ascii=False)
        emit("done", segments=len(out), language=info.language)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        emit("error", message=f"{type(e).__name__}: {e}"[:300])
        sys.exit(1)


if __name__ == "__main__":
    main()
