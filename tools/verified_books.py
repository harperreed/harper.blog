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
APPROVED = "842d91b17f365f01fda8d6544ab08afdeea918e362c385d24b990363e327262c"
LEDGER = Path("migration-state.json")


def validate(books):
    keys = "".join(event_key(b) for b in books)
    if (
        len({b.isbn for b in books}) != 24
        or hashlib.sha256(keys.encode()).hexdigest() != APPROVED
    ):
        raise ValueError("Selection changed")


def selected():
    books = []
    for path in sorted((ROOT / "data/books").glob("2026-*.yaml")):
        data = yaml.safe_load(path.read_bytes())
        code = edition(data)
        if not code or str(data.get("read_at") or "") < "2026-02-01":
            continue
        author = data["authors"]["author"]
        if isinstance(author, list):
            author = author[0]
        books.append(
            Book(
                code,
                data.get("title_without_series") or data["title"],
                " ".join(author["name"].split()),
                date.fromisoformat(str(data["read_at"])[:10]),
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
    targets = {b.isbn for b in books}
    original = [r for r in rows if edition(r["_microblog"]) not in targets]
    if fingerprint(shelf_id, original) != baseline or len(rows) != len(original) + done:
        raise ValueError("Inventory changed")
    occupied = set()
    parsed = shelf_books({"items": rows}, len(rows), occupied=occupied)
    actual = {(b.isbn, b.finished) for b in parsed if b.isbn in targets}
    if actual != {(b.isbn, b.finished) for b in books[:done]}:
        raise ValueError("Unexpected assignment or date")
    titles = {title_hold(r.get("title") or "") for r in rows}
    for b in books[done:]:
        if title_hold(b.title) in titles or b.asins & occupied:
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
    start, stop = {"backup": (0, 0), "probe": (0, 1), "finish": (1, 24)}[phase]
    if len(rows) != 843 + start:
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
