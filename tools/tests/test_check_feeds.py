# ABOUTME: Tests for the check_feeds.py feed-validity checker.
# ABOUTME: Exercises check_feed() for healthy/broken/empty XML and main() missing-feed guard.

import textwrap

HEALTHY_FEED = textwrap.dedent("""\
    <?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0">
      <channel>
        <title>Test Feed</title>
        <link>https://example.com</link>
        <lastBuildDate>Tue, 02 Jan 2024 00:00:00 +0000</lastBuildDate>
        <item>
          <title>Post One</title>
          <link>https://example.com/1</link>
          <pubDate>Mon, 01 Jan 2024 00:00:00 +0000</pubDate>
        </item>
        <item>
          <title>Post Two</title>
          <link>https://example.com/2</link>
          <pubDate>Tue, 02 Jan 2024 00:00:00 +0000</pubDate>
        </item>
      </channel>
    </rss>
""")

BROKEN_FEED = textwrap.dedent("""\
    <?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0">
      <channel>
        <title>Broken Feed</title>
        <item>
          <link>https://example.com/1</link>
    """)  # unclosed tag — not well-formed XML

EMPTY_FEED = textwrap.dedent("""\
    <?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0">
      <channel>
        <title>Empty Feed</title>
        <link>https://example.com</link>
      </channel>
    </rss>
""")  # zero <item> elements


def test_check_feed_healthy(tmp_path):
    """A well-formed feed with 2 items and valid dates returns no problems."""
    f = tmp_path / "index.xml"
    f.write_text(HEALTHY_FEED, encoding="utf-8")

    import check_feeds

    assert check_feeds.check_feed(f) == []


def test_check_feed_broken_xml(tmp_path):
    """An unclosed tag must produce a parse-error problem string."""
    f = tmp_path / "index.xml"
    f.write_text(BROKEN_FEED, encoding="utf-8")

    import check_feeds

    problems = check_feeds.check_feed(f)
    assert len(problems) >= 1
    assert "parse" in problems[0].lower() or "xml" in problems[0].lower()


def test_check_feed_empty_items(tmp_path):
    """A feed with zero <item> elements must report an item-count problem."""
    f = tmp_path / "index.xml"
    f.write_text(EMPTY_FEED, encoding="utf-8")

    import check_feeds

    problems = check_feeds.check_feed(f)
    assert len(problems) >= 1
    assert any("item" in p.lower() for p in problems)


def test_main_fails_when_feed_missing(tmp_path):
    """main() must return 1 when any expected feed file is absent."""
    import check_feeds

    # tmp_path has no feed files at all
    result = check_feeds.main([str(tmp_path)])
    assert result == 1


def test_rejects_stale_channel_and_zero_dates(tmp_path):
    import check_feeds

    f = tmp_path / "index.xml"
    f.write_text(HEALTHY_FEED.replace("Tue, 02 Jan 2024", "Mon, 04 Dec 2017", 1))
    assert any("lastBuildDate" in p for p in check_feeds.check_feed(f))
    f.write_text(HEALTHY_FEED.replace("Tue, 02 Jan 2024", "Mon, 01 Jan 0001"))
    assert any("pubDate" in p for p in check_feeds.check_feed(f))


def test_rejects_relative_images_and_candidates(tmp_path):
    import check_feeds

    f = tmp_path / "index.xml"
    body = """<description><![CDATA[<picture><source srcset="/a.webp 480w, /b.webp 768w">
        <img
          src="/b.jpeg"></picture>]]></description>"""
    f.write_text(HEALTHY_FEED.replace("</item>", body + "</item>", 1))
    problems = check_feeds.check_feed(f)
    assert any("srcset" in p for p in problems)
    assert any("src " in p for p in problems)
    f.write_text(
        f.read_text()
        .replace('"/', '"https://example.org/')
        .replace(", /", ", https://example.org/")
    )
    assert check_feeds.check_feed(f) == []


def test_site_checks_feed_pairs_and_discovery(tmp_path, capsys):
    import check_feeds

    feed = HEALTHY_FEED.replace("<title>Post One", "<guid>post</guid><title>Post One")
    for name in check_feeds.FEED_PATHS:
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(feed)
    page = tmp_path / "page"
    page.mkdir()
    (page / "index.xml").write_text(EMPTY_FEED)
    (page / "index.html").write_text('<a href="/page/index.xml">Old feed</a>')
    assert check_feeds.main([str(tmp_path)]) == 0
    (page / "index.html").write_text(
        '<link type="application/rss+xml" href="/page/index.xml">'
    )
    (tmp_path / "index.xml").write_text(feed.replace(">post<", ">note<"))
    (tmp_path / "es/notes/index.xml").write_text(EMPTY_FEED)
    assert check_feeds.main([str(tmp_path)]) == 1
    output = capsys.readouterr().out
    assert "advertises" in output
    assert "items differ" in output
    assert "no <item>" in output
