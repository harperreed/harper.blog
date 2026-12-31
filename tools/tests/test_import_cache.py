# ABOUTME: Exercise persistent JSON caching for links and historical book imports.
# ABOUTME: Use local storage, an SDK response over loopback and archived book data.
import json
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import frontmatter
import pytest
import yaml

from import_cache import JsonCache

TOOLS = Path(__file__).resolve().parents[1]


def test_cache_persists_only_json_and_honors_expiration(tmp_path):
    cache = JsonCache(tmp_path)
    cache.set("page", "café", expire=86400)
    cache.set("expired", "stale", expire=0)
    assert cache.get("expired") is None
    with pytest.raises(TypeError):
        cache.set("page", object(), expire=86400)
    reopened = JsonCache(tmp_path)
    assert reopened.get("page") == "café"
    assert reopened.stats() == (1, 0)


def test_cache_ignores_legacy_database_and_recovers_from_invalid_json(tmp_path):
    legacy = tmp_path / "cache.db"
    legacy.write_bytes(b"unreadable old cache")
    cache = JsonCache(tmp_path)
    cache.set("book", {"id": "1"}, expire=60)
    with closing(sqlite3.connect(cache.path)) as db, db:
        db.execute(
            "UPDATE responses SET value = ? WHERE key = ?", (b"truncated", "book")
        )
    assert cache.get("book") is None
    cache.set("book", {"id": "2"}, expire=60)
    assert cache.get("book") == {"id": "2"}
    assert legacy.read_bytes() == b"unreadable old cache"


def test_cached_summary_restores_typed_tags(links, exa_stand_in):
    links.client.base_url = exa_stand_in.url
    tags = {"tags": ["books"], "summary": "A reading list."}
    exa_stand_in.body = {
        "id": "chatcmpl-local",
        "created": 1,
        "model": "placeholder-model",
        "object": "chat.completion",
        "choices": [
            {
                "index": 0,
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": json.dumps(tags)},
            }
        ],
    }
    for _ in range(2):
        assert links.get_tags_summary("Books", "Reading") == links.Tags(**tags)
    assert len(exa_stand_in.requests) == 1


def test_historical_backfill_uses_cached_reviews_and_book(tmp_path):
    name = "2006-11-05-a-scanner-darkly"
    book = yaml.safe_load((TOOLS.parent / "data/books" / f"{name}.yaml").read_text())
    work = tmp_path / "tools"
    work.mkdir()
    cache = JsonCache(work / "book_cache")
    keys = (
        "id",
        "title",
        "date",
        "read_at",
        "started_at",
        "review_rating",
        "link",
        "average_rating",
    )
    review = {key: book[key] for key in keys}
    cache.set("goodreads_reviews_page_1_200", [review], expire=604800)
    cache.set(f"goodreads_book_{book['id']}", book, expire=604800)
    # The archived cover keeps this run offline.
    bundle = tmp_path / "content/books" / name
    bundle.mkdir(parents=True)
    cover = f"{book['kindle_asin']}.jpg"
    shutil.copyfile(TOOLS.parent / "content/books" / name / cover, bundle / cover)
    result = subprocess.run(
        [
            sys.executable,
            str(TOOLS / "grab_read_books_historical.py"),
            "--pages",
            "1",
            "--delay",
            "0",
        ],
        cwd=work,
        env={"PYTHON_DOTENV_DISABLED": "1"},
        capture_output=True,
        text=True,
        check=True,
    )
    assert "Processed: 1, Skipped: 0, Failed: 0" in result.stderr, result.stderr
    post = frontmatter.load(bundle / "index.md")
    assert post["title"] == book["title"]
    assert post["book_author"] == book["authors"]["author"]["name"]


def test_historical_import_keeps_distinct_finishes_of_one_edition(tmp_path):
    slug = "2006-11-05-hyperion-hyperion-cantos-1"
    book = yaml.safe_load((TOOLS.parent / "data/books" / f"{slug}.yaml").read_text())
    work = tmp_path / "tools"
    work.mkdir()
    cache = JsonCache(work / "book_cache")
    second = dict(book, date="2025-02-25T00:00:00-08:00", read_at="2025-02-25T00:00:00-08:00")
    renamed = dict(second, title="Hyperion")
    cache.set("goodreads_reviews_page_1_200", [book, second, renamed], expire=604800)
    cache.set(f"goodreads_book_{book['id']}", book, expire=604800)
    names = [slug, slug.replace("2006-11-05", "2025-02-25")]
    for name in names:
        bundle = tmp_path / "content/books" / name
        bundle.mkdir(parents=True)
        cover = f"{book['kindle_asin']}.jpg"
        shutil.copyfile(TOOLS.parent / "content/books" / slug / cover, bundle / cover)
    subprocess.run(
        [sys.executable, str(TOOLS / "grab_read_books_historical.py"), "--pages", "1", "--delay", "0"],
        cwd=work, env={"PYTHON_DOTENV_DISABLED": "1"}, capture_output=True, text=True, check=True,
    )
    paths = sorted((tmp_path / "content/books").glob("*/index.md"))
    assert [path.parent.name for path in paths] == names
    for path, sibling in zip(paths, reversed(names), strict=True):
        assert frontmatter.load(path)["related_reads"] == [sibling]
