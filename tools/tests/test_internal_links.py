# ABOUTME: Exercise the built-site link check against real HTML and files.
# ABOUTME: Cover broken historical URLs and working local, encoded and external links.
from check_internal_links import check_links


def test_internal_targets(tmp_path):
    posts = tmp_path / "posts"
    posts.mkdir()
    (posts / "index.html").write_text('<li id="year-2003">2003</li>')
    (tmp_path / "two words.jpg").write_bytes(b"photo")
    page = tmp_path / "index.html"
    page.write_text("""
        <a href="/posts/#year-2003">2003</a>
        <a href="https://harper.blog/posts/?page=1">Archive</a>
        <a href="https://example.org/photolog">External</a>
        <img src="/two%20words.jpg">
    """)
    assert check_links(tmp_path) == []
    page.write_text("""
        <a href=/photolog.php>photolog</a>
        <img src="https://harper.blog/images/Peace-Logo.jpg">
        <a href="/posts/#year-2009">2009</a>
    """)
    problems = check_links(tmp_path)
    assert len(problems) == 3
    for path in ("/photolog.php", "/images/Peace-Logo.jpg", "#year-2009"):
        assert any(path in problem for problem in problems)
