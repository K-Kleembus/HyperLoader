# Changelog

## Unreleased (branch `wip`)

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
