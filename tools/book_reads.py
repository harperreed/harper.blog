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


def reading_key(work, isbn):
    return str(work) if work else (f"isbn:{isbn}" if isbn else "")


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
        for path in sorted(self.content.glob("*/index.md")):
            self.record(path.parent.name, frontmatter.load(path))

    def record(self, slug, post):
        work = reading_key(post.get("goodreads_work_id"), post.get("isbn"))
        if work and post.get("build", {}).get("list") != "never":
            self.works[str(work)][slug] = day(post.get("date"))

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
        entries = self.works.get(reading_key(work_id(book), book.get("isbn13")))
        if not entries:
            return slug
        finish = day(book.get("read_at"))
        if not finish:
            return slug if slug in entries else None
        for existing, date in entries.items():
            if date != finish:
                continue
            path = self.data / f"{existing}.yaml"
            if existing == slug and not path.exists():
                return slug  # Let the importer restore a missing archive file.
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
            finishes = {}
            for slug, date in entries.items():
                # Some legacy page dates came from date_added or started_at.
                if self.review(slug, date)["read_at"]:
                    finishes.setdefault(date, slug)

            confirmed = set(finishes.values())
            for slug in entries:
                path = self.content / slug / "index.md"
                post = frontmatter.load(path)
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
