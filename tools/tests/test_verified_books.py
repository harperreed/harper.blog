# ABOUTME: Test the approved migration scope and the guards around the first real assignment.
# ABOUTME: Exercise the archived input and Micro.blog feed parser without credentials.
import pytest
from verified_books import selected, validate, fingerprint, scan


def test_archive_scope():
    books = selected()
    assert len(books) == 12
    assert books[0].isbn == "9780307781888"
    assert str(books[0].finished) == "2026-12-24"
    assert books[-1].isbn == "9780062839756"
    assert len({b.isbn for b in books}) == 12
    with pytest.raises(ValueError):
        validate(books[:-1] + [books[0]])


def test_backup_and_probe():
    books = selected()
    first = books[0]
    old = dict(
        id=1,
        title="Hyperion",
        date_published="2006-11-05T00:00:00Z",
        _microblog={"isbn": "9780553283686"},
    )
    receipt = dict(
        id=2,
        title=first.title,
        authors=[{"name": first.author}],
        date_published="2026-12-24T00:00:00Z",
        _microblog={"isbn": first.isbn},
    )
    before = fingerprint(11, [old])
    assert scan(11, [old], books, 0, before) == books
    assert scan(11, [old, receipt], books, 1, before) == books[1:]
    for rows in (
        [old],
        [old, receipt, receipt],
        [old, dict(receipt, id=old["id"])],
        [dict(old, id=4), receipt],
        [old, dict(receipt, date_published="2026-12-25T00:00:00Z")],
        [old, dict(receipt, _microblog={"isbn": "9780553288209"})],
    ):
        with pytest.raises(ValueError):
            scan(11, rows, books, 1, before)
    with pytest.raises(ValueError):
        scan(13, [old], books, 0, before)
    with pytest.raises(ValueError):
        scan(
            11,
            [dict(old, title=books[-1].title)],
            books,
            0,
            fingerprint(11, [dict(old, title=books[-1].title)]),
        )


def test_lost_receipt_preserves_intent(tmp_path, monkeypatch):
    import json
    import verified_books as migration
    from microblog_books import event_key

    book = selected()[0]
    saved = []
    monkeypatch.setattr(migration, "LEDGER", tmp_path / "ledger.json")

    class Interrupted:
        def inventory(self):
            return 11, [], set()

        def request(self, method, path, data):
            raise TimeoutError()

    with pytest.raises(TimeoutError):
        migration.apply_book(Interrupted(), book, saved.append)
    assert saved == [{"ledger": {"pending": event_key(book), "completed": []}}]
    assert saved[0]["ledger"] == json.loads(migration.LEDGER.read_bytes())
    with pytest.raises(RuntimeError, match="unknown"):
        migration.apply_book(Interrupted(), book, saved.append)


def test_reread_uses_separate_edition_and_protects_the_original():
    books = selected()
    assert [str(b.finished) for b in books[:4]] == [
        f"2026-12-{day}" for day in (24, 26, 28, 30)
    ]
    assert books[-1].author == "Neal Stephenson"
    old = dict(
        id=1,
        title="Hyperion",
        date_published="2006-11-05T00:00:00Z",
        _microblog={"isbn": "9780553283686"},
    )
    assert scan("11", [old], books, 0, fingerprint("11", [old])) == books
    for code in (books[0].isbn, "9780553288209"):
        rows = [dict(old, _microblog={"isbn": code})]
        with pytest.raises(ValueError):
            scan("11", rows, books, 0, fingerprint("11", rows))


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
