# ABOUTME: Identify finished books by Goodreads work or Micro.blog ISBN and local day.
# ABOUTME: Link only dates confirmed by personal reviews in the book archive.
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import frontmatter
import yaml

from book_files import write_frontmatter_file, write_text_file


def work_id(book):
    return str((book.get("work") or {}).get("id") or "")


def day(value):
    try:
        return datetime.fromisoformat(str(value)).date()
    except ValueError:
        return None


class BookReads:
    def __init__(self, content_dir, data_dir):
        self.content = Path(content_dir)
        self.data = Path(data_dir)
        self.works = defaultdict(dict)
        self.work_by_isbn = {}
        for path in sorted(self.content.glob("*/index.md")):
            self.record(path.parent.name, frontmatter.load(path))

    def reading_key(self, work, isbn):
        if not isbn or not isinstance(isbn, str):
            return str(work or "")
        fallback = f"isbn:{isbn}"
        if work:
            # A later Goodreads lookup can identify an earlier ISBN-only read.
            self.work_by_isbn[isbn] = str(work)
            if fallback in self.works:
                self.works[str(work)].update(self.works.pop(fallback))
        return self.work_by_isbn.get(isbn, fallback)

    def record(self, slug, post):
        if post.get("build", {}).get("list") == "never":
            return
        work = self.reading_key(post.get("goodreads_work_id"), post.get("isbn"))
        if work:
            self.works[work][slug] = day(post.get("date"))

    def review(self, slug, date):
        path = self.data / f"{slug}.yaml"
        review = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(review, dict) or "read_at" not in review:
            raise ValueError(f"{path}: missing personal read_at field")
        if review["read_at"] not in ("", None) and (not date or day(review["read_at"]) != date):
            raise ValueError(f"{path}: invalid or conflicting finish date")
        return review

    def reconcile(self, book, slug):
        """Confirm legacy dates before skipping renamed copies of an existing read."""
        entries = self.works.get(self.reading_key(work_id(book), book.get("isbn13")))
        if not entries:
            return slug
        finish = day(book.get("read_at"))
        if not finish:
            return slug if slug in entries else None
        for existing, date in entries.items():
            if date != finish:
                continue
            path = self.data / f"{existing}.yaml"
            if not path.exists():
                return existing  # Restore the archive under the original URL.
            review = self.review(existing, date)
            if not review["read_at"]:
                # A matching work and day can confirm a former date_added fallback.
                review["read_at"] = book["read_at"]
                write_text_file(yaml.safe_dump(review), path)
            return slug if existing == slug else None
        return slug

    def link(self):
        updated = 0
        for entries in self.works.values():
            if len(entries) < 2:
                continue
            posts = {
                slug: frontmatter.load(self.content / slug / "index.md")
                for slug in entries
            }
            linked = {other for post in posts.values() for other in post.get("related_reads", [])}
            finishes = {}
            for slug, date in entries.items():
                # An unlinked legacy page can lack a review. Never erase existing links on missing data.
                if slug not in linked and not posts[slug].get("related_reads"):
                    if not (self.data / f"{slug}.yaml").exists():
                        continue
                # Some legacy page dates came from date_added or started_at.
                if self.review(slug, date)["read_at"]:
                    finishes.setdefault(date, slug)

            confirmed = set(finishes.values())
            for slug, post in posts.items():
                path = self.content / slug / "index.md"
                links = sorted(confirmed - {slug}) if slug in confirmed else []
                if post.get("related_reads", []) == links:
                    continue
                if links:
                    post["related_reads"] = links
                else:
                    post.metadata.pop("related_reads", None)
                write_frontmatter_file(post, path)
                updated += 1
        return updated
