# ABOUTME: Persist expiring JSON for the link and historical book importers.
# ABOUTME: Keep the database separate from DiskCache files that contain Python objects.
import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path


class JsonCache:
    def __init__(self, directory):
        self.path = Path(directory).resolve() / "responses.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.hits = self.misses = 0
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS responses "
                "(key TEXT PRIMARY KEY, value TEXT NOT NULL, expires REAL NOT NULL)"
            )
            db.execute("CREATE INDEX IF NOT EXISTS expiry ON responses(expires)")

    def get(self, key):
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(
                "SELECT value FROM responses WHERE key = ? AND expires > ?",
                (key, time.time()),
            ).fetchone()
        if row:
            try:
                value = json.loads(row[0])
            except (TypeError, ValueError, RecursionError):
                # A damaged entry is a miss. The next successful fetch replaces it.
                pass
            else:
                self.hits += 1
                return value
        self.misses += 1
        return None

    def set(self, key, value, *, expire):
        text = json.dumps(value, allow_nan=False)
        now = time.time()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM responses WHERE expires <= ?", (now,))
            db.execute(
                "INSERT OR REPLACE INTO responses (key, value, expires) VALUES (?, ?, ?)",
                (key, text, now + expire),
            )

    def stats(self):
        return self.hits, self.misses
