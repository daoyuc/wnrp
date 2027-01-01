"""RSS 面板和 CLI 共用的同步服务。采集并发、落库串行，每个来源独立提交。"""
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

from ... import app_paths
from ...i18n import t
from . import fetcher, opml, parser
from .store import connect

_TITLE = "coalesce(nullif(f.title,''),nullif(f.source_title,''),f.url)"
_ARTICLE = f"""a.id,a.feed_id,a.title,a.link,a.published,a.is_read,{_TITLE} AS feed_title"""
_JOIN = ' FROM articles a JOIN feeds f ON f.id=a.feed_id '


def _feed(db, feed_id):
    row = db.execute('SELECT * FROM feeds WHERE id=?', (feed_id,)).fetchone()
    if row is None:
        raise ValueError(t('订阅源不存在：{id}', id=feed_id))
    return dict(row)


def _unique(db, url, exclude=None):
    row = db.execute('SELECT id FROM feeds WHERE url=?', (url,)).fetchone()
    if row and row['id'] != exclude:
        raise ValueError(t('已订阅此地址'))


def _download(feed):
    response = fetcher.fetch(feed['url'], feed['etag'], feed['modified'])
    if response['status'] == 304:
        return {'title': feed['source_title'], 'articles': [],
                'etag': response.get('etag', feed['etag']),
                'modified': response.get('modified', feed['modified'])}
    parsed = parser.parse(response['body'], response['url'], response.get('content_type', ''))
    return {**parsed, 'etag': response.get('etag', ''), 'modified': response.get('modified', '')}


def _save(db, feed, result, error):
    # 编辑、删除、停用或另一个进程已刷新时，丢弃过期的在途响应。
    cursor = db.execute('''UPDATE feeds SET last_checked=?,last_error=?,revision=revision+1
                           WHERE id=? AND revision=? AND enabled=1''',
                        (int(time.time()), error, feed['id'], feed['revision']))
    if not cursor.rowcount or result is None:
        return 0
    db.execute('UPDATE feeds SET source_title=?,etag=?,modified=? WHERE id=?',
               (result['title'], result['etag'], result['modified'], feed['id']))
    added = 0
    for item in reversed(result['articles']):
        values = (feed['id'], item['uid'], item['title'], item['link'], item['body'], item['published'])
        inserted = db.execute('''INSERT INTO articles(feed_id,uid,title,link,body,published)
                                 VALUES(?,?,?,?,?,?) ON CONFLICT(feed_id,uid) DO NOTHING''', values)
        if inserted.rowcount:
            added += 1
        else:
            db.execute('''UPDATE articles SET title=?,link=?,body=?,published=?
                          WHERE feed_id=? AND uid=?''', values[2:] + values[:2])
    return added


class Reader:
    def __init__(self, db_path=None):
        self.path = Path(db_path or app_paths.data_file('plugins/rss/rss.db'))

    def feeds(self):
        with connect(self.path) as db:
            rows = db.execute(f'''SELECT f.id, f.url, {_TITLE} AS title, f.title AS custom_title,
                f.group_name, f.enabled, f.last_checked, f.last_error,
                (SELECT count(*) FROM articles WHERE feed_id=f.id AND is_read=0) AS unread
                FROM feeds f ORDER BY f.group_name, title COLLATE NOCASE, f.id''')
            return [dict(row) for row in rows]

    def add(self, url, title='', group_name='', dry_run=False):
        url = fetcher.normalize_url(url)
        values = (url, title.strip(), group_name.strip())
        with connect(self.path, not dry_run) as db:
            _unique(db, url)
            feed_id = None
            if not dry_run:
                feed_id = db.execute('INSERT INTO feeds(url,title,group_name) VALUES(?,?,?)',
                                     values).lastrowid
        return {'id': feed_id, 'url': url, 'title': values[1] or url,
                'group_name': values[2], 'dry_run': dry_run}

    def update(self, feed_id, *, url=None, title=None, group_name=None, enabled=None, dry_run=False):
        with connect(self.path, not dry_run) as db:
            old = _feed(db, feed_id)
            address = old['url'] if url is None else fetcher.normalize_url(url)
            _unique(db, address, feed_id)
            changed = address != old['url']
            fields = {'url': address, 'title': old['title'] if title is None else title.strip(),
                      'group_name': old['group_name'] if group_name is None else group_name.strip(),
                      'enabled': old['enabled'] if enabled is None else int(bool(enabled))}
            if not dry_run:
                db.execute('''UPDATE feeds SET url=:url,title=:title,group_name=:group_name,
                              enabled=:enabled,revision=revision+1 WHERE id=:id''',
                           {**fields, 'id': feed_id})
                if changed:
                    db.execute("""UPDATE feeds SET source_title='',etag='',modified='',
                                  last_checked=0,last_error='' WHERE id=?""", (feed_id,))
        return {'id': feed_id, **fields, 'dry_run': dry_run}

    def remove(self, feed_id, dry_run=False):
        with connect(self.path, not dry_run) as db:
            old = _feed(db, feed_id)
            count = db.execute('SELECT count(*) FROM articles WHERE feed_id=?', (feed_id,)).fetchone()[0]
            if not dry_run:
                db.execute('DELETE FROM feeds WHERE id=?', (feed_id,))
        return {'id': feed_id, 'url': old['url'], 'articles': count, 'dry_run': dry_run}

    def import_opml(self, path, dry_run=False):
        rows, skipped = opml.load(path)
        with connect(self.path, not dry_run and bool(rows)) as db:
            urls = {r[0] for r in db.execute('SELECT url FROM feeds')}
            new = []
            for row in rows:
                if row[0] in urls:
                    skipped += 1
                else:
                    new.append(row)
                    urls.add(row[0])
            if not dry_run and new:
                db.executemany('INSERT INTO feeds(url,title,group_name) VALUES(?,?,?)', new)
        return {'added': len(new), 'skipped': skipped, 'dry_run': dry_run}

    def export_opml(self, path, dry_run=False):
        return opml.export(path, self.feeds(), dry_run)

    def refresh(self, feed_id=None, dry_run=False, due_minutes=0):
        with connect(self.path) as db:
            if feed_id is not None:
                feeds = [_feed(db, feed_id)]
            else:
                feeds = [dict(r) for r in db.execute('SELECT * FROM feeds WHERE enabled=1 ORDER BY id')]
        cutoff = time.time() - max(0, due_minutes) * 60
        feeds = [f for f in feeds if f['enabled'] and (not due_minutes or f['last_checked'] <= cutoff)]
        report = {'total': len(feeds), 'added': 0, 'failed': 0, 'errors': [], 'dry_run': dry_run}
        if dry_run or not feeds:
            return {**report, 'feed_ids': [f['id'] for f in feeds]}
        # 在途任务有界，慢源不会导致其他所有响应积压在内存中。
        remaining = iter(feeds)
        with ThreadPoolExecutor(max_workers=4, thread_name_prefix='rss') as pool:
            jobs = {pool.submit(_download, f): f for _, f in zip(range(4), remaining)}
            while jobs:
                done, _ = wait(jobs, return_when=FIRST_COMPLETED)
                for future in done:
                    feed = jobs.pop(future)
                    error = ''
                    try:
                        result = future.result()
                    except Exception as exc:  # 单源的网络、编码或解析错误不影响其它源和已有缓存
                        result = None
                        error = (str(exc) or type(exc).__name__)[:500]
                        report['errors'].append(f"#{feed['id']}: {error}")
                        report['failed'] += 1
                    with connect(self.path, True) as db:
                        report['added'] += _save(db, feed, result, error)
                    feed = next(remaining, None)
                    if feed is not None:
                        jobs[pool.submit(_download, feed)] = feed
        return report

    def articles(self, query='', feed_id=None, unread=False, limit=100, offset=0):
        if not 1 <= limit <= 500 or offset < 0:
            raise ValueError(t('每页限 1 至 500 篇，偏移量不能为负数'))
        sql = 'SELECT ' + _ARTICLE + _JOIN + 'WHERE 1=1'
        params = []
        if feed_id is not None:
            sql += ' AND a.feed_id=?'
            params.append(feed_id)
        if unread:
            sql += ' AND a.is_read=0'
        if query.strip():
            sql += ' AND (instr(lower(a.title),lower(?)) OR instr(lower(a.body),lower(?)))'
            params.extend([query.strip()] * 2)
        sql += ' ORDER BY a.published DESC,a.id DESC LIMIT ? OFFSET ?'
        with connect(self.path) as db:
            if feed_id is not None:
                _feed(db, feed_id)
            return [dict(row) for row in db.execute(sql, [*params, limit, offset])]

    def article(self, article_id):
        with connect(self.path) as db:
            row = db.execute('SELECT ' + _ARTICLE + ',a.body' + _JOIN + 'WHERE a.id=?',
                             (article_id,)).fetchone()
            if row is None:
                raise ValueError(t('文章不存在：{id}', id=article_id))
            return dict(row)

    def mark(self, article_id, is_read=True, dry_run=False):
        with connect(self.path, not dry_run) as db:
            if not db.execute('SELECT 1 FROM articles WHERE id=?', (article_id,)).fetchone():
                raise ValueError(t('文章不存在：{id}', id=article_id))
            if not dry_run:
                db.execute('UPDATE articles SET is_read=? WHERE id=?', (int(is_read), article_id))
        return {'id': article_id, 'is_read': bool(is_read), 'dry_run': dry_run}
