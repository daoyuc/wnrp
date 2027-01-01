"""RSS 面板和 CLI 共用的同步服务。采集并发、落库串行，每个来源独立提交。"""
import json
import os
import re
import sqlite3
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

from ... import app_paths
from ...file_backup import set_secret_permissions
from ...i18n import t
from . import ai, assist, discover as discovery, engine, fetcher, opml, parser
from .context import ai_settings, local_context, match_event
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


def _is_html(body, content_type):
    kind = (content_type or '').split(';')[0].lower()
    if 'html' in kind:
        return True
    prefix = body.lstrip()[:512].lower()
    return prefix.startswith((b'<!doctype html', b'<html'))


def _discover_feed(response):
    """从网页响应中发现可解析的真实订阅源；找到后返回 feed 响应与解析结果。"""
    base_url = response.get('url') or ''
    candidates = discovery.discover(
        response.get('body', b''), base_url, response.get('content_type', ''))
    candidates.sort(key=lambda item: (0 if 'rss' in item.get('type', '') or 'atom' in item.get('type', '')
                                     else 1))
    for candidate in candidates[:8]:
        candidate_url = candidate.get('url')
        if not candidate_url or candidate_url == base_url:
            continue
        fetched = None
        for _ in range(2):
            try:
                fetched = fetcher.fetch(candidate_url)
                break
            except Exception:  # noqa: BLE001 - 重试一次后再尝试下一个候选
                continue
        if not fetched or fetched.get('status') != 200:
            continue
        try:
            parsed = parser.parse(fetched.get('body', b''),
                                  fetched.get('url') or candidate_url,
                                  fetched.get('content_type', ''))
        except Exception:  # noqa: BLE001 - 非 feed 链接跳过
            continue
        return {**parsed, 'etag': fetched.get('etag', ''),
                'modified': fetched.get('modified', ''),
                'resolved_url': fetched.get('url') or candidate_url}
    return None


def _download(feed):
    response = fetcher.fetch(feed['url'], feed['etag'], feed['modified'])
    if response['status'] == 304:
        return {'title': feed['source_title'], 'articles': [],
                'etag': response.get('etag', feed['etag']),
                'modified': response.get('modified', feed['modified'])}
    content_type = response.get('content_type', '')
    if _is_html(response.get('body', b''), content_type):
        resolved = _discover_feed(response)
        if resolved is None:
            raise ValueError(t('网页中未找到可用的 RSS / Atom 订阅地址'))
        return resolved
    try:
        parsed = parser.parse(response['body'], response['url'], content_type)
    except Exception:
        resolved = _discover_feed(response)
        if resolved is None:
            raise
        return resolved
    return {**parsed, 'etag': response.get('etag', ''), 'modified': response.get('modified', '')}


def _save(db, feed, result, error, now):
    # 编辑、删除、停用或另一个进程已刷新时，丢弃过期的在途响应。
    cursor = db.execute('''UPDATE feeds SET last_checked=?,last_error=?,revision=revision+1
                           WHERE id=? AND revision=? AND enabled=1''',
                        (now, error, feed['id'], feed['revision']))
    if not cursor.rowcount:
        return 0
    if result is not None:
        resolved_url = result.get('resolved_url') or feed['url']
        if resolved_url != feed['url'] and db.execute(
                'SELECT 1 FROM feeds WHERE url=? AND id<>?', (resolved_url, feed['id'])).fetchone():
            resolved_url = feed['url']
        db.execute('UPDATE feeds SET url=?,source_title=?,etag=?,modified=? WHERE id=?',
                   (resolved_url, result['title'], result['etag'], result['modified'], feed['id']))
        added = 0
        for item in reversed(result['articles']):
            fingerprint = engine.version_fingerprint(item['title'], item['body'])
            old = db.execute('SELECT id,title,body FROM articles WHERE feed_id=? AND uid=?',
                             (feed['id'], item['uid'])).fetchone()
            if old is None:
                article_id = db.execute('''INSERT INTO articles(feed_id,uid,title,link,body,published)
                                           VALUES(?,?,?,?,?,?)''',
                                        (feed['id'], item['uid'], item['title'], item['link'],
                                         item['body'], item['published'])).lastrowid
                db.execute('''INSERT INTO article_versions(article_id,fingerprint,title,body,captured_at)
                              VALUES(?,?,?,?,?)''',
                           (article_id, fingerprint, item['title'], item['body'], now))
                added += 1
            else:
                db.execute('''UPDATE articles SET title=?,link=?,body=?,published=?
                              WHERE id=?''',
                           (item['title'], item['link'], item['body'], item['published'], old['id']))
                last = db.execute('SELECT fingerprint FROM article_versions WHERE article_id=? '
                                  'ORDER BY id DESC LIMIT 1', (old['id'],)).fetchone()
                if last is None or last['fingerprint'] != fingerprint:
                    db.execute('''INSERT INTO article_versions(article_id,fingerprint,title,body,captured_at)
                                  VALUES(?,?,?,?,?)''',
                               (old['id'], fingerprint, item['title'], item['body'], now))
        if result['articles']:
            engine.ingest_feed(db, feed['id'], now)
        engine.check_watches(db, now)
        return added
    engine.check_watches(db, now)
    return 0


class Reader:
    def __init__(self, db_path=None, context=None, ai_config=None):
        self.path = Path(db_path or app_paths.data_file('plugins/rss/rss.db'))
        self.context = context
        self.ai_config = ai_config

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
                engine.ingest_feed(db, feed_id)
        return {'id': feed_id, **fields, 'dry_run': dry_run}

    def remove(self, feed_id, dry_run=False):
        with connect(self.path, not dry_run) as db:
            old = _feed(db, feed_id)
            count = db.execute('SELECT count(*) FROM articles WHERE feed_id=?', (feed_id,)).fetchone()[0]
            if not dry_run:
                db.execute('DELETE FROM feeds WHERE id=?', (feed_id,))
                engine.prune_events(db)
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

    def discover(self, url):
        """只读发现网页声明的订阅地址；复用公开抓取边界，不写库。"""
        normalized = fetcher.normalize_url(url)
        response = fetcher.fetch(normalized)
        if response.get('status') != 200:
            raise ValueError(t('订阅源请求失败：HTTP {status}', status=response.get('status', 0)))
        return discovery.discover(response.get('body', b''), response.get('url', normalized),
                                  response.get('content_type', ''))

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
        now = int(time.time())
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
                        report['added'] += _save(db, feed, result, error, now)
                    feed = next(remaining, None)
                    if feed is not None:
                        jobs[pool.submit(_download, feed)] = feed
        return report

    def articles(self, query='', feed_id=None, unread=False, limit=100, offset=0):
        if not 1 <= limit <= 500 or offset < 0:
            raise ValueError(t('每页限 1 至 500 篇，偏移量不能为负数'))
        query = query.strip()
        sql = 'SELECT ' + _ARTICLE + _JOIN + 'WHERE 1=1'
        params = []
        if feed_id is not None:
            sql += ' AND a.feed_id=?'
            params.append(feed_id)
        if unread:
            sql += ' AND a.is_read=0'
        order = ' ORDER BY a.published DESC,a.id DESC LIMIT ? OFFSET ?'
        with connect(self.path) as db:
            if feed_id is not None:
                _feed(db, feed_id)
            if query:
                fts = bool(re.fullmatch(r'[A-Za-z0-9_\s]+', query)) and bool(db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='article_fts'"
                ).fetchone())
                if fts:
                    terms = re.findall(r'[A-Za-z0-9_]+', query)
                    expr = ' AND '.join('"' + term.replace('"', '""') + '"' for term in terms)
                    try:
                        return [dict(row) for row in db.execute(
                            sql + ' AND a.id IN (SELECT rowid FROM article_fts '
                                  'WHERE article_fts MATCH ?)' + order,
                            [*params, expr, limit, offset])]
                    except sqlite3.OperationalError:
                        pass
                sql += ' AND (instr(lower(a.title),lower(?)) OR instr(lower(a.body),lower(?)))'
                params.extend([query, query])
            return [dict(row) for row in db.execute(sql + order, [*params, limit, offset])]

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

    # ------------------------------------------------------------------ #
    # 阶段 2：事件、增量、条件追踪与精选
    # ------------------------------------------------------------------ #
    def _context(self, context):
        return context if context is not None else (
            self.context if self.context is not None else local_context())

    def _known(self, db, event_id):
        row = db.execute('SELECT * FROM event_states WHERE event_id=?', (event_id,)).fetchone()
        if row is None:
            return None
        try:
            return json.loads(row['state_json'])
        except (TypeError, ValueError):
            return None

    def _rules(self, db, event_id=None):
        sql = '''SELECT w.*, e.title AS event_title FROM watch_rules w
                 JOIN events e ON e.id=w.event_id'''
        params = []
        if event_id is not None:
            sql += ' WHERE w.event_id=?'
            params.append(event_id)
        sql += ' ORDER BY w.id DESC'
        return [dict(row) for row in db.execute(sql, params)]

    def _rule_view(self, row):
        return {
            'id': row['id'], 'event_id': row['event_id'], 'event_title': row['event_title'],
            'condition': row['condition'], 'condition_label': engine.watch_label(row['condition']),
            'value': row['value'], 'status': row['status'], 'created_at': row['created_at'],
            'triggered_at': row['triggered_at'], 'checked_at': row['checked_at'],
        }

    def _topic(self, row):
        return (row['software'] or row['title'] or '').strip().lower()

    def _feedback_map(self, db):
        result = {}
        for row in db.execute('SELECT action, topic FROM feedback'):
            block = result.setdefault(row['topic'], {'more': 0, 'less': 0})
            block[row['action']] = block.get(row['action'], 0) + 1
        return result

    def _view(self, db, row, context, now, interests=None, feedback_map=None, filters=None):
        state = json.loads(row['state_json'] or '{}')
        known = self._known(db, row['id'])
        change = engine.delta(state, known)
        rules = [self._rule_view(r) for r in self._rules(db, row['id'])]
        watch_triggered = any(r['status'] == 'triggered' for r in rules)
        env_reasons = match_event(state, context)
        feedback = (feedback_map or {}).get(self._topic(row))
        matched_filters = self._matches_filters(row, state, filters or [])
        score, reasons = engine.reasons_for(
            state, change, env_reasons, watch_triggered, interests, now, feedback)
        return {
            'id': row['id'], 'title': row['title'], 'software': row['software'],
            'version': row['version'], 'stage': row['stage'],
            'stage_label': engine.stage_label(row['stage']) if row['stage'] else '',
            'stage_rank': row['stage_rank'], 'official_confirmed': bool(state.get('official_confirmed')),
            'article_count': state.get('article_count', 0), 'source_count': state.get('source_count', 0),
            'latest_published': state.get('latest_published', 0), 'revisions': state.get('revisions', 0),
            'known': change['known'], 'changed': change['changed'], 'new_articles': change['new_articles'],
            'delta': change, 'watch_triggered': watch_triggered, 'watches': rules,
            'env_reasons': env_reasons, 'score': score, 'reasons': reasons,
            'matched_filters': matched_filters, 'muted': bool(matched_filters),
            'estimated_seconds': engine.estimate_seconds(state),
        }

    def _filter_rules(self, db):
        return [dict(row) for row in db.execute(
            'SELECT id,name,include_text,exclude_text,created_at FROM filters '
            'WHERE enabled=1 ORDER BY id')]

    def _matches_filters(self, row, state, rules):
        if not rules:
            return []
        haystack = ' '.join([
            str(row['title'] or ''), str(row['software'] or ''),
            *[str(item.get('title') or '') for item in state.get('evidence', [])],
            *[str(item.get('snippet') or '') for item in state.get('evidence', [])],
        ]).lower()
        matched = []
        for rule in rules:
            includes = [part.strip().lower() for part in
                        re.split(r'[,，]', rule.get('include_text') or '') if part.strip()]
            excludes = [part.strip().lower() for part in
                        re.split(r'[,，]', rule.get('exclude_text') or '') if part.strip()]
            if includes and all(part in haystack for part in includes) and not any(
                    part in haystack for part in excludes):
                matched.append(rule['name'])
        return matched

    def events(self, include_unchanged=True, context=None, now=None, include_muted=False):
        now = int(time.time()) if now is None else int(now)
        context = self._context(context)
        with connect(self.path) as db:
            rows = db.execute('SELECT * FROM events ORDER BY latest_published DESC,id DESC').fetchall()
            feedback_map = self._feedback_map(db)
            filters = self._filter_rules(db)
            views = [self._view(db, row, context, now, feedback_map=feedback_map,
                                filters=filters) for row in rows]
        if not include_muted:
            views = [v for v in views if not v['muted']]
        if not include_unchanged:
            views = [v for v in views if v['changed'] or v['watch_triggered']]
        views.sort(key=lambda v: (v['watch_triggered'], v['changed'], v['score'],
                                  v['latest_published'], v['id']), reverse=True)
        return views

    def changes(self, event_id, context=None, now=None):
        now = int(time.time()) if now is None else int(now)
        context = self._context(context)
        with connect(self.path) as db:
            row = db.execute('SELECT * FROM events WHERE id=?', (event_id,)).fetchone()
            if row is None:
                raise ValueError(t('事件不存在：{id}', id=event_id))
            view = self._view(db, row, context, now, feedback_map=self._feedback_map(db),
                              filters=self._filter_rules(db))
            state = json.loads(row['state_json'] or '{}')
            known = self._known(db, event_id)
            snapshots = [{'id': s['id'], 'fingerprint': s['fingerprint'],
                          'state': json.loads(s['state_json']), 'created_at': s['created_at']}
                         for s in db.execute('SELECT * FROM event_snapshots WHERE event_id=? '
                                             'ORDER BY id DESC LIMIT 20', (event_id,))]
            bookmark = db.execute('SELECT note FROM bookmarks WHERE event_id=?',
                                  (event_id,)).fetchone()
        return {**view, 'state': state, 'evidence': state.get('evidence', []),
                'known_state': known, 'snapshots': snapshots,
                'bookmarked': bookmark is not None,
                'bookmark_note': bookmark['note'] if bookmark else '',
                'brief': assist.local_brief(state, now=now)}

    def acknowledge(self, event_id, dry_run=False, now=None):
        now = int(time.time()) if now is None else int(now)
        with connect(self.path, not dry_run) as db:
            row = db.execute('SELECT * FROM events WHERE id=?', (event_id,)).fetchone()
            if row is None:
                raise ValueError(t('事件不存在：{id}', id=event_id))
            if not dry_run:
                db.execute('''INSERT INTO event_states(event_id,fingerprint,state_json,known_at)
                              VALUES(?,?,?,?) ON CONFLICT(event_id) DO UPDATE SET
                              fingerprint=excluded.fingerprint,state_json=excluded.state_json,
                              known_at=excluded.known_at''',
                           (event_id, row['fingerprint'], row['state_json'], now))
                db.execute("UPDATE watch_rules SET status='done' WHERE event_id=? "
                           "AND status='triggered'", (event_id,))
        return {'event_id': event_id, 'known_at': now, 'dry_run': dry_run}

    def watch(self, event_id, condition, value='', dry_run=False, now=None):
        value = engine.validate_condition_value(condition, value)
        now = int(time.time()) if now is None else int(now)
        with connect(self.path, not dry_run) as db:
            row = db.execute('SELECT * FROM events WHERE id=?', (event_id,)).fetchone()
            if row is None:
                raise ValueError(t('事件不存在：{id}', id=event_id))
            state = json.loads(row['state_json'] or '{}')
            base = engine.baseline(state)
            hit = engine.evaluate_watch(condition, value, state, base, now)
            if dry_run:
                return {'id': None, 'event_id': event_id, 'condition': condition,
                        'condition_label': engine.watch_label(condition), 'value': value,
                        'status': 'triggered' if hit else 'active', 'would_trigger': hit,
                        'dry_run': True}
            rule_id = db.execute('''INSERT INTO watch_rules(event_id,condition,value,status,
                                   baseline_json,created_at,triggered_at,checked_at)
                                   VALUES(?,?,?,?,?,?,?,?)''',
                                 (event_id, condition, value, 'triggered' if hit else 'active',
                                  json.dumps(base, ensure_ascii=False),
                                  now, now if hit else 0, now)).lastrowid
        return {'id': rule_id, 'event_id': event_id, 'condition': condition,
                'condition_label': engine.watch_label(condition), 'value': value,
                'status': 'triggered' if hit else 'active', 'would_trigger': hit,
                'dry_run': False}

    def watches(self, event_id=None):
        with connect(self.path) as db:
            if event_id is not None and not db.execute(
                    'SELECT 1 FROM events WHERE id=?', (event_id,)).fetchone():
                raise ValueError(t('事件不存在：{id}', id=event_id))
            return [self._rule_view(row) for row in self._rules(db, event_id)]

    def unwatch(self, rule_id, dry_run=False):
        with connect(self.path, not dry_run) as db:
            row = db.execute('SELECT * FROM watch_rules WHERE id=?', (rule_id,)).fetchone()
            if row is None:
                raise ValueError(t('追踪规则不存在：{id}', id=rule_id))
            if not dry_run:
                db.execute('DELETE FROM watch_rules WHERE id=?', (rule_id,))
        return {'id': rule_id, 'event_id': row['event_id'], 'condition': row['condition'],
                'dry_run': dry_run}

    def check_watches(self, now=None, dry_run=False):
        now = int(time.time()) if now is None else int(now)
        if dry_run:
            with connect(self.path) as db:
                rows = db.execute('''SELECT w.*, e.state_json, e.title AS event_title FROM watch_rules w
                                     JOIN events e ON e.id=w.event_id WHERE w.status='active' ''').fetchall()
                hits = []
                for row in rows:
                    state = json.loads(row['state_json'] or '{}')
                    try:
                        base = json.loads(row['baseline_json'] or '{}')
                    except (TypeError, ValueError):
                        base = {}
                    if engine.evaluate_watch(row['condition'], row['value'], state, base, now):
                        hits.append({'rule_id': row['id'], 'event_id': row['event_id'],
                                     'condition': row['condition'], 'value': row['value'],
                                     'event_title': row['event_title']})
                return hits
        with connect(self.path, True) as db:
            return engine.check_watches(db, now)

    def today(self, minutes=5, interests=None, context=None, now=None):
        if isinstance(minutes, bool) or not isinstance(minutes, int) or not 1 <= minutes <= 60:
            raise ValueError(t('阅读时间需在 1 至 60 分钟之间'))
        now = int(time.time()) if now is None else int(now)
        context = self._context(context)
        with connect(self.path) as db:
            rows = db.execute('SELECT * FROM events ORDER BY latest_published DESC,id DESC').fetchall()
            feedback_map = self._feedback_map(db)
            filters = self._filter_rules(db)
            views = [self._view(db, row, context, now, interests, feedback_map,
                                filters=filters) for row in rows]
        candidates = [v for v in views if (v['changed'] or v['watch_triggered']) and not v['muted']]
        candidates.sort(key=lambda v: (-v['score'], -v['latest_published'], -v['id']))
        budget = minutes * 60
        selected, used = [], 0
        for view in candidates:
            estimate = view['estimated_seconds']
            if selected and used + estimate > budget:
                break
            selected.append(view)
            used += estimate
        return {
            'minutes': minutes, 'budget_seconds': budget, 'estimated_seconds': used,
            'events': selected, 'remaining_count': len(candidates) - len(selected),
            'total_events': len(views),
        }

    def related(self, context=None, include_unchanged=True, now=None):
        now = int(time.time()) if now is None else int(now)
        context = self._context(context)
        with connect(self.path) as db:
            rows = db.execute('SELECT * FROM events ORDER BY latest_published DESC,id DESC').fetchall()
            feedback_map = self._feedback_map(db)
            filters = self._filter_rules(db)
            views = [self._view(db, row, context, now, feedback_map=feedback_map,
                                filters=filters) for row in rows]
        views = [v for v in views if v['env_reasons'] and not v['muted']]
        if not include_unchanged:
            views = [v for v in views if v['changed'] or v['watch_triggered']]
        views.sort(key=lambda v: (v['score'], v['latest_published'], v['id']), reverse=True)
        return views

    # ------------------------------------------------------------------ #
    # 阶段 3：反馈、收藏、修订历史与每周回顾
    # ------------------------------------------------------------------ #
    def feedback(self, event_id, action, dry_run=False, now=None):
        if action not in ('more', 'less'):
            raise ValueError(t('反馈类型无效'))
        now = int(time.time()) if now is None else int(now)
        with connect(self.path, not dry_run) as db:
            row = db.execute('SELECT * FROM events WHERE id=?', (event_id,)).fetchone()
            if row is None:
                raise ValueError(t('事件不存在：{id}', id=event_id))
            topic = self._topic(row)
            if not dry_run:
                db.execute('''INSERT INTO feedback(event_id,action,topic,created_at)
                              VALUES(?,?,?,?) ON CONFLICT(event_id) DO UPDATE SET
                              action=excluded.action,topic=excluded.topic,
                              created_at=excluded.created_at''',
                           (event_id, action, topic, now))
        return {'event_id': event_id, 'action': action, 'topic': topic, 'dry_run': dry_run}

    def bookmark(self, event_id, note='', dry_run=False, now=None):
        now = int(time.time()) if now is None else int(now)
        note = str(note or '').strip()[:1000]
        with connect(self.path, not dry_run) as db:
            if not db.execute('SELECT 1 FROM events WHERE id=?', (event_id,)).fetchone():
                raise ValueError(t('事件不存在：{id}', id=event_id))
            if not dry_run:
                db.execute('''INSERT INTO bookmarks(event_id,note,created_at,updated_at)
                              VALUES(?,?,?,?) ON CONFLICT(event_id) DO UPDATE SET
                              note=excluded.note,updated_at=excluded.updated_at''',
                           (event_id, note, now, now))
        return {'event_id': event_id, 'note': note, 'dry_run': dry_run}

    def unbookmark(self, event_id, dry_run=False):
        with connect(self.path, not dry_run) as db:
            row = db.execute('SELECT * FROM bookmarks WHERE event_id=?', (event_id,)).fetchone()
            if row is None:
                raise ValueError(t('收藏不存在：{id}', id=event_id))
            if not dry_run:
                db.execute('DELETE FROM bookmarks WHERE event_id=?', (event_id,))
        return {'event_id': event_id, 'dry_run': dry_run}

    def bookmarks(self, context=None, now=None):
        now = int(time.time()) if now is None else int(now)
        context = self._context(context)
        with connect(self.path) as db:
            rows = db.execute('''SELECT e.*, b.note, b.created_at AS bookmarked_at,
                                 b.updated_at AS bookmark_updated_at
                                 FROM bookmarks b JOIN events e ON e.id=b.event_id
                                 ORDER BY b.updated_at DESC, e.id DESC''').fetchall()
            feedback_map = self._feedback_map(db)
            filters = self._filter_rules(db)
            views = []
            for row in rows:
                view = self._view(db, row, context, now, feedback_map=feedback_map,
                                  filters=filters)
                view['bookmark_note'] = row['note']
                view['bookmarked_at'] = row['bookmarked_at']
                view['bookmark_updated_at'] = row['bookmark_updated_at']
                views.append(view)
        return views

    def revisions(self, article_id):
        with connect(self.path) as db:
            article = db.execute('SELECT ' + _ARTICLE + ',a.body' + _JOIN + 'WHERE a.id=?',
                                 (article_id,)).fetchone()
            if article is None:
                raise ValueError(t('文章不存在：{id}', id=article_id))
            versions = [dict(row) for row in db.execute(
                'SELECT id,fingerprint,title,body,captured_at FROM article_versions '
                'WHERE article_id=? ORDER BY id', (article_id,))]
        return {'article': dict(article), 'versions': versions}

    def brief(self, event_id, question='', use_ai=False, context=None, now=None):
        now = int(time.time()) if now is None else int(now)
        with connect(self.path) as db:
            row = db.execute('SELECT * FROM events WHERE id=?', (event_id,)).fetchone()
            if row is None:
                raise ValueError(t('事件不存在：{id}', id=event_id))
            state = json.loads(row['state_json'] or '{}')
        local = assist.local_brief(state, question, now)
        result = {'event_id': event_id, 'title': row['title'], 'mode': 'local', **local}
        if use_ai:
            settings = self.ai_config if self.ai_config is not None else ai_settings()
            prompt = assist.ai_prompt(local, state, question)
            result['ai'] = ai.complete(prompt, settings)
            result['mode'] = 'local+ai'
        return result

    def watch_natural(self, event_id, text, dry_run=False, now=None):
        now = int(time.time()) if now is None else int(now)
        condition, value = assist.parse_watch_text(text, now)
        result = self.watch(event_id, condition, value, dry_run=dry_run, now=now)
        return {**result, 'text': str(text or '').strip()}

    def review(self, days=7, context=None, now=None):
        if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 365:
            raise ValueError(t('回顾天数需在 1 至 365 天之间'))
        now = int(time.time()) if now is None else int(now)
        since = now - days * 86400
        context = self._context(context)
        with connect(self.path) as db:
            rows = db.execute('SELECT * FROM events ORDER BY latest_published DESC,id DESC').fetchall()
            feedback_map = self._feedback_map(db)
            filters = self._filter_rules(db)
            views = [self._view(db, row, context, now, feedback_map=feedback_map,
                                filters=filters) for row in rows]
            in_window = [v for v in views if (v['latest_published'] or 0) >= since and not v['muted']]
            active = [v for v in in_window if v['changed'] or v['watch_triggered']]
            active.sort(key=lambda v: (v['score'], v['latest_published'], v['id']), reverse=True)
            acknowledged = db.execute(
                'SELECT count(*) FROM event_states WHERE known_at>=?', (since,)).fetchone()[0]
            bookmarks = db.execute(
                'SELECT count(*) FROM bookmarks WHERE updated_at>=?', (since,)).fetchone()[0]
            feedback = {row['action']: row['n'] for row in db.execute(
                'SELECT action,count(*) AS n FROM feedback WHERE created_at>=? GROUP BY action',
                (since,))}
        return {
            'days': days, 'since': since, 'now': now,
            'total_events': len(in_window), 'changed_events': len(active),
            'new_events': sum(1 for v in in_window if not v['known']),
            'watch_triggered': sum(1 for v in in_window if v['watch_triggered']),
            'acknowledged': acknowledged, 'bookmarks': bookmarks,
            'feedback_more': feedback.get('more', 0), 'feedback_less': feedback.get('less', 0),
            'events': active[:20],
        }

    # ------------------------------------------------------------------ #
    # 阶段 5：自定义静音规则与归档迁移
    # ------------------------------------------------------------------ #
    def filters(self):
        with connect(self.path) as db:
            return [dict(row) for row in db.execute(
                'SELECT id,name,include_text,exclude_text,enabled,created_at '
                'FROM filters ORDER BY id')]

    def add_filter(self, name, include_text, exclude_text='', dry_run=False, now=None):
        now = int(time.time()) if now is None else int(now)
        name = str(name or '').strip()
        include_text = str(include_text or '').strip()
        exclude_text = str(exclude_text or '').strip()
        if not name or not include_text:
            raise ValueError(t('规则名称和包含关键词不能为空'))
        with connect(self.path, not dry_run) as db:
            filter_id = None
            if not dry_run:
                filter_id = db.execute(
                    'INSERT INTO filters(name,include_text,exclude_text,enabled,created_at) '
                    'VALUES(?,?,?,1,?)', (name, include_text, exclude_text, now)).lastrowid
        return {'id': filter_id, 'name': name, 'include_text': include_text,
                'exclude_text': exclude_text, 'enabled': True, 'dry_run': dry_run}

    def remove_filter(self, filter_id, dry_run=False):
        with connect(self.path, not dry_run) as db:
            row = db.execute('SELECT * FROM filters WHERE id=?', (filter_id,)).fetchone()
            if row is None:
                raise ValueError(t('静音规则不存在：{id}', id=filter_id))
            if not dry_run:
                db.execute('DELETE FROM filters WHERE id=?', (filter_id,))
        return {'id': filter_id, 'name': row['name'], 'dry_run': dry_run}

    _ARCHIVE_TABLES = (
        ('feeds', 'id,url,title,source_title,group_name,enabled,etag,modified,'
                  'last_checked,last_error,revision'),
        ('articles', 'id,feed_id,uid,title,link,body,published,is_read'),
        ('article_versions', 'id,article_id,fingerprint,title,body,captured_at'),
        ('events', 'id,event_key,software,version,stage,stage_rank,title,state_json,'
                   'fingerprint,created_at,updated_at,latest_published'),
        ('event_articles', 'event_id,article_id,software,version,stage,stage_rank,official'),
        ('event_snapshots', 'id,event_id,fingerprint,state_json,created_at'),
        ('event_states', 'event_id,fingerprint,state_json,known_at'),
        ('watch_rules', 'id,event_id,condition,value,status,baseline_json,'
                        'created_at,triggered_at,checked_at'),
        ('feedback', 'event_id,action,topic,created_at'),
        ('bookmarks', 'event_id,note,created_at,updated_at'),
        ('filters', 'id,name,include_text,exclude_text,enabled,created_at'),
        ('topics', 'id,name,description,created_at,updated_at'),
        ('topic_events', 'topic_id,event_id,note,added_at'),
    )

    def export_archive(self, path, dry_run=False, now=None):
        target = Path(path)
        if target.suffix.lower() != '.json' or not target.parent.is_dir():
            raise ValueError(t('请选择新的 .json 归档文件，不覆盖已有文件。'))
        if os.path.lexists(target):
            raise FileExistsError(t('请选择新的 .json 归档文件，不覆盖已有文件。'))
        now = int(time.time()) if now is None else int(now)
        tables, counts = {}, {}
        with connect(self.path) as db:
            for table, columns in self._ARCHIVE_TABLES:
                rows = [dict(row) for row in db.execute(
                    f'SELECT {columns} FROM {table}')]
                tables[table] = rows
                counts[table] = len(rows)
        payload = {'format': 'signal-rss-archive', 'version': 1,
                   'exported_at': now, 'tables': tables}
        if not dry_run:
            with target.open('x', encoding='utf-8') as dest:
                set_secret_permissions(str(target))
                json.dump(payload, dest, ensure_ascii=False, indent=2)
        return {'path': str(target), 'counts': counts, 'dry_run': dry_run}

    def import_archive(self, path, dry_run=False, merge=False, now=None):
        target = Path(path)
        if not target.is_file() or target.stat().st_size > 64 * 1024 * 1024:
            raise ValueError(t('归档文件不存在或超过 64 MiB'))
        try:
            raw = json.loads(target.read_text(encoding='utf-8'))
        except (OSError, ValueError, TypeError):
            raise ValueError(t('归档格式无效')) from None
        if (not isinstance(raw, dict) or raw.get('format') != 'signal-rss-archive'
                or raw.get('version') != 1 or not isinstance(raw.get('tables'), dict)):
            raise ValueError(t('归档格式无效'))
        tables = raw['tables']
        rows_by_table = {}
        counts = {}
        for table, columns in self._ARCHIVE_TABLES:
            names = [name.strip() for name in columns.split(',')]
            rows = tables.get(table, [])
            if not isinstance(rows, list):
                raise ValueError(t('归档内容不完整'))
            for row in rows:
                if not isinstance(row, dict) or any(name not in row for name in names):
                    raise ValueError(t('归档内容不完整'))
            rows_by_table[table] = (names, rows)
            counts[table] = len(rows)
        now = int(time.time()) if now is None else int(now)
        with connect(self.path, not dry_run) as db:
            if not merge:
                for table, _ in self._ARCHIVE_TABLES:
                    if db.execute(f'SELECT 1 FROM {table} LIMIT 1').fetchone():
                        raise ValueError(t('归档只能导入到空库，避免覆盖现有数据'))
                if dry_run:
                    return {'path': str(target), 'counts': counts, 'dry_run': True,
                            'merge': False}
                for table, (names, rows) in rows_by_table.items():
                    if not rows:
                        continue
                    sql = (f"INSERT INTO {table} ({','.join(names)}) "
                           f"VALUES ({','.join('?' for _ in names)})")
                    db.executemany(sql, [[row[name] for name in names] for row in rows])
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                              "AND name='article_fts'").fetchone():
                    db.execute("INSERT INTO article_fts(article_fts) VALUES('rebuild')")
                return {'path': str(target), 'counts': counts, 'dry_run': False,
                        'merge': False}
            if dry_run:
                return {'path': str(target), 'counts': counts, 'dry_run': True,
                        'merge': True}
            merged = self._merge_archive(db, rows_by_table, now)
        return {'path': str(target), 'counts': counts, 'dry_run': False,
                'merge': True, 'merged': merged}

    def _remap_state_json(self, state_json, article_map, feed_map):
        try:
            state = json.loads(state_json or '{}')
        except (TypeError, ValueError):
            return state_json
        if isinstance(state, dict):
            if isinstance(state.get('article_ids'), list):
                state['article_ids'] = sorted({article_map[i] for i in state['article_ids']
                                               if i in article_map})
            if isinstance(state.get('source_ids'), list):
                state['source_ids'] = sorted({feed_map[i] for i in state['source_ids']
                                              if i in feed_map})
            evidence = []
            for item in state.get('evidence', []):
                if not isinstance(item, dict):
                    continue
                item = dict(item)
                if item.get('article_id') in article_map:
                    item['article_id'] = article_map[item['article_id']]
                if item.get('feed_id') in feed_map:
                    item['feed_id'] = feed_map[item['feed_id']]
                evidence.append(item)
            state['evidence'] = evidence
        return json.dumps(state, ensure_ascii=False, sort_keys=True)

    def _merge_archive(self, db, rows_by_table, now):
        def rows(table):
            return rows_by_table.get(table, (None, []))[1]

        feed_map, article_map, event_map, topic_map = {}, {}, {}, {}
        feeds_added = 0
        articles_added = 0
        feeds_cols = ['url', 'title', 'source_title', 'group_name', 'enabled', 'etag',
                      'modified', 'last_checked', 'last_error', 'revision']
        for row in rows('feeds'):
            existing = db.execute('SELECT id FROM feeds WHERE url=?', (row['url'],)).fetchone()
            if existing:
                feed_map[row['id']] = existing['id']
            else:
                feed_map[row['id']] = db.execute(
                    f"INSERT INTO feeds({','.join(feeds_cols)}) "
                    f"VALUES({','.join('?' for _ in feeds_cols)})",
                    [row[key] for key in feeds_cols]).lastrowid
                feeds_added += 1
        for row in rows('articles'):
            feed_id = feed_map.get(row['feed_id'])
            if feed_id is None:
                raise ValueError(t('归档内容不完整'))
            existing = db.execute('SELECT id,is_read FROM articles WHERE feed_id=? AND uid=?',
                                  (feed_id, row['uid'])).fetchone()
            if existing:
                article_map[row['id']] = existing['id']
                if row['is_read'] and not existing['is_read']:
                    db.execute('UPDATE articles SET is_read=1 WHERE id=?', (existing['id'],))
            else:
                article_map[row['id']] = db.execute(
                    'INSERT INTO articles(feed_id,uid,title,link,body,published,is_read) '
                    'VALUES(?,?,?,?,?,?,?)',
                    (feed_id, row['uid'], row['title'], row['link'], row['body'],
                     row['published'], row['is_read'])).lastrowid
                articles_added += 1
        for row in rows('article_versions'):
            article_id = article_map.get(row['article_id'])
            if article_id is None:
                continue
            if not db.execute('SELECT 1 FROM article_versions WHERE article_id=? '
                              'AND fingerprint=?', (article_id, row['fingerprint'])).fetchone():
                db.execute('INSERT INTO article_versions(article_id,fingerprint,title,body,'
                           'captured_at) VALUES(?,?,?,?,?)',
                           (article_id, row['fingerprint'], row['title'], row['body'],
                            row['captured_at']))
        events_cols = ['event_key', 'software', 'version', 'stage', 'stage_rank', 'title',
                       'created_at', 'updated_at', 'latest_published']
        for row in rows('events'):
            existing = db.execute('SELECT id FROM events WHERE event_key=?',
                                  (row['event_key'],)).fetchone()
            if existing:
                event_map[row['id']] = existing['id']
            else:
                event_map[row['id']] = db.execute(
                    f"INSERT INTO events({','.join(events_cols)},state_json,fingerprint) "
                    f"VALUES({','.join('?' for _ in events_cols)},'{{}}','')",
                    [row[key] for key in events_cols]).lastrowid
        affected = set()
        for row in rows('event_articles'):
            event_id = event_map.get(row['event_id'])
            article_id = article_map.get(row['article_id'])
            if event_id is None or article_id is None:
                continue
            db.execute('''INSERT OR IGNORE INTO event_articles(event_id,article_id,software,
                          version,stage,stage_rank,official) VALUES(?,?,?,?,?,?,?)''',
                       (event_id, article_id, row['software'], row['version'], row['stage'],
                        row['stage_rank'], row['official']))
            affected.add(event_id)
        for event_id in affected:
            engine.recompute_event(db, event_id, now)
        for row in rows('event_states'):
            event_id = event_map.get(row['event_id'])
            if event_id is None:
                continue
            existing = db.execute('SELECT known_at FROM event_states WHERE event_id=?',
                                  (event_id,)).fetchone()
            if existing and existing['known_at'] >= row['known_at']:
                continue
            state_json = self._remap_state_json(row['state_json'], article_map, feed_map)
            db.execute('''INSERT INTO event_states(event_id,fingerprint,state_json,known_at)
                          VALUES(?,?,?,?) ON CONFLICT(event_id) DO UPDATE SET
                          fingerprint=excluded.fingerprint,state_json=excluded.state_json,
                          known_at=excluded.known_at''',
                       (event_id, row['fingerprint'], state_json, row['known_at']))
        for row in rows('watch_rules'):
            event_id = event_map.get(row['event_id'])
            if event_id is None:
                continue
            existing = db.execute(
                'SELECT id,status,triggered_at FROM watch_rules WHERE event_id=? '
                'AND condition=? AND value=?', (event_id, row['condition'], row['value'])).fetchone()
            if existing:
                if row['status'] == 'triggered' and existing['status'] != 'triggered':
                    db.execute("UPDATE watch_rules SET status='triggered',triggered_at=? "
                               'WHERE id=?', (row['triggered_at'], existing['id']))
                continue
            db.execute('''INSERT INTO watch_rules(event_id,condition,value,status,
                          baseline_json,created_at,triggered_at,checked_at)
                          VALUES(?,?,?,?,?,?,?,?)''',
                       (event_id, row['condition'], row['value'], row['status'],
                        row['baseline_json'], row['created_at'], row['triggered_at'],
                        row['checked_at']))
        for row in rows('feedback'):
            event_id = event_map.get(row['event_id'])
            if event_id is None:
                continue
            existing = db.execute('SELECT created_at FROM feedback WHERE event_id=?',
                                  (event_id,)).fetchone()
            if existing and existing['created_at'] >= row['created_at']:
                continue
            db.execute('''INSERT INTO feedback(event_id,action,topic,created_at)
                          VALUES(?,?,?,?) ON CONFLICT(event_id) DO UPDATE SET
                          action=excluded.action,topic=excluded.topic,
                          created_at=excluded.created_at''',
                       (event_id, row['action'], row['topic'], row['created_at']))
        for row in rows('bookmarks'):
            event_id = event_map.get(row['event_id'])
            if event_id is None:
                continue
            existing = db.execute('SELECT updated_at FROM bookmarks WHERE event_id=?',
                                  (event_id,)).fetchone()
            if existing and existing['updated_at'] >= row['updated_at']:
                continue
            db.execute('''INSERT INTO bookmarks(event_id,note,created_at,updated_at)
                          VALUES(?,?,?,?) ON CONFLICT(event_id) DO UPDATE SET
                          note=excluded.note,created_at=excluded.created_at,
                          updated_at=excluded.updated_at''',
                       (event_id, row['note'], row['created_at'], row['updated_at']))
        for row in rows('filters'):
            if not db.execute('SELECT 1 FROM filters WHERE name=?', (row['name'],)).fetchone():
                db.execute('INSERT INTO filters(name,include_text,exclude_text,enabled,created_at) '
                           'VALUES(?,?,?,?,?)',
                           (row['name'], row['include_text'], row['exclude_text'],
                            row['enabled'], row['created_at']))
        for row in rows('topics'):
            existing = db.execute('SELECT id FROM topics WHERE name=?', (row['name'],)).fetchone()
            if existing:
                topic_map[row['id']] = existing['id']
            else:
                topic_map[row['id']] = db.execute(
                    'INSERT INTO topics(name,description,created_at,updated_at) '
                    'VALUES(?,?,?,?)',
                    (row['name'], row['description'], row['created_at'],
                     row['updated_at'])).lastrowid
        for row in rows('topic_events'):
            topic_id = topic_map.get(row['topic_id'])
            event_id = event_map.get(row['event_id'])
            if topic_id is None or event_id is None:
                continue
            existing = db.execute('SELECT 1 FROM topic_events WHERE topic_id=? AND event_id=?',
                                  (topic_id, event_id)).fetchone()
            if not existing:
                db.execute('INSERT INTO topic_events(topic_id,event_id,note,added_at) '
                           'VALUES(?,?,?,?)',
                           (topic_id, event_id, row['note'], row['added_at']))
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                      "AND name='article_fts'").fetchone():
            db.execute("INSERT INTO article_fts(article_fts) VALUES('rebuild')")
        return {
            'feeds_added': feeds_added,
            'articles_added': articles_added,
            'events_merged': len(event_map),
            'topics_merged': len(topic_map),
        }

    # ------------------------------------------------------------------ #
    # 阶段 6：专题与共享专题包
    # ------------------------------------------------------------------ #
    _TOPIC_TABLES = (
        ('feeds', 'id,url,title,source_title,group_name,enabled,etag,modified,'
                  'last_checked,last_error,revision'),
        ('articles', 'id,feed_id,uid,title,link,body,published,is_read'),
        ('article_versions', 'id,article_id,fingerprint,title,body,captured_at'),
        ('events', 'id,event_key,software,version,stage,stage_rank,title,state_json,'
                   'fingerprint,created_at,updated_at,latest_published'),
        ('event_articles', 'event_id,article_id,software,version,stage,stage_rank,official'),
        ('event_snapshots', 'id,event_id,fingerprint,state_json,created_at'),
    )

    def topics(self):
        with connect(self.path) as db:
            rows = db.execute('''SELECT t.*,
                (SELECT count(*) FROM topic_events te WHERE te.topic_id=t.id) AS event_count
                FROM topics t ORDER BY t.updated_at DESC,t.id DESC''').fetchall()
            return [dict(row) for row in rows]

    def topic_create(self, name, description='', dry_run=False, now=None):
        now = int(time.time()) if now is None else int(now)
        name = str(name or '').strip()
        if not name:
            raise ValueError(t('专题名称不能为空'))
        description = str(description or '').strip()
        with connect(self.path, not dry_run) as db:
            if db.execute('SELECT 1 FROM topics WHERE name=?', (name,)).fetchone():
                raise ValueError(t('专题名称已存在：{name}', name=name))
            topic_id = None
            if not dry_run:
                topic_id = db.execute(
                    'INSERT INTO topics(name,description,created_at,updated_at) '
                    'VALUES(?,?,?,?)', (name, description, now, now)).lastrowid
        return {'id': topic_id, 'name': name, 'description': description,
                'dry_run': dry_run}

    def topic_add(self, topic_id, event_id, note='', dry_run=False, now=None):
        now = int(time.time()) if now is None else int(now)
        note = str(note or '').strip()[:1000]
        with connect(self.path, not dry_run) as db:
            if not db.execute('SELECT 1 FROM topics WHERE id=?', (topic_id,)).fetchone():
                raise ValueError(t('专题不存在：{id}', id=topic_id))
            if not db.execute('SELECT 1 FROM events WHERE id=?', (event_id,)).fetchone():
                raise ValueError(t('事件不存在：{id}', id=event_id))
            if not dry_run:
                db.execute('''INSERT INTO topic_events(topic_id,event_id,note,added_at)
                              VALUES(?,?,?,?) ON CONFLICT(topic_id,event_id) DO UPDATE SET
                              note=excluded.note''', (topic_id, event_id, note, now))
                db.execute('UPDATE topics SET updated_at=? WHERE id=?', (now, topic_id))
        return {'topic_id': topic_id, 'event_id': event_id, 'note': note,
                'dry_run': dry_run}

    def topic_remove(self, topic_id, event_id, dry_run=False, now=None):
        now = int(time.time()) if now is None else int(now)
        with connect(self.path, not dry_run) as db:
            row = db.execute('SELECT 1 FROM topic_events WHERE topic_id=? AND event_id=?',
                             (topic_id, event_id)).fetchone()
            if row is None:
                raise ValueError(t('专题中不存在该事件'))
            if not dry_run:
                db.execute('DELETE FROM topic_events WHERE topic_id=? AND event_id=?',
                           (topic_id, event_id))
                db.execute('UPDATE topics SET updated_at=? WHERE id=?', (now, topic_id))
        return {'topic_id': topic_id, 'event_id': event_id, 'dry_run': dry_run}

    def topic_delete(self, topic_id, dry_run=False):
        with connect(self.path, not dry_run) as db:
            row = db.execute('SELECT * FROM topics WHERE id=?', (topic_id,)).fetchone()
            if row is None:
                raise ValueError(t('专题不存在：{id}', id=topic_id))
            if not dry_run:
                db.execute('DELETE FROM topics WHERE id=?', (topic_id,))
        return {'id': topic_id, 'name': row['name'], 'dry_run': dry_run}

    def topic_events(self, topic_id, context=None, now=None):
        now = int(time.time()) if now is None else int(now)
        context = self._context(context)
        with connect(self.path) as db:
            if not db.execute('SELECT 1 FROM topics WHERE id=?', (topic_id,)).fetchone():
                raise ValueError(t('专题不存在：{id}', id=topic_id))
            rows = db.execute('''SELECT e.*, te.note AS topic_note, te.added_at AS topic_added_at
                                 FROM topic_events te JOIN events e ON e.id=te.event_id
                                 WHERE te.topic_id=? ORDER BY te.added_at DESC,e.latest_published DESC''',
                              (topic_id,)).fetchall()
            feedback_map = self._feedback_map(db)
            filters = self._filter_rules(db)
            views = []
            for row in rows:
                view = self._view(db, row, context, now, feedback_map=feedback_map,
                                  filters=filters)
                view['topic_note'] = row['topic_note']
                view['topic_added_at'] = row['topic_added_at']
                views.append(view)
            return views

    def topic_export(self, topic_id, path, dry_run=False, now=None):
        target = Path(path)
        if target.suffix.lower() != '.json' or not target.parent.is_dir():
            raise ValueError(t('请选择新的 .json 专题包文件，不覆盖已有文件。'))
        if os.path.lexists(target):
            raise FileExistsError(t('请选择新的 .json 专题包文件，不覆盖已有文件。'))
        now = int(time.time()) if now is None else int(now)
        with connect(self.path) as db:
            topic = db.execute('SELECT * FROM topics WHERE id=?', (topic_id,)).fetchone()
            if topic is None:
                raise ValueError(t('专题不存在：{id}', id=topic_id))
            topic_events = [dict(row) for row in db.execute(
                'SELECT event_id,note,added_at FROM topic_events WHERE topic_id=? '
                'ORDER BY added_at,event_id', (topic_id,))]
            event_ids = [row['event_id'] for row in topic_events]
            tables = {}
            if event_ids:
                marks = ','.join('?' for _ in event_ids)
                links = [dict(row) for row in db.execute(
                    f'SELECT event_id,article_id,software,version,stage,stage_rank,official '
                    f'FROM event_articles WHERE event_id IN ({marks})', event_ids)]
                article_ids = sorted({row['article_id'] for row in links})
                feed_ids = sorted({row[0] for row in db.execute(
                    f'SELECT DISTINCT feed_id FROM articles WHERE id IN '
                    f'({",".join("?" for _ in article_ids)})', article_ids)}) if article_ids else []
                def fetch(table, columns, key, ids):
                    if not ids:
                        return []
                    marks = ','.join('?' for _ in ids)
                    return [dict(row) for row in db.execute(
                        f'SELECT {columns} FROM {table} WHERE {key} IN ({marks})', ids)]
                tables = {
                    'feeds': fetch('feeds', dict(self._TOPIC_TABLES)['feeds'], 'id', feed_ids),
                    'articles': fetch('articles', dict(self._TOPIC_TABLES)['articles'], 'id', article_ids),
                    'article_versions': fetch('article_versions',
                                              dict(self._TOPIC_TABLES)['article_versions'],
                                              'article_id', article_ids),
                    'events': fetch('events', dict(self._TOPIC_TABLES)['events'], 'id', event_ids),
                    'event_articles': links,
                    'event_snapshots': fetch('event_snapshots',
                                             dict(self._TOPIC_TABLES)['event_snapshots'],
                                             'event_id', event_ids),
                }
            payload = {
                'format': 'signal-rss-topic', 'version': 1, 'exported_at': now,
                'topic': {'name': topic['name'], 'description': topic['description']},
                'topic_events': topic_events, 'tables': tables,
            }
        if not dry_run:
            with target.open('x', encoding='utf-8') as dest:
                set_secret_permissions(str(target))
                json.dump(payload, dest, ensure_ascii=False, indent=2)
        counts = {table: len(rows) for table, rows in tables.items()}
        return {'path': str(target), 'topic': topic['name'], 'counts': counts,
                'dry_run': dry_run}

    def topic_import(self, path, dry_run=False, name=None, now=None):
        target = Path(path)
        if not target.is_file() or target.stat().st_size > 64 * 1024 * 1024:
            raise ValueError(t('专题包文件不存在或超过 64 MiB'))
        try:
            raw = json.loads(target.read_text(encoding='utf-8'))
        except (OSError, ValueError, TypeError):
            raise ValueError(t('专题包格式无效')) from None
        if (not isinstance(raw, dict) or raw.get('format') != 'signal-rss-topic'
                or raw.get('version') != 1 or not isinstance(raw.get('topic'), dict)
                or not isinstance(raw.get('tables'), dict)
                or not isinstance(raw.get('topic_events'), list)):
            raise ValueError(t('专题包格式无效'))
        topic_name = str(name or raw['topic'].get('name') or '').strip()
        if not topic_name:
            raise ValueError(t('专题名称不能为空'))
        description = str(raw['topic'].get('description') or '').strip()
        tables = raw['tables']
        rows_by_table = {}
        counts = {}
        for table, columns in self._TOPIC_TABLES:
            names = [part.strip() for part in columns.split(',')]
            rows = tables.get(table, [])
            if not isinstance(rows, list):
                raise ValueError(t('专题包内容不完整'))
            for row in rows:
                if not isinstance(row, dict) or any(key not in row for key in names):
                    raise ValueError(t('专题包内容不完整'))
            rows_by_table[table] = (names, rows)
            counts[table] = len(rows)
        event_ids = {row['id'] for row in rows_by_table['events'][1]}
        topic_events = []
        for item in raw['topic_events']:
            if not isinstance(item, dict) or item.get('event_id') not in event_ids:
                raise ValueError(t('专题包内容不完整'))
            topic_events.append(item)
        now = int(time.time()) if now is None else int(now)
        with connect(self.path, not dry_run) as db:
            if db.execute('SELECT 1 FROM topics WHERE name=?', (topic_name,)).fetchone():
                raise ValueError(t('专题名称已存在：{name}', name=topic_name))
            if dry_run:
                return {'path': str(target), 'name': topic_name, 'counts': counts,
                        'dry_run': True}
            feed_map, article_map, event_map = {}, {}, {}
            feeds_cols = ['url', 'title', 'source_title', 'group_name', 'enabled', 'etag',
                          'modified', 'last_checked', 'last_error', 'revision']
            for row in rows_by_table['feeds'][1]:
                existing = db.execute('SELECT id FROM feeds WHERE url=?', (row['url'],)).fetchone()
                if existing:
                    feed_map[row['id']] = existing['id']
                else:
                    feed_map[row['id']] = db.execute(
                        f"INSERT INTO feeds({','.join(feeds_cols)}) "
                        f"VALUES({','.join('?' for _ in feeds_cols)})",
                        [row[key] for key in feeds_cols]).lastrowid
            articles_cols = ['feed_id', 'uid', 'title', 'link', 'body', 'published']
            for row in rows_by_table['articles'][1]:
                feed_id = feed_map.get(row['feed_id'])
                if feed_id is None:
                    raise ValueError(t('专题包内容不完整'))
                existing = db.execute('SELECT id FROM articles WHERE feed_id=? AND uid=?',
                                      (feed_id, row['uid'])).fetchone()
                if existing:
                    article_map[row['id']] = existing['id']
                else:
                    article_map[row['id']] = db.execute(
                        f"INSERT INTO articles({','.join(articles_cols)},is_read) "
                        f"VALUES({','.join('?' for _ in articles_cols)},0)",
                        [feed_id, row['uid'], row['title'], row['link'], row['body'],
                         row['published']]).lastrowid
            for row in rows_by_table['article_versions'][1]:
                article_id = article_map.get(row['article_id'])
                if article_id is None:
                    continue
                exists = db.execute(
                    'SELECT 1 FROM article_versions WHERE article_id=? AND fingerprint=?',
                    (article_id, row['fingerprint'])).fetchone()
                if not exists:
                    db.execute('INSERT INTO article_versions(article_id,fingerprint,title,body,'
                               'captured_at) VALUES(?,?,?,?,?)',
                               (article_id, row['fingerprint'], row['title'], row['body'],
                                row['captured_at']))
            events_cols = ['event_key', 'software', 'version', 'stage', 'stage_rank', 'title',
                           'created_at', 'updated_at', 'latest_published']
            for row in rows_by_table['events'][1]:
                existing = db.execute('SELECT id FROM events WHERE event_key=?',
                                      (row['event_key'],)).fetchone()
                if existing:
                    event_map[row['id']] = existing['id']
                else:
                    event_map[row['id']] = db.execute(
                        f"INSERT INTO events({','.join(events_cols)},state_json,fingerprint) "
                        f"VALUES({','.join('?' for _ in events_cols)},'{{}}','')",
                        [row[key] for key in events_cols]).lastrowid
            affected = set()
            for row in rows_by_table['event_articles'][1]:
                event_id = event_map.get(row['event_id'])
                article_id = article_map.get(row['article_id'])
                if event_id is None or article_id is None:
                    continue
                db.execute('''INSERT OR IGNORE INTO event_articles(event_id,article_id,software,
                              version,stage,stage_rank,official) VALUES(?,?,?,?,?,?,?)''',
                           (event_id, article_id, row['software'], row['version'], row['stage'],
                            row['stage_rank'], row['official']))
                affected.add(event_id)
            for event_id in affected:
                engine.recompute_event(db, event_id, now)
            topic_id = db.execute(
                'INSERT INTO topics(name,description,created_at,updated_at) VALUES(?,?,?,?)',
                (topic_name, description, now, now)).lastrowid
            added_events = 0
            for item in topic_events:
                event_id = event_map.get(item['event_id'])
                if event_id is None:
                    continue
                db.execute('INSERT OR IGNORE INTO topic_events(topic_id,event_id,note,added_at) '
                           'VALUES(?,?,?,?)', (topic_id, event_id, str(item.get('note') or '')[:1000],
                                              item.get('added_at') or now))
                added_events += 1
        return {'path': str(target), 'topic_id': topic_id, 'name': topic_name,
                'events': added_events, 'counts': counts, 'dry_run': False}
