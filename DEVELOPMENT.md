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
    theme.py          color palette + accent colors per tab
    brand_icons.py    service logos (YouTube, TikTok, Spotify, Apple Music) as SVG
    icons.py, net.py, paths.py, tasks.py
  ui/                 reusable widgets, job list, header, backdrop (accent glow behind the pages),
                      component_progress (install/update progress next to a component)
  modules/            the tabs (home, youtube, tiktok, spotify, apple_music, instrumentler, settings)
                      ytdlp_base.py = shared yt-dlp tab, music_base.py = shared music-link tab
  music/              music pipeline (Spotify/Apple Music links → search → download → tags)
  workers/            scripts that run in other Pythons (AI engine, updater)
```

## Design rules (so everything lines up)
- Sizes only from `core/theme.py`: `CONTROL_H` (every button/input/combo = 34 px), `CONTROL_H_BIG`,
  `ICON_BTN`, `RADIUS`, `RADIUS_CARD`, `GAP`, `PAGE_MARGIN`, `LABEL_COL`. No ad-hoc pixel values.
- Use the building blocks from `ui/widgets.py`: `button()`, `icon_button()`, `Segmented`, `Card`, `page_header()`,
  `PathPicker`, `Banner`, `DropZone`, `retain_size()` (hidden elements keep their space).
- Forms: `form_card()` in `modules/settings_page.py` (fixed label column, help text below the field).
- Every page gets its own stylesheet with its accent color when it's created → switching tabs is instant.
  Everything around the pages (backdrop, top bar, logo, tab indicator, taskbar icon) listens to
  `theme.accent_frame` and shifts color smoothly; page titles simply switch with the page.
  Animations never block input.
- Never call `setVisible(True)` on a widget before it sits in a layout: for a moment it becomes its
  own tiny window. Use `if not x: w.hide()` instead.
- `page_header(..., accent=self.accent)` and the "Options" button (`T.OPTIONS_BTN_W`, right edge of
  the options row) look the same on every download page.
- Icon font sizes via `GlyphLabel` (not `setFont`), otherwise the stylesheet overrides the size.
  An icon name from `core/brand_icons.py` (e.g. `"youtube"`) works everywhere a glyph name does.
- Pages are transparent and cards slightly see-through, so the backdrop glow shows. Colors only
  from the constants in `core/theme.py`.
- Installs/updates of components: always via `ctx.run_component_job()`, the progress then shows up
  next to the component (home page, Settings › Updates).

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

Audio tracks and subtitles: when one link is in the field, `ytdlp_info.probe()` reads it in the background
(`yt-dlp -J`, first video of a playlist). The audio-track combo only appears when the video has several
languages; the subtitle-language combo (mode "Subtitles") lists real subtitles, then auto-generated, then
auto-translated ones. These choices only apply to the analyzed link – other links get the original audio and
the preferred subtitle language (the last one picked by hand). Subtitles are written as `name.hl-part-<id>.<lang>.srt`
and then cleaned up and converted by `core/subtitles.py` (SRT, VTT or plain text). The mode is offered on every
tab that supports video and doesn't hide `"subs"`.
Per site: `hidden_options` (options that make no sense there), `default_filename`,
`collection_regex` (links that always download everything into a subfolder, e.g. TikTok profiles)
and `compat_before_res` (see `modules/tiktok.py`).

## Music pipeline (Spotify, Apple Music & future streaming links)

`hyperloader/music/` is independent of the UI:

- `spotify.py` reads a link into a `Collection` (list of `TrackMeta`).
  Without login via the public embed page (max. 100 songs); with your own
  Spotify developer app (client ID/secret in the settings) via the official API.
- `apple_music.py` reads an Apple Music link: the song list from the public web page
  (embedded JSON), album/track number/date/genre/cover from the public iTunes lookup API.
- `sources.py` searches every song on DRM-free sources (YouTube Music via the
  public web search, YouTube videos, SoundCloud via yt-dlp), scores
  title/artist/length/versions (live, remix, sped up …) and picks the best quality
  among the good matches. Copy-protected sources are never touched.
- `enrich.py` adds album, track number, ISRC, genre from the public Deezer API
  (compilations are avoided).
- `tagging.py` writes tags + cover (mp3/m4a/opus/ogg/flac, via mutagen).

A new importer (e.g. Deezer playlists) only needs a reader that returns a `Collection`
and a small tab class: subclass `MusicLinkModule` (`modules/music_base.py`), set `service` and
`url_re`, implement `read_link()` – search, download, tags, .m3u8 and the version picker are
shared (see `modules/apple_music.py`).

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
The update channel is the public repo `K-Kleembus/HyperLoader` (`UPDATE_REPO` in `version.py`).
Publishing a new version:
1. raise `VERSION` in `hyperloader/version.py`
2. commit
3. `powershell -ExecutionPolicy Bypass -File release.ps1 -Notes "What's new"`
   → builds, pushes and creates the GitHub release `v<version>` with the zip.

Installed copies find the update on start and install it on request
(Settings › Updates). `System\data\`, `System\engines\`, `System\models\` and `Output\` are never touched.

Release layout (since 1.2.0): `HyperLoader.exe`, `README.txt`, `Output\` and `System\`
(`runtime\`, `app\`, `bin\`, `data\`, `engines\`, `models\`). In development there is no `System\`:
the repo root plays both roles (`SYSTEM_DIR == APP_DIR` in `core/paths.py`).
Versions up to 1.1.x had everything at the top level. Their updater expects `runtime\` and `app\` at the
top of the update and takes the first zip of a release, so every release also carries
`HyperLoader-<version>-legacy-update.zip` (same files, old layout), uploaded first. The new
`workers/apply_update.py` installs either layout into `System\`, and on start `paths.migrate_old_layout()`
moves an old `data\`, `engines\`, `models\` into `System\` and deletes the old code folders.

Launcher and antivirus: `tools\HyperLoader.exe` is the compiled launcher, kept in the repo so every release
ships the byte-identical file (Defender's ML heuristics once flagged it as `Trojan:Win32/Bearfoos.A!ml`, a
false positive; a file confirmed as clean by Microsoft stays clean only as long as its hash doesn't change).
`build.ps1` recompiles it only when `tools\launcher.cs` or the icon change (`tools\HyperLoader.exe.source`
holds their hashes). After a change: commit both files and report the new exe to Microsoft
(microsoft.com/wdsi/filesubmission, "Software developer", "incorrectly detected").

App update flow (since 1.4.2): the update is downloaded while the app runs, then the app shows
"Restart now" instead of "Update". Closing the app installs it and the app stays closed;
"Restart now" installs it and opens the new version (`apply_update.py ... --restart`).
While files are copied, `System\updating.lock` exists and `HyperLoader.exe` waits with a small
"Finishing the update" window instead of starting a half-copied app (locks older than 5 min are ignored).

Web installer: `tools\setup.cs` → `tools\HyperLoaderSetup.exe` (compiled by `build.ps1` only when the source or
the icon change, kept in the repo like the launcher). It lives in the fixed pre-release `installer`
(`publish-installer.ps1`), so its link never changes:
`https://github.com/K-Kleembus/HyperLoader/releases/download/installer/HyperLoaderSetup.exe`.
Being a pre-release it is never "latest" and the update check (`/releases/latest`) ignores it.
When run, it follows `releases/latest/download/HyperLoader.zip` (one redirect reveals the version – no GitHub API,
which allows only 60 requests per hour), checks `HyperLoader.zip.sha256`, installs per user into
`%LOCALAPPDATA%\Programs\HyperLoader` (no admin rights), adds the Start menu entry, an optional desktop shortcut and
the uninstall entry in Settings › Apps (`System\Uninstall.exe /uninstall`, keeps downloaded files). Running it
again updates in place (code folders replaced, `data`/`engines`/`models` kept). `release.ps1` therefore uploads the
zip under the fixed name `HyperLoader.zip` plus its `.sha256` with every release; the release notes are only
"what's new". An installed copy has `System\installed`, saves to `Downloads\HyperLoader` instead of `Output\`
(`paths.INSTALLED`) and keeps the version of its uninstall entry current. The logo as plain image is
`hyperloader\assets\icon.png` (256 px, from `tools\make_icon.py`).

The repo is public, so every installed copy can check and update without a login.
A token (Settings › Updates) is only needed if the update channel is ever switched to a private repo.
