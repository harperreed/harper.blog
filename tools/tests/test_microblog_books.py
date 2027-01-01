# ABOUTME: Check the Finished Reading shelf contract and one-way Goodreads imports.
# ABOUTME: Exercise real book bundles, personal dates and external-write recovery.
from datetime import date
from pathlib import Path

import frontmatter
import pytest
import yaml

from microblog_books import Book, isbn13, shelf_books, plan, publish

ROOT = Path(__file__).resolve().parents[2]
HYPERION = "2006-11-05-hyperion-hyperion-cantos-1"


def review():
    return yaml.safe_load((ROOT / "data/books" / f"{HYPERION}.yaml").read_text())


def entry():
    return {
        "id": 79,
        "title": "Hyperion",
        "authors": [{"name": "Dan Simmons"}],
        "date_published": "2006-11-05T12:00:00+00:00",
        "_microblog": {"isbn": "9780553283686"},
    }


def test_match_goodreads_and_microblog_by_edition():
    assert isbn13("0-553-28368-5") == "9780553283686"
    assert isbn13("9780553283686") == "9780553283686"
    assert not isbn13("9780553283687")
    assert not isbn13("B004G60EHS")
    assert not isbn13({"@nil": "true"})


def test_shelf_preserves_personal_days_and_separate_finishes():
    later = dict(entry(), id=80, date_published="2026-10-02T01:00:00+00:00")
    books = shelf_books({"items": [entry(), later]}, 2)
    assert [b.finished for b in books] == [date(2006, 11, 5), date(2026, 10, 1)]
    assert shelf_books({"items": []}, 0) == []
    for payload in (
        {"items": []},
        {"items": [{}]},
        {"items": [dict(entry(), date_published="")]},
        {},
    ):
        with pytest.raises(ValueError):
            shelf_books(payload, 1)


def test_microblog_owns_conflicting_dates_and_missing_books_only():
    remote = shelf_books({"items": [entry()]}, 1)
    same = review()
    other = dict(same, read_at="2026-04-20")
    assert plan([same, other], remote, set()).add == []
    assert plan([same], [], set()).add[0].finished == date(2006, 11, 5)
    assert not plan([same], [], {"9780553283686"}).add
    for invalid in [dict(same, read_at=""), dict(same, isbn="", isbn13="")]:
        assert not plan([invalid], [], set()).add


def test_publish_only_shelf_entries_and_reuse_old_urls(tmp_path):
    import shutil

    source = ROOT / "content/books" / HYPERION
    archived = tmp_path / "content/books" / HYPERION
    shutil.copytree(source, archived)
    data = tmp_path / "data/books"
    data.mkdir(parents=True)
    shutil.copyfile(ROOT / "data/books" / f"{HYPERION}.yaml", data / f"{HYPERION}.yaml")
    old = archived / "index.md"
    original = frontmatter.load(old)
    books = shelf_books({"items": [entry()]}, 1)
    assert publish(tmp_path, books) == 0
    newer = Book("9780553283686", "Hyperion", "Dan Simmons", date(2026, 10, 1), 80)
    assert publish(tmp_path, [newer], new_since=date(2006, 1, 1)) == 1
    assert publish(tmp_path, [newer], new_since=date(2006, 1, 1)) == 0
    assert frontmatter.load(old).content == original.content
    sibling = frontmatter.load(old)["related_reads"][0]
    new = frontmatter.load(archived.parent / sibling / "index.md")
    assert new["related_reads"] == [HYPERION]
    assert str(new["date"]).startswith("2026-10-01")
    assert new["isbn"] == "9780553283686"


def test_new_shelf_only_book_gets_reread_links_and_no_collision(tmp_path):
    from dataclasses import replace

    book = shelf_books({"items": [entry()]}, 1)[0]
    same_day = replace(book, title="Hyperion (another title)", book_id=83)
    other = replace(book, isbn="9780553288209", book_id=81)
    later = replace(book, finished=date(2015, 1, 19), book_id=82)
    assert (
        publish(tmp_path, [book, same_day, other, later], new_since=date(2006, 1, 1))
        == 3
    )
    assert publish(tmp_path, [same_day, other, later], new_since=date(2006, 1, 1)) == 0
    posts = [
        frontmatter.load(p) for p in (tmp_path / "content/books").glob("*/index.md")
    ]
    assert len(posts) == 3
    for post in posts:
        if post["isbn"] == book.isbn:
            assert len(post["related_reads"]) == 1
            assert post["asin"] == "0553283685"
            assert "goodreads_work_id" not in post
        else:
            assert "related_reads" not in post


def test_validate_both_isbn_formats():
    assert isbn13("0-8044-2957-X") == "9780804429573"
    assert not isbn13("0-8044-2957-1")
    assert isbn13({"#text": "0553283685"}) == "9780553283686"


def test_api_only_reads_the_finished_shelf_and_counts_every_item(monkeypatch):
    from microblog_books import Microblog

    calls = []

    def send(session, request, **kwargs):
        import json
        import requests

        assert request.method == "GET"
        assert request.headers["Authorization"] == "Bearer test"
        assert kwargs["allow_redirects"] is False
        assert kwargs["timeout"] > 0
        calls.append(request.url)
        response = requests.Response()
        response.status_code = 200
        payload = (
            {"items": [entry()]}
            if request.url.endswith("/22")
            else {
                "items": [
                    {"id": 21, "_microblog": {"type": "reading", "books_count": 5}},
                    {"id": 22, "_microblog": {"type": "finished", "books_count": 1}},
                ]
            }
        )
        response._content = json.dumps(payload).encode()
        return response

    monkeypatch.setattr("requests.Session.send", send)
    client = Microblog("test")
    assert client.finished()[0].isbn == "9780553283686"
    assert calls == [
        "https://micro.blog/books/bookshelves",
        "https://micro.blog/books/bookshelves/22",
    ]


def test_rejected_shelf_never_exposes_token_or_response(monkeypatch):
    import requests
    from microblog_books import Microblog

    def send(*args, **kwargs):
        response = requests.Response()
        response.status_code = 401
        response._content = b"private library"
        return response

    monkeypatch.setattr("requests.Session.send", send)
    with pytest.raises(RuntimeError, match="401") as error:
        Microblog("secret-token").finished()
    assert "secret-token" not in str(error.value)
    assert "private" not in str(error.value)


def test_apply_checks_both_receipts_and_never_replays_an_unknown_write(
    tmp_path, monkeypatch
):
    from dataclasses import replace
    from microblog_books import Microblog, sync_one

    calls = []
    remote = []
    ledger = tmp_path / "state.json"
    client = Microblog("test")
    book = plan([review()], [], set()).add[0]

    def request(method, path, data=None):
        if method == "GET":
            if path == "/books/bookshelves":
                return {
                    "items": [
                        {
                            "id": 22,
                            "_microblog": {
                                "type": "finished",
                                "books_count": len(remote),
                            },
                        }
                    ]
                }
            assert path == "/books/bookshelves/22"
            return {"items": remote.copy()}
        assert method == "POST"
        assert ledger.is_file()
        calls.append((path, data))
        if path.endswith("/assign"):
            raise RuntimeError("lost receipt")
        remote[0]["date_published"] = data["date_finished"] + "T12:00:00Z"
        return {}

    monkeypatch.setattr(client, "request", request)
    with pytest.raises(RuntimeError, match="lost receipt"):
        sync_one(client, book, ledger)
    with pytest.raises(RuntimeError, match="unknown"):
        sync_one(client, book, ledger)
    assert len(calls) == 1
    remote.append(dict(entry(), date_published="2026-12-01T12:00:00+00:00"))
    # A later run must not overwrite a possibly manual date after an unknown outcome.
    with pytest.raises(RuntimeError, match="unknown"):
        sync_one(client, book, ledger)
    assert len(calls) == 1
    remote[:] = [entry()]
    sync_one(client, book, ledger)
    assert len(calls) == 1
    sync_one(client, replace(book, finished=date(2026, 12, 1)), ledger)
    assert len(calls) == 1


def test_new_assignment_is_backdated_and_verified(tmp_path, monkeypatch):
    from microblog_books import Microblog, sync_one

    calls = []
    remote = []
    client = Microblog("test")
    book = plan([review()], [], set()).add[0]

    def request(method, path, data=None):
        if method == "GET":
            if path == "/books/bookshelves":
                return {
                    "items": [
                        {
                            "id": 22,
                            "_microblog": {
                                "type": "finished",
                                "books_count": len(remote),
                            },
                        }
                    ]
                }
            assert path == "/books/bookshelves/22"
            return {"items": remote.copy()}
        assert method == "POST"
        calls.append((path, data))
        if path.endswith("/assign"):
            from datetime import datetime
            from microblog_books import ZONE

            remote.append(dict(entry(), date_published=datetime.now(ZONE).isoformat()))
        else:
            remote[0]["date_published"] = data["date_finished"] + "T12:00:00Z"
        return {}

    monkeypatch.setattr(client, "request", request)
    ledger = tmp_path / "state.json"
    sync_one(client, book, ledger)
    assert calls[0][0] == "/books/bookshelves/22/assign"
    assert calls[0][1]["isbn"] == book.isbn
    assert calls[1] == (
        "/books/bookshelves/22/save/79",
        {"date_finished": "2006-11-05"},
    )
    assert client.finished() == shelf_books({"items": [entry()]}, 1)
    remote.clear()
    sync_one(client, book, ledger)
    assert len(calls) == 2


def test_blog_import_uses_only_finished_shelf_even_when_goodreads_fails(
    tmp_path, monkeypatch
):
    import grab_read_books

    tools = tmp_path / "tools"
    tools.mkdir()
    monkeypatch.chdir(tools)
    monkeypatch.setenv("MICROBLOG_TOKEN", "test")
    shelf = shelf_books({"items": [entry()]}, 1)
    monkeypatch.setattr("microblog_books.Microblog.finished", lambda client: shelf)

    attempts = []
    monkeypatch.setenv("GOODREADS_KEY", "test")

    def inaccessible(*args, **kwargs):
        attempts.append(kwargs["limit"])
        raise RuntimeError("Goodreads offline")

    monkeypatch.setattr(grab_read_books, "get_goodreads_books", inaccessible)
    monkeypatch.setattr(grab_read_books, "downloadAmazonImage", lambda *args: None)
    assert grab_read_books.main(new_since=date(2006, 1, 1)) == 0
    assert attempts == [15]
    (path,) = (tmp_path / "content/books").glob("*/index.md")
    post = frontmatter.load(path)
    assert post["microblog_id"] == 79
    assert post["title"] == "Hyperion"


def test_no_goodreads_bypass_on_empty_shelf(tmp_path, monkeypatch):
    import grab_read_books

    tools = tmp_path / "tools"
    tools.mkdir()
    monkeypatch.chdir(tools)
    monkeypatch.setenv("MICROBLOG_TOKEN", "test")
    monkeypatch.setattr("microblog_books.Microblog.finished", lambda client: [])
    monkeypatch.setattr(
        grab_read_books, "get_goodreads_books", lambda **kwargs: [review()]
    )
    monkeypatch.setattr(grab_read_books, "get_goodreads_book", lambda *args: {})
    monkeypatch.setattr(
        grab_read_books, "get_book_summary", lambda data: {"Tagline": "", "Summary": ""}
    )
    monkeypatch.setattr(grab_read_books, "downloadAmazonImage", lambda *args: None)
    assert grab_read_books.main() == 0
    assert not list((tmp_path / "content/books").glob("*/index.md"))


def test_archive_review_accounts_for_every_bundle():
    from sync_goodreads import backfill

    rows = backfill(ROOT)
    assert len(rows) == len(list((ROOT / "content/books").glob("*/index.md")))
    by_slug = {row["slug"]: row for row in rows}
    assert by_slug[HYPERION]["status"] == "candidate"
    assert by_slug[HYPERION]["finished"] == "2006-11-05"
    assert by_slug[HYPERION]["isbn"] == "9780553283686"
    assert by_slug["2008-01-13-old-man-s-war-old-man-s-war-1"]["status"] == "no_finish"
    assert (
        by_slug["2026-06-29-the-devotion-of-suspect-x-detective-galileo-1"]["status"]
        == "unlisted"
    )
    assert (
        by_slug["2015-01-19-the-rise-of-endymion-hyperion-cantos-4"]["status"]
        == "no_isbn"
    )
    assert (
        by_slug["2025-02-23-dungeon-crawler-carl-dungeon-crawler-carl-1"]["status"]
        == "date_conflict"
    )


def test_daily_ingest_skips_history_and_completed_receipts(tmp_path):
    import json
    from microblog_books import event_key
    from sync_goodreads import next_book

    first = review()
    second = dict(
        first,
        isbn13="9780553288209",
        title="The Fall of Hyperion",
        read_at="2026-11-12",
    )
    ledger = tmp_path / "ledger.json"
    cutoff = date(2026, 1, 1)
    request = next_book([first, second], [], set(), ledger, cutoff)
    assert request.title == second["title"]
    assert not next_book([first], [], set(), ledger, cutoff)
    ledger.write_text(json.dumps({"completed": [event_key(request)]}))
    assert not next_book([first, second], [], set(), ledger, cutoff)
    ledger.write_text(json.dumps({"pending": event_key(request), "completed": []}))
    assert next_book([first, second], [request], set(), ledger, cutoff) == request
    with pytest.raises(RuntimeError, match="pending"):
        next_book([first], [], set(), ledger, cutoff)


def test_same_microblog_id_corrects_a_date_without_a_false_reread(tmp_path):
    from dataclasses import replace

    book = shelf_books({"items": [entry()]}, 1)[0]
    assert publish(tmp_path, [book], new_since=date(2006, 1, 1)) == 1
    (old,) = (tmp_path / "content/books").glob("*/index.md")
    corrected = replace(book, finished=date(2006, 11, 6))
    assert publish(tmp_path, [corrected]) == 0
    assert list((tmp_path / "content/books").glob("*/index.md")) == [old]
    assert frontmatter.load(old)["date"].startswith("2006-11-06")
    assert "related_reads" not in frontmatter.load(old)
    assert publish(tmp_path, [corrected]) == 0


def test_one_id_cannot_describe_two_editions(tmp_path):
    from dataclasses import replace

    book = shelf_books({"items": [entry()]}, 1)[0]
    assert publish(tmp_path, [book], new_since=date(2006, 1, 1)) == 1
    with pytest.raises(ValueError, match="ISBN"):
        publish(tmp_path, [replace(book, isbn="9780553288209")])
    assert len(list((tmp_path / "content/books").glob("*/index.md"))) == 1


def test_custom_shelf_is_protected(monkeypatch):
    from microblog_books import Microblog

    client = Microblog("test")

    def request(method, path):
        assert method == "GET"
        if path.endswith("bookshelves"):
            return {
                "items": [
                    {"id": 1, "_microblog": {"type": "finished", "books_count": 0}},
                    {"id": 2, "_microblog": {"type": None, "books_count": 1}},
                ]
            }
        return {"items": [entry()] if path.endswith("/2") else []}

    monkeypatch.setattr(client, "request", request)
    assert client.inventory() == (1, [], {"9780553283686"})


def test_existing_older_date_after_assignment_is_never_overwritten(
    tmp_path, monkeypatch
):
    from dataclasses import replace
    from microblog_books import Microblog, sync_one

    client = Microblog("test")
    old = shelf_books({"items": [entry()]}, 1)[0]
    monkeypatch.setattr(client, "inventory", lambda: (22, [], set()))
    monkeypatch.setattr(client, "finished", lambda: [old])
    calls = []
    monkeypatch.setattr(
        client, "request", lambda method, path, data: calls.append(path)
    )
    with pytest.raises(RuntimeError, match="existing date"):
        sync_one(
            client, replace(old, finished=date(2026, 1, 12)), tmp_path / "ledger.json"
        )
    assert calls == ["/books/bookshelves/22/assign"]


def unbound_archive(path):
    # Production assigns IDs on first import. Recreate the pre-import fixture.
    post = frontmatter.load(path)
    post.metadata.pop("microblog_id", None)
    post.metadata.pop("isbn", None)
    path.write_text(frontmatter.dumps(post))


def test_existing_url_tracks_corrections_after_initial_shelf_match(tmp_path):
    import shutil
    from dataclasses import replace

    archived = tmp_path / "content/books" / HYPERION
    shutil.copytree(ROOT / "content/books" / HYPERION, archived)
    unbound_archive(archived / "index.md")
    data = tmp_path / "data/books"
    data.mkdir(parents=True)
    shutil.copyfile(ROOT / "data/books" / f"{HYPERION}.yaml", data / f"{HYPERION}.yaml")
    book = shelf_books({"items": [entry()]}, 1)[0]
    assert publish(tmp_path, [book]) == 0
    assert publish(tmp_path, [replace(book, finished=date(2006, 11, 6))]) == 0
    assert frontmatter.load(archived / "index.md")["date"].startswith("2006-11-06")
    assert len(list(archived.parent.iterdir())) == 1


def test_checkpoint_failure_stops_before_writing(tmp_path, monkeypatch):
    from microblog_books import Microblog, sync_one

    client = Microblog("test")
    monkeypatch.setattr(client, "inventory", lambda: (22, [], set()))
    monkeypatch.setattr(
        client, "request", lambda *args: pytest.fail("unexpected write")
    )

    def unavailable():
        raise RuntimeError("checkpoint failed")

    book = plan([review()], [], set()).add[0]
    with pytest.raises(RuntimeError, match="checkpoint failed"):
        sync_one(client, book, tmp_path / "state.json", unavailable)


def test_writes_blocked_outside_main(monkeypatch):
    import sync_goodreads

    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_REPOSITORY", "harperreed/harper.blog")
    monkeypatch.setenv("GITHUB_REF", "refs/heads/preview")
    with pytest.raises(SystemExit) as error:
        sync_goodreads.main(["sync-one", "--since", "2026-01-01"])
    assert error.value.code == 2


def test_publisher_waits_for_verified_date(tmp_path, monkeypatch):
    import grab_read_books

    work = tmp_path / "tools"
    work.mkdir()
    monkeypatch.chdir(work)
    (work / "book_sync.json").write_text('{"pending": "unknown", "completed": []}')
    monkeypatch.setenv("MICROBLOG_TOKEN", "test")
    monkeypatch.setattr(
        "microblog_books.Microblog.finished",
        lambda client: pytest.fail("premature read"),
    )
    assert grab_read_books.main() == 1
    assert not (tmp_path / "content/books").exists()


def test_midnight_finish_preserves_the_goodreads_calendar_date():
    midnight = dict(entry(), date_published="2006-11-05T00:00:00Z")
    (book,) = shelf_books({"items": [midnight]}, 1)
    assert book.finished == date(2006, 11, 5)
    assert plan([review()], [book], set()).matched == 1


def test_both_dates_for_one_isbn_count_as_matches():
    from dataclasses import replace

    (first,) = shelf_books({"items": [entry()]}, 1)
    later = replace(first, book_id=80, finished=date(2026, 1, 10))
    assert plan([review()], [first, later], set()).matched == 1
    assert plan([review()], [later, first], set()).matched == 1


def test_hold_unidentified_shelf_books_without_blocking_others(
    tmp_path, monkeypatch, caplog
):
    from microblog_books import Microblog, sync_one

    client = Microblog("test")
    valid = dict(
        entry(), title="The Fall of Hyperion", _microblog={"isbn": "9780553288209"}
    )
    missing = dict(entry(), id=80, _microblog={"isbn": ""})
    invalid = dict(
        entry(), id=81, title="Private book", _microblog={"isbn": "B004G60EHS"}
    )
    rows = [valid, missing, invalid]

    def request(method, path, data=None):
        assert method == "GET"
        if path.endswith("bookshelves"):
            return {
                "items": [
                    {"id": 22, "_microblog": {"type": "finished", "books_count": 3}}
                ]
            }
        return {"items": rows}

    monkeypatch.setattr(client, "request", request)
    assert client.finished() == shelf_books({"items": [valid]}, 1)
    assert "2" in caplog.text and "Private book" not in caplog.text
    _, finished, occupied = client.inventory()
    result = plan([review()], finished, occupied)
    assert not result.add
    (incoming,) = plan([review()], [], set()).add
    sync_one(client, incoming, tmp_path / "state.json")
    assert not (tmp_path / "state.json").exists()


@pytest.mark.parametrize(
    "held",
    [
        dict(entry(), id=80, date_published="", _microblog={"isbn": ""}),
        dict(
            entry(), id=80, title="Different title", _microblog={"isbn": "B004G60EHS"}
        ),
    ],
)
def test_ambiguous_assignment_is_held_by_title_or_kindle_id(
    tmp_path, monkeypatch, held
):
    from microblog_books import Microblog, sync_one

    client = Microblog("test")
    shelf = {"id": 22, "_microblog": {"type": "finished", "books_count": 2}}
    valid = dict(
        entry(), title="The Fall of Hyperion", _microblog={"isbn": "9780553288209"}
    )
    monkeypatch.setattr(client, "shelves", lambda: (shelf, [shelf]))
    monkeypatch.setattr(client, "contents", lambda _: {"items": [valid, held]})
    monkeypatch.setattr(client, "request", lambda *a: pytest.fail("unexpected write"))
    _, finished, occupied = client.inventory()
    assert len(finished) == 1
    assert not plan([review()], finished, occupied).add
    sync_one(client, plan([review()], [], set()).add[0], tmp_path / "ledger.json")


def test_first_import_links_verified_history_and_holds_unmatched_dates(
    tmp_path, monkeypatch
):
    import shutil
    from dataclasses import replace
    import grab_read_books

    work = tmp_path / "tools"
    work.mkdir()
    monkeypatch.chdir(work)
    monkeypatch.setenv("MICROBLOG_TOKEN", "test")
    monkeypatch.delenv("GOODREADS_KEY", raising=False)
    monkeypatch.setattr(grab_read_books, "downloadAmazonImage", lambda *args: None)
    for name in (f"content/books/{HYPERION}/index.md", f"data/books/{HYPERION}.yaml"):
        (tmp_path / name).parent.mkdir(parents=True)
        shutil.copyfile(ROOT / name, tmp_path / name)
    unbound_archive(tmp_path / "content/books" / HYPERION / "index.md")
    original = shelf_books({"items": [entry()]}, 1)[0]
    unmatched = replace(
        original,
        title="The Rise of Endymion",
        isbn="9780553572988",
        book_id=81,
        finished=date(2015, 1, 19),
    )
    fresh = replace(original, book_id=82, finished=date(2026, 12, 31))
    items = [original, unmatched, fresh]
    monkeypatch.setattr("microblog_books.Microblog.finished", lambda self: items)
    assert grab_read_books.main() == 0
    content = tmp_path / "content/books"
    assert {p.parent.name for p in content.glob("*/index.md")} == {
        HYPERION,
        "2026-12-31-hyperion",
    }
    assert frontmatter.load(content / HYPERION / "index.md")["microblog_id"] == 79
    assert (
        frontmatter.load(content / "2026-12-31-hyperion/index.md")["microblog_id"] == 82
    )


def test_publisher_default_holds_unmatched_history(tmp_path):
    book = shelf_books({"items": [entry()]}, 1)[0]
    assert publish(tmp_path, [book]) == 0
    assert not list((tmp_path / "content/books").glob("*/index.md"))


def test_earlier_goodreads_row_does_not_hide_an_eligible_finish(tmp_path):
    from sync_goodreads import next_book

    old = review()
    new = dict(old, read_at="2026-12-31")
    cutoff = date(2026, 12, 31)
    for rows in ([old, new], [new, old]):
        found = next_book(rows, [], set(), tmp_path / "ledger.json", cutoff)
        assert found and found.finished == cutoff


def test_reused_shelf_id_cannot_be_backdated(tmp_path):
    from datetime import date
    from dataclasses import replace
    from microblog_books import Book, sync_one

    original = Book("9780553283686", "Hyperion", "Dan Simmons", date(2006, 11, 5), 79)
    reread = replace(
        original, isbn="9780307781888", finished=date(2026, 12, 24), book_id=None
    )
    calls = []

    class Duplicate:
        def inventory(self):
            return 1, [original], set()

        def finished(self):
            return [original, replace(reread, book_id=79)]

        def request(self, method, path, data):
            calls.append(path)

    with pytest.raises(RuntimeError, match="existing ID"):
        sync_one(Duplicate(), reread, tmp_path / "ledger.json")
    assert calls == ["/books/bookshelves/1/assign"]


def test_verified_alternate_binds_a_kindle_read_without_changing_its_source(tmp_path):
    slug = "2026-11-12-d-heavy-water-bomb-light-2"
    path = tmp_path / "content/books" / slug / "index.md"
    path.parent.mkdir(parents=True)
    post = frontmatter.load(ROOT / path.relative_to(tmp_path))
    post.metadata.pop("microblog_id", None)
    post.metadata.pop("isbn", None)
    path.write_text(frontmatter.dumps(post))
    source = tmp_path / "data/books" / f"{slug}.yaml"
    source.parent.mkdir(parents=True)
    data = yaml.safe_load((ROOT / source.relative_to(tmp_path)).read_bytes())
    data["microblog_isbn"] = "9780062839756"
    source.write_text(yaml.safe_dump(data))
    original = source.read_bytes()
    entry = Book("9780062839756", "D", "Neal Stephenson", date(2026, 11, 12), 83)
    assert publish(tmp_path, [entry]) == 0
    assert frontmatter.load(path)["microblog_id"] == 83
    assert publish(tmp_path, [entry]) == 0
    assert source.read_bytes() == original


def test_renamed_finish_can_restore_missing_archive(tmp_path):
    from book_reads import BookReads

    path = tmp_path / "content/books/original/index.md"
    path.parent.mkdir(parents=True)
    path.write_text(
        frontmatter.dumps(
            frontmatter.Post("Keep", date="2026-12-31", goodreads_work_id="123")
        )
    )
    reads = BookReads(path.parents[1], tmp_path / "data/books")
    assert (
        reads.reconcile({"work": {"id": "123"}, "read_at": "2026-12-31"}, "renamed")
        == "original"
    )


def test_work_metadata_joins_earlier_isbn_only_reads(tmp_path):
    from dataclasses import replace

    first = Book("9780553283686", "Hyperion", "Dan Simmons", date(2026, 12, 31), 1)
    assert publish(tmp_path, [first]) == 1
    renamed = replace(first, book_id=2, title="Renamed Hyperion")
    later = replace(renamed, book_id=3, finished=date(2027, 1, 10))
    reviews = {first.isbn: {"work": {"id": "1383900"}}}
    assert publish(tmp_path, [renamed, later], reviews=reviews) == 1
    assert publish(tmp_path, [first, later]) == 0
    pages = sorted((tmp_path / "content/books").glob("*/index.md"))
    assert len(pages) == 2
    for path, other in (pages, pages[::-1]):
        assert frontmatter.load(path)["related_reads"] == [other.parent.name]


def test_interrupted_enrichment_reuses_the_matching_archive(tmp_path):
    book = Book("9780553283686", "Hyperion", "Dan Simmons", date(2026, 12, 31), 1)
    sidecar = tmp_path / "data/books/2026-12-31-hyperion.yaml"
    sidecar.parent.mkdir(parents=True)
    data = dict(
        isbn13=book.isbn,
        read_at="2026-12-31T00:00:00-06:00",
        microblog_id=1,
        title=book.title,
        author=book.author,
        work={"id": "1383900"},
        review_rating=5,
    )
    for changed in (
        {"microblog_id": 2},
        {"read_at": "2026-12-30"},
        {"isbn13": "9780553288209"},
    ):
        sidecar.write_text(yaml.safe_dump(dict(data, **changed)))
        with pytest.raises(ValueError, match="unrelated"):
            publish(tmp_path, [book])
    sidecar.write_text(yaml.safe_dump(data))
    assert publish(tmp_path, [book]) == 1
    assert yaml.safe_load(sidecar.read_bytes()) == data
    post = frontmatter.load(tmp_path / "content/books/2026-12-31-hyperion/index.md")
    assert post["goodreads_work_id"] == "1383900"


def test_known_record_gains_a_work_id_before_another_edition_arrives(tmp_path):
    first = Book("9780553283686", "Hyperion", "Dan Simmons", date(2026, 12, 31), 79)
    later = Book("9780307781888", "Hyperion", "Dan Simmons", date(2027, 1, 10), 80)
    assert publish(tmp_path, [first]) == 1
    reviews = {b.isbn: {"work": {"id": "1383900"}} for b in (first, later)}
    assert publish(tmp_path, [first, later], reviews=reviews) == 1
    assert publish(tmp_path, [first, later]) == 0
    pages = sorted((tmp_path / "content/books").glob("*/index.md"))
    for path, other in (pages, pages[::-1]):
        post = frontmatter.load(path)
        assert post["goodreads_work_id"] == "1383900"
        assert post["related_reads"] == [other.parent.name]


def test_recover_renamed_shelf_archive_at_original_url(tmp_path):
    path = tmp_path / "content/books/original/index.md"
    path.parent.mkdir(parents=True)
    path.write_text(
        frontmatter.dumps(
            frontmatter.Post("Keep", date="2026-12-31", goodreads_work_id="1383900")
        )
    )
    book = Book("9780553283686", "Hyperion", "Dan Simmons", date(2026, 12, 31), 79)
    reviews = {book.isbn: {"work": {"id": "1383900"}}}
    assert publish(tmp_path, [book], reviews=reviews) == 0
    source = tmp_path / "data/books/original.yaml"
    assert yaml.safe_load(source.read_bytes())["isbn13"] == book.isbn
    assert frontmatter.load(path).content == "Keep"
    assert list(path.parents[1].glob("*/index.md")) == [path]
    corrected = Book(book.isbn, book.title, book.author, date(2027, 1, 1), 79)
    assert publish(tmp_path, [corrected]) == 0
    post = frontmatter.load(path)
    assert post["microblog_id"] == 79 and post["isbn"] == book.isbn
    assert post.content == "Keep" and post["date"].startswith("2027-01-01")
    assert yaml.safe_load(source.read_bytes())["read_at"] == post["date"]
    assert list(path.parents[1].glob("*/index.md")) == [path]


def test_unconfirmed_isbn_only_post_does_not_block_confirmed_links(tmp_path):
    path = tmp_path / "content/books/unconfirmed/index.md"
    path.parent.mkdir(parents=True)
    first = Book("9780553283686", "Hyperion", "Dan Simmons", date(2026, 12, 31), 79)
    later = Book("9780307781888", "Hyperion", "Dan Simmons", date(2027, 1, 10), 80)
    path.write_text(
        frontmatter.dumps(frontmatter.Post("Keep", date="2006-11-05", isbn=first.isbn))
    )
    original = path.read_bytes()
    reviews = {b.isbn: {"work": {"id": "1383900"}} for b in (first, later)}
    assert publish(tmp_path, [first, later], reviews=reviews) == 2
    assert path.read_bytes() == original
    pages = sorted(path.parents[1].glob("20*/index.md"))
    for page, other in (pages, pages[::-1]):
        assert frontmatter.load(page)["related_reads"] == [other.parent.name]
