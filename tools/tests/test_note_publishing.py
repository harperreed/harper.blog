# ABOUTME: Run the notes importer against a loopback JSON feed and real image files.
# ABOUTME: Verify retry, cleanup, date handling and registry behavior on disk.
import json
import sys
import threading
from datetime import datetime
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import frontmatter
import pytest

import deduplicate_notes as cleanup
import grab_micro_posts_fixed as notes


@pytest.fixture
def feed(tmp_path, monkeypatch):
    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    root = Path(__file__).resolve().parents[2]
    for i, name in enumerate(("static/apple-touch-icon.png", "assets/images/og.png")):
        (tmp_path / f"{i}.png").write_bytes((root / name).read_bytes())
    with ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(Handler, directory=tmp_path)
    ) as server:
        worker = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.02}
        )
        worker.start()
        base = f"http://127.0.0.1:{server.server_port}"
        monkeypatch.setattr(sys, "argv", ["grab_micro_posts_fixed.py"])
        monkeypatch.setenv("NOTES_JSON_FEED_URL", base + "/feed.json")
        monkeypatch.setenv("NOTES_HUGO_CONTENT_DIR", str(tmp_path / "notes"))
        monkeypatch.setenv("NOTES_HUGO_DATA_DIR", str(tmp_path / "data"))
        monkeypatch.setattr(notes, "ARCHIVAL_FEED_URL", base + "/feed.json")
        notes.get_archival_feed.cache_clear()

        def run(*bodies, null_date=False, missing_url=False):
            items = [
                dict(
                    url=f"{base}/post/{i}",
                    content_html=body.replace("BASE", base),
                    date_published=f"2026-12-0{i + 1}T10:00:00Z",
                )
                for i, body in enumerate(bodies)
            ]
            if null_date:
                items[0]["date_published"] = None
            if missing_url:
                del items[0]["url"]
            (tmp_path / "feed.json").write_text(json.dumps({"items": items}))
            return notes.main()

        try:
            yield run
        finally:
            notes.get_archival_feed.cache_clear()
            server.shutdown()
            worker.join()


@pytest.mark.parametrize(
    "pattern",
    [
        '<img src="BASE/{}.png">',
        'Sunset <img src="BASE/{}.png">',
        "https://example.org/{}",
        '<a href="https://example.org/{}">Visit</a>',
    ],
)
def test_distinct_destinations_survive_import_and_cleanup(feed, tmp_path, pattern):
    bodies = [pattern.format(i) for i in range(2)]
    assert feed(*bodies) == 0
    assert feed(*bodies) == 0
    directory = tmp_path / "notes"
    duplicates, posts = cleanup.find_and_analyze_notes(directory)
    assert len(posts) == 2
    assert not duplicates
    assert len(notes.load_url_registry(tmp_path / "data")) == 2
    assert len(notes.load_content_registry(tmp_path / "data")) == 2
    if "<img" in pattern:
        assert {p.read_bytes() for p in directory.glob("*/image*")} == {
            p.read_bytes() for p in tmp_path.glob("*.png")
        }


def test_empty_feed_is_valid(feed, tmp_path):
    assert feed() == 0
    assert not list((tmp_path / "notes").iterdir())


def test_requested_archive_must_be_readable(feed, monkeypatch, caplog):
    monkeypatch.setattr(sys, "argv", ["grab_micro_posts_fixed.py", "--check-archive"])
    monkeypatch.setattr(
        notes, "ARCHIVAL_FEED_URL", notes.ARCHIVAL_FEED_URL + ".missing"
    )
    assert feed("One") == 1
    assert "404" in caplog.text


def test_unusable_entries_fail_unless_another_note_succeeds(feed, tmp_path, caplog):
    assert feed("One", missing_url=True) == 1
    assert "url" in caplog.text.lower()
    assert not notes.load_url_registry(tmp_path / "data")
    assert feed("One", "Two", missing_url=True) == 0
    assert len(notes.load_url_registry(tmp_path / "data")) == 1


def test_null_date_does_not_abort_batch(feed, tmp_path):
    assert feed("Red", "Blue", null_date=True) == 0
    posts = [frontmatter.load(p) for p in (tmp_path / "notes").glob("*/index.md")]
    assert len(posts) == 2
    assert all(isinstance(p["date"], datetime) and p["date"].tzinfo for p in posts)


def test_retry_after_directory_creation(feed, tmp_path):
    assert feed("One") == 0
    original = next((tmp_path / "notes").glob("*/index.md"))
    original.rename(tmp_path / "original.md")
    (tmp_path / "data").rename(tmp_path / "saved")
    assert feed("One") == 0
    assert original.read_bytes() == (tmp_path / "original.md").read_bytes()
    assert len(notes.load_url_registry(tmp_path / "data")) == 1


def test_retry_ignores_stranded_staging_bundle(feed, tmp_path):
    assert feed("One") == 0
    directory = tmp_path / "notes"
    original = next(directory.glob("*/index.md"))
    stage = directory / "tmp-abandoned"
    stage.mkdir()
    original.parent.rename(stage / "bundle")
    (tmp_path / "data").rename(tmp_path / "saved")
    assert feed("One") == 0
    assert original.is_file()
    assert original.read_bytes() == (stage / "bundle/index.md").read_bytes()


def test_identical_text_keeps_both_sources_and_first_hash_record(feed, tmp_path):
    data = tmp_path / "data"
    assert feed("Same") == 0
    original = notes.load_content_registry(data)
    assert feed("Same", "Same") == 0
    assert len(list((tmp_path / "notes").glob("*/index.md"))) == 2
    assert len(notes.load_url_registry(data)) == 2
    assert notes.load_content_registry(data) == original


def test_incomplete_post_is_preserved_and_not_registered(feed, tmp_path, caplog):
    assert feed("One") == 0
    original = next((tmp_path / "notes").glob("*/index.md"))
    original.write_text("---\ntitle: partial")
    (tmp_path / "data").rename(tmp_path / "saved")
    assert feed("One") == 1
    assert original.read_text() == "---\ntitle: partial"
    assert not notes.load_url_registry(tmp_path / "data")
    assert "incomplete" in caplog.text.lower()


def test_empty_download_does_not_publish_an_empty_note(feed, tmp_path, caplog):
    (tmp_path / "0.png").write_bytes(b"")
    assert feed('<img src="BASE/0.png">') == 1
    assert "empty" in caplog.text.lower()
    assert not list((tmp_path / "notes").iterdir())
    assert not notes.load_url_registry(tmp_path / "data")


def test_empty_image_is_not_a_complete_note(feed, tmp_path, caplog):
    body = '<img src="BASE/0.png">'
    assert feed(body) == 0
    photo = next((tmp_path / "notes").glob("*/image_1.png"))
    photo.write_bytes(b"")
    (tmp_path / "data").rename(tmp_path / "saved")
    assert feed(body) == 1
    assert "incomplete" in caplog.text.lower()
    assert not notes.load_url_registry(tmp_path / "data")


def test_all_writes_failed_and_partial_success(feed, tmp_path, caplog):
    assert feed("One") == 0
    folder = next((tmp_path / "notes").iterdir())
    folder.rename(tmp_path / "saved-post")
    (tmp_path / "data").rename(tmp_path / "saved-data")
    folder.write_text("do not overwrite")
    assert feed("One") == 1
    assert not notes.load_url_registry(tmp_path / "data")
    assert feed("One", "Two") == 0
    assert folder.read_text() == "do not overwrite"
    assert len(notes.load_url_registry(tmp_path / "data")) == 1
    assert "error" in caplog.text.lower()


def test_registry_error_leaves_post_for_retry(feed, tmp_path, caplog):
    data = tmp_path / "data"
    data.mkdir()
    data.chmod(0o500)
    try:
        assert feed("One") == 1
    finally:
        data.chmod(0o700)
    assert "registry" in caplog.text.lower()
    assert feed("Edited upstream") == 0
    [published] = (tmp_path / "notes").glob("*/index.md")
    assert frontmatter.load(published).content == "One"
    assert frontmatter.load(published)["content_hash"] in notes.load_content_registry(
        data
    )
    assert (
        len(notes.load_url_registry(data))
        == len(notes.load_content_registry(data))
        == 1
    )


def test_registry_failure_stops_batch_before_id_reuse(feed, tmp_path, caplog):
    data = tmp_path / "data"
    data.mkdir()
    data.chmod(0o500)
    try:
        assert feed("One", "Two") == 1
    finally:
        data.chmod(0o700)
    assert "registry" in caplog.text.lower()
    assert feed("One", "Two") == 0
    posts = [frontmatter.load(p) for p in (tmp_path / "notes").glob("*/index.md")]
    assert len(posts) == len({p["translationKey"] for p in posts}) == 2


def test_dry_run_compares_attachments_without_writing_a_log(tmp_path, monkeypatch):
    directory = tmp_path / "content" / "notes"
    for name, image in (("a", b"one"), ("b", b"two"), ("c", b"one")):
        bundle = directory / name
        bundle.mkdir(parents=True)
        (bundle / "index.md").write_text("---\ntitle: Photo\n---\nSunset")
        (bundle / "image_1.jpg").write_bytes(image)
    groups, _ = cleanup.find_and_analyze_notes(directory)
    assert len(groups) == 1
    assert {Path(p).parent.name for p in next(iter(groups.values()))} == {"a", "c"}
    monkeypatch.setattr(
        sys, "argv", ["deduplicate_notes.py", "-n", "-d", str(directory)]
    )
    cleanup.main()
    assert not (directory.parent / "data").exists()
    assert len(list(directory.glob("*/index.md"))) == 3
