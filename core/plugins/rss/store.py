"""讯脉私有库。每次调用独占一个连接，不跨线程传递 SQLite 对象。"""
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from ...file_backup import set_secret_permissions

_SCHEMA = """
CREATE TABLE IF NOT EXISTS feeds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    url TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL DEFAULT '',
    source_title TEXT NOT NULL DEFAULT '',
    group_name TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1,
    etag TEXT NOT NULL DEFAULT '',
    modified TEXT NOT NULL DEFAULT '',
    last_checked INTEGER NOT NULL DEFAULT 0,
    last_error TEXT NOT NULL DEFAULT '',
    revision INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS articles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    feed_id INTEGER NOT NULL REFERENCES feeds(id) ON DELETE CASCADE,
    uid TEXT NOT NULL,
    title TEXT NOT NULL,
    link TEXT NOT NULL,
    body TEXT NOT NULL,
    published INTEGER NOT NULL,
    is_read INTEGER NOT NULL DEFAULT 0,
    UNIQUE(feed_id, uid)
);
CREATE INDEX IF NOT EXISTS article_date ON articles(published DESC, id DESC);
CREATE INDEX IF NOT EXISTS feed_date ON articles(feed_id, published DESC, id DESC);
CREATE INDEX IF NOT EXISTS feed_unread ON articles(feed_id) WHERE is_read=0;
PRAGMA user_version=1;
"""


@contextmanager
def connect(path: Path, write=False):
    """空库查询和预览只使用内存。写事务包括校验，网络等待期间不持锁。"""
    if write:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    exists = path.exists()
    uri = path.absolute().as_uri() + ('?mode=rwc' if write else '?mode=ro')
    db = sqlite3.connect(uri if exists or write else ':memory:', uri=True)
    try:
        if write and not exists:
            set_secret_permissions(str(path))
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        version = db.execute('PRAGMA user_version').fetchone()[0]
        if version == 0 and (write or not exists):
            db.executescript('BEGIN IMMEDIATE;\n' + _SCHEMA + 'COMMIT;')
        elif version != 1:
            raise ValueError('Unsupported RSS database version')
        with db:
            if write:
                db.execute('BEGIN IMMEDIATE')
            yield db
    finally:
        db.close()
