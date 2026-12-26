"""yt-dlp plugin (loaded by yt-dlp.exe via --plugin-dirs, never imported by HyperLoader itself).

YouTube throttles each connection of the clients that still work without a PO token to a few dozen KiB/s,
so a 4 MB song takes minutes. Every piece fetched with its own request starts fast, though. For YouTube
https formats of known size this downloads the file in pieces over several connections into yt-dlp's
usual ".part" file – same bytes, same file names, same progress lines – and falls back to yt-dlp's own
download on any problem. Importing the module installs it (yt-dlp imports every plugin module on start).

Also: YouTube sometimes hands out a server that can't be reached (seen Dec 2026: "rr4---sn-2oh0j5-5c" was
NXDOMAIN even at Google's own name servers; days later the same group resolved but never answered, so yt-dlp
waited 20 s per try, ten times). Every link names a second server for that case ("mn" = the two nodes,
"fvip" = the number to use there), which is what YouTube's own player falls back to; so does this, when that
server answers.
"""
import os
import socket
from itertools import islice
import time
from urllib.parse import parse_qs, urlsplit, urlunsplit
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

try:  # a future yt-dlp may move these: then yt-dlp simply downloads as usual
    from yt_dlp.downloader.http import HttpFD
    from yt_dlp.networking import Request
    from yt_dlp.utils import update_url_query
except ImportError:
    HttpFD = None

WORKERS = 8
CONNECT_TIMEOUT = 5  # a working server answers in well under a second
PIECE = 256 * 1024
MIN_SIZE = 1024 * 1024
TRIES = 3
# Next to a ".part" this plugin is filling: the file has its full size from the start and is filled in any
# order, so it must never be resumed by yt-dlp (it would find the length complete and keep the gaps).
# A ".part" with this marker left by a canceled or crashed run is deleted and fetched again.
MARK = ".hlparallel"

_original = HttpFD.real_download if HttpFD is not None else None


def _suitable(fd, filename, info):
    size = info.get("filesize")
    url = info.get("url") or ""
    return (filename != "-" and isinstance(size, int) and size >= MIN_SIZE
            and info.get("extractor_key") == "Youtube" and "googlevideo.com/" in url
            and "range=" not in url and not info.get("request_data")
            and not fd.params.get("test") and not fd.params.get("ratelimit")
            and not fd.params.get("throttledratelimit")
            and not os.path.exists(fd.temp_name(filename)))  # resume a file yt-dlp started itself


def _drop_unfinished(fd, filename) -> bool:
    """Deletes a ".part" this plugin left unfinished (app closed, crash). True if there was one."""
    tmp = fd.temp_name(filename)
    if not os.path.exists(tmp + MARK):
        return False
    for f in (tmp, tmp + MARK):
        try:
            os.remove(f)
        except OSError:
            pass
    return True


def _parallel(fd, filename, info):
    size = info["filesize"]
    url = info["url"]
    headers = {"Accept-Encoding": "identity", **(info.get("http_headers") or {})}
    ext = {}
    target = fd._get_impersonate_target(info)
    if target is not None:
        ext["impersonate"] = target
    tmp = fd.temp_name(filename)
    pieces = [(a, min(a + PIECE, size) - 1) for a in range(0, size, PIECE)]

    def fetch(piece):
        a, b = piece
        for attempt in range(TRIES):
            try:
                req = Request(update_url_query(url, {"range": f"{a}-{b}"}), headers=headers, extensions=ext)
                with fd.ydl.urlopen(req) as r:
                    data = r.read()
                if len(data) == b - a + 1:
                    return a, data, r.headers.get("last-modified")
            except Exception:  # noqa: BLE001 - retried, then the whole file falls back to yt-dlp
                if attempt == TRIES - 1:
                    raise
            time.sleep(0.5 * (attempt + 1))
        raise OSError(f"short read for bytes {a}-{b}")

    fd.report_destination(filename)
    with open(tmp + MARK, "wb"):
        pass
    start = time.time()
    done = 0
    modified = None
    with open(tmp, "wb") as out, ThreadPoolExecutor(WORKERS) as pool:
        out.truncate(size)
        todo = iter(pieces)
        # islice, not zip(todo, range(n)): zip takes one piece more from todo and drops it (a hole of zeros)
        running = {pool.submit(fetch, p) for p in islice(todo, WORKERS * 2)}
        try:
            while running:
                finished, running = wait(running, return_when=FIRST_COMPLETED)
                for f in finished:
                    a, data, modified = f.result()
                    out.seek(a)
                    out.write(data)
                    done += len(data)
                    nxt = next(todo, None)
                    if nxt:
                        running.add(pool.submit(fetch, nxt))
                elapsed = time.time() - start
                speed = done / elapsed if elapsed > 0 else None
                fd._hook_progress({
                    "status": "downloading", "downloaded_bytes": done, "total_bytes": size,
                    "tmpfilename": tmp, "filename": filename, "elapsed": elapsed, "speed": speed,
                    "eta": (size - done) / speed if speed else None, "ctx_id": info.get("ctx_id"),
                }, info)
        except BaseException:
            for f in running:
                f.cancel()
            raise
    if done != size:  # every piece written once: anything else leaves a gap (falls back to yt-dlp's download)
        raise OSError(f"got {done} of {size} bytes")
    fd.try_rename(tmp, filename)
    try:
        os.remove(tmp + MARK)
    except OSError:
        pass
    if fd.params.get("updatetime"):
        info["filetime"] = fd.try_utime(filename, modified)
    fd._hook_progress({
        "downloaded_bytes": size, "total_bytes": size, "filename": filename, "status": "finished",
        "elapsed": time.time() - start, "ctx_id": info.get("ctx_id"),
    }, info)
    return True


def fallback_url(url: str, answers=None) -> str | None:
    """The same link on YouTube's fallback server, if its own server doesn't answer and that one does; else None."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if not host.endswith(".googlevideo.com"):
        return None
    q = parse_qs(parts.query)
    nodes = (q.get("mn") or [""])[0].split(",")
    fvip = (q.get("fvip") or [""])[0]
    if len(nodes) < 2 or not fvip.isdigit() or not nodes[1].startswith("sn-"):
        return None
    check = answers or _answers
    if check(host):
        return None
    alt = f"rr{fvip}---{nodes[1]}.googlevideo.com"
    if alt == host or not check(alt):  # offline, or a proxy only: leave the link to yt-dlp
        return None
    return urlunsplit(parts._replace(netloc=alt))


_known: dict = {}


def _answers(host: str) -> bool:
    """The server's name exists and it takes a connection."""
    if host not in _known:
        try:
            socket.create_connection((host, 443), timeout=CONNECT_TIMEOUT).close()
            _known[host] = True
        except OSError:  # unknown name, timeout, refused
            _known[host] = False
    return _known[host]


def real_download(self, filename, info_dict):
    try:
        alt = fallback_url(info_dict.get("url") or "")
        if alt:
            self.to_screen(f"[HL] YouTube's server {urlsplit(info_dict['url']).hostname} doesn't answer, "
                           f"using its fallback server {urlsplit(alt).hostname}")
            info_dict["url"] = alt
    except Exception:  # noqa: BLE001 - never stop a download over this
        pass
    try:
        if _drop_unfinished(self, filename):
            self.to_screen("[HL] Deleted an unfinished parallel download, starting it again")
    except Exception:  # noqa: BLE001
        pass
    try:
        suitable = _suitable(self, filename, info_dict)
    except Exception:  # noqa: BLE001 - e.g. a renamed internal in a future yt-dlp
        suitable = False
    if suitable:
        try:
            return _parallel(self, filename, info_dict)
        except Exception as e:  # noqa: BLE001
            self.report_warning(f"Parallel download failed ({e}), downloading normally")
            for f in (self.temp_name(filename), self.temp_name(filename) + MARK):
                try:
                    os.remove(f)  # never let yt-dlp resume a file with gaps
                except OSError:
                    pass
    return _original(self, filename, info_dict)


real_download._hl_parallel = True
if HttpFD is not None and not getattr(HttpFD.real_download, "_hl_parallel", False):
    HttpFD.real_download = real_download
