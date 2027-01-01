"""可解释的事件归组、增量快照、条件追踪与推荐排序（纯本地规则）。"""
import hashlib
import json
import re
import time
from datetime import datetime
from urllib.parse import urlsplit

from ...i18n import t

STAGES = {'dev': 0, 'alpha': 1, 'beta': 2, 'rc': 3, 'stable': 4}
STAGE_LABELS = {
    'dev': '开发版', 'alpha': '预览版', 'beta': '测试版',
    'rc': '候选版', 'stable': '正式版',
}
CONDITIONS = {
    'stable_release': '正式版发布',
    'version_gte': '版本达到指定值',
    'source_confirmed': '指定来源确认',
    'new_revision': '原文出现修订',
    'material_change': '事件有实质变化',
    'remind_at': '到指定时间提醒',
}

_VERSION = re.compile(
    r'(?<![\w.])v?(\d+\.\d+(?:\.\d+)?)(?:[\s\-_.]*?(RC|alpha|beta|preview|dev|stable)'
    r'[\s\-_.]*?(\d+)?)?', re.I)
_STOP = {
    'the', 'a', 'an', 'new', 'release', 'releases', 'version', 'available',
    'for', 'testing', 'from', 'of', 'in', 'on', 'with', 'and', 'to', 'is',
    'notes', 'blog', 'news', 'announcements', 'official', 'update', 'updates',
}
_GENERIC = {'framework', 'core', 'project', 'package', 'library'}


def _clean_words(text):
    return re.findall(r'[A-Za-z][A-Za-z0-9+.#_-]*', text or '')


def _slug(text):
    return re.sub(r'[^a-z0-9]+', '-', (text or '').lower()).strip('-')


def _version_tuple(value):
    parts = [int(x) for x in re.findall(r'\d+', str(value or ''))[:3]]
    return tuple(parts + [0] * (3 - len(parts)))


def parse_version(value):
    """校验条件值，返回可比较版本元组。"""
    text = str(value or '').strip().lstrip('vV')
    if not re.fullmatch(r'\d+(?:\.\d+){0,2}', text):
        raise ValueError(t('版本号格式无效'))
    return _version_tuple(text)


def version_fingerprint(title, body):
    return hashlib.sha256(((title or '') + '\0' + (body or '')).encode('utf-8')).hexdigest()


def _infer_software(feed):
    url = str(feed.get('url') or '')
    try:
        parts = urlsplit(url)
        host = (parts.hostname or '').lower()
        path = parts.path.strip('/')
    except ValueError:
        host, path = '', ''
    if host == 'github.com' and '/' in path:
        owner, repo = path.split('/', 1)[0], path.split('/', 1)[1].split('/')[0]
        if owner and repo:
            return f'{owner}/{repo}'
    if host.endswith('php.net'):
        return 'PHP'
    if host.endswith('laravel.com'):
        return 'Laravel'
    for label in ('php', 'laravel', 'redis', 'mysql'):
        if label in host.split('.'):
            return label.capitalize() if label != 'php' else 'PHP'
    for text in (feed.get('title'), feed.get('source_title'), feed.get('group_name')):
        words = _clean_words(text)
        words = [w for w in words if w.lower() not in _STOP and w.lower() not in _GENERIC]
        if words:
            return ' '.join(words[:2])
    return 'News'


def _stage_from(text, captured=None):
    lower = (text or '').lower()
    if captured:
        key = captured.lower()
        if key in STAGES:
            return key
    if re.search(r'\brc\s*\d*\b|release[ -]candidate|候选', lower):
        return 'rc'
    if re.search(r'\balpha\b|\bpreview\b|\bdev\b|\bnightly\b|snapshot|开发版|预览版', lower):
        return 'alpha'
    if re.search(r'\bbeta\b|\btesting\b|测试版', lower):
        return 'beta'
    return 'stable'


def _software_from_prefix(title, start, feed):
    prefix = title[:start]
    words = [w for w in _clean_words(prefix) if w.lower() not in _STOP]
    if not words:
        return _infer_software(feed)
    # 去掉版本号前面的 "Release notes from framework" 之类噪声词。
    software = ' '.join(words[-3:]).strip('.-_ ')
    return software or _infer_software(feed)


def _is_official(feed, software):
    words = [w.lower() for w in re.findall(r'[A-Za-z0-9]+', software or '')]
    words = [w for w in words if len(w) >= 3 and w not in _GENERIC]
    if not words:
        return False
    url = str(feed.get('url') or '')
    try:
        parts = urlsplit(url)
        host = (parts.hostname or '').lower()
        path = parts.path.lower()
    except ValueError:
        host, path = '', ''
    if any(word in host for word in words):
        return True
    if host.endswith('github.com') and any(word in path for word in words):
        return True
    return False


def extract_event(article, feed):
    """从标题提取技术发布事件；无法可靠识别版本时保守归入标题主题。"""
    title = str(article.get('title') or '').strip()
    if not title:
        return None
    match = _VERSION.search(title)
    allow = bool(match and (match.start() > 0 or title[:1].lower() == 'v'
                            or _clean_words(title[:match.start()])))
    if match and allow:
        software = _software_from_prefix(title, match.start(), feed)
        version = match.group(1)
        stage = _stage_from(title, match.group(2))
        parts = [int(x) for x in version.split('.')]
        series = '.'.join(str(x) for x in parts[:2])
        if software and re.search(r'[A-Za-z]', software):
            return {
                'event_key': f'release:{_slug(software)}:{series}',
                'software': software,
                'version': version,
                'version_tuple': _version_tuple(version),
                'stage': stage,
                'stage_rank': STAGES[stage],
                'title': f'{software} {version}',
                'official': _is_official(feed, software),
            }
    normalized = re.sub(r'[^\w\u4e00-\u9fff]+', ' ', title.lower()).strip()
    if not normalized:
        return None
    digest = hashlib.sha1(normalized.encode('utf-8')).hexdigest()[:16]
    return {
        'event_key': f'topic:{digest}',
        'software': '', 'version': '', 'version_tuple': (0, 0, 0),
        'stage': '', 'stage_rank': 0, 'title': title, 'official': False,
    }


def _ensure_versions(db, article_id, title, body, now):
    row = db.execute('SELECT 1 FROM article_versions WHERE article_id=? LIMIT 1',
                     (article_id,)).fetchone()
    if row is None:
        db.execute('''INSERT INTO article_versions(article_id,fingerprint,title,body,captured_at)
                      VALUES(?,?,?,?,?)''',
                   (article_id, version_fingerprint(title, body), title, body, now))


def ingest_feed(db, feed_id, now=None):
    """把某来源的文章重新归入事件；事件键或来源元数据改变时可安全重跑。"""
    now = int(time.time()) if now is None else int(now)
    feed_row = db.execute('SELECT * FROM feeds WHERE id=?', (feed_id,)).fetchone()
    if feed_row is None:
        return
    feed = dict(feed_row)
    articles = [dict(row) for row in db.execute(
        'SELECT id,title,body,link,published,feed_id FROM articles WHERE feed_id=?', (feed_id,))]
    affected = set()
    for article in articles:
        _ensure_versions(db, article['id'], article['title'], article['body'], now)
        old = [row[0] for row in db.execute(
            'SELECT event_id FROM event_articles WHERE article_id=?', (article['id'],))]
        affected.update(old)
        db.execute('DELETE FROM event_articles WHERE article_id=?', (article['id'],))
        extracted = extract_event(article, feed)
        if extracted is None:
            continue
        db.execute('''INSERT INTO events(event_key,software,version,stage,stage_rank,title,
                      state_json,fingerprint,created_at,updated_at,latest_published)
                      VALUES(?,?,?,?,?,?,'{}','',?,?,?)
                      ON CONFLICT(event_key) DO UPDATE SET
                      software=excluded.software,version=excluded.version,
                      stage=excluded.stage,stage_rank=excluded.stage_rank,title=excluded.title''',
                   (extracted['event_key'], extracted['software'], extracted['version'],
                    extracted['stage'], extracted['stage_rank'], extracted['title'],
                    now, now, article['published'] or 0))
        event_id = db.execute('SELECT id FROM events WHERE event_key=?',
                              (extracted['event_key'],)).fetchone()[0]
        db.execute('''INSERT OR REPLACE INTO event_articles(event_id,article_id,software,
                      version,stage,stage_rank,official) VALUES(?,?,?,?,?,?,?)''',
                   (event_id, article['id'], extracted['software'], extracted['version'],
                    extracted['stage'], extracted['stage_rank'], int(extracted['official'])))
        affected.add(event_id)
    for event_id in affected:
        recompute_event(db, event_id, now)
    prune_events(db)


def rebuild(db, now=None):
    now = int(time.time()) if now is None else int(now)
    db.execute('DELETE FROM event_articles')
    db.execute('DELETE FROM events')
    for row in db.execute('SELECT id FROM feeds ORDER BY id').fetchall():
        ingest_feed(db, row[0], now)
    prune_events(db)


def prune_events(db):
    db.execute('''DELETE FROM events WHERE id NOT IN
                  (SELECT DISTINCT event_id FROM event_articles)''')


def recompute_event(db, event_id, now=None):
    now = int(time.time()) if now is None else int(now)
    rows = [dict(row) for row in db.execute('''
        SELECT a.id AS article_id,a.title,a.body,a.link,a.published,a.feed_id,
               ea.software,ea.version,ea.stage,ea.stage_rank,ea.official,
               f.title AS feed_title,f.source_title,f.url AS feed_url,
               (SELECT count(*) FROM article_versions v WHERE v.article_id=a.id) AS versions
        FROM event_articles ea JOIN articles a ON a.id=ea.article_id
        JOIN feeds f ON f.id=a.feed_id WHERE ea.event_id=?''', (event_id,))]
    if not rows:
        return
    primary = max(rows, key=lambda r: (
        _version_tuple(r['version']), r['stage_rank'], r['published'] or 0, r['article_id']))
    software = primary['software'] or ''
    version = primary['version'] or ''
    stage = primary['stage'] or ''
    stage_rank = int(primary['stage_rank'] or 0)
    revisions = sum(max(0, int(r['versions']) - 1) for r in rows)
    official = any(bool(r['official']) for r in rows)
    article_ids = sorted(r['article_id'] for r in rows)
    source_ids = sorted({r['feed_id'] for r in rows})
    latest = max((r['published'] or 0) for r in rows)
    title = f'{software} {version}'.strip() if software and version else primary['title']
    evidence = [{
        'article_id': r['article_id'], 'title': r['title'], 'link': r['link'],
        'published': r['published'] or 0, 'feed_id': r['feed_id'],
        'feed_title': r['feed_title'] or r['source_title'] or r['feed_url'],
        'feed_url': r['feed_url'], 'official': bool(r['official']),
        'version': r['version'], 'stage': r['stage'],
        'snippet': ' '.join((r['body'] or '').split())[:280],
    } for r in rows]
    material = {
        'software': software, 'version': version, 'stage': stage,
        'official_confirmed': official, 'revisions': revisions,
    }
    fingerprint = hashlib.sha256(json.dumps(
        material, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()
    state = {
        **material, 'stage_rank': stage_rank, 'title': title,
        'article_ids': article_ids, 'source_ids': source_ids,
        'article_count': len(rows), 'source_count': len(source_ids),
        'latest_published': latest, 'evidence': evidence, 'fingerprint': fingerprint,
    }
    state_json = json.dumps(state, ensure_ascii=False, sort_keys=True)
    db.execute('''UPDATE events SET software=?,version=?,stage=?,stage_rank=?,title=?,
                  state_json=?,fingerprint=?,updated_at=?,latest_published=? WHERE id=?''',
               (software, version, stage, stage_rank, title, state_json,
                fingerprint, now, latest, event_id))
    last = db.execute('SELECT fingerprint FROM event_snapshots WHERE event_id=? '
                      'ORDER BY id DESC LIMIT 1', (event_id,)).fetchone()
    if last is None or last['fingerprint'] != fingerprint:
        db.execute('''INSERT INTO event_snapshots(event_id,fingerprint,state_json,created_at)
                      VALUES(?,?,?,?)''', (event_id, fingerprint, state_json, now))


def _event_state(row):
    try:
        return json.loads(row['state_json'] or '{}')
    except (TypeError, ValueError):
        return {}


def delta(state, known):
    current_ids = list(state.get('article_ids') or [])
    if not known:
        return {
            'known': False, 'changed': True, 'new_event': True, 'material': True,
            'new_articles': len(current_ids), 'new_article_ids': current_ids,
            'changes': [{'field': 'new_event', 'from': None, 'to': state.get('title', '')}],
        }
    known_ids = set(known.get('article_ids') or [])
    new_ids = [aid for aid in current_ids if aid not in known_ids]
    changes = []
    for field in ('version', 'stage', 'official_confirmed', 'revisions'):
        before, after = known.get(field), state.get(field)
        if before != after:
            changes.append({'field': field, 'from': before, 'to': after})
    return {
        'known': True, 'changed': bool(changes), 'new_event': False,
        'material': bool(changes), 'new_articles': len(new_ids),
        'new_article_ids': new_ids, 'changes': changes,
    }


def baseline(state):
    return {
        'fingerprint': state.get('fingerprint', ''),
        'revisions': state.get('revisions', 0),
        'version': state.get('version', ''),
        'stage_rank': state.get('stage_rank', 0),
    }


def _remind_timestamp(value):
    text = str(value or '').strip()
    if not text:
        raise ValueError(t('请提供提醒时间'))
    if text.isdigit():
        return int(text)
    try:
        return int(datetime.fromisoformat(text).timestamp())
    except ValueError:
        raise ValueError(t('提醒时间格式无效')) from None


def evaluate_watch(condition, value, state, base, now=None):
    now = int(time.time()) if now is None else int(now)
    if condition not in CONDITIONS:
        raise ValueError(t('不支持的追踪条件'))
    if condition == 'stable_release':
        return int(state.get('stage_rank') or 0) >= STAGES['stable']
    if condition == 'version_gte':
        target = parse_version(value)
        return _version_tuple(state.get('version')) >= target
    if condition == 'source_confirmed':
        if not state.get('official_confirmed'):
            return False
        needle = str(value or '').strip().lower()
        if not needle:
            return True
        return any(needle in ' '.join(str(e.get(k) or '') for k in ('feed_title', 'feed_url', 'link')).lower()
                   for e in state.get('evidence', []) if e.get('official'))
    if condition == 'new_revision':
        return int(state.get('revisions') or 0) > int(base.get('revisions') or 0)
    if condition == 'material_change':
        return state.get('fingerprint', '') != base.get('fingerprint', '')
    if condition == 'remind_at':
        return now >= _remind_timestamp(value)
    return False


def validate_condition_value(condition, value):
    if condition not in CONDITIONS:
        raise ValueError(t('不支持的追踪条件'))
    text = str(value or '').strip()
    if condition == 'version_gte':
        parse_version(text)
    elif condition == 'remind_at':
        _remind_timestamp(text)
    elif condition != 'source_confirmed' and text:
        raise ValueError(t('此条件不需要值'))
    return text


def check_watches(db, now=None):
    now = int(time.time()) if now is None else int(now)
    triggered = []
    rows = db.execute('''SELECT w.*, e.state_json, e.title AS event_title FROM watch_rules w
                         JOIN events e ON e.id=w.event_id WHERE w.status='active' ''').fetchall()
    for row in rows:
        state = _event_state(row)
        try:
            base = json.loads(row['baseline_json'] or '{}')
        except (TypeError, ValueError):
            base = {}
        hit = evaluate_watch(row['condition'], row['value'], state, base, now)
        if hit:
            db.execute("UPDATE watch_rules SET status='triggered',triggered_at=?,checked_at=? "
                       "WHERE id=?", (now, now, row['id']))
            triggered.append({'rule_id': row['id'], 'event_id': row['event_id'],
                              'condition': row['condition'], 'value': row['value'],
                              'event_title': row['event_title']})
        else:
            db.execute('UPDATE watch_rules SET checked_at=? WHERE id=?', (now, row['id']))
    return triggered


def watch_label(condition):
    return t(CONDITIONS.get(condition, condition))


def stage_label(stage):
    return t(STAGE_LABELS.get(stage, stage or '—'))


def estimate_seconds(state):
    return min(90, 30 + 15 * max(0, int(state.get('source_count') or 1) - 1))


def reasons_for(event, change, env_reasons, watch_triggered, interests=None, now=None,
                feedback=None):
    now = int(time.time()) if now is None else int(now)
    state = event
    reasons = []

    def add(code, label, points, **extra):
        reasons.append({'code': code, 'label': label, 'points': points, **extra})

    if watch_triggered:
        add('watch', t('你等待的条件已满足'), 35)
    if change.get('new_event'):
        add('new', t('首次发现的事件'), 25)
    elif change.get('changed'):
        add('change', t('事件有新的版本或状态变化'), 30)
    if env_reasons:
        series = ', '.join(sorted({str(r.get('series') or '') for r in env_reasons if r.get('series')}))
        add('environment', t('与本机 PHP 版本有关'), 20, detail=series)
    if state.get('official_confirmed'):
        add('official', t('来自官方或项目来源'), 15)
    if any(c.get('field') == 'revisions' for c in change.get('changes', [])):
        add('revision', t('原始文章有修订'), 10)
    for word in (interests or []):
        token = str(word).strip().lower()
        if token and token in (str(state.get('title') or '') + ' ' + str(state.get('software') or '')).lower():
            add('interest', t('匹配关注主题：{topic}', topic=word), 20, detail=word)
            break
    if feedback:
        more, less = int(feedback.get('more', 0)), int(feedback.get('less', 0))
        if more > less:
            add('feedback_more', t('你反馈过想多看类似内容'), 15)
        elif less > more:
            add('feedback_less', t('你反馈过想少看类似内容'), -20)
    if state.get('latest_published') and now - int(state['latest_published']) <= 7 * 86400:
        add('recent', t('近期更新'), 10)
    if not env_reasons and not any(r['code'] == 'interest' for r in reasons):
        add('explore', t('探索相关主题'), 5)
    score = max(0, min(100, sum(r['points'] for r in reasons)))
    return score, reasons
