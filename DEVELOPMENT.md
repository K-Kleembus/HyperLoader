# HyperLoader – Development

## Running
- **From source:** `HyperLoader (Dev).bat` (uses `.venv`, code changes take effect immediately)
- **Build the package:** `powershell -ExecutionPolicy Bypass -File build.ps1`
  → `build\dist\HyperLoader\` and `release\HyperLoader-<version>.zip`

Fresh setup: `py -3.12 -m venv .venv` → `.venv\Scripts\pip install -r requirements-dev.txt`
→ `bin\` needs `yt-dlp.exe`, `ffmpeg.exe`, `deno.exe`, `uv.exe` (after pip, uv.exe is in `.venv\Scripts`).

**Tests:** `.venv\Scripts\python -m pytest tests` – the real app, offscreen, in a test install of its own
(`build\test-home`), so your settings, history and Output folder are never touched. Every test also fails when any
widget opens as a window of its own: a widget made visible before it has a parent flashes up as a tiny separate window.
Build widgets with their parent, or only call `hide()`/`setVisible(False)` before they are in a layout.
**Lint:** `.venv\Scripts\ruff check hyperloader tests` (settings in `ruff.toml`).
**CI:** `.github/workflows/tests.yml` runs ruff and the tests on a Windows runner on every push and pull request
(it never builds or releases). Changes are collected in `docs/CHANGELOG.md`.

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
  modules/            the tabs (home, download, instrumentler, converter, transcribe, more, settings) and the sites
                      the Download tab hands links to (youtube, tiktok, sites.py, spotify, apple_music)
                      ytdlp_base.py = shared yt-dlp site, music_base.py = shared music-link site
  music/              music pipeline (Spotify/Apple Music links → search → download → tags)
  workers/            scripts that run in other Pythons (AI engine, updater)
```

## Design rules (so everything lines up)
- Sizes only from `core/theme.py`: `CONTROL_H` (every button/input/combo = 34 px), `CONTROL_H_BIG`,
  `ICON_BTN`, `RADIUS`, `RADIUS_CARD`, `GAP`, `PAGE_MARGIN`, `LABEL_COL`. No ad-hoc pixel values.
- Use the building blocks from `ui/widgets.py`: `button()`, `icon_button()`, `Segmented`, `Card`, `page_header()`,
  `PathPicker`, `Banner`, `DropZone`, `retain_size()` (hidden elements keep their space).
- Forms: `form_card()` in `modules/settings_page.py` (fixed label column, help text below the field).
  A text field with `Field.preview` (a function: typed text → example) gets a grey "Example: …" line under it that
  follows every key press (the yt-dlp "File name": `ytdlp_options.preview_filename`, offline, fixed `EXAMPLE_VIDEO`).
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
- Dropdowns in a row of controls: `ElidedCombo(min_chars)` – as wide as its longest entry when there is room,
  otherwise shortened with "…" (full text as tooltip). `Segmented` never shrinks below its natural width, so a row
  must fit the minimum window width (940 px) with the combos at their minimum.
- Every list that can be empty gets an `EmptyState` with a sentence that says what to do.
- White text on an accent: always `Accent.fill()` (each stop darkened to WCAG AA 4.5:1, `theme.readable_on_white`);
  the bright brand colors (`start`/`end`) are for glow, lines and icons. `tests/test_contrast.py` checks every accent.
- Keyboard focus: `ui/focus.py` marks a widget focused by Tab with `kbfocus`; the stylesheet draws `FOCUS_RING`.
  No ring after a click.
- Something that can be undone gets no "Are you sure?" dialog: do it, then `ctx.undoable.emit(title, text, undo)`
  (a toast with "Undo"). Dialogs only for what can't be undone (uninstall, cancel all, quit with running tasks).
- Done, but not everything worked: `job.succeed(detail, warning)` - the card turns yellow ("done with warnings").

## Download tab and sites
There is one **Download** tab (`modules/download.py`) for every link. Sites (`is_site = True`: YouTube, TikTok, Instagram,
X, Twitch, Reddit, Facebook, Spotify, Apple Music, SoundCloud, Bandcamp, Other sites) are listed one by one under More
and can be pinned like any tool (none is by default). The page is `DownloaderView`: the Download tab's view takes any
link, a site's own tab is the same view `locked` to that site – fixed accent and options (its own
`<site>.last_options`), only its jobs in the list (`JobList(only=…)`), and links of other sites get a banner with
"Open in Download" (or in that site's tab when it's pinned). On the Download tab, while you type or paste, `DownloadModule.groups()` asks each site `claims_url()` (first match in `MODULES` order, "Other sites"
takes the rest) and the page takes the first link's site: accent (`current_accent()`; the header + input card get that
site's stylesheet, the window frame shifts through `theme.set_current`), logo, title and the options row – video/audio/
subtitles for `YtDlpModule` sites, format and sources for `MusicLinkModule` services. No link: neutral accent
(`ACCENT_DOWNLOAD`) and every video option. Links without `https://` ("youtu.be/…") count too (`find_links`).

Video options are shared by all yt-dlp sites (setting `download.video_options`, first taken from the old
`youtube.last_options`); `YtDlpModule.restrict()` switches off what a site can't do (`modes()`, `hidden_options`) for its
downloads only, so the choice comes back for the next site. Music options are bound to the service's own settings.
Several links of different sites at once: each site gets its links (`_queue`), the subtitle says "and links of N more
sites". Sites keep their settings, cookies, folders and synced links (Settings › Download lists them; a pinned site also gets an entry
of its own, an unpinned site's page has a "‹ Download" breadcrumb, `navigate("settings:youtube")` works either way). `navigate("<site>")` and links from the browser, a drop
or Ctrl+V (`AppContext.route_text` → `DownloadModule.target_for`) go to the site tab you're on if they're its links, else
the Download tab if you're on it, else the site's tab if it's pinned, else the Download tab – filled in, never started.

One queue for everything (`make_queue(lane_limit=…)`): a job's `module_id` is its lane, each site's "Max. parallel
downloads" is that lane's limit, so a long playlist never holds up another site's video. Sites point `self.queue` at it
(`MusicLinkModule.attach()` also expands read links into songs); jobs carry their site's `accent`, so each card and
progress bar has the site's color. A site's `busy_jobs()` / badge counts its own jobs (`lane_jobs()`); `ctx.busy()` skips sites (the Download tab counts
them), and "More" doesn't light up for site jobs while the Download tab is in the bar.

A tab bar saved before the Download tab existed gets it once, in front of its first site tab (`tabs.migrate()`).
Sections under More and in the tab bar editor: `ui/tab_bar_editor.SECTIONS` – Download, Video & social, Music,
Audio & video tools (Instrumentler, Converter, Transcribe).


On the Download tab the option row (`opts_row`) and "Options" are greyed out (disabled + opacity) until the field
holds a link, since they depend on the site; the folder button stays usable. With an empty queue and no link, the
sites drift by as chips (`ui/marquee.Marquee`: two copies of the chips for a seamless loop, keeps running under the mouse, runs only
while visible, stands still when Windows' animation effects are off) along the bottom edge; it hides (keeping its space) once there is a link. Empty states have a title only – no instructions.

### Motion
`ui/motion.py`: short animations for state changes only (100–140 ms, progress 180 ms, OutCubic in / InCubic out),
never blocking input: the new state is usable at once, a new action interrupts or retargets a running one, all skipped when Windows' animation effects are off or the widget isn't on screen.
Page switches (main tabs, Settings sections) are instant (a fading snapshot of the old page read as flicker). On a
main tab switch the page changes first, then the glow/top bar shift to the new accent (140 ms) and the tab underline
slides over (150 ms) – started after the page switch so they don't trail behind its build-up. The Download tab keeps
the site of its last download (header, accent, options) when the field empties; a link of another site changes it. `reveal(w, show)` grows/shrinks a block (every `Banner` does this in `setVisible`, the
options panels, job cards); `Burst` lets only a few through at once, so a playlist or "Clear all" doesn't animate.
`smooth_value(bar, v)` glides progress forward. `Segmented` draws its selection as one pill (`QFrame#SegmentPill`)
that glides to the chosen segment. Not animated: page switches, typing, text, menus, dialogs, scrolling.

### Sign in to YouTube
Settings › Download › YouTube starts with an account card (`ToolModule.settings_header()` → `youtube.AccountCard`).
"Sign in" runs `workers/youtube_signin.py` as its own process (pythonw of the app runtime): a pywebview window on Edge
WebView2 (part of Windows 11, pywebview is ~4 MB in requirements.txt), in a private session that is deleted when the
window closes. As soon as YouTube sets `LOGIN_INFO`, the page goes to robots.txt (no scripts), the cookies are written
to `data/youtube_cookies.txt` and the window closes; `youtube.cookies_file` then points there. Nothing else ever uses
that session, so the browser can't rotate the cookies away (why exported cookies kept dying) – yt-dlp writes the rotated
ones back into the file itself. When yt-dlp reports "cookies are no longer valid", the card switches to "sign-in
expired" and a notification says so once. Reading cookies straight from installed browsers isn't possible: Chrome/Edge
encrypt them per app (App-Bound Encryption) and Opera locks the database while it runs. Test without an account:
`python hyperloader/workers/youtube_signin.py out.txt --probe`.
## Tab bar and "More"
Every module with `show_in_tabs = True` is a tool (sites included). All tools are listed under **More** (`modules/more.py`), grouped
by `category` (`"video"`, `"music"`, `"tools"`). The tab bar shows Home, the *pinned* tools and More; the home page
shows the same pinned tools as cards. Which tools are pinned and in which order lives in one setting,
`general.tabs` (`core/tabs.py`, default: Download, Instrumentler, Converter, Transcribe); it is changed by the pin
on a More card (`ui/tool_tile.py`), by right-clicking a tab and in Settings › Tab bar (`ui/tab_bar_editor.py`: a pinned
list – drag a row (it lifts off, the others glide aside) or Alt+Up/Down to sort, "Unpin" – and a "Not pinned" list
with a "Pin" button each; no checkboxes, no arrow buttons). The pinned rows are plain widgets at fixed slots, moved –
never rebuilt – on every change.
Header, home page and the settings navigation all listen to that key and rebuild themselves.

The settings navigation mirrors the tab bar: General, Tab bar, Updates, About (fixed places), then under "TOOLS" only
the pinned tools that have settings, in tab order, and one "More tools" entry listing the rest; a tool page opened from
there shows a "‹ More tools" breadcrumb. `show_section(id)` takes any section or tool id and picks the right entry
(`navigate("settings:instagram")` works whether Instagram is pinned or not). Pages are built on their first visit. A page of an unpinned
tool is built the first time it's opened; while it's shown, "More" stays lit. When the tabs don't fit, they show
icons only (names as tooltips), and with very many pinned tools the logo drops its name as well.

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
2. Add it to `MODULES` in `modules/__init__.py`. Done – card under More, color, settings, logs,
   history and badge work automatically; pin it to get a tab.

## New yt-dlp site (e.g. SoundCloud)
```python
class SoundCloudModule(YtDlpModule):
    id = "soundcloud"; title = "SoundCloud"; accent = Accent("#FF5500", "#FFAA00")
    url_regex = r"soundcloud\.com/"; supports_video = False
    description = "Tracks and playlists from SoundCloud"
```
Options, cookies, error messages, logs – all inherited from `ytdlp_base.py`; the Download tab recognizes its links.
The sites in `modules/sites.py` (Instagram, X, Twitch, Reddit, Facebook, SoundCloud, Bandcamp) are exactly that.
`OtherSitesModule` (id `web`) takes any link; it must stay after every other site in `MODULES`, because links go to the
first site that `claims_url()` them (it claims none itself, it's the fallback).
Vimeo is no site of its own: yt-dlp needs a signed-in account for vimeo.com links (they still work under "Other sites" with cookies).

Audio tracks and subtitles: when one link of a yt-dlp site is in the Download field, `ytdlp_info.probe()` reads it in the background
(`yt-dlp -J`, first video of a playlist). The audio-track combo only appears when the video has several
languages; the subtitle-language combo (mode "Subtitles") lists real subtitles, then auto-generated, then
auto-translated ones. The same probe keeps the formats (`MediaInfo.formats`, `duration`): `ytdlp_info.estimate()` mimics yt-dlp's choice
for the options shown (`-S res:<q>,vcodec:h264,acodec:m4a`, `ba` = chosen or original track) and the line under the
link (`size_lbl`) says "1080p · 245 MB" – "approx." for `filesize_approx`, a bitrate × duration guess, a conversion or a
clip; only the resolution when no size is known; nothing for playlists, subtitles and pictures.
These choices only apply to the analyzed link – other links get the original audio and
the preferred subtitle language (the last one picked by hand). Subtitles are written as `name.hl-part-<id>.<lang>.srt`
and then cleaned up and converted by `core/subtitles.py` (SRT, VTT or plain text). The mode is offered for every
site that supports video and doesn't hide `"subs"`.
Per site: `hidden_options` (options that make no sense there), `default_filename`,
`collection_regex` (links that always download everything into a subfolder, e.g. TikTok profiles)
and `compat_before_res` (see `modules/tiktok.py`).

Download speed: every yt-dlp download gets `components.ytdlp_speed_args()` – `--concurrent-fragments 8` (HLS/DASH)
and our yt-dlp plugin `ytdlp_plugins/hyperloader/yt_dlp_plugins/postprocessor/hl_parallel_http.py` (loaded by
yt-dlp.exe through `--plugin-dirs`, never imported by the app). YouTube throttles each connection of the clients that
still work without a PO token to a few dozen KiB/s; the plugin wraps `HttpFD.real_download` and fetches YouTube https
formats of known size in 256 KiB pieces over 8 connections into yt-dlp's normal `.part` file (same bytes, file names,
progress lines and cancel cleanup). On any error it deletes its `.part` and lets yt-dlp download as usual (a warning in
the job log). If a yt-dlp update changes the internals it relies on, it silently does nothing. It writes every piece
exactly once and checks that the bytes add up before the rename (up to 1.11 the first batch dropped one piece: 256 KiB of
zeros at 4 MiB in every download – `test_parallel_download_writes_every_piece`).
`hl_no_ffprobe.py` (same folder): HyperLoader ships no ffprobe, but yt-dlp asks ffprobe for a file's duration before it
changes chapters (SponsorBlock mark/cut, `ModifyChaptersPP`); the plugin answers from `ffmpeg -i` instead.

## Synced links and repeat downloads
`core/sync.py` keeps the synced links (setting `sync.items`: id, module, link, title, options, last sync). A module
says `supports_sync` and implements `sync_item()`: yt-dlp tabs download with `--download-archive data/sync/<id>.txt`
(`DownloadOptions.sync_id`), so later runs only fetch new items – a run with nothing new ends quietly ("Up to date",
no toast, no history entry). Music tabs just read the link again; existing songs are skipped anyway. `ui/sync_bar.py`
is the row on the page (count, "Sync now", "Manage"); `app._sync_when_idle` syncs on start, after the automatic
component updates.
Where a new synced link starts (`ui/sync_start_dialog.py`, asked once per "Download" for the links not synced yet,
last choice in `download.sync_start`): "Everything" just syncs; "Only the newest N" / "from today on" first queue a
`SyncStartJob` (`modules/sync_start.py`): `yt-dlp --flat-playlist --print [HL:E]{id,ie_key,…}` lists the link (a
channel's tabs are listed in turn), and `sync.mark_downloaded` writes "<extractor key> <id>" for all but the first N
into the archive – yt-dlp's own archive format, so the sync that follows skips them. Canceled or failed, the link is
not kept in sync (an empty archive would download everything next time). The job carries `opts.sync_id`, so a
"Sync now" meanwhile waits.
"Sync while open" (`general.sync_interval`, hours): `core/auto_sync.AutoSync`, started after the startup updates,
checks every 5 minutes and calls `sync_item()` for each link whose `last_sync` (or last try, kept in memory) is older
than the interval – queued at the end like any download, so it never jumps ahead of the user's own. Nothing starts
while a component update runs. The message after a sync: `Job.toast` (title, text) replaces the card's title/detail
in `on_job_finished` – "3 new videos from <channel>" (`ytdlp_job.new_items_toast`, counts `[HL:F]` items, not chapter
parts); music runs of a synced link (`CollectionRun.synced`) count only songs that didn't exist (`existed`) and stay
silent when nothing is new.

Open downloads across a restart (`modules/resume.py`): the Download tab writes `resume.collect(queue.jobs)` to
`data/pending.json` 2 s after each queue change and in `DownloadModule.shutdown()`, which also sets `keep_partials` on
every open job – `YtDlpJob._cancel` then only kills yt-dlp, the `.part` files stay and yt-dlp continues them later.
One entry per link: `ytdlp` (link + options + announced streams + start time), `sync` (the item id) or `music` (the
collection's link; re-read with `songs_only=True`, so saved songs are skipped). Converter & co. aren't remembered.
`offer_resume()` (after the startup updates) shows `resume_banner` and a toast (`ctx.notify_action`); unanswered
entries stay in `_restorable` and are written down again with the queue. "Discard" runs `_delete_partials` for the
streams of each entry (only files written since it started; no start time = nothing deleted).

Repeat downloads: history entries carry `source` (`history.url_key()`: tracking parameters dropped, every YouTube
link form -> `youtube:<id>`) and `variant` (`download_variant()`: mode, subtitle language, clip). Before queueing single
videos, `YtDlpModule._downloaded_before()` looks for a finished entry whose files still exist and shows a banner
instead of downloading twice (setting `general.warn_duplicates`).

## Converter
`modules/converter.py`: local files through FFmpeg (the `ffmpeg` component). Each `ConvertJob` first runs
`ffmpeg -i <file>` to learn duration and streams (`parse_probe`; there is no ffprobe), then `build_args()` builds the
command and `-progress pipe:1` drives the progress bar. Output goes to `name.hl-part.<ext>` and is renamed when done
(deleted on cancel/failure). "Shrink" computes the bitrate from the target size (`shrink_bitrates`) and, if the result
is still too big, encodes once more with a smaller bitrate. `build_args` and friends are plain functions – easy to test.

## Volume, chapters, thumbnails
- `core/loudness.py`: "Normalize volume" for yt-dlp tabs (audio mode, `DownloadOptions.normalize`) and the music
  pipeline (`<tab>.normalize`). Two FFmpeg passes (measure, then one linear gain to -14 LUFS); files already within
  0.5 LU are left alone. It runs after yt-dlp, not as `--postprocessor-args`: yt-dlp copies the audio stream when
  the format already matches, and a filter can't be combined with a stream copy. Tags/cover are carried over
  with mutagen (`copy_tags`), because FFmpeg drops Ogg covers.
- `split_chapters`: `--split-chapters` with a `chapter:` output template (folder named after the video). The
  `[SplitChapters] Chapter …; Destination:` lines arrive before the item's `[HL:F]` line, so the parts replace the
  full file in `outputs`, and the full file is deleted when the job is done. Skipped for clips; hidden where
  `chapters` is hidden (`_option_hidden`).
- `save_thumbnail`: `--write-thumbnail --convert-thumbnails jpg` (kept even when it is embedded too).
- `sponsorblock`: "" / "mark" (`--sponsorblock-mark` + `--embed-chapters`) / "remove" (`--sponsorblock-remove`), for
  `SPONSOR_CATEGORIES`. Saved options and synced links of 1.10 hold a bool: `DownloadOptions.__post_init__` turns True
  into "remove". A site that hides "sponsor" gets "" (`restrict`).
- Live streams: `live_from_start` (`--live-from-start`) and `live_wait` (`--wait-for-video 30-300`) are on by default and
  passed for every video/audio download (`--wait-for-video` not for playlists, channels and syncs: one scheduled
  premiere would hold up the whole list for hours) – yt-dlp ignores them for normal videos, so several links or an unprobed link
  still get them. Their boxes only show when the probe says `live_status` is_live / is_upcoming. `[HL:T]` carries
  `live_status`; a live job shows "Recording live · 1:02:05 · 50 MB" from the progress template's
  `downloaded_bytes|elapsed` (also used for any download without a percent) and `[wait]` lines as "Waiting for the
  live stream to start · 01:23:45 left". Cancel = the usual kill + `_delete_partials` (fragments, .part, .ytdl).
  There is no "stop and keep": yt-dlp only finishes a live file on Ctrl+C, which can't be sent to a process without
  a console on Windows.
- `latest` ("Only the newest N", per download): `--max-downloads N` for playlist/collection downloads (not for syncs).
  It counts the items yt-dlp gets to across a channel's tabs (`--playlist-items` would apply to each level: N tabs × N
  videos). yt-dlp then exits with 101 (`MAX_DOWNLOADS_REACHED`), which the job takes as done; the card counts "(1/N)".
  The box says "Only the first" for links that aren't channels/profiles (`is_channel`), and hides for single videos.

## Instrumentler: tempo, key, transposing
- `workers/analyze.py` runs in the audio engine after the separation (librosa/numpy come with audio-separator):
  BPM from librosa's beat tracker, refined by the average beat distance (the tracker alone snaps to whole 23 ms
  frames: 117.5 instead of 120); key = best Krumhansl-Kessler match of the harmonic part's chroma. It analyzes the
  instrumental when there is one. The `done` event carries `analysis`; failures there never fail the separation.
- `core/audio_fx.py` runs in HyperLoader afterwards: key/tempo with FFmpeg's `rubberband` filter (vocals keep
  their formants), result named `… [+2 st · 90%].ext`, then BPM/key tags (TBPM/TKEY in MP3 and WAV, BPM/INITIALKEY
  in FLAC) with the values after the change (`SeparationJob.result_tempo_key`).

## Transcribe
`modules/transcribe.py` + `workers/transcribe.py`: faster-whisper (CTranslate2, no torch) in its own engine
(`SpeechEngine`, `engines/ai-speech`; the GPU variant adds the CUDA 12 / cuDNN 9 pip packages, whose DLLs the worker
registers itself). Like Instrumentler, the worker runs in the engine's python and talks through `@@HL {json}` lines.
The worker decodes the file with HyperLoader's FFmpeg into 16 kHz float samples (faster-whisper's own decoder depends
on whatever PyAV version is installed and broke with PyAV 19). Model "auto" = `large-v3-turbo` on a GPU, `small` on
the CPU; models live in `models/whisper`. The worker returns segments with word timings; `build_cues()` turns them into
subtitle cues (≤ 2 lines × 42 characters, ≤ 6 s) and `render()` writes SRT, VTT or text.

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
- `lyrics.py` fetches lyrics from LRCLIB (`/api/get` with album + length, then the more forgiving
  `/api/search`): plain text for the tags, synced LRC for an optional `.lrc` file (setting `<tab>.lyrics`).
- `tagging.py` writes tags + cover + lyrics (mp3/m4a/opus/ogg/flac, via mutagen).

A new importer (e.g. Deezer playlists) only needs a reader that returns a `Collection`
and a small site class: subclass `MusicLinkModule` (`modules/music_base.py`), set `service` and
`url_re`, implement `read_link()` – search, download, tags, .m3u8 and the version picker are
shared (see `modules/apple_music.py`).

Jobs can have a `group` (songs of a playlist stay together and in order in the
list), `quiet` (no toast) and `no_history` (one history entry per playlist instead).

## Jobs
- Custom job: subclass `Job`, implement `_start()` (non-blocking) and `_cancel()`,
  call `self.update(percent, text)`, `self.outputs.append(path)`, and finally `self.succeed()` / `self.fail(text)`.
- Blocking Python function: `ThreadJob(module_id, title, fn)` – `fn(job)` runs in the background.
- `retryable = True` + `clone()` → "Try again" button (and "Run all failed again" in the ⋯ menu).
- Exceptions: `self.fail_error(e, "Couldn't …")` – the user gets one readable sentence from `core/errors.py`, the
  traceback goes into the job's log. Never show `str(e)` directly. Programs that end without a result:
  `errors.crash("FFmpeg", exit_code, last_lines)` (known cause, or "it crashed (0xC0000005)" – searchable).
- Canceling a process: `ProcessRunner.kill(then=cleanup)`. taskkill runs in a thread (the UI never waits); `then`
  runs once the whole tree is gone, so half-written files are no longer locked. Kill the tree before the parent:
  yt-dlp.exe works in a child process that would otherwise keep running.
- `JobLog` opens its file with the first line, `JobList` builds its cards in chunks (`CHUNK`) and sorts them in
  with a binary search, and a card's clock only ticks while its job runs: a 1000-song playlist queues instantly.

## Links from anywhere
`MainWindow.take_links(text, files)`: the home page's link field, Ctrl+V outside a text field (`paste_anywhere`) and
drops on the window. Files → `ctx.handle_arguments` (asks via `choose_tool` when several tools fit); links →
`ctx.route_text`, which fills them in on the Download tab (it picks the site of each) – never started. Ctrl+1…9 = the n-th tab, Ctrl+, = Settings (the
tab tooltips show them).

## When all tasks are done
`ui/after_done.py`: the power button in the header (`Header.add_right_widget`, counted by `_fit`). It listens to every
module's `badge_changed` plus the system queue; once `ctx.busy()` stays 0 for 3 s with an action chosen, a 60 s
countdown box starts (a new task cancels it). Sleep = `SetSuspendState(0, 0, 0)` via ctypes (rundll32 can't pass
the arguments and may hibernate instead), shutdown = `shutdown /s /t 0` without `/f`. The choice is never saved.

## Windows integration
`core/integration.py`, switched on in Settings › General (`general.browser_links`, `general.send_to`; applied by
`MainWindow._on_integration_setting`, re-applied on every start because the portable folder can move).
- `hyperloader:` links: HKCU `Software\Classes\hyperloader`, command = the launcher (or pythonw + main.py in
  development). The bookmarklet sends `hyperloader:<encoded page URL>`. `link_from_arg()` lets only http(s) links
  through; `AppContext.offer_link()` fills it in on the Download tab and never
  starts a download (any website can open such links). A second instance forwards it over the local socket.
- "Send to": `%APPDATA%\Microsoft\Windows\SendTo\HyperLoader.lnk` (via `QFile.link`). Files several tools accept
  go through `AppContext.choose_tool` → `ui/tool_chooser.py`.
- Switching off only removes entries that point to this copy. The uninstaller (`tools/setup.cs`) doesn't remove
  them yet.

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
"what's new". An installed copy has `System\installed`, saves to `%USERPROFILE%\HyperLoader` instead of `Output\`
(`paths.INSTALLED`; up to 1.5.x it was `Downloads\HyperLoader`, which Explorer often groups by date – a one-time
toast says where things go now) and keeps the version of its uninstall entry current.

Output folders: `paths.output_root()` = setting `general.output_dir` (default `DEFAULT_OUTPUT_DIR`). Every tab's
folder field defaults to a subfolder of it via `default_factory`, which is evaluated on each read – so changing the
output folder moves every tab that wasn't set by hand. Settings › General › Folders lists the tabs with their own
folder (`TabFolders`) and resets them in one go. Use `output_root()`, never a fixed path, in new tabs. The logo as plain image is
`hyperloader\assets\icon.png` (256 px, from `tools\make_icon.py`).

The repo is public, so every installed copy can check and update without a login.
A token (Settings › Updates) is only needed if the update channel is ever switched to a private repo.
