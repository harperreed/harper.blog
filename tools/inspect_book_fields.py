# ABOUTME: Compare the finished shelf with the Goodreads read list without writing.
# ABOUTME: Never print response data, exception text, URLs, or credentials.
import logging
import os
from datetime import datetime

import requests

from fix_book_dates import fetch_all_reviews

logging.disable(logging.CRITICAL)


def fields(data, allowed):
    return sorted({k for row in data for k in row if k in allowed.split()})


def get_feed(path):
    response = requests.get(
        "https://micro.blog/books/bookshelves" + path,
        headers={"Authorization": "Bearer " + os.environ["MICROBLOG_TOKEN"]},
        timeout=30, allow_redirects=False,
    )
    response.raise_for_status()
    feed = response.json()
    if feed.get("next_url"):
        raise ValueError()
    return feed["items"]


def shelf():
    shelves = get_feed("")
    finished = [row for row in shelves if row["_microblog"].get("type") == "finished"]
    print("Finished shelves", len(finished))
    result = []
    for item in finished:
        rows = get_feed("/" + str(int(item["id"])))
        print("Shelf count, received", int(item["_microblog"]["books_count"]), len(rows))
        print("Book fields", fields(rows, "id title authors date_published date_modified image url _microblog"))
        print("Metadata fields", fields([r["_microblog"] for r in rows], "isbn isbn13 author_id date_finished finished_at read_at"))
        result.extend(rows)
    return result


def goodreads():
    reviews = fetch_all_reviews(os.environ["GOODREADS_KEY"])
    print("Goodreads count, with finish", len(reviews), sum(bool(r.get("read_at")) for r in reviews))
    print("Review fields", fields(reviews, "read_at date_added date_updated started_at read_count read_dates read_history finished_at"))
    print("Goodreads ISBN fields", fields([r["book"] for r in reviews], "isbn isbn13 work"))
    return reviews


def scalar(value):
    if isinstance(value, dict):
        value = value.get("#text")
    return str(value or "").replace("-", "").strip()


def compare(rows, reviews):
    indexed = set()
    dated = set()
    for r in reviews:
        for field in ("isbn13", "isbn"):
            isbn = scalar(r["book"].get(field))
            if isbn:
                indexed.add(isbn)
                if r.get("read_at"):
                    dated.add((isbn, datetime.strptime(r["read_at"], "%a %b %d %H:%M:%S %z %Y").date()))
    isbns = [scalar(r["_microblog"].get("isbn")) for r in rows]
    print("Shelf with ISBN, unique, overlap", sum(map(bool, isbns)), len(set(isbns) - {""}), sum(i in indexed for i in isbns))
    print("Shelf exact ISBN and calendar day matches", sum(
        (isbn, datetime.fromisoformat(row["date_published"]).date()) in dated
        for isbn, row in zip(isbns, rows) if row.get("date_published")
    ))


def main():
    results = []
    for fetch in (shelf, goodreads):
        try:
            results.append(fetch())
        except Exception:
            print(fetch.__name__, "unavailable")
    if len(results) != 2:
        return 1
    try:
        compare(*results)
    except Exception:
        print("Comparison failed")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
