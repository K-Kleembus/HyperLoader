# Changelog

## 1.11.1 (2026-12-28)

### Changed
- "Only a part" (Download and Converter): type only the digits, the colons come by themselves. "1000" becomes 10:00;
  before, a plain "10" silently meant 10 seconds. Leaving the field turns 0:90 into 1:30. Empty still means from the
  start / to the end, and fractions ("1:02.5") still work.

## 1.11.0 (2026-12-27)

### New
- Size and resolution before the download: a line under the link says what the chosen options give
  ("1080p · 245 MB"); it changes with the quality, format, audio track and clip. "approx." when the site only
  gives an estimate or a conversion changes the size, only the resolution when the site names no size, nothing for
  playlists.
- "Keep in sync" asks where a new playlist or channel starts: "Everything", "Only the newest N" (playlists:
  "Only the first N", they keep their own order) or "Only new ones from today on". The older videos are written into
  the link's archive as downloaded (a quick listing, nothing is downloaded), so later syncs never fetch them. A link
  that is already synced just syncs. The choice is remembered.
- "Only the newest N" (Options, next to the playlist choice): a playlist or channel download stops after N videos.
  Channels and profiles list the newest first; for a playlist the box says "Only the first N", because playlists keep
  their own order. Per download, like a clip; hidden for a single video. Ticked together with "Keep in sync", it is
  the suggested start.
- "Sync while open" (Settings › General): synced links are checked again every hour, 6 or 24 hours while the app
  is open, besides "Sync on start". They queue up behind your own downloads; a failed sync waits another interval.
- After a sync that found something: "3 new videos from <channel>" (Spotify/Apple Music: "2 new songs from
  <playlist>"). A sync with nothing new says nothing – synced music links no longer report "30 of 30 downloaded"
  and "30 songs queued" every time.
- "File name" (Settings › Download › a site) shows a grey "Example: Blender - Big Buck Bunny.mp4" line while you
  type: the template applied to a fixed example video, offline (unknown fields become "NA", as yt-dlp writes them).
- Live streams: a running stream is recorded from its beginning ("Record from the start"), a scheduled one waits
  until it starts (single links; a playlist or channel doesn't wait for one premiere) ("Wait until it starts", with the time left on the card). While recording, the card shows the
  running time and size instead of a percent bar; the line under the link says "Live stream" or when it starts.
  Both boxes appear in Options when the pasted link is a stream and are on by default. Canceling removes the
  recorded fragments.
- Downloads that were still open when HyperLoader closed (or crashed) come back: the next start says "3 downloads
  were still open" (toast + a banner on the Download tab) with "Continue" and "Discard". Closing no longer deletes
  half-loaded files, so yt-dlp continues them where they stopped (a YouTube download that used the parallel
  download starts that file over instead; the finished file is complete either way); "Discard" deletes them
  (only files written by those downloads). Synced links run their sync again, music links are read again (saved songs are skipped). The
  quit question says that open downloads can be continued.
- SponsorBlock is a choice now: "Sponsor segments: Off / Mark as chapters / Cut out" (before: a checkbox that cut
  them out). "Mark as chapters" keeps the video whole and adds chapters where sponsors, self-promotion and
  "subscribe" reminders are. A ticked box of 1.10 (also in synced links) stays "Cut out".

### Fixed (found by testing the built 1.11.0 with real downloads)
- YouTube downloads over about 4 MB had a 256 KB hole of zeros at 4 MB (the parallel download dropped one piece):
  a moment of broken picture or sound, ffmpeg reports decode errors. In every version since 1.7.0. The bytes are
  now the same as yt-dlp's own download.
- SponsorBlock never worked: "Cut out" (and the checkbox before 1.11) failed with "ffprobe not found", HyperLoader
  has no ffprobe. "Mark as chapters" and "Cut out" now work.
- A deleted, private or ended video no longer waits forever as "Waiting for the live stream to start": only a link
  known to be a scheduled stream waits (the box stays on).
- Recording a running stream from its start shows time and size again (it stayed on "Starting download …":
  yt-dlp loads video and audio side by side then and marks each progress line with "1:" / "2:").

## 1.10.0 (never released on its own: ships as part of 1.11.0)

### Updates and releases
- Canceling an app update while it is being checked or extracted really cancels it: nothing gets installed on the
  next close.
- "Restart now": if the update can't be applied (a file in use, the old app didn't close in time, an error), the app
  opens again (the old version) instead of staying closed, and the next start says that the update wasn't installed.
- A tool whose version can't be read (e.g. a virus scanner holds yt-dlp.exe) no longer stops the start-up chain:
  automatic updates, sync on start and the update notice still happen.
- The update lock is removed when the updater can't be started, so HyperLoader.exe doesn't wait 5 minutes on every
  start; the updater keeps the lock fresh while it copies (slow disks), so the launcher doesn't start the old app in
  the middle of an update.
- yt-dlp and Deno updates can be canceled and stop after 10 minutes; "Try again" can no longer run two at once.
- An app update asks GitHub again if the last answer is older than 10 minutes (a newer version may be out).
- The update check no longer reads the GitHub CLI's login (`gh auth token`); only a token set in Settings is used.
- FFmpeg and uv now come along with app updates when the update has a newer version; a tool is never downgraded.
- Installer (HyperLoaderSetup.exe): an update that fails halfway puts the old code folders back instead of leaving a
  broken install. *(needs a rebuild of HyperLoaderSetup.exe on Windows)*
- release.ps1: the release is created as a draft and published only when every file is uploaded (the web installer
  no longer gets a 404 during a release); stops when the build changed tracked files or `git push` failed.
- build.ps1: picks the newest Python runtime by version, not by name (3.12.10 > 3.12.9).

### Downloads, sync, music
- A playlist or channel where a few videos are private or removed is no longer "Failed": it is done with a yellow
  warning ("2 not available"), and a synced link counts as up to date. Cookies are only tried again when a video
  needs a sign-in.
- A link synced as video and the same link synced as MP3 are now two synced links with an archive each (before, the
  MP3s were "nothing new"). Synced links of 1.9.x keep their archive; a copy is saved in data/sync/backup-1.9 first.
  "Manage" shows the kind ("Audio · MP3").
- Synced music links always skip songs that already exist, even with "Skip existing" off (before, every sync loaded
  the whole list again).
- YouTube links decide themselves whether they are a playlist: a playlist or channel link downloads everything, a
  single video only itself, and a video opened from a playlist (watch?v=…&list=…) asks "Only the video / Whole
  playlist". Mixes ("list=RD…") count as one video. Other sites keep the "Download whole playlist" box.
- Channels are saved with the upload date in front instead of a position that changed with every new video.
- "Extra yt-dlp arguments": quotes are removed as on the Windows command line (`--user-agent "A B"`).
- The progress bar no longer starts at 50 % when subtitles are embedded.
- Canceling during merging/embedding no longer leaves "Title.temp.mp4" behind.
- The parallel YouTube download (yt-dlp plugin) marks its unfinished file: one left by a crash or by closing the app
  is downloaded again instead of being taken as complete with gaps in it.
- Spotify with your own access key: works with the Web API as changed in 2026 (playlist "items", no batch lookup);
  when the key doesn't work, a message says why and that the public page (max. 100 songs) was used instead.
- Spotify albums: artists with a comma in the name ("Tyler, The Creator") stay one artist.
- File names are shortened so the whole path fits Windows' 260 characters (deep folders, long titles).
- "Already downloaded" tells MP3 and FLAC, or two audio tracks, of the same video apart.
- Links: two links glued by a comma, links in Chinese/Japanese text, "Foo_(bar)" links, `spotify:track:…` and
  Apple Music links without a country or from the embed player are recognized.
- Music errors from SoundCloud name SoundCloud, not YouTube; sign-in errors point to sign-in or cookies.

### Converter, Instrumentler, Transcribe, settings
- Converter: videos with an odd width or height (screen recordings) convert to MP4/MKV instead of failing.
- Converter "Shrink": a result that is still over the limit says so (yellow); audio that can't fit in listenable
  quality is refused up front, like video.
- Converter "Only a part" applies only while "Options" is open (a closed panel no longer trims later files
  unnoticed); an end before the start is refused with a clear message.
- Instrumentler never overwrites an earlier result ("Song (Instrumental) (2).mp3"), also for key/tempo changes;
  a separation that produced no file is an error, not "Done · 0 file(s)".
- Transcribe: "Translate to English" never uses large-v3-turbo (it can't translate); if the GPU fails while
  transcribing (missing CUDA library), the file is done on the CPU instead of failing.
- Dropdowns keep their explanation tooltip (e.g. "Longer videos get a lower resolution.").
- A setting changed elsewhere (e.g. "Use the output folder everywhere") shows its new value in the open settings.
- settings.json locked for a moment by OneDrive/a virus scanner is read again instead of being replaced by the
  backup; a save that fails is tried again.
- Version check: "1.10" and "1.10.0" are the same version.
- README: the cookie options named as they are in the app.

### Look, keyboard and handling
- Keyboard focus is visible: a light ring on the control reached with Tab (no ring after a mouse click).
- Empty "Recent" and an empty tab bar list show an empty state with a hint.
- Wording: the home page card is "Updates" (like the settings page), the More page is "More tools", the sync row
  says "new items" (also for music).
- Notifications stay while the mouse is on them.
- "Choose files" opens in the folder of the files picked last.
- The site strip on the Download tab checks only once a second while the window is minimized or animations are off
  (was 60 times a second).
- Settings › Updates is rebuilt once after a burst of changes, and only while it is visible.

### AI engines
- The GPU version is only installed where it can run: driver and graphics card are checked (PyTorch: driver 570+,
  Turing or newer; Transcribe: driver 525+); otherwise the CPU version is installed and the log says why.
- "Compute on: CPU only" also installs the much smaller CPU version.
- The install checks the free space first, and a failed install says why in the banner.
- YouTube sign-in: the temporary browser profile is deleted afterwards; the cookies file is readable by the
  Windows user only. *(ACL via icacls: untested on Windows)*
- Contrast: buttons, the chosen segment and ticked boxes use a darker shade of each tab's colors under white text,
  so every one reaches WCAG AA (4.5:1; before down to 1.4:1 on TikTok). Glow, lines and icons keep the bright
  brand colors. Spotify, Instrumentler and Transcribe now have white text too (was dark).
- Undo instead of "Are you sure?": clearing the history, "Use the output folder everywhere", "Stop syncing",
  unpinning a tab and resetting the tab bar happen at once and show a notification with "Undo" (10 s, longer while
  the mouse is on it). Uninstall, "Cancel all" and quitting with running tasks still ask (they can't be undone).

### Music
- New setting "Cover in the file" (Spotify, Apple Music): "Original size" stays the default; "Smaller: 1400 px"
  is there for car radios and old players. "Cover only (JPG)" always saves the original.

### Development
- ruff configuration (`ruff.toml`) and a GitHub Actions workflow (Windows runner: ruff + pytest on every push).
- The updater (`apply_update.py`) and `core/paths.py` also import outside Windows, so more tests run on Linux.
