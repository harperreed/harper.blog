# harper.blog

Dana Sigil works with Doctor Biz (Byline Champ).
Use the personal artifact host with the local agent label for Dana Sigil.
Use the `harper.blog` team collection. This solo task has no board.

## Publishing checks

- Run `make check` for Python tools, translations and color contrast.
- Run `cd tools && uv run pytest tests/test_microblog_books.py` for `microblog_books.py`, `sync_goodreads.py` and `grab_read_books.py`.
- Run `uv run --project tools tools/sync_goodreads.py backfill` for offline migration counts across `content/books` and `data/books`.
- Run `cd tools && uv run pytest tests/test_book_files.py` for atomic writes in `book_files.py`.
- Run `cd tools && uv run pytest tests/test_grab_read_books.py tests/test_backfill_goodreads_ids.py tests/test_import_cache.py` for both Goodreads importers, `book_reads.py`, `backfill_goodreads_ids.py` and `strip_is_reread.py`.
- Run `cd tools && uv run pytest tests/test_import_cache.py` for `import_cache.py`, `grab_starred_links.py` and `grab_read_books_historical.py`.
- After staging generated Markdown, run `uv run --project tools tools/check_generated.py` from the repository root.
  It checks the staged posts under `content/{books,links,music,notes}` before the four import workflows commit.
- Build with the pinned Hugo and `./scripts/build_with_random_theme.sh --destination <empty-dir> --minify -e production`.
  Use a temporary destination to protect any running preview.
- Run `uv run --project tools tools/check_feeds.py <built-dir>` for RSS templates, section lists, feed discovery and embedded images.
  Run `uv run --project tools tools/check_redirects.py <built-dir>` for `static/_redirects`.
  Run `uv run --project tools tools/check_internal_links.py <built-dir>` for HTML links, images and archive year anchors.
  Run `uv run --project tools tools/check_inline_styles.py` for inline styles in HTML layouts.
- Run `actionlint` on changed files in `.github/workflows/`.
- Run `uv run --no-project --python 3.12 tools/monitor_imports.py` to preview alerts against GitHub without writing.
  Run `cd tools && uv run pytest tests/test_monitor_imports.py` for the monitor and the four publishing schedules.
- Run `uv run --project tools tools/deduplicate_notes.py --notes-dir content/notes --dry-run` to review duplicate bundles without writing files.
