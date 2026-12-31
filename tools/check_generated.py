# ABOUTME: Validate generated posts from Git's index before the import jobs commit.
# ABOUTME: Run uv run --project tools tools/check_generated.py from the repo root.
import subprocess
import sys
from datetime import datetime
from email.utils import parsedate_to_datetime

import frontmatter
import yaml


def validate(path: str) -> None:
    raw = subprocess.check_output(["git", "show", f":{path}"])
    post = frontmatter.loads(raw.decode("utf-8"))
    if not str(post.get("title") or "").strip():
        raise ValueError("missing title or incomplete front matter")
    date = str(post.get("date", ""))
    try:
        datetime.fromisoformat(date)
    except ValueError:
        # Existing link posts can keep their original RSS dates during a backfill.
        parsedate_to_datetime(date)
    if path.startswith("content/links/") and not post.content.strip():
        raise ValueError("missing link body")


def main() -> int:
    changed = subprocess.check_output(
        [
            "git",
            "diff",
            "--cached",
            "--name-only",
            "-z",
            "--diff-filter=ACMR",
            "--",
            "content/*.md",
        ]
    )
    paths = changed.decode("utf-8").split("\0")[:-1]
    errors = 0
    for path in paths:
        try:
            validate(path)
        except (ValueError, TypeError, yaml.YAMLError) as error:
            print(f"{path}: {error}", file=sys.stderr)
            errors += 1
    print(f"Checked {len(paths)} staged posts, found {errors} errors.")
    return int(errors > 0)


if __name__ == "__main__":
    sys.exit(main())
