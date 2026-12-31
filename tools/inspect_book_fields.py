# ABOUTME: Compare the finished shelf with the Goodreads read list without writing.
# ABOUTME: Never print response data, exception text, URLs, or credentials.
import logging
import os
import re
from collections import Counter, defaultdict
from pathlib import Path

import yaml
from datetime import datetime
from zoneinfo import ZoneInfo

import requests

from fix_book_dates import fetch_all_reviews

logging.disable(logging.CRITICAL)


def fields(data, allowed):
    return sorted({k for row in data for k in row if k in allowed.split()})


def get_feed(path):
    token = os.environ["MICROBLOG_TOKEN"].strip()
    print("Missing tokens", int(not token), flush=True)
    response = requests.get(
        "https://micro.blog/books/bookshelves" + path,
        headers={"Authorization": "Bearer " + token},
        timeout=30, allow_redirects=False,
    )
    code = response.status_code
    print("Unauthorized, forbidden, not found, redirects, busy, server errors, success",
          int(code == 401), int(code == 403), int(code == 404), int(300 <= code < 400),
          int(code == 429), int(code >= 500), int(code == 200), flush=True)
    response.raise_for_status()
    feed = response.json()
    print("Feed fields", fields([feed], "items next_url error _microblog"))
    if feed.get("next_url"):
        raise ValueError()
    return feed["items"]


def shelf():
    shelves = get_feed("")
    finished = [row for row in shelves if (row.get("_microblog") or {}).get("type") == "finished"]
    print("Finished shelves", len(finished))
    result = []
    for item in finished:
        rows = get_feed("/" + str(int(item["id"])))
        print("Shelf count, received", int(item["_microblog"]["books_count"]), len(rows))
        print("Book fields", fields(rows, "id title authors date_published date_modified image url _microblog"))
        print("Metadata fields", fields([r["_microblog"] for r in rows], "isbn isbn13 author_id date_finished finished_at read_at"))
        print("Shelf missing title, ID, date", sum(not r.get("title") for r in rows),
              sum(not r.get("id") for r in rows), sum(not r.get("date_published") for r in rows))
        if len(rows) != int(item["_microblog"]["books_count"]):
            raise ValueError()
        result.extend(rows)
    if len(finished) != 1:
        raise ValueError()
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


def isbn13(raw):
    if isinstance(raw, dict):
        raw = raw.get("#text")
    code = re.sub(r"[- ]", "", str(raw or "")).upper()
    if re.fullmatch(r"[0-9]{9}[0-9X]", code):
        if isbn10_digit(code[:9]) != code[-1]:
            return ""
        prefix = "978" + code[:9]
        return prefix + check_digit(prefix)
    if re.fullmatch(r"97[89][0-9]{10}", code) and check_digit(code[:-1]) == code[-1]:
        return code
    return ""


def check_digit(prefix):
    return str(
        -sum(int(c) * (1 if i % 2 == 0 else 3) for i, c in enumerate(prefix)) % 10
    )


def isbn10_digit(digits):
    check = sum(i * int(c) for i, c in enumerate(digits, 1)) % 11
    return "X" if check == 10 else str(check)


def edition(data):
    return isbn13(data.get("isbn13")) or isbn13(data.get("isbn"))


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
    print("Goodreads distinct dated ISBNs present on shelf", len({i for i, _ in dated} & set(isbns)))
    print("Shelf with ISBN, unique, overlap", sum(map(bool, isbns)), len(set(isbns) - {""}), sum(i in indexed for i in isbns))
    print("Shelf exact ISBN and calendar day matches", sum(
        (isbn, datetime.fromisoformat(row["date_published"]).astimezone(ZoneInfo("America/Chicago")).date()) in dated
        for isbn, row in zip(isbns, rows) if row.get("date_published")
    ))


def distribution(rows, reviews):
    # Compare both date conventions. Emit counts only, never a date, title or ID.
    chicago = ZoneInfo("America/Chicago")
    live = defaultdict(set)
    for review in reviews:
        code = edition(review["book"])
        if code and review.get("read_at"):
            live[code].add(datetime.strptime(review["read_at"], "%a %b %d %H:%M:%S %z %Y").date())
    days = Counter()
    stamps = Counter()
    matches = Counter()
    dates = defaultdict(set)
    titles = set()
    for row in rows:
        published = datetime.fromisoformat(row["date_published"])
        local = published.astimezone(chicago).date()
        days[local] += 1
        stamps[published] += 1
        code = edition(row["_microblog"])
        titles.add(row["title"].strip().casefold())
        if code:
            dates[code].add(published.date())
            matches["valid"] += 1
            if code in live:
                matches["dated"] += 1
                matches["raw"] += published.date() in live[code]
                if published.date() in live[code] and published.time() == datetime.min.time():
                    matches["midnight"] += 1
                matches["local"] += local in live[code]
                matches["adjacent"] += any(abs((local - d).days) == 1 for d in live[code])
                matches["older"] += local < min(live[code])
                matches["later"] += local > max(live[code])
    print("Shelf valid ISBN rows, unique ISBNs, unique book IDs", matches["valid"], len(dates), len({r["id"] for r in rows}))
    print("Distinct shelf days, most on one day, most at one instant", len(days), max(days.values(), default=0), max(stamps.values(), default=0))
    print("Dated Goodreads matches, raw day, local day, adjacent day, earlier, later",
          *(matches[k] for k in ("dated", "raw", "local", "adjacent", "older", "later")))
    print("Raw matches at midnight, distinct ISBN-day pairs", matches["midnight"], sum(map(len, dates.values())))
    candidates = {}
    for path in Path("../data/books").glob("*.yaml"):
        book = yaml.load(path.read_bytes(), Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))
        code = edition(book)
        if code and book.get("read_at"):
            candidates[(code, datetime.fromisoformat(str(book["read_at"])).date())] = book["title"].strip().casefold()
    counts = Counter()
    for (code, day), title in candidates.items():
        if code in dates:
            counts["matched" if day in dates[code] else "different"] += 1
        elif title in titles:
            counts["title"] += 1
        else:
            counts["missing"] += 1
    print("Archive candidate pairs, original same day, different day, title only, neither",
          len(candidates), *(counts[k] for k in ("matched", "different", "title", "missing")))


def main():
    results = []
    for fetch in (shelf, goodreads):
        try:
            results.append(fetch())
        except Exception as exc:
            print(fetch.__name__, "timeouts, connection errors, format errors, missing fields",
                  int(isinstance(exc, requests.Timeout)), int(isinstance(exc, requests.ConnectionError)),
                  int(isinstance(exc, ValueError)), int(isinstance(exc, KeyError)))
    if len(results) != 2:
        return 1
    try:
        compare(*results)
        distribution(*results)
    except Exception:
        print("Comparison failed")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
