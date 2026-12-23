import logging
import re
import sys
from datetime import date
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from PySide6.QtCore import QProcess
from PySide6.QtWidgets import QWidget

from ..core import errors
from ..core import theme as T
from ..core.paths import DATA_DIR
from ..core.settings import Field
from ..core.theme import ACCENT_RED
from ..ui.widgets import Card, button, hbox, label, vbox
from .ytdlp_base import YtDlpModule

log = logging.getLogger("hyperloader.youtube")

SIGNIN_SCRIPT = Path(__file__).resolve().parent.parent / "workers" / "youtube_signin.py"


def youtube_playlist_kind(url: str) -> str | None:
    """What a YouTube link is: "list" (playlist, channel), "single" (one video) or "both" (a video opened from a
    playlist: watch?v=…&list=…). Mixes ("list=RD…") and "Watch later"/"Liked" count as one video: a mix is an
    endless list YouTube makes up, the other two need a sign-in."""
    u = url if "://" in url else "https://" + url
    parts = urlsplit(u)
    host, path = (parts.hostname or "").lower(), parts.path
    q = parse_qs(parts.query)
    lst = (q.get("list") or [""])[0]
    video = bool((q.get("v") or [""])[0]) or host == "youtu.be" or path.startswith(("/shorts/", "/live/"))
    if lst and (lst.startswith(("RD", "UL")) or lst in ("WL", "LL", "LM")):
        lst = ""
    if re.match(r"/(@[^/]+|channel/[^/]+|c/[^/]+|user/[^/]+)(/(videos|shorts|streams|featured|playlists)?)?/?$", path):
        return "list"
    if lst:
        return "both" if video else "list"
    return "single" if video else None


class YouTubeModule(YtDlpModule):
    id = "youtube"
    title = "YouTube"
    icon = "youtube"
    accent = ACCENT_RED
    category = "video"
    description = "Videos and music from YouTube as MP4 or MP3."
    url_regex = r"(youtube\.com/|youtu\.be/|music\.youtube\.com/)"
    url_placeholder = "www.youtube.com/watch?v=…"
    page_title = "YouTube Downloader"
    page_subtitle = "Download videos or playlists"

    _signin: QProcess | None = None

    def playlist_kind(self, url: str) -> str | None:
        return youtube_playlist_kind(url)

    def settings_fields(self) -> list[Field]:
        fields = super().settings_fields()
        for f in fields:  # the account card above replaces "read from browser" (which can't work with Chrome & co.)
            if f.key == "youtube.cookies_mode":
                f.label, f.section = "Use sign-in", "Sign-in"
                f.help = "For age-restricted videos, bot checks and Premium audio."
            elif f.key == "youtube.cookies_file":
                f.section, f.help = "Sign-in", "Set by signing in above. Or pick a cookies.txt of your own."
        return fields

    def cookie_choices(self) -> list[tuple[str, str]]:
        return [("Never", "never"), ("When a video needs it", "on_error"), ("Always", "always")]

    # ---------------------------------------------------------------- sign-in (instead of exporting cookies.txt)
    @property
    def signin_file(self) -> Path:
        return DATA_DIR / "youtube_cookies.txt"

    def signed_in(self) -> bool:
        return self.uses_signin() and self.signin_file.is_file()

    def uses_signin(self) -> bool:
        p = self.ctx.settings.get_path("youtube.cookies_file")
        return p is not None and p.resolve() == self.signin_file.resolve()

    def signing_in(self) -> bool:
        return self._signin is not None

    def sign_in(self) -> None:
        """A small Edge window, private session: sign in there once, the cookies land in our own cookies.txt."""
        if self._signin is not None:
            return
        exe = Path(sys.executable)
        exe = exe.with_name("pythonw.exe") if exe.with_name("pythonw.exe").is_file() else exe
        out = self.signin_file.with_name("youtube_cookies.new.txt")
        out.unlink(missing_ok=True)
        p = QProcess(self)
        p.setProgram(str(exe))
        p.setArguments([str(SIGNIN_SCRIPT), str(out)])
        p.finished.connect(lambda code, _status: self._signin_done(code, out))
        p.errorOccurred.connect(lambda err: err == QProcess.FailedToStart and self._signin_done(2, out))
        self._signin = p
        p.start()
        self.ctx.settings.changed.emit("youtube.signin_state", "busy")

    def cancel_sign_in(self) -> None:
        if self._signin is not None:
            self._signin.kill()

    def _signin_done(self, code: int, out: Path) -> None:
        p, self._signin = self._signin, None
        if p is None:
            return
        err = bytes(p.readAllStandardError()).decode("utf-8", "replace").strip().splitlines()
        p.deleteLater()
        s = self.ctx.settings
        if code == 0 and out.is_file():
            out.replace(self.signin_file)
            s.set("youtube.cookies_file", str(self.signin_file))
            if s.get("youtube.cookies_mode") in ("never", "browser"):
                s.set("youtube.cookies_mode", "on_error")
            s.set("youtube.signin_date", date.today().isoformat())
            s.set("youtube.signin_expired", False)
            self.ctx.notify.emit("Signed in to YouTube", "Age-restricted videos and Premium audio work now.", "success")
        elif code == 2 or (code != 1 and err):
            log.warning("YouTube sign-in failed: %s", "\n".join(err))
            self.ctx.notify.emit("Couldn't sign in",
                                 errors.friendly(err[-1]) if err else "The sign-in window closed unexpectedly.", "error")
        out.unlink(missing_ok=True)
        s.changed.emit("youtube.signin_state", "done")

    def sign_out(self) -> None:
        s = self.ctx.settings
        if self.uses_signin():
            s.reset("youtube.cookies_file")
        self.signin_file.unlink(missing_ok=True)
        s.set("youtube.signin_date", "")
        s.set("youtube.signin_expired", False)
        self.ctx.notify.emit("Signed out of YouTube", "HyperLoader deleted its YouTube cookies.", "info")

    def cookies_rejected(self) -> None:
        """yt-dlp says YouTube no longer accepts the cookies: once, say so and how to fix it."""
        s = self.ctx.settings
        if self.signed_in() and not s.get("youtube.signin_expired"):
            s.set("youtube.signin_expired", True)
            self.ctx.notify.emit("YouTube sign-in expired", "Sign in again under Settings › Download › YouTube.", "warning")

    def settings_header(self) -> QWidget:
        return AccountCard(self)


class AccountCard(Card):
    """Top of the YouTube settings: signed in or not, one button to change that."""

    def __init__(self, m: YouTubeModule) -> None:
        super().__init__(padding=18, spacing=10)
        self.m = m
        self.title = label("", "h2")
        self.text = label("", "muted", wrap=True)
        self.primary = button("", "account", "primary", on_click=self._primary)
        self.secondary = button("", kind="ghost", on_click=self._secondary)
        # same width in every state: nothing moves when the text changes
        self.primary.setFixedWidth(max(T.OPTIONS_BTN_W, *(self._width(self.primary, t) for t in
                                       ("Sign in to YouTube", "Sign in again", "Waiting …"))))
        self.secondary.setFixedWidth(max(self._width(self.secondary, t) for t in ("Sign out", "Cancel")))
        self.add(hbox(vbox(self.title, self.text, spacing=4), self.secondary, self.primary))
        self._refresh()
        m.ctx.settings.changed.connect(self._on_setting)

    def _on_setting(self, key: str, _v) -> None:
        if key.startswith("youtube.signin") or key in ("youtube.cookies_file", "youtube.cookies_mode"):
            try:
                self._refresh()
            except RuntimeError:  # page gone
                pass

    def _refresh(self) -> None:
        m, s = self.m, self.m.ctx.settings
        self.primary.setEnabled(True)
        if m.signing_in():
            self.title.setText("Signing in …")
            self.text.setText("Finish signing in in the new window. It closes by itself.")
            self.primary.setText("Waiting …")
            self.primary.setEnabled(False)
            self.secondary.setText("Cancel")
            self.secondary.setVisible(True)
        elif m.signed_in() and s.get("youtube.signin_expired"):
            self.title.setText("YouTube sign-in expired")
            self.text.setText("YouTube no longer accepts this sign-in.")
            self.primary.setText("Sign in again")
            self.secondary.setText("Sign out")
            self.secondary.setVisible(True)
        elif m.signed_in():
            when = s.get("youtube.signin_date") or ""
            try:
                when = date.fromisoformat(when).strftime("%d %b %Y").lstrip("0")
            except ValueError:
                when = ""
            mode = s.get("youtube.cookies_mode")
            use = {"never": "Not used right now (“Use sign-in” is set to Never).",
                   "always": "Used for every download."}.get(mode, "Used when a video needs it (age restriction, "
                                                                   "bot check) and for Premium audio.")
            self.title.setText("Signed in to YouTube" + (f" · since {when}" if when else ""))
            self.text.setText(f"{use} Nothing to export – yt-dlp keeps the sign-in fresh.")
            self.primary.setText("Sign in again")
            self.secondary.setText("Sign out")
            self.secondary.setVisible(True)
        else:
            self.title.setText("YouTube account")
            self.text.setText("For age-restricted and members-only videos and Premium audio. "
                              "Opens a private Edge window. HyperLoader never sees your password.")
            self.primary.setText("Sign in to YouTube")
            self.secondary.setVisible(False)

    @staticmethod
    def _width(b, text: str) -> int:
        old = b.text()
        b.setText(text)
        w = b.sizeHint().width()
        b.setText(old)
        return w
    def _primary(self) -> None:
        self.m.sign_in()
        self._refresh()

    def _secondary(self) -> None:
        if self.m.signing_in():
            self.m.cancel_sign_in()
        else:
            self.m.sign_out()
        self._refresh()
