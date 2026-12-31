# ABOUTME: Import JSON feed entries as Hugo note bundles.
# ABOUTME: Publish complete bundles before recording their source URLs.
import hashlib
import json
import logging
import os
import re
import tempfile
from pathlib import Path
from datetime import UTC, datetime
from functools import lru_cache
from urllib.parse import urljoin, urlparse

import frontmatter
import html2text
import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from slugify import slugify

from book_files import write_frontmatter_file
from note_utils import generate_content_hash, normalize_url, get_note_id_from_title

# Load environment variables from .env file if it exists
load_dotenv()

# Centralized logging configuration
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler()
    ]
)

# Registry files will be stored in the data directory
URL_REGISTRY_FILENAME = "processed_urls.json"
CONTENT_REGISTRY_FILENAME = "processed_content_hashes.json"

# Network safety: cap how long we wait for feeds and how large an image can be.
HTTP_TIMEOUT = 30
MAX_IMAGE_BYTES = 10 * 1024 * 1024


def parse_feed_date(value):
    """Parse a feed date string into a timezone-aware UTC datetime.

    Accepts ISO 8601 strings with or without a UTC offset. Naive strings (no
    offset) are assumed to be UTC. Unparseable or missing values fall back to
    the current UTC time so a single malformed entry can't crash the whole run.

    Args:
        value (str | None): The raw date_published value from a feed entry.

    Returns:
        datetime: Always timezone-aware, in UTC.
    """
    if value is None:
        return datetime.now(UTC)
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None:
            # Naive datetime — feed didn't include an offset; treat as UTC.
            dt = dt.replace(tzinfo=UTC)
        return dt
    except (ValueError, TypeError):
        logging.warning(f"Unparseable feed date '{value}', substituting current UTC time")
        return datetime.now(UTC)


class RegistryCorruptError(RuntimeError):
    """Raised when a registry file exists but cannot be parsed as JSON.

    A missing registry is fine (first run). A present-but-unreadable registry
    must abort — silently resetting would recreate every historical note.
    """


class RegistryWriteError(RuntimeError):
    """Stop the batch until both registries can record completed bundles."""


def strip_html(html_string):
    """
    Convert HTML to plain text.
    
    Args:
        html_string (str): HTML content
        
    Returns:
        str: Plain text without HTML tags
    """
    if "<" not in html_string:
        return html_string
    return BeautifulSoup(html_string, "html.parser").get_text()


def download_json_feed(url):
    """
    Download and parse JSON feed from URL.
    
    Args:
        url (str): Feed URL
        
    Returns:
        dict: Parsed JSON feed
        
    Raises:
        requests.RequestException: If download fails
    """
    try:
        response = requests.get(url, timeout=HTTP_TIMEOUT)
        response.raise_for_status()
        return response.json()
    except requests.RequestException as e:
        logging.error(f"Failed to download JSON feed: {e}")
        raise


def html_to_markdown(html_content):
    """
    Convert HTML to Markdown.

    Args:
        html_content (str): HTML content

    Returns:
        str: Markdown content
    """
    h = html2text.HTML2Text()
    h.wrap_links = False
    h.body_width = 0  # Disable line wrapping
    result = h.handle(html_content)
    # html2text decodes HTML entities in text nodes, so entity-encoded tags like
    # &lt;script&gt; become <script> in the output. Escape any remaining angle-bracket
    # sequences that look like HTML tags so goldmark (unsafe=true) can't execute them.
    result = re.sub(r'<(/?)([a-zA-Z][^>]*)>', lambda m: f'&lt;{m.group(1)}{m.group(2)}&gt;', result)
    return result


def download_image(url, output_path):
    """
    Download an image from URL to local file.

    Rejects non-image content types and aborts if the download exceeds
    MAX_IMAGE_BYTES to prevent poisoning the build with untrusted blobs.
    Uses a temp file in the same directory so a failed download never leaves
    a partial file at output_path.

    Args:
        url (str): Image URL
        output_path (str): Local path to save image

    Returns:
        bool: True if successful, False otherwise
    """
    tmp_path = None
    try:
        response = requests.get(url, timeout=HTTP_TIMEOUT, stream=True)
        response.raise_for_status()
        content_type = response.headers.get("Content-Type", "")
        if not content_type.startswith("image/"):
            logging.warning(f"Skipping non-image response for {url}: Content-Type={content_type!r}")
            response.close()
            return False
        output_dir = os.path.dirname(os.path.abspath(output_path))
        tmp_fd, tmp_path = tempfile.mkstemp(dir=output_dir)
        total = 0
        with os.fdopen(tmp_fd, "wb") as f:
            for chunk in response.iter_content(chunk_size=65536):
                total += len(chunk)
                if total > MAX_IMAGE_BYTES:
                    logging.warning(f"Image too large (>{MAX_IMAGE_BYTES} bytes), aborting: {url}")
                    response.close()
                    os.unlink(tmp_path)
                    tmp_path = None
                    return False
                f.write(chunk)
        os.replace(tmp_path, output_path)
        tmp_path = None
        return True
    except requests.RequestException as e:
        logging.error(f"Failed to download image from {url}: {e}")
        return False
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.unlink(tmp_path)


def process_images(content, post_dir, base_url=None):
    """
    Process images in markdown content.

    Args:
        content (str): Markdown content
        post_dir (str): Directory to save images
        base_url (str, optional): Base URL to resolve relative image URLs

    Returns:
        str: Updated content with local image references
    """
    img_pattern = re.compile(r'!\[([^\]]*)\]\(([^)]+)\)')
    img_matches = img_pattern.findall(content)

    for i, (alt_text, img_url) in enumerate(img_matches):
        # Resolve relative URLs to absolute URLs
        resolved_url = img_url
        if base_url and not img_url.startswith(('http://', 'https://', '//')):
            resolved_url = urljoin(base_url, img_url)
            logging.debug(f"Resolved relative URL '{img_url}' to '{resolved_url}'")

        parsed_url = urlparse(resolved_url)
        file_extension = os.path.splitext(parsed_url.path)[1]
        if not file_extension:
            file_extension = '.jpg'  # Default to .jpg if no extension is found
        local_img_path = f'image_{i + 1}{file_extension}'
        full_img_path = os.path.join(post_dir, local_img_path)
        if download_image(resolved_url, full_img_path):
            # Remove the image from the content
            content = content.replace(f'![{alt_text}]({img_url})', '')

    # Remove any empty lines left after removing images
    content = re.sub(r'\n\s*\n', '\n\n', content)
    return content.strip()


def generate_hash(content):
    """
    Generate a 12-character SHA-1 hash of the content.
    
    Args:
        content (str): Content to hash
        
    Returns:
        str: 12-character hash
    """
    sha1 = hashlib.sha1()
    sha1.update(content.encode('utf-8'))
    return sha1.hexdigest()[:12]


def load_url_registry(data_dir):
    """
    Load the URL registry from data directory.
    
    Args:
        data_dir (str): Data directory path
        
    Returns:
        dict: Dictionary with processed URLs and their timestamps
    """
    registry_path = os.path.join(data_dir, URL_REGISTRY_FILENAME)
    if os.path.exists(registry_path):
        try:
            with open(registry_path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError) as e:
            logging.error(f"Error loading URL registry: {e}")
            raise RegistryCorruptError(
                f"{registry_path}: {e} — refusing to run with an empty registry (would recreate existing notes)"
            ) from e
    return {}


def save_url_registry(registry, data_dir):
    """
    Save URL registry to data directory (atomic write via temp file + os.replace).

    Args:
        registry (dict): URL registry
        data_dir (str): Data directory path
    """
    registry_path = os.path.join(data_dir, URL_REGISTRY_FILENAME)
    try:
        fd, tmp_path = tempfile.mkstemp(dir=data_dir, prefix=URL_REGISTRY_FILENAME + ".tmp")
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump(registry, f, indent=2)
            os.replace(tmp_path, registry_path)
        except Exception:
            os.unlink(tmp_path)
            raise
    except OSError as e:
        raise RegistryWriteError(f"Error saving URL registry: {e}") from e


def load_content_registry(data_dir):
    """
    Load the content hash registry from data directory.
    
    Args:
        data_dir (str): Data directory path
        
    Returns:
        dict: Dictionary with content hashes and their metadata
    """
    registry_path = os.path.join(data_dir, CONTENT_REGISTRY_FILENAME)
    if os.path.exists(registry_path):
        try:
            with open(registry_path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError) as e:
            logging.error(f"Error loading content registry: {e}")
            raise RegistryCorruptError(
                f"{registry_path}: {e} — refusing to run with an empty registry (would recreate existing notes)"
            ) from e
    return {}


def save_content_registry(registry, data_dir):
    """
    Save content hash registry to data directory (atomic write via temp file + os.replace).

    Args:
        registry (dict): Content hash registry
        data_dir (str): Data directory path
    """
    registry_path = os.path.join(data_dir, CONTENT_REGISTRY_FILENAME)
    try:
        fd, tmp_path = tempfile.mkstemp(dir=data_dir, prefix=CONTENT_REGISTRY_FILENAME + ".tmp")
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump(registry, f, indent=2)
            os.replace(tmp_path, registry_path)
        except Exception:
            os.unlink(tmp_path)
            raise
    except OSError as e:
        raise RegistryWriteError(f"Error saving content registry: {e}") from e


def is_duplicate_content(content, hugo_content_dir, content_registry=None):
    """Look up an exact content match without treating empty bodies as copies."""
    content_hash = generate_content_hash(content)
    if content_registry and content_hash in content_registry:
        path = content_registry[content_hash].get("path")
        if path and Path(path).is_file():
            return True, path
    for file_path in Path(hugo_content_dir).glob("*/index.md"):
        try:
            post = frontmatter.load(file_path)
        except (OSError, ValueError) as error:
            logging.warning("Cannot read %s: %s", file_path, error)
            continue
        if post.content and generate_content_hash(post.content) == content_hash:
            return True, str(file_path)
    return False, None


ARCHIVAL_FEED_URL = "https://raw.githubusercontent.com/harperreed/harper.micro.blog/refs/heads/main/feed.json"


@lru_cache(maxsize=1)
def get_archival_feed():
    """
    Fetch and cache the archival feed.
    
    Returns:
        dict: Parsed JSON feed or None if fetch fails
    """
    try:
        response = requests.get(ARCHIVAL_FEED_URL, timeout=HTTP_TIMEOUT)
        response.raise_for_status()
        return response.json()
    except Exception as e:
        logging.error(f"Failed to fetch archival feed: {e}")
        return None


def scan_existing_notes(hugo_content_dir, *, sources=None):
    """
    Scan the content directory for existing notes and build indexes.
    
    Args:
        hugo_content_dir (str): Content directory
        
    Returns:
        tuple: (highest_note_id, note_id_map, existing_note_ids)
            - highest_note_id: Highest note ID found
            - note_id_map: Dictionary mapping note IDs to file paths
            - existing_note_ids: Set of all note IDs found
    """
    note_id_map = {}
    existing_note_ids = set()

    # Only direct children are note bundles. Nested staging files are unpublished.
    for file_path in Path(hugo_content_dir).glob("*/index.md"):
        try:
            post = frontmatter.load(file_path)
        except Exception as error:
            logging.error("Error reading file %s: %s", file_path, error)
            continue
        if sources is not None and post.get("original_url"):
            sources[normalize_url(post["original_url"])] = file_path
        note_id = get_note_id_from_title(post.get("title"))
        if note_id is not None:
            note_id_map[note_id] = str(file_path)
            existing_note_ids.add(note_id)
        translation_key = post.get("translationKey") or ""
        if translation_key.startswith("note-") and translation_key[5:].isdigit():
            existing_note_ids.add(int(translation_key[5:]))

    highest_note_id = max(existing_note_ids, default=0)
    return highest_note_id, note_id_map, existing_note_ids


def get_highest_note_id(hugo_content_dir):
    """
    Find the highest note ID from existing posts.
    
    Args:
        hugo_content_dir (str): Content directory
        
    Returns:
        int: Highest note ID
    """
    highest_id, _, _ = scan_existing_notes(hugo_content_dir)
    return highest_id


def create_description(content, max_length=160):
    """
    Create a short description from content.
    
    Args:
        content (str): Source content
        max_length (int): Maximum description length
        
    Returns:
        str: Truncated description
    """
    # Strip markdown syntax
    clean_content = re.sub(r'[#*`_~\[\]\(\)!]', '', content)
    # Normalize whitespace
    clean_content = ' '.join(clean_content.split())
    # Truncate and add ellipsis if needed
    if len(clean_content) > max_length:
        return clean_content[:max_length-3] + '...'
    return clean_content


def validate_note_body(content, bundle):
    images = list(bundle.glob("image_*"))
    if not content.strip() and not images:
        raise ValueError(f"incomplete note: empty body in {bundle}")
    if any(not image.is_file() or not image.stat().st_size for image in images):
        raise ValueError(f"incomplete note: empty image in {bundle}")


def create_hugo_content(entry, output_dir, url_registry, content_registry, data_dir, next_note_id, *, sources=None):
    """
    Create a Hugo content post from a feed entry.
    
    Args:
        entry (dict): Feed entry
        output_dir (str): Output directory
        url_registry (dict): Registry of processed URLs
        content_registry (dict): Registry of processed content hashes
        data_dir (str): Data directory path
        next_note_id (int): Next note ID to assign; the caller computes it once
            from the notes pre-scan and increments it per created note.

    Returns:
        bool: True if post was created, False otherwise
    """
    sub_title = entry.get('title', "Untitled")
    content = entry.get('content_text') or entry.get('content_html', '')
    post_url = entry.get('url', '')
    normalized_url = normalize_url(post_url)
    if not normalized_url or normalized_url in url_registry:
        return False

    date = parse_feed_date(entry.get('date_published'))
    # Generate a robust content hash for duplicate detection
    pure_content_hash = generate_content_hash(content)
    
    # Generate a unique file hash that includes URL, date, and content
    hash_input = f"{normalized_url}|{date.isoformat()}|{pure_content_hash}"
    file_hash = generate_hash(hash_input)
    
    content_text = strip_html(content)
    slug = slugify(content_text[:50])  # Limit slug length
    
    base_filename = f"{date.strftime('%Y-%m-%d')}_{file_hash}_{slug[:30]}"
    post_dir = os.path.join(output_dir, base_filename)
    
    if sources is None:
        sources = {}
        scan_existing_notes(output_dir, sources=sources)
    existing = sources.get(normalized_url)
    file_path = existing or Path(post_dir) / "index.md"
    if existing:
        post = frontmatter.load(file_path)
        if not post.get("date") or not post.get("title"):
            raise ValueError(f"incomplete note: {file_path}")
        validate_note_body(post.content, file_path.parent)
        post_id = get_note_id_from_title(post["title"])
    else:
        # Publish in one rename. An empty directory left by an interrupted import
        # can be replaced, but a non-empty bundle must never be overwritten.
        if file_path.parent.is_dir() and any(file_path.parent.iterdir()):
            raise ValueError(f"incomplete or conflicting note: {file_path.parent}")
        post_id = next_note_id
        # Keep unfinished downloads outside the directory staged by the workflow.
        with tempfile.TemporaryDirectory(dir=Path(output_dir).parent, prefix=".note-") as stage:
            bundle = Path(stage) / "bundle"
            bundle.mkdir()
            if '<' in content and '>' in content:
                content = html_to_markdown(content)
            content = process_images(content, bundle, base_url=post_url)
            validate_note_body(content, bundle)
            # Feed bodies must never be parsed as front matter.
            post = frontmatter.Post(
                content,
                title=f"Note #{post_id}",
                sub_title=sub_title,
                description=create_description(content),
                date=date,
                draft=False,
                original_url=post_url,
                translationKey=f"note-{post_id}",
                content_hash=pure_content_hash,
            )
            write_frontmatter_file(post, bundle / "index.md")
            bundle.rename(file_path.parent)
        logging.info("Created new post: %s with Note ID: %s", file_path, post_id)

    # The URL registry is the commit marker. A retry can recover a complete
    # bundle from its source URL even when its filename or feed date changed.
    # Keep the first representative when several sources share a body.
    published_hash = post.get("content_hash") or generate_content_hash(post.content)
    content_registry.setdefault(published_hash, {
        'path': str(file_path),
        'url': post['original_url'],
        'date': post["date"].isoformat() if isinstance(post["date"], datetime) else str(post["date"]),
        'note_id': post_id,
    })
    save_content_registry(content_registry, data_dir)
    url_registry[normalized_url] = datetime.now(UTC).isoformat()
    save_url_registry(url_registry, data_dir)
    return existing is None


def main():
    """Main function to process microblog entries. Returns 0 on success, 1 on failure."""
    import argparse

    # Set up command line arguments
    parser = argparse.ArgumentParser(description='Process microblog entries and create Hugo content')
    parser.add_argument('--check-archive', action='store_true',
                        help='Check the archive for missing posts and import them')
    parser.add_argument('--verbose', '-v', action='store_true',
                        help='Enable verbose logging')
    args = parser.parse_args()

    # Set logging level based on verbosity
    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)
        logging.info("Verbose logging enabled")

    json_feed_url = os.getenv('NOTES_JSON_FEED_URL')
    hugo_content_dir = os.getenv('NOTES_HUGO_CONTENT_DIR')

    if not json_feed_url or not hugo_content_dir:
        logging.error("NOTES_JSON_FEED_URL and NOTES_HUGO_CONTENT_DIR must be set in the .env file")
        return 1

    hugo_data_dir = os.getenv('NOTES_HUGO_DATA_DIR', os.path.join(os.path.dirname(hugo_content_dir), 'data', 'notes'))

    # Create directories if they don't exist
    os.makedirs(hugo_content_dir, exist_ok=True)
    os.makedirs(hugo_data_dir, exist_ok=True)

    # Load registries
    try:
        url_registry = load_url_registry(hugo_data_dir)
        content_registry = load_content_registry(hugo_data_dir)
    except RegistryCorruptError as e:
        logging.error(f"Registry corrupt, aborting: {e}")
        return 1
    logging.info(f"Loaded {len(url_registry)} entries from URL registry")
    logging.info(f"Loaded {len(content_registry)} entries from content registry")
    
    # Scan existing notes to build indexes
    sources = {}
    highest_note_id, _, existing_note_ids = scan_existing_notes(hugo_content_dir, sources=sources)
    logging.info(f"Found {len(existing_note_ids)} existing notes with IDs, highest ID: {highest_note_id}")

    try:
        # Download feed
        feed_data = download_json_feed(json_feed_url)
        if not isinstance(feed_data, dict) or not isinstance(feed_data.get("items"), list):
            logging.error("Expected a JSON feed with an items list")
            return 1
        
        # If --check-archive flag is used, also fetch the archival feed
        archival_items = []
        if args.check_archive:
            logging.info("Checking archive for missing posts...")
            archive_feed = get_archival_feed()
            if isinstance(archive_feed, dict) and isinstance(archive_feed.get("items"), list):
                archival_items = archive_feed.get('items', [])
                logging.info(f"Found {len(archival_items)} posts in the archive")
                
                # Analyze archive for missing post IDs
                archive_ids = {}
                for item in archival_items:
                    item_id_str = item.get('id', '').split('/')[-1]
                    if item_id_str and item_id_str.isdigit():
                        archive_ids[int(item_id_str)] = item
                
                # Check which IDs from the archive are missing in our content
                missing_ids = set(archive_ids.keys()) - existing_note_ids
                if missing_ids:
                    logging.info(f"Found {len(missing_ids)} missing post IDs: {sorted(missing_ids)}")
                else:
                    logging.info("No missing posts by ID detected")
            else:
                logging.error("Expected an archive feed with an items list")
                return 1
        
        # Combine items if necessary
        all_items = list(feed_data.get('items', []))
        if args.check_archive and archival_items:
            # Track IDs we've already seen to avoid duplicates
            seen_ids = set()
            for item in all_items:
                item_id = item.get('id', '').split('/')[-1]
                if item_id:
                    seen_ids.add(item_id)
            
            # Add archive items that aren't in the main feed
            archive_additions = 0
            for item in archival_items:
                item_id = item.get('id', '').split('/')[-1]
                # Add to feed if either:
                # 1. The ID isn't already in the feed
                # 2. The ID is missing from our existing content
                if item_id and (item_id not in seen_ids or 
                               (item_id.isdigit() and int(item_id) not in existing_note_ids)):
                    all_items.append(item)
                    archive_additions += 1
                    if item_id.isdigit() and int(item_id) not in existing_note_ids:
                        logging.info(f"Adding missing post with ID: {item_id}")
            
            logging.info(f"Added {archive_additions} missing posts from the archive")
            feed_data['items'] = all_items
            
        # Normalize dates once, including the fallback for missing or null dates.
        unique_entries = {}
        failures = 0
        for entry in feed_data["items"]:
            source = entry.get("url") if isinstance(entry, dict) else None
            if not isinstance(source, str) or not source.strip():
                logging.error("Skipping note without a source URL")
                failures += 1
                continue
            url = normalize_url(source)
            if url in url_registry:
                continue
            date = parse_feed_date(entry.get("date_published"))
            if url not in unique_entries or date > unique_entries[url][0]:
                unique_entries[url] = (date, dict(entry, date_published=date.isoformat()))

        sorted_entries = sorted(unique_entries.values(), key=lambda pair: pair[0])
        new_posts_created = 0
        next_note_id = highest_note_id + 1
        for _, entry in sorted_entries:
            try:
                created = create_hugo_content(
                    entry, hugo_content_dir, url_registry, content_registry, hugo_data_dir, next_note_id,
                    sources=sources,
                )
            except RegistryWriteError as error:
                logging.error("%s", error)
                return 1
            except (OSError, ValueError) as error:
                logging.error("Failed to import note: %s", error)
                failures += 1
                continue
            if created:
                new_posts_created += 1
                next_note_id += 1

        logging.info(f"Processed {len(sorted_entries)} entries.")
        logging.info(f"Created {new_posts_created} new posts.")
        logging.info(f"URL registry now contains {len(url_registry)} entries.")
        logging.info(f"Content registry now contains {len(content_registry)} entries.")
        return int(failures > 0 and new_posts_created == 0)

    except Exception as e:
        logging.error(f"Unexpected error: {e}")
        import traceback
        logging.error(traceback.format_exc())
        return 1


if __name__ == "__main__":
    import sys
    sys.exit(main())
