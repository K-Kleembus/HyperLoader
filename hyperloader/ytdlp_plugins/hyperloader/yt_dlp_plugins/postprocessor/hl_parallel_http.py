"""yt-dlp plugin (loaded by yt-dlp.exe via --plugin-dirs, never imported by HyperLoader itself).

YouTube throttles each connection of the clients that still work without a PO token to a few dozen KiB/s,
so a 4 MB song takes minutes. Every piece fetched with its own request starts fast, though. For YouTube
https formats of known size this downloads the file in pieces over several connections into yt-dlp's
usual ".part" file – same bytes, same file names, same progress lines – and falls back to yt-dlp's own
download on any problem. Importing the module installs it (yt-dlp imports every plugin module on start).

Also: YouTube sometimes hands out a server name that no DNS knows (seen Dec 2026: "rr4---sn-2oh0j5-5c" was
NXDOMAIN even at Google's own name servers). Every link names a second server for that case ("mn" = the two
nodes, "fvip" = the number to use there), which is what YouTube's own player falls back to; so does this.
"""
import os
import socket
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
PIECE = 256 * 1024
MIN_SIZE = 1024 * 1024
TRIES = 3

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
    start = time.time()
    done = 0
    modified = None
    with open(tmp, "wb") as out, ThreadPoolExecutor(WORKERS) as pool:
        out.truncate(size)
        todo = iter(pieces)
        running = {pool.submit(fetch, p) for p, _ in zip(todo, range(WORKERS * 2))}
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
    fd.try_rename(tmp, filename)
    if fd.params.get("updatetime"):
        info["filetime"] = fd.try_utime(filename, modified)
    fd._hook_progress({
        "downloaded_bytes": size, "total_bytes": size, "filename": filename, "status": "finished",
        "elapsed": time.time() - start, "ctx_id": info.get("ctx_id"),
    }, info)
    return True


def fallback_url(url: str, resolves=None) -> str | None:
    """The same link on YouTube's fallback server, if its own server can't be found; else None."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if not host.endswith(".googlevideo.com"):
        return None
    q = parse_qs(parts.query)
    nodes = (q.get("mn") or [""])[0].split(",")
    fvip = (q.get("fvip") or [""])[0]
    if len(nodes) < 2 or not fvip.isdigit() or not nodes[1].startswith("sn-"):
        return None
    if (resolves or _resolves)(host):
        return None
    return urlunsplit(parts._replace(netloc=f"rr{fvip}---{nodes[1]}.googlevideo.com"))


_known: dict = {}


def _resolves(host: str) -> bool:
    if host not in _known:
        try:
            socket.getaddrinfo(host, 443)
            _known[host] = True
        except socket.gaierror:
            _known[host] = False
        except OSError:  # anything else (offline …): not this case, leave the link alone
            _known[host] = True
    return _known[host]


def real_download(self, filename, info_dict):
    try:
        alt = fallback_url(info_dict.get("url") or "")
        if alt:
            self.to_screen(f"[HL] YouTube's server {urlsplit(info_dict['url']).hostname} doesn't exist, "
                           f"using its fallback server {urlsplit(alt).hostname}")
            info_dict["url"] = alt
    except Exception:  # noqa: BLE001 - never stop a download over this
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
            try:
                os.remove(self.temp_name(filename))  # never let yt-dlp resume a file with gaps
            except OSError:
                pass
    return _original(self, filename, info_dict)


real_download._hl_parallel = True
if HttpFD is not None and not getattr(HttpFD.real_download, "_hl_parallel", False):
    HttpFD.real_download = real_download
