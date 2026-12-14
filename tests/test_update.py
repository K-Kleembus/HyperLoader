"""App update: a cut-off or damaged download is never installed."""
import http.server
import threading
from pathlib import Path

import pytest


class _Srv(http.server.BaseHTTPRequestHandler):
    body = b""
    claim = 0

    def do_GET(self):  # noqa: N802
        self.send_response(200)
        self.send_header("Content-Length", str(self.claim or len(self.body)))
        self.end_headers()
        self.wfile.write(self.body)  # may be shorter than announced: the connection then just ends

    def log_message(self, *_a):
        pass


@pytest.fixture
def server():
    srv = http.server.HTTPServer(("127.0.0.1", 0), _Srv)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()


def test_cut_off_download_is_an_error(server, tmp_path):
    from hyperloader.core import net
    _Srv.body, _Srv.claim = b"x" * 1000, 5000
    with pytest.raises(Exception) as e:
        net.download(f"http://127.0.0.1:{server.server_port}/HyperLoader.zip", tmp_path / "HyperLoader.zip")
    assert "incomplete" in str(e.value).lower()
    assert not (tmp_path / "HyperLoader.zip").exists()


def test_damaged_update_is_not_installed(server, tmp_path, monkeypatch):
    import hashlib
    from hyperloader.core import components
    good = b"PK-the-real-zip"
    _Srv.body, _Srv.claim = b"PK-something-else", 0
    monkeypatch.setattr(components, "CACHE_DIR", tmp_path)
    installed = []
    monkeypatch.setattr(components, "prepare_restart_update", lambda *a: installed.append(a))
    url = f"http://127.0.0.1:{server.server_port}/"
    release = {"tag_name": "v9.9.9", "assets": [
        {"name": "HyperLoader.zip", "url": url + "zip", "digest": "sha256:" + hashlib.sha256(good).hexdigest()}]}
    upd = components.AppComponent.__new__(components.AppComponent)  # no QObject setup needed for this
    upd.token = lambda: None
    upd._release = release

    class J:
        cancel_requested = False

        def update_from_thread(self, *_a):
            pass
    with pytest.raises(RuntimeError, match="damaged"):
        upd.do_update(J())
    assert installed == [] and not (tmp_path / "update" / "HyperLoader.zip").exists()


def test_sha_from_the_side_file(server, tmp_path, monkeypatch):
    from hyperloader.core import components
    h = "ab" * 32
    _Srv.body, _Srv.claim = f"{h}  HyperLoader.zip\n".encode(), 0
    monkeypatch.setattr(components, "CACHE_DIR", tmp_path)
    url = f"http://127.0.0.1:{server.server_port}/"
    data = {"assets": [{"name": "HyperLoader.zip", "url": url + "zip"},
                       {"name": "HyperLoader.zip.sha256", "url": url + "sha"}]}
    assert components.AppComponent._expected_sha(data, data["assets"][0], None) == h
