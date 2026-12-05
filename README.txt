HyperLoader
===========

Start: double-click HyperLoader.exe. Nothing to install.

YouTube
  Paste a link (or just copy it – HyperLoader suggests it automatically),
  pick Video or Audio, click "Download". Under "Options": quality,
  playlists, only a clip, remove sponsor segments and more.
  Finished files go to "Output\YouTube Video" or "Output\YouTube Audio"
  (can be changed in Settings).

TikTok
  Paste a TikTok link and click "Download" – as video or just the sound.
  A profile link (www.tiktok.com/@name) downloads all videos of that
  profile into their own folder. Finished files go to "Output\TikTok Video"
  or "Output\TikTok Audio".

Spotify
  Paste a Spotify link (song, album, playlist or artist) and click
  "Download". Spotify itself is copy-protected – so HyperLoader only takes
  the song list and info from Spotify and downloads each song from the best
  matching source (YouTube Music, YouTube, SoundCloud).
  Cover, album, track number etc. are written into the file.
  Got the wrong version? Next to the song: "More" › "Choose another
  version …" – you can also paste your own link there (e.g. Bandcamp).
  Playlists with more than 100 songs: Settings › Spotify › Spotify access.
  Finished files go to "Output\Spotify".

Apple Music
  Works like Spotify: paste an Apple Music link (song, album, playlist or
  artist). The song list comes from Apple Music, the songs themselves from
  YouTube Music, YouTube or SoundCloud. Finished files go to
  "Output\Apple Music".

Instrumentler
  The first time, click "Install now" to install the AI engine (once, approx.
  1.5 GB without / approx. 4–5 GB with an NVIDIA graphics card). Then drop
  songs onto the area.
  The AI model is downloaded automatically with the first song (~600 MB).

If something doesn't work
  - YouTube downloads suddenly fail: Settings › Updates › yt-dlp
    "Update" (normally happens automatically on start).
  - Age-restricted videos: Settings › YouTube › Cookies.
  - Every task has a log (icon on the right of the list), all logs are under
    Settings › General › Folders › Logs.
  - Windows warning "Windows protected your PC": "More info" ›
    "Run anyway" (the app is not signed).

Folders
  Output\   your downloads and instrumentals
  System\   the app itself – nothing in here needs to be touched
    data\      your settings, history, logs   (created automatically)
    engines\   AI engine                      (after installing it)
    models\    AI models                      (after first use)

Sharing: zip the whole folder. Best without System\data\, System\engines\,
System\models\ and the contents of Output\ – they are personal or big and
get created/downloaded again automatically on your friend's PC.
