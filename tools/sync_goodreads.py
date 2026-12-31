# ABOUTME: Plan the historical migration and forward new Goodreads finishes to Micro.blog.
# ABOUTME: Persist one intent before writing and confirm the result before moving on.
import argparse
import json
import os
import subprocess
import sys
from collections import Counter
from datetime import date
from pathlib import Path

from book_reads import day, work_id
from microblog_books import (
    Microblog,
    archive_records,
    asin_holds,
    edition,
    event_key,
    finish_days,
    plan,
    title_hold,
)

ROOT = Path(__file__).resolve().parents[1]
LEDGER = ROOT / "tools/book_sync.json"


def backfill(root, finished=None, occupied=None):
    """Classify every historical URL. Candidates still require a live shelf comparison."""
    rows = []
    existing = finish_days(finished or [])
    occupied = occupied or set()
    for slug, post, data in archive_records(root):
        code = edition(data)
        read = day(data.get("read_at"))
        if post.get("build", {}).get("list") == "never":
            status = "unlisted"
        elif (
            not data
            or not work_id(data)
            or work_id(data) != str(post.get("goodreads_work_id"))
        ):
            status = "unverified_work"
        elif not read:
            status = "no_finish"
        elif read != day(post.get("date")):
            status = "date_conflict"
        elif not code:
            status = "no_isbn"
        elif code in existing:
            status = "matched" if read in existing[code] else "date_conflict"
        elif (
            title_hold(post["title"]) in occupied
            or asin_holds(data.get("asin"), data.get("kindle_asin")) & occupied
        ):
            status = "review_edition"
        elif code in occupied:
            status = "other_shelf"
        else:
            status = "candidate" if finished is None else "ready"
        rows.append(
            {
                "slug": slug,
                "title": post["title"],
                "author": post.get("book_author", ""),
                "status": status,
                "isbn": code,
                "finished": str(read) if read else "",
            }
        )
    counts = Counter(
        row["isbn"] for row in rows if row["status"] in ("candidate", "ready")
    )
    for row in rows:
        if row["status"] in ("candidate", "ready") and counts[row["isbn"]] > 1:
            row["status"] = "repeated_isbn"
    return rows


def next_book(reviews, finished, occupied, ledger, cutoff):
    state = json.loads(ledger.read_text()) if ledger.exists() else {"completed": []}
    if state.get("pending"):
        for review in reviews:
            for book in plan([review], [], set()).add:
                if event_key(book) == state["pending"]:
                    return book
        raise RuntimeError(
            "A pending book has left the Goodreads feed. Check the ledger."
        )
    # A historic edition must not claim an ISBN before a newer finish.
    current = [r for r in reviews if (day(r.get("read_at")) or cutoff) >= cutoff]
    changes = plan(current, finished, occupied)
    print(
        f"Goodreads {len(reviews)}. Before cutoff {len(reviews) - len(current)}. "
        f"Existing {changes.matched}. "
        f"Other shelf {changes.other_shelf}. Date conflicts {changes.conflicts}. "
        f"Undated {changes.undated}. No ISBN {changes.missing_isbn}. Missing {len(changes.add)}."
    )
    eligible = [
        book for book in changes.add if event_key(book) not in state["completed"]
    ]
    print(f"Eligible new finishes {len(eligible)}.")
    return min(eligible, key=lambda book: book.finished, default=None)


def checkpoint():
    """Serialize scheduled writes through a fast-forward push before sending anything."""

    def git(*args):
        subprocess.run(["git", *args], cwd=ROOT, check=True)

    git("add", "--", "tools/book_sync.json")
    git(
        "commit",
        "-m",
        "chore(books): record sync checkpoint",
        "--",
        "tools/book_sync.json",
    )
    git("push", "origin", "HEAD:main")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__ or "Sync finished books via Micro.blog."
    )
    parser.add_argument(
        "action",
        choices=["backfill", "compare", "plan", "sync-one"],
        help="Only sync-one can write. Backfill is offline. Compare reads the live shelves.",
    )
    parser.add_argument(
        "--since",
        type=date.fromisoformat,
        help="First eligible Goodreads finish (YYYY-MM-DD).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Create a new private JSON file of migration decisions.",
    )
    args = parser.parse_args(argv)
    if args.action in ("plan", "sync-one") and not args.since:
        parser.error("Supply --since to keep history out of the daily sync.")
    if args.action == "sync-one" and (
        os.getenv("GITHUB_REPOSITORY") != "harperreed/harper.blog"
        or os.getenv("GITHUB_REF") != "refs/heads/main"
        or os.getenv("GITHUB_ACTIONS") != "true"
    ):
        parser.error("Only the scheduled main branch workflow can write.")
    try:
        finished = occupied = None
        if args.action != "backfill":
            client = Microblog(os.environ["MICROBLOG_TOKEN"])
            _, finished, occupied = client.inventory()
        if args.action in ("backfill", "compare"):
            rows = backfill(ROOT, finished, occupied)
            print(len(rows), "bundles", dict(Counter(r["status"] for r in rows)))
            if args.output:
                with open(
                    args.output,
                    "x",
                    opener=lambda path, flags: os.open(path, flags, 0o600),
                ) as output:
                    json.dump(rows, output, indent=2)
            return 0
        from grab_read_books import get_goodreads_books
        from microblog_books import sync_one

        reviews = get_goodreads_books(limit=200)
        book = next_book(reviews, finished, occupied, LEDGER, args.since)
        if book and args.action == "sync-one":
            sync_one(client, book, LEDGER, checkpoint)
        return 0
    except Exception as error:
        print(
            f"Book sync failed ({type(error).__name__}). Check credentials and pending writes.",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
