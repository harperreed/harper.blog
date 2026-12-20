# ABOUTME: Behavior tests for the grab_starred_links backfill, which adds tags
# ABOUTME: and a summary to link posts that were created without them.
import frontmatter
import pytest

URL = "https://xkcd.com/3338/"
TEXT = "A comic about friends you only know through the internet."


def write_post(links_dir, name, url=URL, **extra):
    post = frontmatter.Post("Internet Friends")
    post.metadata.update(
        {
            "title": "Internet Friends",
            "date": "2026-12-18T00:34:21+00:00",
            "draft": False,
            "original_url": url,
            "translationKey": url,
            **extra,
        }
    )
    path = links_dir / name
    path.write_text(frontmatter.dumps(post), encoding="utf-8")
    return path


@pytest.fixture
def tagger(links, monkeypatch):
    """Replace the OpenAI call; record the page text it was given."""
    seen = []

    def fake_tags(title, content):
        seen.append(content)
        return links.Tags(tags=["comics", "internet"], summary="A calm comic.")

    monkeypatch.setattr(links, "get_tags_summary", fake_tags)
    return seen


@pytest.fixture
def links_dir(tmp_path):
    return tmp_path / "links"


def test_backfill_adds_tags_and_summary_and_keeps_the_rest(links, exa_stand_in, tagger, links_dir):
    path = write_post(links_dir, "20261218-internet-friends-e6106c.md")
    before = frontmatter.load(path)
    exa_stand_in.page(URL, TEXT)

    assert links.backfill(since="20260801") == 0

    after = frontmatter.load(path)
    assert after["tags"] == ["comics", "internet"]
    assert after["summary"] == "A calm comic."
    assert tagger == [TEXT]
    assert after.content == before.content
    for key in before.metadata:
        assert after[key] == before[key]


def test_backfill_leaves_posts_that_have_tags_or_a_summary(links, exa_stand_in, tagger, links_dir):
    tagged = write_post(links_dir, "20261201-tagged-aaaaaa.md", tags=["kept"])
    summarized = write_post(links_dir, "20261202-summarized-bbbbbb.md", summary="Kept.")
    originals = [tagged.read_bytes(), summarized.read_bytes()]

    assert links.backfill(since="20260801") == 0

    assert [tagged.read_bytes(), summarized.read_bytes()] == originals
    assert exa_stand_in.requests == []


def test_backfill_ignores_posts_older_than_since(links, exa_stand_in, tagger, links_dir):
    old = write_post(links_dir, "20260731-old-cccccc.md")
    first_day = write_post(links_dir, "20260801-first-day-dddddd.md")
    original = old.read_bytes()
    exa_stand_in.page(URL, TEXT)

    assert links.backfill(since="20260801") == 0

    assert old.read_bytes() == original
    assert "tags" in frontmatter.load(first_day).metadata


def test_backfill_ignores_section_index_pages(links, exa_stand_in, tagger, links_dir):
    index = links_dir / "_index.md"
    index.write_text("---\ntitle: Links\n---\n", encoding="utf-8")

    assert links.backfill(since="20260801") == 0

    assert index.read_text(encoding="utf-8") == "---\ntitle: Links\n---\n"
    assert exa_stand_in.requests == []


def test_dry_run_changes_nothing_and_calls_nothing(links, exa_stand_in, tagger, links_dir):
    path = write_post(links_dir, "20261218-internet-friends-e6106c.md")
    original = path.read_bytes()

    assert links.backfill(since="20260801", dry_run=True) == 0

    assert path.read_bytes() == original
    assert exa_stand_in.requests == []
    assert tagger == []


def test_limit_caps_how_many_posts_are_attempted(links, exa_stand_in, tagger, links_dir):
    first = write_post(links_dir, "20261201-first-aaaaaa.md")
    second = write_post(links_dir, "20261202-second-bbbbbb.md")
    exa_stand_in.page(URL, TEXT)

    assert links.backfill(since="20260801", limit=1) == 0

    assert "tags" in frontmatter.load(first).metadata
    assert "tags" not in frontmatter.load(second).metadata


def test_post_is_untouched_and_run_fails_when_the_page_cannot_be_fetched(
    links, exa_stand_in, tagger, links_dir
):
    path = write_post(links_dir, "20261218-internet-friends-e6106c.md")
    original = path.read_bytes()
    exa_stand_in.unreachable(URL)

    assert links.backfill(since="20260801") == 1

    assert path.read_bytes() == original
    assert tagger == []


def test_post_is_untouched_when_tagging_fails(links, exa_stand_in, links_dir, monkeypatch):
    class BrokenOpenAI:
        def __getattr__(self, name):
            raise RuntimeError("OpenAI is unavailable")

    monkeypatch.setattr(links, "client", BrokenOpenAI())
    path = write_post(links_dir, "20261218-internet-friends-e6106c.md")
    original = path.read_bytes()
    exa_stand_in.page(URL, TEXT)

    assert links.backfill(since="20260801") == 1

    assert path.read_bytes() == original


def test_one_good_post_keeps_the_run_green_when_another_fails(
    links, exa_stand_in, tagger, links_dir, monkeypatch
):
    good = write_post(links_dir, "20261201-good-aaaaaa.md")
    write_post(links_dir, "20261202-bad-bbbbbb.md", url="https://gone.invalid/")
    monkeypatch.setattr(links, "scrape_url", lambda url: TEXT if url == URL else "")

    assert links.backfill(since="20260801") == 0

    assert "tags" in frontmatter.load(good).metadata
