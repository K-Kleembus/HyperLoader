"""Instrumentler engine worker.

Runs inside the AI python (NOT inside HyperLoader itself). It stays alive and
keeps the model loaded between jobs. Protocol:
  stdin : one JSON command per line  {"cmd": "separate", ...} | {"cmd": "quit"}
  stdout: lines starting with "@@HL " followed by a JSON event
Everything else on stdout/stderr is plain log output.
"""
import json
import os
import re
import sys
import traceback

REAL_STDOUT = sys.stdout
PCT_RE = re.compile(r"(\d{1,3})%\|")


def emit(event, **data):
    data["event"] = event
    REAL_STDOUT.write("@@HL " + json.dumps(data, ensure_ascii=False) + "\n")
    REAL_STDOUT.flush()


class ProgressSniffer:
    """Replaces sys.stderr: turns tqdm progress bars into progress events, passes logs through."""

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
                emit("progress", pct=pct)
            return len(s)
        return self.real.write(s)

    def flush(self):
        self.real.flush()

    def isatty(self):
        return False

    def __getattr__(self, name):
        return getattr(self.real, name)


sys.stderr = ProgressSniffer(sys.__stderr__)

STEMS = {"instrumental": "Instrumental", "vocals": "Vocals", "both": None}

_sep = None
_key = None


def get_separator(cmd):
    global _sep, _key
    key = (cmd["model"], cmd["model_dir"], cmd["format"], cmd["stems"])
    if _sep is not None and _key == key:
        return _sep
    emit("status", text="Loading AI model …")
    import logging
    from audio_separator.separator import Separator

    os.makedirs(cmd["model_dir"], exist_ok=True)
    sep = Separator(
        log_level=logging.INFO,
        output_dir=cmd["out_dir"],
        model_file_dir=cmd["model_dir"],
        output_format=cmd["format"],
        output_single_stem=STEMS.get(cmd["stems"]),
    )
    sep.load_model(model_filename=cmd["model"])
    _sep, _key = sep, key
    emit("status", text="Model loaded")
    return sep


def free_path(p):
    """``p`` if it doesn't exist yet, else "name (2).ext", "name (3).ext" …"""
    from pathlib import Path
    p = Path(p)
    n = 2
    out = p
    while out.exists():
        out = p.with_name(f"{p.stem} ({n}){p.suffix}")
        n += 1
    return out


def separate(cmd):
    sep = get_separator(cmd)
    out_dir = cmd["out_dir"]
    os.makedirs(out_dir, exist_ok=True)
    sep.output_dir = out_dir
    if getattr(sep, "model_instance", None) is not None:
        sep.model_instance.output_dir = out_dir
    base = os.path.splitext(os.path.basename(cmd["file"]))[0]
    ext = "." + str(getattr(sep, "output_format", "") or "wav").lower()
    # never over an earlier result (the same song again, another model, a "song.mp3" from another folder)
    n = 1
    while any(os.path.exists(os.path.join(out_dir, f"{base} ({stem}){'' if n == 1 else f' ({n})'}{ext}"))
              for stem in ("Instrumental", "Vocals")):
        n += 1
    tail = "" if n == 1 else f" ({n})"
    names = {"Instrumental": f"{base} (Instrumental){tail}", "Vocals": f"{base} (Vocals){tail}"}
    sys.stderr.last = -1
    emit("status", text="Separating vocals and instrumental …")
    files = sep.separate(cmd["file"], custom_output_names=names)
    outputs = [f if os.path.isabs(f) else os.path.join(out_dir, f) for f in files]
    return outputs


def analysis_for(cmd, outputs):
    """Tempo + key – from the instrumental when there is one (vocals only blur the chords)."""
    if not cmd.get("analyze"):
        return {}
    emit("status", text="Detecting tempo and key …")
    src = next((o for o in outputs if "(Instrumental)" in os.path.basename(o)), cmd["file"])
    try:
        from analyze import analyze  # workers/analyze.py, next to this script
        return analyze(src)
    except Exception:  # noqa: BLE001 - a bonus, never a reason to fail the separation
        traceback.print_exc(file=REAL_STDOUT)
        REAL_STDOUT.flush()
        return {}


def main():
    import torch  # noqa: F401  (import early so the first job doesn't look stuck)

    try:
        device = "GPU (" + torch.cuda.get_device_name(0) + ")" if torch.cuda.is_available() else "CPU"
    except Exception:  # noqa: BLE001
        device = "CPU"
    emit("ready", device=device)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            cmd = json.loads(line)
        except ValueError:
            continue
        if cmd.get("cmd") == "quit":
            break
        if cmd.get("cmd") == "separate":
            try:
                outputs = separate(cmd)
                emit("done", id=cmd.get("id"), outputs=outputs, analysis=analysis_for(cmd, outputs))
            except Exception as e:  # noqa: BLE001
                traceback.print_exc(file=REAL_STDOUT)
                REAL_STDOUT.flush()
                emit("error", id=cmd.get("id"), message=f"{type(e).__name__}: {e}")


if __name__ == "__main__":
    main()
