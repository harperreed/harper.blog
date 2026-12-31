# ABOUTME: Exercise the pre-commit check with a real Git index.
# ABOUTME: Check staged bytes even when the worktree holds different content.
import subprocess
import sys
from pathlib import Path

import pytest

CHECK = Path(__file__).resolve().parents[1] / "check_generated.py"
POST = "---\ntitle: Example\ndate: 2026-12-18\n---\nOriginal body"


def run_check(repo):
    return subprocess.run(
        [sys.executable, CHECK], cwd=repo, capture_output=True, text=True
    )


@pytest.fixture
def repo(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "content/links").mkdir(parents=True)
    return tmp_path


@pytest.mark.parametrize(
    "broken",
    [
        "",
        "---\ntitle: Example\ndate: 2026-12-18\nsummary: partial",
        POST.replace("Example", ""),
        POST.replace("2026-12-18", "invalid"),
        POST.replace("Example", "["),
        POST.replace("Original body", ""),
    ],
)
def test_bad_staged_post_blocks_publish(repo, broken):
    post = repo / "content/links/example link.md"
    post.write_text(broken)
    subprocess.run(["git", "add", "content"], cwd=repo, check=True)
    post.write_text(POST)
    result = run_check(repo)
    assert result.returncode == 1
    assert "content/links/example link.md" in result.stderr


def test_empty_batch_and_real_posts_pass(repo):
    assert run_check(repo).returncode == 0
    content = CHECK.parents[1] / "content"
    for section in ("links", "music", "books", "notes"):
        directory = repo / "content" / section
        directory.mkdir(exist_ok=True)
        pattern = "20*/index.md" if section in ("notes", "books") else "20*.md"
        latest = max((content / section).glob(pattern))
        (directory / latest.name).write_bytes(latest.read_bytes())
    subprocess.run(["git", "add", "content"], cwd=repo, check=True)
    result = run_check(repo)
    assert result.returncode == 0, result.stderr
    assert "4" in result.stdout
