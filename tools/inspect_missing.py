# ABOUTME: Compare the 2026 archive with all shelves, including records without an ISBN.
# ABOUTME: Return encrypted match flags only. Never export a shelf record or a credential.
import json
import re
import shutil
import subprocess
import unicodedata
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path

import yaml

from inspect_book_fields import edition, get_feed, goodreads, scalar


def inventory():
    shelves = get_feed("")
    finished, others = [], []
    counts = 0
    for shelf in shelves:
        rows = get_feed("/" + str(int(shelf["id"])))
        if len(rows) != int(shelf["_microblog"]["books_count"]):
            raise ValueError()
        if shelf["_microblog"].get("type") == "finished":
            counts += 1
            finished.extend(rows)
        else:
            others.extend(rows)
    if counts != 1 or not finished:
        raise ValueError()
    print(
        "Shelves, finished rows, other rows", len(shelves), len(finished), len(others)
    )
    return finished, others


def name(text):
    return "".join(
        c for c in unicodedata.normalize("NFKD", text.casefold()) if c.isalnum()
    )


def short(text):
    return name(re.split(r"[:(\[—]| - ", text)[0])


def match(book, row, finished):
    meta = row.get("_microblog") or {}
    code = edition(meta)
    raw = scalar(meta.get("isbn")).upper()
    flags = []
    if code and code == edition(book):
        flags.append("isbn")
    if raw and raw in {scalar(book.get(k)).upper() for k in ("asin", "kindle_asin")}:
        flags.append("asin")
    if (
        raw.isdigit()
        and len(raw) < 10
        and edition(book)
        and edition({"isbn": raw.zfill(10)}) == edition(book)
    ):
        flags.append("leading-zero")
    title = book.get("title_without_series") or book["title"]
    other = row.get("title") or ""
    if name(other) in {name(title), name(book["title"])}:
        flags.append("title")
    elif short(title) and short(title) == short(other):
        flags.append("short")
    elif SequenceMatcher(None, name(title), name(other)).ratio() >= 0.82:
        flags.append("similar")
    by = book["authors"]["author"]
    if isinstance(by, list):
        by = by[0]
    author = any(
        name(a.get("name") or "") == name(by["name"]) for a in row.get("authors") or []
    )
    day = str(row.get("date_published") or "")[:10]
    original = str(book["read_at"])[:10]
    if not flags and not (author and finished and day == original):
        return None
    if author:
        flags.append("author")
    if finished:
        flags.append(
            "undated"
            if not day
            else "same"
            if day == original
            else "later"
            if day > original
            else "earlier"
        )
    if not code:
        flags.append("no-isbn")
    elif code != edition(book):
        flags.append("other-isbn")
    return flags


def goodreads_matches(book, reviews):
    for review in reviews:
        other = review["book"]
        work = scalar((other.get("work") or {}).get("id"))
        if scalar(other["id"]) == str(book["id"]):
            via = (
                "id+isbn" if edition(book) and edition(other) == edition(book) else "id"
            )
        elif work and work == scalar((book.get("work") or {}).get("id")):
            via = "work"
        elif edition(other) and edition(other) == edition(book):
            via = "isbn"
        else:
            continue
        if not review.get("read_at"):
            yield [via, "undated"]
        else:
            day = datetime.strptime(review["read_at"], "%a %b %d %H:%M:%S %z %Y").date()
            yield [
                via,
                "same" if str(day) == str(book["read_at"])[:10] else "different",
            ]


def compare(finished, others, reviews):
    present = {
        (edition(row["_microblog"]), row["date_published"][:10]) for row in finished
    }
    results = {}
    candidates = set()
    missing = 0
    for path in sorted(Path("../data/books").glob("*.yaml")):
        book = yaml.load(
            path.read_bytes(), Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader)
        )
        code = edition(book)
        absent = False
        if code and book.get("read_at"):
            key = code, str(book["read_at"])[:10]
            candidates.add(key)
            absent = key not in present
            missing += absent
        if str(book.get("read_at")).startswith("2026-"):
            results[path.stem] = {
                "missing": absent,
                "finished": list(
                    filter(None, (match(book, r, True) for r in finished))
                ),
                "elsewhere": list(
                    filter(None, (match(book, r, False) for r in others))
                ),
                "goodreads": list(goodreads_matches(book, reviews)),
            }
    print(
        "Candidates, absent pairs, entries checked",
        len(candidates),
        missing,
        len(results),
    )
    return results


def seal(results):
    subprocess.run(
        [
            shutil.which("openssl"),
            "cms",
            "-encrypt",
            "-binary",
            "-aes-256-gcm",
            "-outform",
            "DER",
            "-recip",
            "recipient.pem",
            "-keyopt",
            "rsa_padding_mode:oaep",
            "-keyopt",
            "rsa_oaep_md:sha256",
            "-out",
            "comparison.cms",
        ],
        input=json.dumps(results).encode(),
        check=True,
        env={},
    )


if __name__ == "__main__":
    try:
        seal(compare(*inventory(), goodreads()))
    except Exception:
        raise SystemExit("Book comparison failed")
