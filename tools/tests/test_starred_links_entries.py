# ABOUTME: Behavior tests for how grab_starred_links classifies feed entries.
# ABOUTME: An entry that can never become a post must not fail the cron run.
import importlib
import sys

import feedparser
import pytest


@pytest.fixture
def links(tmp_path, monkeypatch):
    """Import grab_starred_links with placeholder credentials in a temp dir."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "placeholder")
    monkeypatch.setenv("FIRECRAWL_API_KEY", "placeholder")
    monkeypatch.setenv("OPENAI_MODEL", "placeholder-model")
    monkeypatch.setenv("LINKS_RSS_URL", "https://feed.invalid/starred.xml")
    monkeypatch.setenv("LINKS_HUGO_CONTENT_DIR", str(tmp_path / "links"))
    (tmp_path / "links").mkdir()
    sys.modules.pop("grab_starred_links", None)
    module = importlib.import_module("grab_starred_links")
    # No network: the scrape returns nothing, so no tagging call is made.
    monkeypatch.setattr(module, "scrape_url", lambda url: "")
    yield module
    module.cache.close()
    sys.modules.pop("grab_starred_links", None)


def entry(title, link):
    # Both dates are set: feedparser warns when it has to map one to the other.
    when = "Fri, 11 Dec 2026 15:00:00 GMT"
    return feedparser.FeedParserDict(title=title, link=link, published=when, updated=when)


UNTITLED = entry("", "https://www.manton.org/2026/12/11/you-could-cobble-together-separate.html")
TITLED = entry("Internet Friends", "https://xkcd.com/3180/")


def test_untitled_entry_is_skipped_not_an_error(links):
    assert links.create_hugo_post(UNTITLED) == "skipped"


def test_titled_entry_is_still_created(links, tmp_path):
    assert links.create_hugo_post(TITLED) == "created"
    assert len(list((tmp_path / "links").glob("*.md"))) == 1


def test_run_with_only_an_untitled_entry_succeeds(links, monkeypatch):
    feed = feedparser.FeedParserDict(entries=[UNTITLED])
    monkeypatch.setattr(links, "fetch_rss_feed", lambda url: feed)
    assert links.main() == 0


def test_run_fails_when_every_attempted_write_fails(links, monkeypatch, tmp_path):
    (tmp_path / "links").rmdir()
    feed = feedparser.FeedParserDict(entries=[TITLED])
    monkeypatch.setattr(links, "fetch_rss_feed", lambda url: feed)
    assert links.main() == 1


def parsed_item(title_xml, description_html):
    """Parse one RSS item with feedparser, as the cron does with the real feed."""
    rss = f"""<?xml version="1.0"?>
<rss version="2.0"><channel><title>Starred</title>
<item>{title_xml}
<link>https://www.manton.org/2026/12/11/you-could-cobble-together-separate.html</link>
<pubDate>Fri, 11 Dec 2026 15:00:00 GMT</pubDate>
<description><![CDATA[{description_html}]]></description>
</item></channel></rss>"""
    return feedparser.parse(rss).entries[0]


BODY = (
    "<p>You could cobble together separate apps &amp; services for this, "
    'but <a href="https://example.com/x">one tool</a> is simpler.</p>'
)


def test_untitled_entry_takes_its_title_from_the_body_text(links, tmp_path):
    assert links.create_hugo_post(parsed_item("", BODY)) == "created"
    (path,) = (tmp_path / "links").glob("*.md")
    post = links.frontmatter.load(path)
    assert post["title"] == "You could cobble together separate apps & services…"
    assert "you-could-cobble-together-separate-apps-services" in path.name


def test_short_body_becomes_the_whole_title_without_ellipsis(links, tmp_path):
    assert links.create_hugo_post(parsed_item("<title></title>", "<p>Good  morning.</p>")) == "created"
    (path,) = (tmp_path / "links").glob("*.md")
    assert links.frontmatter.load(path)["title"] == "Good morning."


def test_feed_title_wins_over_body_text(links, tmp_path):
    assert links.create_hugo_post(parsed_item("<title>Real Title</title>", BODY)) == "created"
    (path,) = (tmp_path / "links").glob("*.md")
    assert links.frontmatter.load(path)["title"] == "Real Title"


def test_untitled_entry_with_markup_but_no_text_is_skipped(links, tmp_path):
    item = parsed_item("", '<p><img src="https://example.com/a.jpg"></p>')
    assert links.create_hugo_post(item) == "skipped"
    assert not list((tmp_path / "links").glob("*.md"))
