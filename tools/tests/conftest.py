# ABOUTME: Shared fixtures for the grab_starred_links tests: a local stand-in
# ABOUTME: for the Exa API, and the module imported with placeholder credentials.
import importlib
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest


class ExaStandIn:
    """A local HTTP server that answers POST /contents the way Exa's docs describe.

    Set `http_status` and `body` to choose the next answer. `requests` holds
    the JSON body of every request the Exa SDK sent.
    """

    def __init__(self):
        self.http_status = 200
        self.body = {}
        self.requests = []
        stand_in = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0))
                stand_in.requests.append(json.loads(self.rfile.read(length)))
                payload = json.dumps(stand_in.body).encode()
                self.send_response(stand_in.http_status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def page(self, url, text):
        """Answer the next request with one successfully fetched page."""
        self.http_status = 200
        self.body = {
            "requestId": "stand-in",
            "results": [{"id": url, "url": url, "title": "", "text": text}],
            "statuses": [{"id": url, "status": "success", "source": "crawled"}],
        }

    def unreachable(self, url):
        """Answer the next request with a per-URL crawl failure."""
        self.http_status = 200
        self.body = {
            "requestId": "stand-in",
            "results": [],
            "statuses": [
                {
                    "id": url,
                    "status": "error",
                    "error": {"tag": "CRAWL_NOT_FOUND", "httpStatusCode": 404},
                }
            ],
        }

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()


@pytest.fixture
def exa_stand_in():
    stand_in = ExaStandIn()
    yield stand_in
    stand_in.close()


@pytest.fixture
def links(tmp_path, monkeypatch, exa_stand_in):
    """Import grab_starred_links with placeholder credentials in a temp dir.

    Its Exa client talks to the local stand-in, never to the network.
    """
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "placeholder")
    monkeypatch.setenv("EXA_API_KEY", "placeholder")
    monkeypatch.setenv("EXA_BASE_URL", exa_stand_in.url)
    monkeypatch.setenv("OPENAI_MODEL", "placeholder-model")
    monkeypatch.setenv("LINKS_RSS_URL", "https://feed.invalid/starred.xml")
    monkeypatch.setenv("LINKS_HUGO_CONTENT_DIR", str(tmp_path / "links"))
    (tmp_path / "links").mkdir()
    sys.modules.pop("grab_starred_links", None)
    module = importlib.import_module("grab_starred_links")
    yield module
    module.cache.close()
    sys.modules.pop("grab_starred_links", None)
