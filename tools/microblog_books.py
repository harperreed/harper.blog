# ABOUTME: Read Micro.blog's Finished Reading shelf and publish its dated books to Hugo.
# ABOUTME: Match older Goodreads bundles by ISBN without moving existing URLs.
import hashlib
import json
import logging
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import frontmatter
import requests
import yaml
from slugify import slugify

from book_files import write_frontmatter_file, write_text_file
from book_reads import BookReads, day, work_id

ZONE = ZoneInfo("America/Chicago")
IMPORT_START = date(2026, 12, 31)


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
    return (
        isbn13(data.get("isbn13"))
        or isbn13(data.get("isbn"))
        or isbn13(data.get("microblog_isbn"))
    )


@dataclass(frozen=True)
class Book:
    isbn: str
    title: str
    author: str
    finished: date
    book_id: int | None = None
    asins: frozenset[str] = field(default_factory=frozenset, repr=False)


def title_hold(title):
    """Hold ambiguous titles for review without merging editions on title alone."""
    return "title:" + slugify(re.sub(r"\s*\([^()]*#\d+[^()]*\)$", "", title.strip()))


def asin_holds(*values):
    # An e-book identifier in an ISBN field can block a duplicate, never identify a finish.
    codes = (str(value or "").strip().upper() for value in values)
    return frozenset(
        "asin:" + code for code in codes if re.fullmatch(r"B[A-Z0-9]{9}", code)
    )


def hold_unidentified(item, occupied):
    title = title_hold(item.get("title") or "")
    codes = asin_holds((item.get("_microblog") or {}).get("isbn"))
    if title == "title:" and not codes:
        raise ValueError("Cannot safely identify a shelved book")
    if title != "title:":
        occupied.add(title)
    occupied.update(codes)


def shelf_books(feed, expected, *, occupied=None):
    rows = feed.get("items")
    if not isinstance(rows, list) or len(rows) != expected or feed.get("next_url"):
        raise ValueError("Incomplete Micro.blog bookshelf")
    result = []
    for row in rows:
        isbn = isbn13((row.get("_microblog") or {}).get("isbn"))
        if not isbn:
            if occupied is not None:
                hold_unidentified(row, occupied)
                if row.get("id"):
                    occupied.add(f"id:{int(row['id'])}")
            continue
        title = (row.get("title") or "").strip()
        authors = [a["name"] for a in row.get("authors") or [] if a.get("name")]
        if not (title and row.get("id") and row.get("date_published")):
            raise ValueError("Missing book ID, title or finish date")
        stamp = datetime.fromisoformat(row["date_published"])
        if stamp.tzinfo is None:
            raise ValueError("Missing timezone on finished book")
        # Micro.blog encodes imported date-only finishes at midnight UTC.
        midnight = stamp.time() == datetime.min.time() and not stamp.utcoffset()
        result.append(
            Book(
                isbn,
                title,
                ", ".join(authors),
                stamp.date() if midnight else stamp.astimezone(ZONE).date(),
                int(row["id"]),
            )
        )
    if len(result) != expected:
        logging.warning(
            "Held %d shelf entries without valid ISBNs for review",
            expected - len(result),
        )
        if not result:
            raise ValueError("No usable ISBNs on the finished shelf")
    return result


def finish_days(books):
    days = defaultdict(set)
    for book in books:
        days[book.isbn].add(book.finished)
    return days


@dataclass
class Plan:
    add: list[Book] = field(default_factory=list)
    matched: int = 0
    conflicts: int = 0
    undated: int = 0
    missing_isbn: int = 0
    other_shelf: int = 0


def plan(reviews, finished, occupied):
    """Only propose new editions. An existing shelf assignment always wins."""
    result = Plan()
    seen = finish_days(finished)
    for review in reviews:
        date_read = day(review.get("read_at"))
        code = edition(review)
        asins = asin_holds(review.get("asin"), review.get("kindle_asin"))
        if not date_read:
            result.undated += 1
        elif not code:
            result.missing_isbn += 1
        elif code in seen:
            if date_read in seen[code]:
                result.matched += 1
            else:
                result.conflicts += 1
        elif (
            code in occupied
            or title_hold(review["title"]) in occupied
            or asins & occupied
        ):
            result.other_shelf += 1
        else:
            authors = review["authors"]["author"]
            if isinstance(authors, list):
                authors = authors[0]
            result.add.append(
                Book(code, review["title"], authors["name"], date_read, asins=asins)
            )
            seen[code].add(date_read)
    return result


def archive_records(root):
    """Join book bundles to archived personal reviews using their stable slugs."""
    for path in sorted((root / "content/books").glob("*/index.md")):
        slug = path.parent.name
        source = root / "data/books" / f"{slug}.yaml"
        data = {}
        if source.is_file():
            data = yaml.load(
                source.read_bytes(),
                Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader),
            )
        yield slug, frontmatter.load(path), data


def bind_finish(path, post, book):
    post["microblog_id"] = book.book_id
    post["isbn"] = book.isbn
    write_frontmatter_file(post, path)


def publish(
    root: Path,
    books: list[Book],
    *,
    reviews=None,
    enrich=None,
    cover=None,
    new_since=IMPORT_START,
):
    if not books:
        return 0
    content = root / "content/books"
    data = root / "data/books"
    data.mkdir(parents=True, exist_ok=True)
    archive_ids = {}
    by_id = {}
    legacy = {}
    for slug, post, review in archive_records(root):
        if post.get("build", {}).get("list") == "never":
            continue
        if work_id(review) and edition(review):
            archive_ids[edition(review)] = work_id(review)
        if post.get("microblog_id"):
            by_id[post["microblog_id"]] = slug
        elif edition(review) and day(review.get("read_at")) == day(post.get("date")):
            legacy[(edition(review), day(post["date"]))] = slug
    incoming = [b.book_id for b in books if b.book_id is not None]
    if len(incoming) != len(set(incoming)):
        raise ValueError("Multiple dates or editions for one Micro.blog ID")
    reads = BookReads(content, data)
    count = 0
    for book in books:
        stamp = datetime.combine(book.finished, datetime.min.time(), ZONE).isoformat()
        match = legacy.pop((book.isbn, book.finished), None)
        if match and book.book_id is not None and book.book_id not in by_id:
            path = content / match / "index.md"
            bind_finish(path, frontmatter.load(path), book)
            continue
        review = (reviews or {}).get(book.isbn)
        work = archive_ids.get(book.isbn) or work_id(review or {})
        record = {
            "isbn13": book.isbn,
            "title": book.title,
            "author": book.author,
            "read_at": stamp,
            "microblog_id": book.book_id,
        }
        if work:
            record["work"] = {"id": work}
        if book.book_id in by_id:
            # An edit to one Micro.blog record is a correction, not a new read.
            slug = by_id[book.book_id]
            path = content / slug / "index.md"
            sidecar = data / f"{slug}.yaml"
            post = frontmatter.load(path)
            missing = not sidecar.exists()
            previous = record if missing else yaml.safe_load(sidecar.read_bytes())
            if post.get("isbn") != book.isbn or edition(previous) != book.isbn:
                raise ValueError("ISBN changed for existing Micro.blog book")
            actual_work = post.get("goodreads_work_id") or work_id(previous) or work
            identified = actual_work and not post.get("goodreads_work_id")
            if missing or identified or day(post["date"]) != book.finished:
                if actual_work:
                    post["goodreads_work_id"] = actual_work
                    if not work_id(previous):
                        previous["work"] = {"id": actual_work}
                if day(post["date"]) != book.finished:
                    post["date"] = previous["read_at"] = stamp
                write_text_file(yaml.safe_dump(previous), sidecar)
                write_frontmatter_file(post, path)
                reads.record(slug, post)
            continue
        # A shelf import must not turn unverified history into new public pages.
        if book.finished < new_since:
            continue
        slug = reads.reconcile(record, slugify(f"{book.finished} {book.title}"))
        if not slug:
            continue
        path = content / slug / "index.md"
        if path.is_file():
            existing = frontmatter.load(path)
            if existing.get("isbn") == book.isbn or (
                work and existing.get("goodreads_work_id") == work
            ):
                sidecar = data / f"{slug}.yaml"
                if not sidecar.exists() and day(existing["date"]) == book.finished:
                    if existing.get("microblog_id") not in (None, book.book_id):
                        continue
                    if existing.get("isbn") not in (None, book.isbn):
                        continue
                    write_text_file(yaml.safe_dump(record), sidecar)
                    if book.book_id is not None:
                        bind_finish(path, existing, book)
                        reads.record(slug, existing)
                continue
            slug += "-" + book.isbn
            path = content / slug / "index.md"
            if path.is_file():
                if frontmatter.load(path).get("isbn") != book.isbn:
                    raise ValueError("Ambiguous book slug")
                continue
        sidecar = data / f"{slug}.yaml"
        if sidecar.exists():
            # A previous attempt may have saved enrichment before writing Markdown.
            saved = yaml.safe_load(sidecar.read_bytes())
            if (
                not isinstance(saved, dict)
                or saved.get("microblog_id") != book.book_id
                or edition(saved) != book.isbn
                or day(saved.get("read_at")) != book.finished
                or (work and work_id(saved) and work_id(saved) != work)
            ):
                raise ValueError("Refusing to replace unrelated book data")
            work = work or work_id(saved)
            record = {**saved, **record}
        post = frontmatter.Post(
            "",
            title=book.title,
            date=stamp,
            book_author=book.author,
            isbn=book.isbn,
            microblog_id=book.book_id,
            layout="book",
            tags=[book.author] if book.author else [],
            draft=False,
        )
        if work:
            post["goodreads_work_id"] = work
        if book.isbn.startswith("978"):
            digits = book.isbn[3:12]
            post["asin"] = digits + isbn10_digit(digits)
        post["tagline"] = f"ISBN {book.isbn}"
        if enrich and review and day(review.get("read_at")) == book.finished:
            try:
                enrich(post, record, review)
            except Exception:
                logging.warning("Optional Goodreads description unavailable")
        path.parent.mkdir(parents=True, exist_ok=True)
        write_text_file(yaml.safe_dump(record), sidecar)
        write_frontmatter_file(post, path)
        if cover and post.get("asin") and re.fullmatch(r"[A-Z0-9]{10}", post["asin"]):
            cover(post["asin"], record, "", str(path.parent / (post["asin"] + ".jpg")))
        reads.record(slug, post)
        count += 1
    reads.link()
    return count


class Microblog:
    def __init__(self, token):
        if not token.strip():
            raise ValueError("Missing MICROBLOG_TOKEN")
        self._token = token.strip()

    def request(self, method, path, data=None):
        try:
            response = requests.request(
                method,
                "https://micro.blog" + path,
                headers={"Authorization": "Bearer " + self._token},
                data=data,
                timeout=30,
                allow_redirects=False,
            )
            if response.status_code != 200:
                raise RuntimeError(f"Micro.blog returned HTTP {response.status_code}")
            feed = response.json()
        except requests.RequestException:
            raise RuntimeError("Micro.blog request failed") from None
        if not isinstance(feed, dict) or "error" in feed or feed.get("next_url"):
            raise ValueError("Invalid or incomplete Micro.blog response")
        return feed

    def shelves(self):
        rows = self.request("GET", "/books/bookshelves")["items"]
        finished = [row for row in rows if row["_microblog"].get("type") == "finished"]
        if len(finished) != 1:
            raise ValueError("Expected exactly one Finished Reading shelf")
        return finished[0], rows

    def contents(self, shelf):
        return self.request("GET", f"/books/bookshelves/{int(shelf['id'])}")

    def finished(self):
        shelf, _ = self.shelves()
        return shelf_books(self.contents(shelf), shelf["_microblog"]["books_count"])

    def inventory(self):
        shelf, rows = self.shelves()
        occupied = set()
        books = shelf_books(
            self.contents(shelf), shelf["_microblog"]["books_count"], occupied=occupied
        )
        for row in rows:
            # Assigning to Finished removes the book from other built-in shelves.
            if row == shelf:
                continue
            items = self.contents(row)["items"]
            if len(items) != row["_microblog"]["books_count"]:
                raise ValueError("Incomplete Micro.blog inventory")
            for item in items:
                code = isbn13((item.get("_microblog") or {}).get("isbn"))
                if not code:
                    hold_unidentified(item, occupied)
                else:
                    occupied.add(code)
        return int(shelf["id"]), books, occupied


def event_key(book):
    return hashlib.sha256(f"{book.isbn}/{book.finished}".encode()).hexdigest()


def pending_key(ledger):
    return json.loads(ledger.read_text()).get("pending") if ledger.exists() else None


def sync_one(client, book, ledger, checkpoint=None):
    """Record intent before assigning. Never replay an uncertain assignment or date edit."""
    state = json.loads(ledger.read_text()) if ledger.exists() else {"completed": []}
    key = event_key(book)

    def save():
        write_text_file(json.dumps(state, sort_keys=True, indent=2) + "\n", ledger)
        if checkpoint:
            checkpoint()

    if key in state["completed"]:
        return
    shelf_id, books, occupied = client.inventory()
    present = [b for b in books if b.isbn == book.isbn]
    if state.get("pending"):
        if state["pending"] != key or not any(
            b.finished == book.finished for b in present
        ):
            raise RuntimeError(
                "Existing assignment outcome unknown. Inspect the shelf before continuing."
            )
    elif (
        present
        or book.isbn in occupied
        or title_hold(book.title) in occupied
        or book.asins & occupied
    ):
        return
    else:
        state["pending"] = key
        save()
        base = f"/books/bookshelves/{shelf_id}"
        client.request(
            "POST",
            base + "/assign",
            {
                "isbn": book.isbn,
                "title": book.title,
                "author": book.author,
            },
        )
        assigned = [b for b in client.finished() if b.isbn == book.isbn]
        if len(assigned) != 1:
            raise RuntimeError("Assignment outcome unknown")
        new = assigned[0]
        if (
            not new.book_id
            or any(b.book_id == new.book_id for b in books)
            or f"id:{new.book_id}" in occupied
        ):
            raise RuntimeError(
                "Micro.blog returned an existing ID for a new assignment"
            )
        if new.finished != book.finished:
            if new.finished != datetime.now(ZONE).date():
                raise RuntimeError(
                    "Unexpected existing date. Check the shelf before continuing."
                )
            client.request(
                "POST",
                f"{base}/save/{new.book_id}",
                {"date_finished": str(book.finished)},
            )
            if not any(
                b.book_id == new.book_id
                and b.isbn == book.isbn
                and b.finished == book.finished
                for b in client.finished()
            ):
                raise RuntimeError("Finish date outcome unknown")
    state.pop("pending")
    state["completed"].append(key)
    save()
