# ABOUTME: Migrate only the six approved Culture finishes on the single-use branch.
# ABOUTME: Back up all shelves and require a fresh receipt for every added book.
import hashlib
import json
import os
import re
import sys
from datetime import date
from pathlib import Path


from microblog_books import (
    Book,
    Microblog,
    asin_holds,
    edition,
    event_key,
    shelf_books,
    sync_one,
    title_hold,
)

BRANCH = "refs/heads/migration/verified-books-20261231"
APPROVED = "a6e6125853d390c5d5d001128a4de9756995d4aed66409fa9cdcff2797b66af7"
LEDGER = Path("migration-state.json")


def validate(books):
    keys = "".join(event_key(b) for b in books)
    if (
        len({b.isbn for b in books}) != 6
        or hashlib.sha256(keys.encode()).hexdigest() != APPROVED
    ):
        raise ValueError("Selection changed")


# Publisher ebook ISBNs and estimated finish days approved for this backfill.
EDITIONS = (
    ("9780316095860", "The Player of Games", "2026-03-05", "B002WM3HC2"),
    ("9780316068796", "Use of Weapons", "2026-03-08", "B0015DWLTE"),
    ("9780316565660", "The State of the Art", "2026-03-11", None),
    ("9780748110025", "Inversions", "2026-03-27", None),
    ("9781439108499", "Look to Windward", "2026-04-01", "B001D20270"),
    ("9780316180481", "Surface Detail", "2026-04-19", None),
)
# Permit a title overlap only for these existing editions on Finished Reading.
ORIGINALS = {
    "9780316095860": "9780061053566",
    "9780316068796": "9781857231359",
    "9781439108499": "9780743421928",
}


def selected():
    books = [
        Book(
            code,
            title,
            "Iain M. Banks",
            date.fromisoformat(finish),
            asins=asin_holds(asin),
        )
        for code, title, finish, asin in EDITIONS
    ]
    validate(books)
    return books


def fingerprint(shelf_id, rows):
    records = sorted(
        (
            str(r["id"]),
            r.get("title"),
            r["date_published"],
            str(r["_microblog"].get("isbn")),
        )
        for r in rows
    )
    return hashlib.sha256(json.dumps([shelf_id, records]).encode()).hexdigest()


def scan(shelf_id, rows, books, done, baseline):
    if len({int(row["id"]) for row in rows}) != len(rows):
        raise ValueError("Duplicate Micro.blog ID")
    targets = {b.isbn for b in books}
    original = [r for r in rows if edition(r["_microblog"]) not in targets]
    if fingerprint(shelf_id, original) != baseline or len(rows) != len(original) + done:
        raise ValueError("Inventory changed")
    occupied = set()
    parsed = shelf_books({"items": rows}, len(rows), occupied=occupied)
    actual = {(b.isbn, b.finished) for b in parsed if b.isbn in targets}
    if actual != {(b.isbn, b.finished) for b in books[:done]}:
        raise ValueError("Unexpected assignment or date")
    for b in books[done:]:
        overlaps = [
            edition(r["_microblog"])
            for r in rows
            if title_hold(r.get("title") or "") == title_hold(b.title)
        ]
        expected = [ORIGINALS[b.isbn]] if b.isbn in ORIGINALS else []
        if (overlaps and overlaps != expected) or b.asins & occupied:
            raise ValueError("Possible duplicate")
    return books[done:]


def snapshot(client):
    finished, shelves = client.shelves()
    contents = {}
    for shelf in shelves:
        feed = client.contents(shelf)
        if len(feed["items"]) != shelf["_microblog"]["books_count"]:
            raise ValueError("Incomplete shelf")
        if shelf != finished and feed["items"]:
            raise ValueError("Other shelf changed")
        contents[str(shelf["id"])] = feed
    if len(contents) != len(shelves) or len(shelves) != 3:
        raise ValueError("Shelf list changed")
    return {"shelves": shelves, "contents": contents, "finished": str(finished["id"])}


def apply_book(client, book, seal):
    def checkpoint():
        seal({"ledger": json.loads(LEDGER.read_bytes())})

    sync_one(client, book, LEDGER, checkpoint)


def run(client, phase, baseline):
    from inspect_missing import seal

    books = selected()
    before = snapshot(client)
    sid = before["finished"]
    rows = before["contents"][sid]["items"]
    start, stop = {"backup": (0, 0), "probe": (0, 1), "finish": (1, 6)}[phase]
    if len(rows) != 879 + start:
        raise ValueError("Unexpected shelf size")
    if phase == "backup":
        baseline = fingerprint(sid, rows)
    remaining = scan(sid, rows, books, start, baseline)
    print("Verified, present, eligible", len(books), start, len(remaining), flush=True)
    if phase == "backup":
        seal(before)
        return
    try:
        for index, book in enumerate(remaining[: stop - start], start + 1):
            apply_book(client, book, seal)
            if event_key(book) not in json.loads(LEDGER.read_bytes())["completed"]:
                raise ValueError("No receipt")
            print("Verified assignments", index, flush=True)
    finally:
        after = snapshot(client)
        if LEDGER.exists():
            after["ledger"] = json.loads(LEDGER.read_bytes())
        seal(after)
    after_rows = after["contents"][sid]["items"]
    pending = scan(after["finished"], after_rows, books, stop, baseline)
    print(
        "Dry run total, confirmed, remaining, shelf size",
        len(books),
        stop,
        len(pending),
        len(after_rows),
    )


if __name__ == "__main__":
    if (
        os.getenv("GITHUB_REF") != BRANCH
        or os.getenv("GITHUB_REPOSITORY") != "harperreed/harper.blog"
        or os.getenv("GITHUB_RUN_ATTEMPT") != "1"
        or os.getenv("GITHUB_ACTOR") != "harperreed"
        or os.getenv("GITHUB_EVENT_NAME") != "push"
    ):
        raise SystemExit("Invalid migration context")
    try:
        run(
            Microblog(os.environ["MICROBLOG_TOKEN"]), sys.argv[1], os.getenv("BASELINE")
        )
    except Exception as exc:
        status = re.fullmatch(r"Micro.blog returned HTTP [0-9]{3}", str(exc))
        print(status[0] if status else type(exc).__name__)
        raise SystemExit(
            "Migration stopped. Check the live shelf and receipt before continuing."
        )
