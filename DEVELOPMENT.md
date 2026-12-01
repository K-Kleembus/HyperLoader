# HyperLoader – Development

## Running
- **From source:** `HyperLoader (Dev).bat` (uses `.venv`, code changes take effect immediately)
- **Build the package:** `powershell -ExecutionPolicy Bypass -File build.ps1`
  → `build\dist\HyperLoader\` and `release\HyperLoader-<version>.zip`

Fresh setup: `py -3.12 -m venv .venv` → `.venv\Scripts\pip install -r requirements-dev.txt`
→ `bin\` needs `yt-dlp.exe`, `ffmpeg.exe`, `deno.exe`, `uv.exe` (after pip, uv.exe is in `.venv\Scripts`).

## Layout
```
hyperloader/
  app.py              main window, startup, single instance, auto-update check
  version.py          version + GitHub repo for app updates
  core/               shared foundation (used by every module)
    module.py         ToolModule – the interface every tab implements
    context.py        AppContext – services every module gets
    settings.py       settings + declarative schema (Field)
    jobs.py           Job / ThreadJob / JobQueue – queue, progress, retry
    logs.py           app log + one log per job (data/logs)
    history.py        history of finished jobs (home page)
    components.py     external tools with version/update (yt-dlp, deno, ffmpeg, uv, app)
    engines.py        portable Python environments for AI features (via uv)
    process.py        processes without console windows, line-by-line output
    theme.py          color palette (MusicShuffler) + accent colors per tab
    icons.py, net.py, paths.py, tasks.py
  ui/                 reusable widgets, job list, log viewer, header
  modules/            the tabs (home, youtube, spotify, instrumentler, settings)
  music/              music pipeline (Spotify links → search → download → tags)
  workers/            scripts that run in other Pythons (AI engine, updater)
```

## Design rules (so everything lines up)
- Sizes only from `core/theme.py`: `CONTROL_H` (every button/input/combo = 34 px), `CONTROL_H_BIG`,
  `ICON_BTN`, `RADIUS`, `RADIUS_CARD`, `GAP`, `PAGE_MARGIN`, `LABEL_COL`. No ad-hoc pixel values.
- Use the building blocks from `ui/widgets.py`: `button()`, `icon_button()`, `Segmented`, `Card`, `page_header()`,
  `PathPicker`, `Banner`, `DropZone`, `retain_size()` (hidden elements keep their space).
- Forms: `form_card()` in `modules/settings_page.py` (fixed label column, help text below the field).
- Every page gets its own stylesheet with its accent color when it's created → switching tabs is instant.
- Icon font sizes via `GlyphLabel` (not `setFont`), otherwise the stylesheet overrides the size.

## Adding a tab
1. `hyperloader/modules/my_tool.py`:
   ```python
   from ..core.module import ToolModule
   from ..core.theme import Accent

   class MyTool(ToolModule):
       id = "mytool"; title = "My Tool"; icon = "bolt"
       accent = Accent("#2EC4B6", "#4ADE80")      # own accent color / gradient
       description = "Short description for the home page"

       def settings_fields(self):                  # show up under Settings automatically
           return [Field("mytool.folder", "Output folder", "folder", default_factory=...)]

       def build_page(self):
           q = self.make_queue()                    # queue incl. history + notifications
           ...                                      # build the page from ui/widgets.py, JobList(q, ...)
   ```
2. Add it to `MODULES` in `modules/__init__.py`. Done – tab, color, settings, logs,
   history and badge work automatically.

## New yt-dlp downloader (e.g. SoundCloud)
```python
class SoundCloudModule(YtDlpModule):
    id = "soundcloud"; title = "SoundCloud"; accent = Accent("#FF5500", "#FFAA00")
    url_regex = r"soundcloud\.com/"; supports_video = False
    description = "Tracks and playlists from SoundCloud"
```
UI, options, cookies, error messages, logs – all inherited from `ytdlp_base.py`.

## Music pipeline (Spotify & future streaming links)

`hyperloader/music/` is independent of the UI:

- `spotify.py` reads a link into a `Collection` (list of `TrackMeta`).
  Without login via the public embed page (max. 100 songs); with your own
  Spotify developer app (client ID/secret in the settings) via the official API.
- `sources.py` searches every song on DRM-free sources (YouTube Music via the
  public web search, YouTube videos, SoundCloud via yt-dlp), scores
  title/artist/length/versions (live, remix, sped up …) and picks the best quality
  among the good matches. Copy-protected sources are never touched.
- `enrich.py` adds album, track number, ISRC, genre from the public Deezer API
  (compilations are avoided).
- `tagging.py` writes tags + cover (mp3/m4a/opus/ogg/flac, via mutagen).

A new importer (e.g. Deezer or Apple Music playlists) only needs a reader that
returns a `Collection` – search, download, tags, .m3u8 and the version picker in
the tab (`modules/spotify.py`) are shared.

Jobs can have a `group` (songs of a playlist stay together and in order in the
list), `quiet` (no toast) and `no_history` (one history entry per playlist instead).

## Jobs
- Custom job: subclass `Job`, implement `_start()` (non-blocking) and `_cancel()`,
  call `self.update(percent, text)`, `self.outputs.append(path)`, and finally `self.succeed()` / `self.fail(text)`.
- Blocking Python function: `ThreadJob(module_id, title, fn)` – `fn(job)` runs in the background.
- `retryable = True` + `clone()` → "Try again" button.

## Language
All code, comments, UI text, docs and file names are in English.

## App updates
The update channel is the private repo `K-Kleembus/HyperLoader` (`UPDATE_REPO` in `version.py`).
Publishing a new version:
1. raise `VERSION` in `hyperloader/version.py`
2. commit
3. `powershell -ExecutionPolicy Bypass -File release.ps1 -Notes "What's new"`
   → builds, pushes and creates the GitHub release `v<version>` with the zip.

Installed copies find the update on start and install it on request
(Settings › Components). `data\`, `engines\`, `models\` and `Output\` are never touched.

Because the repo is private, the update check needs access: either a signed-in GitHub CLI
(`gh auth login`) on the PC or a token under Settings › General › Updates.
Without access (e.g. on friends' PCs) HyperLoader only shows a hint – then send the new zip directly.
