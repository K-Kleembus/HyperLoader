"""yt-dlp plugin (loaded by yt-dlp.exe via --plugin-dirs, never imported by HyperLoader itself).

HyperLoader ships ffmpeg.exe without ffprobe.exe. yt-dlp asks ffprobe for a file's duration before it changes
chapters (SponsorBlock "Mark as chapters" and "Cut out", ModifyChaptersPP) and fails with "Unable to determine
video duration: ffprobe not found" - seen with a real video, every SponsorBlock download failed. Without ffprobe
this reads the duration from ``ffmpeg -i`` (the same way HyperLoader's own converter does); with ffprobe, or if
ffmpeg says nothing useful, yt-dlp's own code runs as before. Importing the module installs it.
"""
import re
import subprocess

try:  # a future yt-dlp may move this: then yt-dlp simply behaves as before
    from yt_dlp.postprocessor.ffmpeg import FFmpegPostProcessor
except ImportError:
    FFmpegPostProcessor = None

DURATION = re.compile(r"Duration:\s*(\d+):(\d\d):(\d\d(?:\.\d+)?)")


def duration_from_ffmpeg(text: str) -> float | None:
    """The duration ffmpeg prints for its input ("Duration: 00:08:06.13, start: …"), in seconds."""
    m = DURATION.search(text or "")
    if not m:
        return None
    h, mi, s = m.groups()
    secs = int(h) * 3600 + int(mi) * 60 + float(s)
    return secs or None


def _real_duration(self, filepath, fatal=True):
    try:
        if not self.probe_available and self.available:
            r = subprocess.run([self.executable, "-hide_banner", "-i", self._ffmpeg_filename_argument(filepath)],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            secs = duration_from_ffmpeg(r.stderr.decode("utf-8", "replace"))
            if secs:
                return secs
    except Exception:  # noqa: BLE001 - never worse than yt-dlp's own answer
        pass
    return _original(self, filepath, fatal)


_original = FFmpegPostProcessor._get_real_video_duration if FFmpegPostProcessor is not None else None
_real_duration._hl_no_ffprobe = True
if FFmpegPostProcessor is not None and not getattr(_original, "_hl_no_ffprobe", False):
    FFmpegPostProcessor._get_real_video_duration = _real_duration
