# Welcome to the Tools Repository! 🚀

This repository contains a suite of powerful tools designed to help you manage and process micro posts and starred links seamlessly. Created by [harperreed](https://github.com/harperreed), these tools allow you to convert, store, and manipulate data from various sources. Let's dive in! 🌟

## 📖 Summary of Project

This project comprises three primary scripts:

1. **grab_micro_posts_fixed.py**: This script downloads JSON feeds, converts HTML content to Markdown, and processes any images associated with the posts to ensure a smooth integration into a Hugo blog.
2. **grab_starred_links.py**: This script fetches RSS feeds of starred links and converts them into Markdown format suitable for Hugo.
3. **convert_posts_to_page_bundles.py**: This script converts posts in the `content/post` directory into page bundle directories, processes images in the markdown content, and updates the image paths.
4. **add_translation_keys.py**: This script adds or updates the translationKey in the frontmatter of Hugo content files, which is essential for multilingual content.

Additionally, the repository includes configuration files (like `pyproject.toml`) to manage dependencies and environment setup effectively.

## Reading log

Micro.blog's Finished Reading shelf supplies the blog. Run these commands from `tools/`.
Review the [bookshelf API](https://microblog.dev/api/books/) before changing the integration.

| Command | Effect |
| --- | --- |
| `uv run sync_goodreads.py backfill` | Count and classify every archived book offline. |
| `uv run sync_goodreads.py compare` | Compare candidates with Micro.blog without writing. |
| `uv run sync_goodreads.py plan --since YYYY-MM-DD` | Compare recent Goodreads finishes with all shelves without writing. |
| `uv run grab_read_books.py` | Read the finished shelf and generate local Hugo bundles. |

For a private review file, pass `--output` and a new path outside the repository to `backfill` or `compare`.
Keep original posts and URLs. Review missing ISBNs, dates, shelf conflicts and ambiguous editions before migration.
Create new blog pages only for finishes on or after the December 31, 2026 migration.
Match earlier entries by ISBN and finish day. Hold unmatched history for review.
If a Kindle record has no valid ISBN, use `microblog_isbn` only for a reviewed alternate edition.
Keep the original Goodreads fields intact.
Existing Micro.blog IDs still track corrections across the cutoff.
Before any bulk migration, back up the shelves. Verify one real write and rerun the comparison.
The backfill commands never write to Micro.blog.

### Scheduled imports

Verify the account and visible books before enabling publication. Every finished book can become public.
Use `MICROBLOG_TOKEN` with read access for shelf checks. Assigning books and saving dates require write access.
Set `BOOK_SYNC_FROM` to the first eligible finish day in repository variables after approving writes.
Leave it unset to skip forwarding. The shelf import runs independently on main.

The workflow checks the latest 200 Goodreads reviews with `GOODREADS_KEY`.
Each run forwards at most one new book. It skips existing shelf assignments and counts missing dates or ISBNs.
The blog can import without Goodreads. Matching Goodreads reviews can supply ratings, covers and summaries with `OPENAI_API_KEY`.
Keep the calendar day for midnight UTC finishes. Convert other timestamps to Chicago time.
Hold shelf entries without valid ISBNs for review. A matching title or Kindle identifier blocks automatic forwarding.
An edit to a known Micro.blog ID corrects the existing page.
Separate records with distinct dates can represent rereads. Removing a shelf entry leaves its archived page intact.

### Interrupted writes

The job pushes a digest of the ISBN and date to `tools/book_sync.json` before assigning a book.
It reads the shelf after each change. Only a confirmed date clears the pending entry.
If a pending write remains, inspect the shelf before retrying. The job never blindly resends the assignment.
If the date needs correction, fix it on Micro.blog. Rerun the workflow to verify it.
If the book left the feed or no assignment landed, reconcile the ledger manually after checking both sources.
Never clear a pending entry solely because the request timed out.

## 🔧 How to Use

### Prerequisites

Before using the tools, ensure you have the following installed:

- Python 3.12 or higher
- Dependencies defined in `pyproject.toml`.

### Setup

1. **Dependencies**

   All dependencies are specified in the `pyproject.toml` file and managed with uv.
   No additional installation steps are needed as scripts are run directly with `uv run`.

2. **Environment Variables**

   Create a `.env` file in your project directory to store your environment variables:

   ```
   NOTES_JSON_FEED_URL=your_json_feed_url_here
   NOTES_HUGO_CONTENT_DIR=your_hugo_content_directory_here
   LINKS_RSS_URL=your_rss_feed_url_here
   LINKS_HUGO_CONTENT_DIR=your_hugo_content_directory_here
   ```

3. **Run the Scripts**

   To fetch micro posts and convert them to Markdown, run:

   ```bash
   uv run tools/grab_micro_posts_fixed.py
   ```

   To fetch starred links and convert them to Markdown, run:

   ```bash
   uv run tools/grab_starred_links.py
   ```

   To convert posts to page bundles, run:

   ```bash
   uv run tools/convert_posts_to_page_bundles.py
   ```
   
   To add translation keys to Hugo content files, run:
   
   ```bash
   uv run tools/add_translation_keys.py /path/to/content/directory
   
   # Directories are processed recursively by default. To disable recursive processing:
   uv run tools/add_translation_keys.py --no-recursive /path/to/content/directory
   
   # To use UUIDs instead of titles for translation keys:
   uv run tools/add_translation_keys.py --uuid /path/to/content/directory
   
   # To run in dry-run mode (no changes):
   uv run tools/add_translation_keys.py --dry-run /path/to/content/directory
   ```

## 🛠️ Tech Info

- **Languages and Frameworks**: Python
- **Key Libraries**:
  - `requests`: For HTTP requests to fetch feeds.
  - `feedparser`: To parse RSS feeds.
  - `html2text`: To convert HTML to Markdown.
  - `python-dotenv`: For loading environment variables from the `.env` file.
  - `python-frontmatter`: For handling front matter in Markdown files.
  - `python-slugify`: To create URL-friendly slugs.
  - `logging`: For centralized logging configuration and error handling.

- **Directory Structure**:
  ```
  tools/
  ├── README.md
  ├── grab_micro_posts_fixed.py # Script to fetch and process micro posts
  ├── grab_starred_links.py     # Script to fetch and process starred links
  ├── convert_posts_to_page_bundles.py # Script to convert posts to page bundles
  ├── add_translation_keys.py   # Script to add translation keys to Hugo content
  ├── pyproject.toml            # Configuration file for project dependencies
  ```

## 📝 Logging and Error Handling

All scripts in this repository use the `logging` module for logging instead of print statements. A centralized logging configuration is set up at the beginning of each script. Errors are logged with appropriate severity levels (e.g., `logging.error`, `logging.warning`).

Comprehensive error handling is implemented in all scripts. Exceptions are caught and logged with detailed error messages. Retry mechanisms are added where appropriate to handle transient errors.

---

This README is your starting point for exploring the repository. If you have any questions or suggestions, feel free to reach out! Happy coding! 🎉
