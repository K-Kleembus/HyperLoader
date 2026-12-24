"""Downloads that were still open when HyperLoader closed (or crashed) come back: "3 downloads were still open –
continue?" on the next start.

The Download tab writes its unfinished downloads to ``data/pending.json`` whenever the queue changes (a crash keeps
the last state) and once more on close, before the queue is canceled. On close the running yt-dlp is stopped without
deleting its half-loaded files (``YtDlpJob.keep_partials``): yt-dlp continues a ``.part`` file where it stopped.
"Continue" queues them again; "Discard" deletes what they had half loaded (only files written while they ran) and
forgets them.

What is remembered: yt-dlp downloads (link + options), synced links (their id: the sync runs again) and music links
(the link: read again, songs that exist are skipped). Converter, Instrumentler and Transcribe start over from the
files the user still has, so they aren't remembered.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict
from pathlib import Path

from ..core import sync
from ..core.paths import DATA_DIR

log = logging.getLogger("hyperloader.resume")

PENDING_FILE = DATA_DIR / "pending.json"


def describe(job) -> dict | None:
    """What it takes to queue this download again, or None (not a download, or nothing to go on)."""
    from .music_jobs import MusicTrackJob, ResolveJob
    from .ytdlp_job import YtDlpJob
    if isinstance(job, YtDlpJob):
        if job.opts.sync_id:
            return {"kind": "sync", "module": job.module.id, "item": job.opts.sync_id, "title": job.title}
        return {"kind": "ytdlp", "module": job.module.id, "url": job.url, "opts": asdict(job.opts),
                "title": job.title, "started": job.started_at or 0,
                "streams": [str(p) for p in job.streams]}
    link = ""
    if isinstance(job, ResolveJob):
        link = job.link
    elif isinstance(job, MusicTrackJob) and job.run is not None:
        link = job.run.col.url
    if link:
        return {"kind": "music", "module": job.module.id, "url": link, "title": job.title}
    return None


def collect(jobs) -> list[dict]:
    """The unfinished downloads, one entry per link (a playlist's 300 songs are one music link)."""
    out, seen = [], set()
    for j in jobs:
        if j.state.finished:
            continue
        d = describe(j)
        if d is None:
            continue
        key = (d["kind"], d["module"], d.get("url") or d.get("item"), json.dumps(d.get("opts"), sort_keys=True))
        if key in seen:
            continue
        seen.add(key)
        out.append(d)
    return out


def save(entries: list[dict], path: Path | None = None) -> None:
    f = path or PENDING_FILE
    try:
        if not entries:
            f.unlink(missing_ok=True)
            return
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(entries, indent=1), encoding="utf-8")
        os.replace(tmp, f)
    except OSError as e:
        log.warning("could not save the open downloads: %s", e)


def load(path: Path | None = None) -> list[dict]:
    f = path or PENDING_FILE
    try:
        raw = json.loads(f.read_text(encoding="utf-8")) if f.exists() else []
    except (OSError, ValueError) as e:
        log.warning("could not read the open downloads: %s", e)
        return []
    return [d for d in raw if isinstance(d, dict) and d.get("kind") in ("ytdlp", "sync", "music")] \
        if isinstance(raw, list) else []


def requeue(ctx, entries: list[dict]) -> int:
    """Queues the entries again; returns how many could be."""
    from .ytdlp_options import DownloadOptions
    n = 0
    for d in entries:
        m = ctx.module(str(d.get("module") or ""))
        if m is None:
            continue
        kind = d["kind"]
        if kind == "sync":
            item = sync.get(str(d.get("item") or ""))
            if item is None:  # stopped syncing meanwhile
                continue
            m.sync_item(item)
        elif kind == "ytdlp" and hasattr(m, "add_urls") and d.get("url"):
            raw = d.get("opts") or {}
            o = DownloadOptions(**{k: v for k, v in raw.items() if k in DownloadOptions.__dataclass_fields__})
            m.add_urls([d["url"]], o)
        elif kind == "music" and hasattr(m, "add_links") and d.get("url"):
            m.add_links([d["url"]], songs_only=True)  # songs saved before the restart are skipped
        else:
            continue
        n += 1
    return n


def discard(ctx, entries: list[dict]) -> None:
    """Deletes what the yt-dlp downloads had half loaded (the same rules as canceling them: only the files they
    announced, only if written while they ran)."""
    from .ytdlp_job import YtDlpJob
    from .ytdlp_options import DownloadOptions
    for d in entries:
        m = ctx.module(str(d.get("module") or ""))
        if d.get("kind") != "ytdlp" or m is None or not d.get("streams"):
            continue
        try:
            job = YtDlpJob(m, d.get("url") or "", DownloadOptions())
            job.streams = [Path(p) for p in d["streams"]]
            job.started_at = float(d.get("started") or 0) or None
            if job.started_at:  # without it every announced file would count as half loaded
                job._delete_partials()
        except Exception:  # noqa: BLE001 - leftovers are no reason to break the start
            log.exception("could not clean up %s", d.get("url"))
