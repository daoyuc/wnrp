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
CREATE TABLE IF NOT EXISTS article_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    article_id INTEGER NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
    fingerprint TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    captured_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS article_versions_article ON article_versions(article_id, id);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_key TEXT NOT NULL UNIQUE,
    software TEXT NOT NULL DEFAULT '',
    version TEXT NOT NULL DEFAULT '',
    stage TEXT NOT NULL DEFAULT '',
    stage_rank INTEGER NOT NULL DEFAULT 0,
    title TEXT NOT NULL,
    state_json TEXT NOT NULL DEFAULT '{}',
    fingerprint TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    latest_published INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS events_latest ON events(latest_published DESC, id DESC);
CREATE TABLE IF NOT EXISTS event_articles (
    event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    article_id INTEGER NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
    software TEXT NOT NULL DEFAULT '',
    version TEXT NOT NULL DEFAULT '',
    stage TEXT NOT NULL DEFAULT '',
    stage_rank INTEGER NOT NULL DEFAULT 0,
    official INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(event_id, article_id)
);
CREATE INDEX IF NOT EXISTS event_articles_article ON event_articles(article_id);
CREATE TABLE IF NOT EXISTS event_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    fingerprint TEXT NOT NULL,
    state_json TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS event_snapshots_event ON event_snapshots(event_id, id);
CREATE TABLE IF NOT EXISTS event_states (
    event_id INTEGER PRIMARY KEY REFERENCES events(id) ON DELETE CASCADE,
    fingerprint TEXT NOT NULL,
    state_json TEXT NOT NULL,
    known_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS watch_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    condition TEXT NOT NULL,
    value TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    baseline_json TEXT NOT NULL DEFAULT '{}',
    created_at INTEGER NOT NULL,
    triggered_at INTEGER NOT NULL DEFAULT 0,
    checked_at INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS watch_rules_event ON watch_rules(event_id, status);
PRAGMA user_version=2;
"""


def _version(db):
    return db.execute('PRAGMA user_version').fetchone()[0]


@contextmanager
def connect(path: Path, write=False):
    """空库查询和预览只使用内存；旧版库首次打开自动升级到事件模型。"""
    if write:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    exists = path.exists()
    uri = path.absolute().as_uri() + ('?mode=rwc' if write else '?mode=ro')
    if not exists and not write:
        uri = ':memory:'
    elif exists and not write:
        probe = sqlite3.connect(uri, uri=True)
        try:
            old_version = _version(probe)
        finally:
            probe.close()
        if old_version == 1:
            uri = path.absolute().as_uri() + '?mode=rw'
    db = sqlite3.connect(uri, uri=uri.startswith('file:'))
    try:
        if write and not exists:
            set_secret_permissions(str(path))
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        version = _version(db)
        if version == 0 and (write or not exists):
            db.executescript('BEGIN IMMEDIATE;\n' + _SCHEMA + 'COMMIT;')
            version = 2
        elif version == 1:
            db.executescript('BEGIN IMMEDIATE;\n' + _SCHEMA + 'COMMIT;')
            from .engine import rebuild
            with db:
                rebuild(db)
            version = 2
        elif version != 2:
            raise ValueError('Unsupported RSS database version')
        with db:
            if write:
                db.execute('BEGIN IMMEDIATE')
            yield db
    finally:
        db.close()
