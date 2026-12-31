# ABOUTME: Exercise the link importer's HTTP and filesystem failure paths.
# ABOUTME: Use real RSS responses and a temporary file size limit.
import resource
import signal
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer

import frontmatter
import pytest

EMPTY = b'<rss version="2.0"><channel><title>Starred</title></channel></rss>'


@pytest.mark.parametrize(
    "status,body,expected",
    [
        (503, b"<html><body>Unavailable</body></html>", 1),
        (503, EMPTY, 1),
        (200, b"<rss><channel>", 1),
        (200, b'<rss version="2.0"></rss>', 1),
        (200, b"<html></html>", 1),
        (200, EMPTY, 0),
    ],
)
def test_feed_status(links, status, body, expected, caplog):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(status)
            self.send_header("Content-Type", "application/rss+xml")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        links.RSS_URL = f"http://127.0.0.1:{server.server_port}/"
        worker = threading.Thread(target=server.handle_request)
        server.timeout = 3
        worker.start()
        try:
            assert links.main() == expected
            if expected:
                assert "Failed to fetch RSS feed" in caplog.text
        finally:
            worker.join()


@contextmanager
def file_limit():
    limits = resource.getrlimit(resource.RLIMIT_FSIZE)
    handler = signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    try:
        resource.setrlimit(resource.RLIMIT_FSIZE, (256, limits[1]))
        yield
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, limits)
        signal.signal(signal.SIGXFSZ, handler)


def test_partial_backfill_keeps_original(links, tmp_path, monkeypatch, caplog):
    directory = tmp_path / "links"
    for title in ("large", "small"):
        post = frontmatter.Post(
            "original body", title=title, original_url=f"https://example.org/{title}"
        )
        (directory / f"20261218-{title}.md").write_text(frontmatter.dumps(post))
    large = directory / "20261218-large.md"
    original = large.read_bytes()
    monkeypatch.setattr(links, "scrape_url", lambda url: "local text")
    monkeypatch.setattr(
        links,
        "get_tags_summary",
        lambda title, text: links.Tags(
            tags=["test"], summary="x" * (1024 if title == "large" else 8)
        ),
    )
    with file_limit():
        status = links.backfill("20261201")
    assert status == 0
    assert "unexpected error" in caplog.text
    assert large.read_bytes() == original
    assert frontmatter.load(directory / "20261218-small.md")["tags"] == ["test"]
    assert len(list(directory.iterdir())) == 2


def test_failed_create_can_retry(links, tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(links, "scrape_url", lambda url: "")
    entry = dict(
        title="Retry", published="2026-12-18", link="https://example.org/" + "x" * 300
    )
    with file_limit():
        result = links.create_hugo_post(entry)
    assert result == "error"
    assert "Error writing post" in caplog.text
    assert not list((tmp_path / "links").iterdir())
    assert links.create_hugo_post(entry) == "created"
