# ABOUTME: Validates RSS feeds in a built Hugo site: well-formed XML, item presence,
# ABOUTME: date parseability, and that every expected feed path actually exists.

"""Usage: uv run check_feeds.py <built-site-dir>

Check generated feeds for missing items, stale dates and broken media references.
Compare the main feeds with Posts and the shared Spanish feeds with English.

Exits 1 with one line per finding, 0 when all feeds are clean.
"""

import sys
import xml.etree.ElementTree as ET
from datetime import datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

LANGUAGES = ("", "es/", "ja/", "ko/", "zh/")
SHARED = ("notes", "media", "media/books", "media/links", "media/music")
FEED_PATHS = {
    "photos/index.xml",
    "now/index.xml",
    *(f"{lang}{feed}index.xml" for lang in LANGUAGES for feed in ("", "posts/")),
    *(f"{lang}{section}/index.xml" for lang in ("", "es/") for section in SHARED),
}


def _parse_date(value: str) -> datetime | None:
    # The email parser treats Hugo's 0001 sentinel as 2001.
    if " 0001 " in value:
        return None
    try:
        date = parsedate_to_datetime(value)
        return date if date.tzinfo else None
    except (ValueError, TypeError, OverflowError):
        return None


def _image_problems(item: ET.Element) -> list[str]:
    problems = []
    for field in ("description", "{http://purl.org/rss/1.0/modules/content/}encoded"):
        body = item.findtext(field, "")
        if "<img" not in body and "<source" not in body:
            continue
        for tag in BeautifulSoup(body, "html.parser").find_all(["img", "source"]):
            if "src" in tag.attrs and not urlsplit(tag["src"]).scheme:
                problems.append(f"relative src {tag['src']!r}")
            for candidate in tag.get("srcset", "").split(","):
                if candidate.strip() and not urlsplit(candidate.split()[0]).scheme:
                    problems.append(f"relative srcset {candidate!r}")
    return problems


def check_feed(path: Path, *, allow_empty: bool = False) -> list[str]:
    """Check one RSS feed file; return problem strings (empty list = healthy)."""
    problems: list[str] = []

    try:
        tree = ET.parse(path)
    except ET.ParseError as exc:
        return [f"{path}: XML parse error: {exc}"]

    root = tree.getroot()
    channel = root.find("channel")
    if channel is None:
        return [f"{path}: no <channel> element"]

    # lastBuildDate is optional but must parse when present.
    last_build = channel.findtext("lastBuildDate")
    built = _parse_date(last_build) if last_build else None
    if last_build is not None and not built:
        problems.append(f"{path}: unparseable <lastBuildDate>: {last_build!r}")

    items = channel.findall("item")
    if not items and not allow_empty:
        problems.append(f"{path}: no <item> elements")
        return problems

    for i, item in enumerate(items):
        link = item.findtext("link")
        if not link:
            problems.append(f"{path}: item[{i}] missing <link>")

        pub_date = item.findtext("pubDate")
        if pub_date is None:
            problems.append(f"{path}: item[{i}] missing <pubDate>")
        elif not (published := _parse_date(pub_date)):
            problems.append(f"{path}: item[{i}] unparseable <pubDate>: {pub_date!r}")
        elif built and published > built:
            problems.append(f"{path}: lastBuildDate precedes item[{i}]")
        problems.extend(f"{path}: item[{i}] {p}" for p in _image_problems(item))

    return problems


def main(argv: list[str]) -> int:
    """Check all expected feeds under the built-site directory; return 0 = clean, 1 = problems."""
    if not argv:
        print("usage: check_feeds.py <built-site-dir>", file=sys.stderr)
        return 1

    site_dir = Path(argv[0])
    all_problems: list[str] = []

    feeds = FEED_PATHS | {
        p.relative_to(site_dir).as_posix() for p in site_dir.rglob("index.xml")
    }
    guids = {}
    for rel in sorted(feeds):
        feed_path = site_dir / rel
        if not feed_path.exists():
            all_problems.append(f"MISSING: {feed_path}")
            continue
        # Keep the Pages endpoint for existing subscribers. Its pages opt out of RSS.
        pages = feed_path.parent.name == "page"
        problems = check_feed(feed_path, allow_empty=pages)
        all_problems.extend(problems)
        if problems:
            continue
        channel = ET.parse(feed_path).find("channel")
        guids[rel] = [
            item.findtext("guid") or item.findtext("link").strip()
            for item in channel.findall("item")
        ]
        if pages and not guids[rel]:
            landing = feed_path.with_name("index.html")
            if not landing.is_file():
                all_problems.append(f"MISSING: {landing}")
                continue
            html = BeautifulSoup(landing.read_text(), "html.parser")
            for link in html.select('link[type="application/rss+xml"][href]'):
                if urlsplit(link["href"]).path == f"/{rel}":
                    all_problems.append(f"{rel}: advertises an opted-out feed")
        icon = channel.findtext("image/url")
        if icon and not (site_dir / urlsplit(icon).path.lstrip("/")).is_file():
            all_problems.append(f"{rel}: missing feed icon {icon}")

    for left, right in [
        *((f"{lang}index.xml", f"{lang}posts/index.xml") for lang in LANGUAGES),
        *((f"es/{section}/index.xml", f"{section}/index.xml") for section in SHARED),
    ]:
        if left in guids and right in guids and guids[left] != guids[right]:
            all_problems.append(f"{left}: items differ from {right}")

    for problem in all_problems:
        print(problem)

    if all_problems:
        print(f"\n{len(all_problems)} feed problem(s).", file=sys.stderr)
        return 1

    print(f"feeds clean: checked {len(feeds)} feeds.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
