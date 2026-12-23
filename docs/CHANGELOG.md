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
