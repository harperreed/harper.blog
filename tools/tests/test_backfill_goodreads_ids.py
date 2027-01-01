# ABOUTME: Tests for the one-time backfill script that adds goodreads_work_id to book frontmatter.
# ABOUTME: Covers work ID extraction from YAML data files and frontmatter updates.

import os
import tempfile

import frontmatter
import yaml

from backfill_goodreads_ids import (
    backfill_work_ids,
    detect_and_link_rereads,
    get_work_id_from_data_file,
)


def test_get_work_id_from_data_file():
    """Extracts work.id from a YAML data file."""
    with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False) as f:
        yaml.safe_dump({"work": {"id": "50700"}, "title": "Old Man's War"}, f)
        f.flush()
        result = get_work_id_from_data_file(f.name)
    os.unlink(f.name)
    assert result == "50700"


def test_get_work_id_from_data_file_missing_work():
    """Returns None when work field is missing."""
    with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False) as f:
        yaml.safe_dump({"title": "No Work Field"}, f)
        f.flush()
        result = get_work_id_from_data_file(f.name)
    os.unlink(f.name)
    assert result is None


def test_backfill_work_ids_writes_goodreads_work_id(tmp_path):
    """Writes goodreads_work_id into content frontmatter from data YAML."""
    data_dir = tmp_path / "data" / "books"
    data_dir.mkdir(parents=True)
    data_file = data_dir / "2025-02-25-some-book.yaml"
    yaml.safe_dump({"work": {"id": "12345"}, "title": "Some Book"}, data_file.open("w"))

    content_dir = tmp_path / "content" / "books" / "2025-02-25-some-book"
    content_dir.mkdir(parents=True)
    post = frontmatter.Post(content="A book description.", title="Some Book", date="2025-02-25")
    (content_dir / "index.md").write_text(frontmatter.dumps(post), encoding="utf-8")

    stats = backfill_work_ids(
        data_dir=str(data_dir),
        content_dir=str(tmp_path / "content" / "books"),
    )

    updated = frontmatter.load(str(content_dir / "index.md"))
    assert updated["goodreads_work_id"] == "12345"
    assert stats["updated"] == 1
    assert stats["skipped"] == 0


def test_backfill_work_ids_skips_already_set(tmp_path):
    """Skips entries that already have goodreads_work_id."""
    data_dir = tmp_path / "data" / "books"
    data_dir.mkdir(parents=True)
    data_file = data_dir / "2025-02-25-some-book.yaml"
    yaml.safe_dump({"work": {"id": "12345"}, "title": "Some Book"}, data_file.open("w"))

    content_dir = tmp_path / "content" / "books" / "2025-02-25-some-book"
    content_dir.mkdir(parents=True)
    post = frontmatter.Post(
        content="A book description.",
        title="Some Book",
        goodreads_work_id="12345",
    )
    (content_dir / "index.md").write_text(frontmatter.dumps(post), encoding="utf-8")

    stats = backfill_work_ids(
        data_dir=str(data_dir),
        content_dir=str(tmp_path / "content" / "books"),
    )

    assert stats["updated"] == 0
    assert stats["skipped"] == 1


def test_detect_and_link_rereads(tmp_path):
    """Detects two entries with same goodreads_work_id and cross-links them."""
    content_dir = tmp_path / "content" / "books"

    dir1 = content_dir / "2006-11-26-old-mans-war"
    dir1.mkdir(parents=True)
    post1 = frontmatter.Post(
        content="First read.",
        title="Old Man's War",
        date="2006-11-26T00:00:00-08:00",
        goodreads_work_id="50700",
    )
    (dir1 / "index.md").write_text(frontmatter.dumps(post1), encoding="utf-8")

    dir2 = content_dir / "2025-02-25-old-mans-war"
    dir2.mkdir(parents=True)
    post2 = frontmatter.Post(
        content="Re-read.",
        title="Old Man's War",
        date="2025-02-25T00:00:00-08:00",
        goodreads_work_id="50700",
    )
    (dir2 / "index.md").write_text(frontmatter.dumps(post2), encoding="utf-8")

    dir3 = content_dir / "2025-01-01-other-book"
    dir3.mkdir(parents=True)
    post3 = frontmatter.Post(
        content="Different book.",
        title="Other Book",
        date="2025-01-01T00:00:00-08:00",
        goodreads_work_id="99999",
    )
    (dir3 / "index.md").write_text(frontmatter.dumps(post3), encoding="utf-8")

    data_dir = tmp_path / "data/books"
    data_dir.mkdir(parents=True)
    for folder, post in ((dir1, post1), (dir2, post2)):
        (data_dir / f"{folder.name}.yaml").write_text(yaml.safe_dump({"read_at": post["date"]}))

    linked = detect_and_link_rereads(content_dir=str(content_dir), data_dir=str(data_dir))

    updated1 = frontmatter.load(str(dir1 / "index.md"))
    updated2 = frontmatter.load(str(dir2 / "index.md"))
    updated3 = frontmatter.load(str(dir3 / "index.md"))

    assert "2025-02-25-old-mans-war" in updated1["related_reads"]
    assert "2006-11-26-old-mans-war" in updated2["related_reads"]
    assert "related_reads" not in updated3.metadata
    assert linked == 2


def test_detect_and_link_rereads_no_duplicates(tmp_path):
    """Does not add duplicate slugs to related_reads if already linked."""
    content_dir = tmp_path / "content" / "books"

    dir1 = content_dir / "2006-11-26-old-mans-war"
    dir1.mkdir(parents=True)
    post1 = frontmatter.Post(
        content="First read.",
        title="Old Man's War",
        date="2006-11-26T00:00:00-08:00",
        goodreads_work_id="50700",
        related_reads=["2025-02-25-old-mans-war"],
    )
    (dir1 / "index.md").write_text(frontmatter.dumps(post1), encoding="utf-8")

    dir2 = content_dir / "2025-02-25-old-mans-war"
    dir2.mkdir(parents=True)
    post2 = frontmatter.Post(
        content="Re-read.",
        title="Old Man's War",
        date="2025-02-25T00:00:00-08:00",
        goodreads_work_id="50700",
        related_reads=["2006-11-26-old-mans-war"],
    )
    (dir2 / "index.md").write_text(frontmatter.dumps(post2), encoding="utf-8")

    data_dir = tmp_path / "data/books"
    data_dir.mkdir(parents=True)
    for folder, post in ((dir1, post1), (dir2, post2)):
        (data_dir / f"{folder.name}.yaml").write_text(yaml.safe_dump({"read_at": post["date"]}))

    linked = detect_and_link_rereads(content_dir=str(content_dir), data_dir=str(data_dir))

    updated1 = frontmatter.load(str(dir1 / "index.md"))
    assert updated1["related_reads"] == ["2025-02-25-old-mans-war"]
    assert linked == 0


def test_backfill_ignores_shelves(tmp_path):
    data_dir = tmp_path / "data" / "books"
    data_dir.mkdir(parents=True)
    data_file = data_dir / "2025-02-25-old-mans-war.yaml"
    data = {
        "work": {"id": "50700"},
        "popular_shelves": {
            "shelf": [
                {"@name": "to-read", "@count": "279892"},
                {"@name": "re-read", "@count": "51"},
            ]
        },
    }
    with open(data_file, "w") as f:
        yaml.safe_dump(data, f)

    content_dir = tmp_path / "content" / "books" / "2025-02-25-old-mans-war"
    content_dir.mkdir(parents=True)
    post = frontmatter.Post(content="Re-read.", title="Old Man's War", date="2025-02-25")
    (content_dir / "index.md").write_text(frontmatter.dumps(post), encoding="utf-8")

    backfill_work_ids(
        data_dir=str(data_dir),
        content_dir=str(tmp_path / "content" / "books"),
    )

    updated = frontmatter.load(str(content_dir / "index.md"))
    assert "is_reread" not in updated.metadata


def test_backfill_ignores_shelves_when_work_id_exists(tmp_path):
    data_dir = tmp_path / "data" / "books"
    data_dir.mkdir(parents=True)
    data_file = data_dir / "2025-02-25-old-mans-war.yaml"
    data = {
        "work": {"id": "50700"},
        "popular_shelves": {
            "shelf": [
                {"@name": "to-read", "@count": "279892"},
                {"@name": "re-read", "@count": "51"},
            ]
        },
    }
    with open(data_file, "w") as f:
        yaml.safe_dump(data, f)

    content_dir = tmp_path / "content" / "books" / "2025-02-25-old-mans-war"
    content_dir.mkdir(parents=True)
    post = frontmatter.Post(
        content="Re-read.",
        title="Old Man's War",
        goodreads_work_id="50700",
    )
    (content_dir / "index.md").write_text(frontmatter.dumps(post), encoding="utf-8")

    stats = backfill_work_ids(
        data_dir=str(data_dir),
        content_dir=str(tmp_path / "content" / "books"),
    )

    updated = frontmatter.load(str(content_dir / "index.md"))
    assert "is_reread" not in updated.metadata
    assert stats["skipped"] == 1


def test_remove_same_day_and_date_added_links(tmp_path):
    data = tmp_path / "data"
    content = tmp_path / "content"
    data.mkdir()
    day = "2026-06-29T00:00:00-07:00"
    for slug, date, finish in [
        ("galileo-1", day, day),
        ("galileo-3", day, day),
        ("undated", "2008-01-13T16:34:16-08:00", ""),
    ]:
        post = frontmatter.Post("Preserve me.", date=date, goodreads_work_id="13558363",
                                related_reads=["galileo-1" if slug != "galileo-1" else "galileo-3"])
        (content / slug).mkdir(parents=True)
        (content / slug / "index.md").write_text(frontmatter.dumps(post))
        (data / f"{slug}.yaml").write_text(yaml.safe_dump({"read_at": finish}))

    assert detect_and_link_rereads(str(content), str(data)) == 3
    assert detect_and_link_rereads(str(content), str(data)) == 0
    for path in content.glob("*/index.md"):
        post = frontmatter.load(path)
        assert "related_reads" not in post.metadata
        assert post.content == "Preserve me."


def test_strip_community_badge_preserves_the_post(tmp_path):
    from strip_is_reread import strip_is_reread

    bundle = tmp_path / "hyperion"
    bundle.mkdir()
    path = bundle / "index.md"
    post = frontmatter.Post("Keep me.", title="Hyperion", is_reread=True, related_reads=["another"])
    path.write_text(frontmatter.dumps(post))
    assert strip_is_reread(str(tmp_path)) == 1
    assert strip_is_reread(str(tmp_path)) == 0
    updated = frontmatter.load(path)
    assert updated.metadata == {"title": "Hyperion", "related_reads": ["another"]}
    assert updated.content == "Keep me."
