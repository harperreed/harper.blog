# ABOUTME: Tests for re-read detection and goodreads_work_id surfacing in the book ingestion script.
# ABOUTME: Covers metadata creation and re-read scanning logic.

from datetime import date
from pathlib import Path

import frontmatter as fm
import pytest
import yaml

import grab_read_books
from grab_read_books import create_post_metadata


def test_create_post_metadata_includes_goodreads_work_id():
    """create_post_metadata includes goodreads_work_id from book_data."""
    book_data = {
        "title": "Old Man's War",
        "work": {"id": "50700"},
    }
    book = {
        "title_without_series": "Old Man's War",
        "read_at": "2025-02-25T00:00:00-08:00",
        "num_pages": "318",
        "review_rating": "5",
        "average_rating": "4.23",
        "link": "https://www.goodreads.com/book/show/51964",
        "started_at": "",
    }
    summary = {"Tagline": "A tagline", "Summary": "A summary", "Description": "Desc"}
    asin = "B000SEIK2S"
    author = "John Scalzi"

    metadata = create_post_metadata(book_data, book, summary, asin, author)

    assert metadata["goodreads_work_id"] == "50700"


def test_create_post_metadata_handles_missing_work_id():
    """create_post_metadata sets goodreads_work_id to empty string when work field is missing."""
    book_data = {"title": "No Work ID Book"}
    book = {
        "title_without_series": "No Work ID Book",
        "read_at": "2025-01-01T00:00:00-08:00",
        "num_pages": "200",
        "review_rating": "3",
        "average_rating": "3.5",
        "link": "https://goodreads.com/book/show/1",
        "started_at": "",
    }
    summary = {"Tagline": "Tag", "Summary": "Sum", "Description": "Desc"}

    metadata = create_post_metadata(book_data, book, summary, "ASIN123", "Author")

    assert metadata["goodreads_work_id"] == ""


def test_create_post_metadata_ignores_community_reread_shelf():
    book_data = {
        "title": "Old Man's War",
        "work": {"id": "50700"},
        "popular_shelves": {
            "shelf": [
                {"@name": "to-read", "@count": "279892"},
                {"@name": "re-read", "@count": "51"},
            ]
        },
    }
    book = {
        "title_without_series": "Old Man's War",
        "read_at": "2025-02-25T00:00:00-08:00",
        "num_pages": "318",
        "review_rating": "5",
        "average_rating": "4.23",
        "link": "https://www.goodreads.com/book/show/51964",
        "started_at": "",
    }
    summary = {"Tagline": "A tagline", "Summary": "A summary", "Description": "Desc"}
    asin = "B000SEIK2S"
    author = "John Scalzi"

    metadata = create_post_metadata(book_data, book, summary, asin, author)

    assert "is_reread" not in metadata


def test_create_post_metadata_omits_reread_without_shelf():
    book_data = {
        "title": "Old Man's War",
        "work": {"id": "50700"},
        "popular_shelves": {
            "shelf": [
                {"@name": "to-read", "@count": "279892"},
                {"@name": "currently-reading", "@count": "1200"},
            ]
        },
    }
    book = {
        "title_without_series": "Old Man's War",
        "read_at": "2025-02-25T00:00:00-08:00",
        "num_pages": "318",
        "review_rating": "5",
        "average_rating": "4.23",
        "link": "https://www.goodreads.com/book/show/51964",
        "started_at": "",
    }
    summary = {"Tagline": "A tagline", "Summary": "A summary", "Description": "Desc"}
    asin = "B000SEIK2S"
    author = "John Scalzi"

    metadata = create_post_metadata(book_data, book, summary, asin, author)

    assert "is_reread" not in metadata


def test_create_post_metadata_falls_back_to_date_added():
    """create_post_metadata uses date_added when read_at and started_at are both empty."""
    book_data = {"title": "Some Book", "work": {"id": "12345"}}
    book = {
        "title_without_series": "Some Book",
        "read_at": "",
        "started_at": "",
        "date_added": "2023-06-15T00:00:00-07:00",
        "num_pages": "250",
        "review_rating": "4",
        "average_rating": "3.9",
        "link": "https://www.goodreads.com/book/show/12345",
    }
    summary = {"Tagline": "A tagline", "Summary": "A summary", "Description": "Desc"}

    metadata = create_post_metadata(book_data, book, summary, "ASIN456", "Some Author")

    assert metadata["date"] == "2023-06-15T00:00:00-07:00"


def test_openai_client_has_timeout():
    import inspect

    import grab_read_books
    assert "OpenAI(timeout=" in inspect.getsource(grab_read_books.get_book_summary)


def use_shelf(monkeypatch, books):
    from microblog_books import Book, Microblog, day, edition
    monkeypatch.setenv("MICROBLOG_TOKEN", "test")
    monkeypatch.setenv("GOODREADS_KEY", "test")
    shelf = [
        Book(edition(b), b["title"], b["authors"]["author"]["name"], day(b["read_at"]), i)
        for i, b in enumerate(books, 1) if b["read_at"]
    ]
    monkeypatch.setattr(Microblog, "finished", lambda client: shelf)


def test_import_distinct_finishes_across_editions(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[2]
    slug = "2006-11-05-hyperion-hyperion-cantos-1"
    original = yaml.safe_load((root / "data/books" / f"{slug}.yaml").read_text())
    work = tmp_path / "tools"
    work.mkdir()
    monkeypatch.chdir(work)
    # Synthetic second finish. The original date and metadata come from the archive.
    second_date = "2025-02-25T23:30:00-08:00"
    second = dict(original, date=second_date, read_at=second_date, id="9000", title="Hyperion")
    renamed = dict(second, title="Hyperion, another edition", id="9001")
    no_finish = dict(second, title="Hyperion, undated", read_at="", date=original["date"])
    books = [original, second, renamed, no_finish]
    use_shelf(monkeypatch, books)
    monkeypatch.setattr(grab_read_books, "get_goodreads_books", lambda limit: books)
    monkeypatch.setattr(grab_read_books, "get_goodreads_book", lambda book_id: {})
    monkeypatch.setattr(grab_read_books, "get_book_summary", lambda data: {"Tagline": "", "Summary": ""})
    monkeypatch.setattr(grab_read_books, "downloadAmazonImage", lambda *args: None)

    assert grab_read_books.main(new_since=date(2006, 1, 1)) == 0
    other = "2025-02-25-hyperion"
    content = tmp_path / "content/books"
    assert sorted(p.name for p in content.iterdir()) == [slug, other]
    assert sorted(p.stem for p in (tmp_path / "data/books").iterdir()) == [slug, other]
    first_path = content / slug / "index.md"
    assert fm.load(first_path)["related_reads"] == [other]
    assert fm.load(content / other / "index.md")["related_reads"] == [slug]
    # A retry must repair a missing reciprocal link without creating another post.
    first = fm.load(first_path)
    del first.metadata["related_reads"]
    first_path.write_text(fm.dumps(first))
    assert grab_read_books.main(new_since=date(2006, 1, 1)) == 0
    assert fm.load(first_path)["related_reads"] == [other]


@pytest.mark.parametrize("title", ["Old Man's War", "Old Man's War (another edition)"])
def test_import_confirms_an_existing_date_added(tmp_path, monkeypatch, title):
    root = Path(__file__).resolve().parents[2]
    work = tmp_path / "tools"
    work.mkdir()
    monkeypatch.chdir(work)
    content = tmp_path / "content/books"
    data = tmp_path / "data/books"
    data.mkdir(parents=True)
    # The legacy page date came from date_added. Only the test supplies a finish.
    for when in ("2006-11-26", "2008-01-13"):
        slug = f"{when}-old-man-s-war"
        source = f"{slug}-old-man-s-war-1"
        (content / slug).mkdir(parents=True)
        post = fm.load(root / "content/books" / source / "index.md")
        post.metadata.pop("related_reads", None)
        (content / slug / "index.md").write_text(fm.dumps(post))
        cached = yaml.safe_load((root / "data/books" / f"{source}.yaml").read_text())
        (data / f"{slug}.yaml").write_text(yaml.safe_dump(cached))
    finish = "2008-01-13T00:00:00-08:00"
    review = dict(cached, title=title, date=finish, read_at=finish)
    use_shelf(monkeypatch, [review])
    monkeypatch.setattr(grab_read_books, "get_goodreads_books", lambda limit: [review])
    monkeypatch.setattr(grab_read_books, "downloadAmazonImage", lambda *args: None)
    assert grab_read_books.main(new_since=date(2006, 1, 1)) == 0
    assert yaml.safe_load((data / f"{slug}.yaml").read_text())["read_at"] == "2008-01-13T00:00:00-06:00"
    assert fm.load(content / slug / "index.md")["related_reads"] == ["2006-11-26-old-man-s-war"]
    assert len(list(content.iterdir())) == 2


@pytest.mark.parametrize("bad_data", [None, "", "{}", "read_at: invalid"])
def test_bad_review_data_never_clears_links(tmp_path, bad_data):
    from book_reads import BookReads

    for slug, other in (("a", "b"), ("b", "a")):
        post = fm.Post("Preserve.", date="2020-01-01", goodreads_work_id="1", related_reads=[other])
        (tmp_path / slug).mkdir()
        (tmp_path / slug / "index.md").write_text(fm.dumps(post))
    (tmp_path / "a.yaml").write_text("read_at: '2020-01-01'")
    if bad_data is not None:
        (tmp_path / "b.yaml").write_text(bad_data)
    with pytest.raises((ValueError, FileNotFoundError), match="b.yaml"):
        BookReads(tmp_path, tmp_path).link()
    assert fm.load(tmp_path / "a/index.md")["related_reads"] == ["b"]
    assert fm.load(tmp_path / "b/index.md")["related_reads"] == ["a"]


@pytest.mark.parametrize(("seconds", "limit"), [(2, 15), (20, 200)])
def test_goodreads_list_waits_for_a_slow_full_page(monkeypatch, seconds, limit):
    """Goodreads needs about 10 seconds to build a 200-review page."""

    def slow_get(*, timeout, **kwargs):
        if timeout < seconds:
            raise grab_read_books.requests.exceptions.ReadTimeout
        response = grab_read_books.requests.Response()
        response.status_code = 200
        response._content = (
            b"<GoodreadsResponse><reviews><review>"
            b"<book><id type='integer'>77566</id><title>Hyperion</title></book>"
            b"<rating>5</rating><owned>0</owned><url>https://www.goodreads.com/review/show/1</url>"
            b"<started_at/><read_at>Sun Nov 05 00:00:00 -0800 2006</read_at>"
            b"</review></reviews></GoodreadsResponse>"
        )
        return response

    monkeypatch.setenv("GOODREADS_KEY", "test")
    monkeypatch.setattr(grab_read_books.requests, "get", slow_get)
    (book,) = grab_read_books.get_goodreads_books(limit=limit)
    assert book["id"] == "77566"
