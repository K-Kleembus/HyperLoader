"""Writes tags and cover art into audio files (mp3, m4a, opus, ogg, flac) with mutagen."""
from __future__ import annotations

import base64
from pathlib import Path

from .model import TrackMeta


def _mime(data: bytes) -> str:
    return "image/png" if data[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"


def _vorbis_picture(data: bytes):
    from mutagen.flac import Picture
    pic = Picture()
    pic.type, pic.mime, pic.desc, pic.data = 3, _mime(data), "Cover", data
    return pic


def tag_file(path: Path, m: TrackMeta, cover: bytes | None, lyrics: str = "") -> None:
    ext = path.suffix.lower()
    track = f"{m.track_no}/{m.track_total}" if m.track_no and m.track_total else str(m.track_no or "")
    if ext == ".mp3":
        from mutagen.id3 import (APIC, ID3, ID3NoHeaderError, TALB, TCON, TDRC, TIT2, TPE1, TPE2, TPOS, TRCK,
                                 TSRC, USLT, WOAS)
        try:
            tags = ID3(path)
            tags.delete(path)
        except ID3NoHeaderError:
            pass
        tags = ID3()
        tags.add(TIT2(encoding=3, text=m.title))
        tags.add(TPE1(encoding=3, text=m.artist))
        for cls, val in ((TALB, m.album), (TPE2, m.album_artist), (TRCK, track), (TPOS, str(m.disc_no or "")),
                         (TDRC, m.date), (TSRC, m.isrc), (TCON, m.genre)):
            if val:
                tags.add(cls(encoding=3, text=val))
        if m.source_url:
            tags.add(WOAS(url=m.source_url))
        if cover:
            tags.add(APIC(encoding=3, mime=_mime(cover), type=3, desc="Cover", data=cover))
        if lyrics:
            tags.add(USLT(encoding=3, lang="XXX", desc="", text=lyrics))
        # ID3v2.3: Windows (Explorer thumbnails, properties) can't read v2.4 – the cover wouldn't show
        tags.update_to_v23()
        tags.save(path, v2_version=3)
    elif ext in (".m4a", ".mp4", ".aac"):
        from mutagen.mp4 import MP4, MP4Cover, MP4FreeForm
        f = MP4(path)
        f.delete()
        f = MP4(path)
        if f.tags is None:
            f.add_tags()
        t = f.tags
        t["\xa9nam"], t["\xa9ART"] = [m.title], [m.artist]
        if m.album:
            t["\xa9alb"] = [m.album]
        if m.album_artist:
            t["aART"] = [m.album_artist]
        if m.track_no:
            t["trkn"] = [(m.track_no, m.track_total or 0)]
        if m.disc_no:
            t["disk"] = [(m.disc_no, 0)]
        if m.date:
            t["\xa9day"] = [m.date]
        if m.genre:
            t["\xa9gen"] = [m.genre]
        if m.isrc:
            t["----:com.apple.iTunes:ISRC"] = [MP4FreeForm(m.isrc.encode())]
        if lyrics:
            t["\xa9lyr"] = [lyrics]
        if cover:
            fmt = MP4Cover.FORMAT_PNG if _mime(cover) == "image/png" else MP4Cover.FORMAT_JPEG
            t["covr"] = [MP4Cover(cover, imageformat=fmt)]
        f.save()
    elif ext in (".opus", ".ogg", ".oga", ".flac"):
        if ext == ".flac":
            from mutagen.flac import FLAC as Cls
        elif ext == ".opus":
            from mutagen.oggopus import OggOpus as Cls
        else:
            from mutagen.oggvorbis import OggVorbis as Cls
        f = Cls(path)
        f.delete()
        if ext == ".flac":
            f.clear_pictures()
        f["TITLE"] = m.title
        f["ARTIST"] = m.artists or [m.artist]
        for key, val in (("ALBUM", m.album), ("ALBUMARTIST", m.album_artist), ("TRACKNUMBER", str(m.track_no or "")),
                         ("TRACKTOTAL", str(m.track_total or "")), ("DISCNUMBER", str(m.disc_no or "")),
                         ("DATE", m.date), ("ISRC", m.isrc), ("GENRE", m.genre), ("LYRICS", lyrics)):
            if val:
                f[key] = val
        if cover:
            pic = _vorbis_picture(cover)
            if ext == ".flac":
                f.add_picture(pic)
            else:
                f["METADATA_BLOCK_PICTURE"] = base64.b64encode(pic.write()).decode("ascii")
        f.save()
    # other formats (wav ...): no tags
