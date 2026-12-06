"""Turn raw errors – Python exceptions, messages of yt-dlp/FFmpeg/the AI engines, Windows exit codes – into one short
sentence that says what happened and what to do. The raw text always stays in the job's log ("Open log")."""
from __future__ import annotations

import re

# (pattern, message) – first match wins; checked against "ExceptionName: message" or the tool's output
RULES: list[tuple[str, str]] = [
    (r"CUDA out of memory|OutOfMemoryError|DefaultCPUAllocator: not enough memory|\bMemoryError\b"
     r"|not enough memory resources|bad allocation",
     "Not enough memory. Close other programs and try again – for AI tasks a lighter model helps "
     "(e.g. MDX-Net in Instrumentler, a smaller model in Transcribe)."),
    (r"WinError 32\b|being used by another process",
     "The file is open in another program. Close it there and try again."),
    (r"WinError 5\b|Errno 13\b|Permission denied|Access is denied",
     "No permission to write there. Choose another folder, or close the program that has the file open."),
    (r"WinError 112\b|Errno 28\b|No space left|not enough space on the disk",
     "The target drive is full. Free up some space or choose another folder."),
    (r"WinError 206\b|Errno 36\b|File name too long|filename or extension is too long",
     "The file name is too long. Choose a shorter folder, or a shorter file name in the tab's settings."),
    (r"WinError 3\b|system cannot find the path",
     "The folder doesn't exist anymore. Check the output folder (Settings › General › Folders)."),
    (r"WinError 21\b|device is not ready",
     "The drive isn't ready (unplugged?). Plug it back in or choose another folder."),
    (r"HTTP Error 429|Too Many Requests",
     "The site is limiting downloads right now (too many requests). Wait a few minutes and try again."),
    (r"HTTP Error 5\d\d|Service Unavailable|Bad Gateway|Internal Server Error",
     "The site's server has problems right now. Try again later."),
    (r"Unable to download webpage|getaddrinfo failed|Errno 11001|Errno 11004|Name or service not known"
     r"|Temporary failure in name resolution"
     r"|urlopen error|timed? ?out|Connection (?:reset|refused|aborted)|RemoteDisconnected|Network is unreachable"
     r"|CERTIFICATE_VERIFY_FAILED|SSLError",
     "Network error. Check your internet connection and try again."),
    (r"DLL load failed|WinError 126\b|WinError 127\b",
     "A part of the AI engine is missing or damaged. Reinstall it under Settings › Updates."),
]

# Windows exit codes of crashed programs (NTSTATUS), unsigned
EXIT_CODES = {
    0xC0000005: "it crashed",
    0xC0000135: "a system file (DLL) is missing",
    0xC0000409: "it crashed",
    0xC00000FD: "it crashed (stack overflow)",
    0xC0000017: "not enough memory",
    0xC000013A: "it was stopped",
    0xC0000142: "it couldn't start (a DLL failed to load)",
}


# bugs rather than conditions the user can fix: say so instead of showing a cryptic fragment like "'title'"
_BUGS = ("KeyError", "IndexError", "AttributeError", "TypeError", "NameError", "AssertionError", "UnboundLocalError",
         "ZeroDivisionError", "RecursionError", "NotImplementedError")
UNEXPECTED = "Unexpected error – details are in the log (⋯ › Open log). Please report it if it happens again."


def match(text: str) -> str | None:
    """The friendly sentence for a known error in ``text``, else None."""
    for pattern, msg in RULES:
        if re.search(pattern, text or "", re.I):
            return msg
    return None


def _clean(text: str) -> str:
    text = re.sub(r"^\[(?:Errno|WinError) -?\d+\]\s*", "", text.strip())
    text = re.sub(r"\s+", " ", text)
    return text[:220]


def friendly(error: BaseException | str) -> str:
    """One readable sentence for an exception or a raw message."""
    if isinstance(error, BaseException):
        raw = f"{type(error).__name__}: {error}"
        known = match(raw)
        if known:
            return known
        if isinstance(error, FileNotFoundError) and error.filename:
            return f"File not found: {error.filename}"
        if type(error).__name__ in _BUGS or not str(error).strip():
            return UNEXPECTED
        return _clean(str(error))
    error = (error or "").strip()
    known = match(error)
    if known:
        return known
    if error.split(":", 1)[0] in _BUGS:
        return UNEXPECTED
    return _clean(re.sub(r"^\w+(?:Error|Exception): ", "", error)) or UNEXPECTED


def exit_text(code: int) -> str:
    """'it crashed (0xC0000005)' – the hex code is what to search for when asking for help."""
    unsigned = code & 0xFFFFFFFF
    if code == -1:
        return "it was stopped or couldn't start"
    reason = EXIT_CODES.get(unsigned)
    if reason:
        return f"{reason} (0x{unsigned:08X})"
    return f"exit code {code}" if unsigned < 0xC0000000 else f"it crashed (0x{unsigned:08X})"


def crash(what: str, code: int, output: list[str] | str) -> str:
    """Message for a program that ended without a result: a known cause from its last output lines if there is
    one, else '<what> quit unexpectedly – it crashed (0xC0000005)' plus its last error line."""
    lines = output.splitlines() if isinstance(output, str) else list(output)
    known = match("\n".join(lines[-15:]))
    if known:
        return known
    hint = next((t.strip() for t in reversed(lines) if re.search(r"error", t, re.I)), "")
    msg = f"{what} quit unexpectedly – {exit_text(code)}"
    return f"{msg}: {_clean(hint)[:160]}" if hint else msg
