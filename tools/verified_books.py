# ABOUTME: Migrate only the verified Goodreads finishes on the single-use branch.
# ABOUTME: Back up all shelves and require a fresh receipt for every added book.
import hashlib
import json
import os
import re
import sys
from datetime import date
from pathlib import Path

import yaml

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

ROOT = Path(__file__).resolve().parents[1]
BRANCH = "refs/heads/migration/verified-books-20261231"
APPROVED = "6287eec682dfb995c12ed20b40969b3abc342f1518e33bb3b6db7add479edeb3"
LEDGER = Path("migration-state.json")


def validate(books):
    keys = "".join(event_key(b) for b in books)
    if (
        len({b.isbn for b in books}) != 12
        or hashlib.sha256(keys.encode()).hexdigest() != APPROVED
    ):
        raise ValueError("Selection changed")


# Reviewed Goodreads edition IDs, alternate ISBNs and approved personal finish dates.
EDITIONS = {
    "77566": ("9780307781888", "2026-12-24"),
    "77565": ("9780307781895", "2026-12-26"),
    "3977": ("9780307781918", "2026-12-28"),
    "10294362": ("9780307781925", "2026-12-30"),
    "8279737": ("9780316095839", "2026-03-02"),
    "8123045": ("9780316040723", "2026-04-10"),
    "16060768": ("9780316212380", "2026-04-25"),
    "247031753": ("9798217190065", "2026-05-20"),
    "10419011": ("9781429992312", "2026-06-29"),
    "63198504": ("9798359296069", "2026-07-27"),
    "241087366": ("9780316568661", "2026-08-31"),
    "246555221": ("9780062839756", "2026-11-12"),
}
# Permit a title overlap only for the four original shelf editions.
ORIGINALS = {
    "9780307781888": "9780553283686",
    "9780307781895": "9780553288209",
    "9780307781918": "9780553572940",
    "9780307781925": "9780553572988",
}


def selected():
    archive = {}
    for path in sorted((ROOT / "data/books").glob("*.yaml")):
        data = yaml.load(
            path.read_bytes(), Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader)
        )
        key = str(data.get("id"))
        if key in EDITIONS:
            archive[key] = data
    books = []
    for key, (code, finish) in EDITIONS.items():
        data = archive[key]
        if code not in ORIGINALS and str(data["read_at"])[:10] != finish:
            raise ValueError("Archive date changed")
        author = data["authors"]["author"]
        if isinstance(author, list):
            author = author[0]
        books.append(
            Book(
                code,
                data.get("title_without_series") or data["title"],
                " ".join(author["name"].split()),
                date.fromisoformat(finish),
                asins=asin_holds(data.get("asin"), data.get("kindle_asin")),
            )
        )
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
    start, stop = {"backup": (0, 0), "probe": (0, 1), "finish": (1, 12)}[phase]
    if len(rows) != 867 + start:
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
