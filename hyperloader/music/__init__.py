"""Shared music pipeline: read a song list from a streaming link, find each song on
DRM-free sources, pick the best match/quality, download it and tag it.

  model.py    TrackMeta / Collection data classes
  spotify.py  Spotify links -> Collection (public embed page, optional official API)
  apple_music.py  Apple Music links -> Collection (public web page + iTunes lookup API)
  sources.py  search sources (YouTube Music, SoundCloud) + match scoring
  enrich.py   extra tags (album, track number, ISRC, genre) from Deezer's public API
  tagging.py  writes tags + cover into mp3/m4a/opus/ogg/flac

A future importer (e.g. Deezer playlists) only needs a new
reader that returns a ``Collection``; searching, downloading and tagging are shared.
"""
