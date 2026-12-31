# ABOUTME: Shared utilities for note/micro-post processing across tools.
# ABOUTME: Contains content normalization, hashing, and note ID extraction.

import hashlib
import re
from urllib.parse import urlparse

from bs4 import BeautifulSoup


def normalize_url(url):
    """Match source URLs using the same spelling as the processed URL registry."""
    if not url:
        return ""
    parsed = urlparse(url)
    normalized = f"{parsed.scheme}://{parsed.netloc}{parsed.path}".rstrip('/').lower()
    if parsed.query:
        normalized += "?" + "&".join(sorted(parsed.query.split('&')))
    return normalized


def normalize_content(content):
    """
    Normalize whitespace and HTML while keeping image and link destinations.

    Used for duplicate detection across grab_micro_posts_fixed.py and
    deduplicate_notes.py. Changes here affect both scripts.

    Args:
        content (str): Content to normalize

    Returns:
        str: Normalized content
    """
    if "<" in content and ">" in content:
        soup = BeautifulSoup(content, "html.parser")
        for tag in soup.select("img[src], a[href]"):
            tag.insert_before(tag.get("src") or tag.get("href") or "")
        content = soup.get_text(" ")
    return " ".join(content.split())


def generate_content_hash(content, truncate=True):
    """
    Generate a SHA-1 hash of normalized content for duplicate detection.

    Args:
        content (str): Content to hash (will be normalized first)
        truncate (bool): If True, return 12-char hash; otherwise full 40-char

    Returns:
        str: SHA-1 hash of the normalized content
    """
    normalized = normalize_content(content)
    sha1 = hashlib.sha1()
    sha1.update(normalized.encode('utf-8'))
    if truncate:
        return sha1.hexdigest()[:12]
    return sha1.hexdigest()


def get_note_id_from_title(title):
    """
    Extract note ID from a title like "Note #123".

    Args:
        title (str): Title string

    Returns:
        int or None: Extracted note ID or None if not found
    """
    if not title:
        return None

    match = re.search(r'Note\s*#(\d+)', title)
    if match:
        return int(match.group(1))
    return None
