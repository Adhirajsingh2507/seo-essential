"""sqlite cache: the same prompt is never paid for twice. Also stores GEO measurement history."""
import functools
import hashlib
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

DB = Path(os.environ.get("SEO_CACHE", Path.home() / ".cache" / "seo-essential" / "seo.db"))


def connect() -> sqlite3.Connection:
    DB.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB)
    c.execute("create table if not exists llm (key text primary key, value text)")
    c.execute("create table if not exists measure (date text, engine text, question text, cited int, mentioned int, urls text)")
    return c


def cached(fn):
    """Memoise fn's string result on disk. fn.uncached skips the cache (for measurement)."""

    @functools.wraps(fn)
    def wrap(*args, **kwargs):
        key = hashlib.sha256(json.dumps([fn.__module__, fn.__qualname__, args, kwargs],
                                        sort_keys=True, default=str).encode()).hexdigest()
        with closing(connect()) as c:
            row = c.execute("select value from llm where key = ?", (key,)).fetchone()
        if row:
            return row[0]
        value = fn(*args, **kwargs)
        with closing(connect()) as c, c:
            c.execute("insert or replace into llm values (?, ?)", (key, value))
        return value

    wrap.uncached = fn
    return wrap
