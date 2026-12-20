# ABOUTME: Behavior tests for scrape_url in grab_starred_links, which reads a
# ABOUTME: page's text through the real Exa SDK against a local stand-in server.
URL = "https://www.manton.org/2026/12/11/you-could-cobble-together-separate.html"
TEXT = "You could cobble together separate products for microblogging."


def test_scrape_returns_the_page_text(links, exa_stand_in):
    exa_stand_in.page(URL, TEXT)
    assert links.scrape_url(URL) == TEXT
    (request,) = exa_stand_in.requests
    assert request["urls"] == [URL]
    assert request["text"]


def test_scrape_reuses_the_cached_text(links, exa_stand_in):
    exa_stand_in.page(URL, TEXT)
    links.scrape_url(URL)
    assert links.scrape_url(URL) == TEXT
    assert len(exa_stand_in.requests) == 1


def test_page_exa_cannot_fetch_gives_empty_text_and_is_retried(links, exa_stand_in):
    exa_stand_in.unreachable(URL)
    assert links.scrape_url(URL) == ""
    exa_stand_in.page(URL, TEXT)
    assert links.scrape_url(URL) == TEXT


def test_exa_api_error_gives_empty_text(links, exa_stand_in):
    exa_stand_in.http_status = 401
    exa_stand_in.body = {"requestId": "stand-in", "error": "Invalid API key", "tag": "INVALID_API_KEY"}
    assert links.scrape_url(URL) == ""


def test_link_post_is_still_created_when_the_scrape_fails(links, exa_stand_in, tmp_path):
    import feedparser

    exa_stand_in.unreachable("https://xkcd.com/3180/")
    when = "Fri, 11 Dec 2026 15:00:00 GMT"
    entry = feedparser.FeedParserDict(
        title="Internet Friends", link="https://xkcd.com/3180/", published=when, updated=when
    )
    assert links.create_hugo_post(entry) == "created"
    (path,) = (tmp_path / "links").glob("*.md")
    assert "summary" not in links.frontmatter.load(path).metadata


def test_exa_reason_is_logged_when_a_page_has_no_text(links, exa_stand_in, caplog):
    exa_stand_in.unreachable(URL)
    with caplog.at_level("WARNING"):
        links.scrape_url(URL)
    assert "CRAWL_NOT_FOUND" in caplog.text
