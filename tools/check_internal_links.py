# ABOUTME: Validate local links and images in Hugo's production output.
# ABOUTME: Run uv run check_internal_links.py <built-dir> before publishing.
import argparse
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit


class Page(HTMLParser):
    def __init__(self, path):
        super().__init__()
        self.targets = set()
        self.ids = set()
        self.feed(path.read_text(encoding="utf-8"))
        self.close()

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if "id" in values:
            self.ids.add(values["id"])
        if tag in ("a", "img"):
            target = values.get("href" if tag == "a" else "src")
            if target:
                self.targets.add(target)


def check_links(site: Path) -> list[str]:
    files = {p.relative_to(site).as_posix() for p in site.rglob("*") if p.is_file()}
    problems = []
    years = set()
    archive_links = []
    for name in sorted(files):
        if not name.endswith(".html"):
            continue
        page = Page(site / name)
        if name == "posts/index.html":
            years = page.ids
        for target in sorted(page.targets):
            url = urlsplit(urljoin("https://harper.blog/" + name, target))
            if url.hostname != "harper.blog":
                continue
            path = unquote(url.path).lstrip("/")
            index = (path.rstrip("/") + "/index.html").lstrip("/")
            if path not in files and index not in files:
                problems.append(f"{name}: missing {target}")
            elif index == "posts/index.html" and url.fragment.startswith("year-"):
                archive_links.append((name, url.fragment))
    for name, fragment in archive_links:
        if fragment not in years:
            problems.append(f"{name}: missing /posts/#{fragment}")
    return problems


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Check links and images in the built site."
    )
    parser.add_argument("site", type=Path)
    site = parser.parse_args().site
    if not (site / "index.html").is_file():
        parser.error(f"No built homepage in {site}")
    problems = check_links(site)
    for problem in problems:
        print(problem)
    print(f"{len(problems)} broken internal links or images.")
    raise SystemExit(int(bool(problems)))
