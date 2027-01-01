# -*- coding: utf-8 -*-
"""讯脉 CLI：仅显式 refresh 联网，预览与正式操作共用 Reader 校验。"""
import argparse

from core.i18n import t
from core.plugins.rss import engine

from .common import COMMON, Result, _leaf


def _reader():
    from core.plugins.rss.service import Reader

    return Reader()


def _text(value: str) -> str:
    """外部订阅内容不能向终端输出控制序列。"""
    return ''.join(ch for ch in value if ch.isprintable() or ch == '\n')


def cmd_feeds(a, r: Result) -> Result:
    feeds = _reader().feeds()
    r.data = {"feeds": feeds, "count": len(feeds)}
    r.say(t("共 {n} 条", n=len(feeds)))
    for feed in feeds:
        state = t("已启用") if feed['enabled'] else t("已停用")
        r.say(_text(f"#{feed['id']} [{state}] {feed['group_name']} {feed['title']} "
                    f"{feed['url']}  unread={feed['unread']}"))
        if feed['last_error']:
            r.say('  ! ' + _text(feed['last_error']))
    return r


def cmd_articles(a, r: Result) -> Result:
    items = _reader().articles(query=a.query, feed_id=a.feed, unread=a.unread,
                               limit=a.limit, offset=a.offset)
    r.data = {"articles": items, "count": len(items)}
    r.say(t("共 {n} 条", n=len(items)))
    for item in items:
        marker = ' ' if item['is_read'] else '*'
        r.say(_text(f"{marker} #{item['id']} [{item['feed_title']}] {item['title']}"))
    return r


def cmd_show(a, r: Result) -> Result:
    item = _reader().article(a.id)
    r.data = {"article": item}
    return r.say(_text(f"{item['title']} — {item['feed_title']}\n{item['link']}\n\n{item['body']}"))


def cmd_events(a, r: Result) -> Result:
    events = _reader().events(include_unchanged=not a.changed,
                              include_muted=getattr(a, 'include_muted', False))
    r.data = {'events': events, 'count': len(events)}
    r.say(t("共 {n} 条", n=len(events)))
    for event in events:
        flag = '!' if event['watch_triggered'] else ('*' if event['changed'] else ' ')
        stage = event.get('stage_label') or ''
        r.say(_text(f"{flag} #{event['id']} {event['title']} {stage} "
                    f"score={event['score']} sources={event['source_count']}"))
    return r


def cmd_changes(a, r: Result) -> Result:
    event = _reader().changes(a.event)
    r.data = {'event': event}
    r.say(_text(f"{event['title']} ({event.get('stage_label', '')})\n"
                f"changed={event['changed']} new_articles={event['new_articles']}"))
    for item in event.get('reasons', []):
        r.say(_text('  · ' + item['label']))
    return r


def cmd_today(a, r: Result) -> Result:
    data = _reader().today(minutes=a.minutes, interests=a.interest)
    r.data = data
    r.say(t("今日精选：预计 {seconds} 秒，还有 {left} 条未列入",
            seconds=data['estimated_seconds'], left=data['remaining_count']))
    for event in data['events']:
        r.say(_text(f"#{event['id']} {event['title']} score={event['score']}"))
        for item in event.get('reasons', []):
            r.say(_text('  · ' + item['label']))
    return r


def cmd_watches(a, r: Result) -> Result:
    rows = _reader().watches(a.event)
    r.data = {'watches': rows, 'count': len(rows)}
    r.say(t("共 {n} 条", n=len(rows)))
    for row in rows:
        r.say(_text(f"#{row['id']} event={row['event_id']} {row['condition_label']} "
                    f"[{row['status']}] {row['event_title']}"))
    return r


def cmd_related(a, r: Result) -> Result:
    events = _reader().related()
    r.data = {'events': events, 'count': len(events)}
    r.say(t("共 {n} 条", n=len(events)))
    for event in events:
        r.say(_text(f"#{event['id']} {event['title']} score={event['score']}"))
    return r


def cmd_conditions(a, r: Result) -> Result:
    items = [{'code': code, 'label': engine.watch_label(code)} for code in engine.CONDITIONS]
    r.data = {'conditions': items, 'count': len(items)}
    for item in items:
        r.say(_text(f"{item['code']}  {item['label']}"))
    return r


def cmd_bookmarks(a, r: Result) -> Result:
    rows = _reader().bookmarks()
    r.data = {'bookmarks': rows, 'count': len(rows)}
    r.say(t("共 {n} 条", n=len(rows)))
    for row in rows:
        note = f" — {_text(row['bookmark_note'])}" if row.get('bookmark_note') else ''
        r.say(_text(f"#{row['id']} {row['title']}{note}"))
    return r


def cmd_revisions(a, r: Result) -> Result:
    data = _reader().revisions(a.article)
    r.data = data
    r.say(_text(f"{data['article']['title']} · {len(data['versions'])} revisions"))
    for version in data['versions']:
        r.say(_text(f"#{version['id']} {version['title']}"))
    return r


def cmd_review(a, r: Result) -> Result:
    data = _reader().review(days=a.days)
    r.data = data
    r.say(t("回顾 {days} 天：变化 {changed} 个事件，已了解 {ack} 个",
            days=data['days'], changed=data['changed_events'], ack=data['acknowledged']))
    for event in data['events']:
        r.say(_text(f"#{event['id']} {event['title']} score={event['score']}"))
    return r


def cmd_topics(a, r: Result) -> Result:
    rows = _reader().topics()
    r.data = {'topics': rows, 'count': len(rows)}
    r.say(t("共 {n} 条", n=len(rows)))
    for row in rows:
        r.say(_text(f"#{row['id']} {row['name']} events={row['event_count']}"))
    return r


def cmd_topic_events(a, r: Result) -> Result:
    rows = _reader().topic_events(a.topic)
    r.data = {'events': rows, 'count': len(rows)}
    r.say(t("共 {n} 条", n=len(rows)))
    for row in rows:
        r.say(_text(f"#{row['id']} {row['title']}"))
    return r


def cmd_discover(a, r: Result) -> Result:
    rows = _reader().discover(a.url)
    r.data = {'candidates': rows, 'count': len(rows)}
    if not rows:
        r.say(t('未发现 RSS / Atom 订阅地址'))
    for row in rows:
        title = f" {row['title']}" if row.get('title') else ''
        r.say(_text(f"{row['url']}  [{row['type']}]{title}"))
    return r


def cmd_filters(a, r: Result) -> Result:
    rows = _reader().filters()
    r.data = {'filters': rows, 'count': len(rows)}
    r.say(t("共 {n} 条", n=len(rows)))
    for row in rows:
        r.say(_text(f"#{row['id']} {row['name']} include={row['include_text']} "
                    f"exclude={row['exclude_text']}"))
    return r


def cmd_brief(a, r: Result) -> Result:
    data = _reader().brief(a.event, question=a.question, use_ai=a.ai)
    r.data = {'brief': data}
    r.say(_text(data['summary']))
    for point in data.get('key_points', []):
        r.say(_text('  · ' + point))
    if data.get('answer'):
        r.say(_text('Q: ' + a.question + '\nA: ' + data['answer']))
    if data.get('ai'):
        r.say(_text('AI: ' + data['ai']))
    return r


def cmd_projects(a, r: Result) -> Result:
    from core.plugins.rss.context import local_context
    projects = local_context().get('projects', [])
    r.data = {'projects': projects, 'count': len(projects)}
    for project in projects:
        r.say(_text(f"{project['path']}  packages={len(project['packages'])}"))
    return r


def cmd_write(a, r: Result) -> Result:
    if (a.action in ('remove', 'unwatch', 'unbookmark', 'filter-remove',
                     'topic-remove', 'topic-delete') and not a.dry_run and not a.yes):
        return r.fail(t("删除需要 --yes"))
    reader = _reader()
    if a.action == 'add':
        data = reader.add(a.url, title=a.title, group_name=a.group_name, dry_run=a.dry_run)
    elif a.action == 'update':
        if all(v is None for v in (a.url, a.title, a.group_name, a.enabled)):
            return r.fail(t("请至少指定一个要更新的字段"))
        data = reader.update(a.feed, url=a.url, title=a.title, group_name=a.group_name,
                             enabled=a.enabled, dry_run=a.dry_run)
    elif a.action == 'remove':
        data = reader.remove(a.feed, dry_run=a.dry_run)
    elif a.action == 'refresh':
        data = reader.refresh(feed_id=a.feed, dry_run=a.dry_run,
                              due_minutes=getattr(a, 'due_minutes', 0))
    elif a.action == 'mark':
        data = reader.mark(a.id, is_read=not a.unread, dry_run=a.dry_run)
    elif a.action == 'ack':
        data = reader.acknowledge(a.event, dry_run=a.dry_run)
    elif a.action == 'watch':
        data = reader.watch(a.event, a.when, value=a.value, dry_run=a.dry_run)
    elif a.action == 'watch-natural':
        data = reader.watch_natural(a.event, a.text, dry_run=a.dry_run)
    elif a.action == 'unwatch':
        data = reader.unwatch(a.id, dry_run=a.dry_run)
    elif a.action == 'feedback':
        data = reader.feedback(a.event, a.feedback_action, dry_run=a.dry_run)
    elif a.action == 'bookmark':
        data = reader.bookmark(a.event, note=a.note, dry_run=a.dry_run)
    elif a.action == 'unbookmark':
        data = reader.unbookmark(a.event, dry_run=a.dry_run)
    elif a.action == 'filter-add':
        data = reader.add_filter(a.name, a.include, exclude_text=a.exclude, dry_run=a.dry_run)
    elif a.action == 'filter-remove':
        data = reader.remove_filter(a.id, dry_run=a.dry_run)
    elif a.action == 'archive-export':
        data = reader.export_archive(a.file, dry_run=a.dry_run)
    elif a.action == 'archive-import':
        data = reader.import_archive(a.file, dry_run=a.dry_run, merge=a.merge)
    elif a.action == 'topic-create':
        data = reader.topic_create(a.name, description=a.description, dry_run=a.dry_run)
    elif a.action == 'topic-add':
        data = reader.topic_add(a.topic, a.event, note=a.note, dry_run=a.dry_run)
    elif a.action == 'topic-remove':
        data = reader.topic_remove(a.topic, a.event, dry_run=a.dry_run)
    elif a.action == 'topic-delete':
        data = reader.topic_delete(a.id, dry_run=a.dry_run)
    elif a.action == 'topic-export':
        data = reader.topic_export(a.topic, a.file, dry_run=a.dry_run)
    elif a.action == 'topic-import':
        data = reader.topic_import(a.file, dry_run=a.dry_run, name=a.name)
    elif a.action == 'import':
        data = reader.import_opml(a.file, dry_run=a.dry_run)
    elif a.action == 'export':
        data = reader.export_opml(a.file, dry_run=a.dry_run)
    else:
        raise ValueError(a.action)

    r.data = {**data, 'dry_run': a.dry_run}
    prefix = '[dry-run] ' if a.dry_run else ''
    fields = '  '.join(f'{k}={v}' for k, v in data.items() if k not in ('dry_run', 'errors'))
    r.say(prefix + a.command + '  ' + _text(fields))
    if a.action == 'refresh' and data['failed']:
        return r.fail(_text('\n'.join(data['errors'])) or f"rss.refresh: failed={data['failed']}")
    return r


def _positive(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError('必须是正整数')
    return number


def _offset(value):
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError('偏移量不能为负数')
    return number


def _nonnegative(value):
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError('不能为负数')
    return number


def register(sub) -> None:
    group = sub.add_parser('rss', help='讯脉：RSS / Atom 订阅与离线阅读', parents=[COMMON])
    actions = group.add_subparsers(dest='action', metavar='<action>')

    def write(name, help_text):
        p = _leaf(actions, name, cmd_write, 'rss.' + name, help_text, allow_abbrev=False)
        p.add_argument('--dry-run', action='store_true', help='只预览，不写入、不联网')
        return p

    _leaf(actions, 'feeds', cmd_feeds, 'rss.feeds', '列出订阅源、未读数与最近错误')
    p = write('add', '添加订阅源（不立即抓取）')
    p.add_argument('--url', required=True, help='RSS / Atom 订阅地址')
    p.add_argument('--title', default='', help='自定义标题')
    p.add_argument('--group', dest='group_name', default='', help='分组名称')
    p = _leaf(actions, 'discover', cmd_discover, 'rss.discover', '从网页发现 RSS / Atom 订阅地址')
    p.add_argument('--url', required=True, help='网站首页或订阅地址')

    p = write('update', '修改订阅源（至少指定一个字段）')
    p.add_argument('--feed', type=_positive, required=True, help='订阅源 ID')
    p.add_argument('--url', help='新的订阅地址')
    p.add_argument('--title', help='自定义标题，传空字符串清除')
    p.add_argument('--group', dest='group_name', help='分组名称，传空字符串清除')
    state = p.add_mutually_exclusive_group()
    state.add_argument('--enable', dest='enabled', action='store_true', default=None, help='启用订阅')
    state.add_argument('--disable', dest='enabled', action='store_false', default=None, help='停用订阅')

    p = write('remove', '删除订阅源及其本地文章（执行需 --yes）')
    p.add_argument('--feed', type=_positive, required=True, help='订阅源 ID')
    p.add_argument('--yes', action='store_true', help='确认删除订阅源及文章')
    p = write('refresh', '联网刷新订阅源，任一源失败时退出码为 1')
    p.add_argument('--feed', type=_positive, help='订阅源 ID（默认刷新所有启用的源）')
    p.add_argument('--due-minutes', type=_nonnegative, default=0,
                   help='只刷新距上次检查超过该分钟数的源（供外部定时任务使用）')

    p = _leaf(actions, 'articles', cmd_articles, 'rss.articles', '离线搜索本地文章（* 表示未读）')
    p.add_argument('--query', default='', help='搜索关键词')
    p.add_argument('--feed', type=_positive, help='只看指定订阅源 ID')
    p.add_argument('--unread', action='store_true', help='只看未读文章')
    p.add_argument('--limit', type=_positive, default=100, help='最多返回条数（1 至 500）')
    p.add_argument('--offset', type=_offset, default=0, help='跳过条数（默认 0）')
    p = _leaf(actions, 'show', cmd_show, 'rss.show', '查看本地文章正文，不改变已读状态')
    p.add_argument('--id', type=_positive, required=True, help='文章 ID')
    p = write('mark', '标记文章为已读或未读（默认已读）')
    p.add_argument('--id', type=_positive, required=True, help='文章 ID')
    p.add_argument('--unread', action='store_true', help='改为未读')

    p = write('import', '从本地 OPML 导入订阅源，不抓取文章')
    p.add_argument('--file', required=True, help='OPML 文件路径')
    p = write('export', '导出订阅源到新 OPML 文件，不覆盖已有文件')
    p.add_argument('--file', required=True, help='尚不存在的 .opml 文件路径')

    p = _leaf(actions, 'events', cmd_events, 'rss.events', '列出本地事件与增量状态')
    p.add_argument('--changed', action='store_true', help='只列有新变化或已触发追踪的事件')
    p.add_argument('--include-muted', action='store_true', help='包含被静音规则匹配的事件')
    p = _leaf(actions, 'changes', cmd_changes, 'rss.changes', '查看事件证据、快照与推荐原因')
    p.add_argument('--event', type=_positive, required=True, help='事件 ID')
    p = _leaf(actions, 'today', cmd_today, 'rss.today', '按时间预算返回今日精选')
    p.add_argument('--minutes', type=_positive, default=5, help='阅读预算分钟数（1 至 60）')
    p.add_argument('--interest', action='append', default=[], help='关注主题（可重复）')
    p = _leaf(actions, 'watches', cmd_watches, 'rss.watches', '列出条件追踪规则')
    p.add_argument('--event', type=_positive, help='只看指定事件 ID')
    p = _leaf(actions, 'related', cmd_related, 'rss.related', '列出与本机 PHP 版本相关的事件')
    p = _leaf(actions, 'conditions', cmd_conditions, 'rss.conditions', '列出可用追踪条件')
    p = write('ack', '将事件当前状态记为已了解')
    p.add_argument('--event', type=_positive, required=True, help='事件 ID')
    p = write('watch', '为事件设置条件追踪')
    p.add_argument('--event', type=_positive, required=True, help='事件 ID')
    p.add_argument('--when', required=True, choices=list(engine.CONDITIONS), help='触发条件')
    p.add_argument('--value', default='', help='条件值（如版本号或提醒时间）')
    p = write('watch-natural', '用自然语言描述追踪条件（本地规则解析）')
    p.add_argument('--event', type=_positive, required=True, help='事件 ID')
    p.add_argument('--text', required=True, help='自然语言条件，如“等正式版再告诉我”')
    p = _leaf(actions, 'brief', cmd_brief, 'rss.brief', '生成事件本地简报与证据问答')
    p.add_argument('--event', type=_positive, required=True, help='事件 ID')
    p.add_argument('--question', default='', help='针对事件证据的问题')
    p.add_argument('--ai', action='store_true', help='显式启用可选 AI 增强（需先配置）')
    p = write('unwatch', '删除条件追踪规则（执行需 --yes）')
    p.add_argument('--id', type=_positive, required=True, help='追踪规则 ID')
    p.add_argument('--yes', action='store_true', help='确认删除追踪规则')
    p = write('feedback', '记录对事件的多推荐或少推荐反馈')
    p.add_argument('--event', type=_positive, required=True, help='事件 ID')
    p.add_argument('--action', dest='feedback_action', required=True,
                   choices=['more', 'less'], help='more 多推荐类似内容 / less 少推荐')
    p = _leaf(actions, 'bookmarks', cmd_bookmarks, 'rss.bookmarks', '列出已收藏的事件')
    p = write('bookmark', '收藏事件并保存备注')
    p.add_argument('--event', type=_positive, required=True, help='事件 ID')
    p.add_argument('--note', default='', help='收藏备注')
    p = write('unbookmark', '取消收藏事件（执行需 --yes）')
    p.add_argument('--event', type=_positive, required=True, help='事件 ID')
    p.add_argument('--yes', action='store_true', help='确认取消收藏')
    p = _leaf(actions, 'revisions', cmd_revisions, 'rss.revisions', '查看原始文章修订历史')
    p.add_argument('--article', type=_positive, required=True, help='文章 ID')
    p = _leaf(actions, 'review', cmd_review, 'rss.review', '查看最近一段时间的阅读回顾')
    p.add_argument('--days', type=_positive, default=7, help='回顾天数（1 至 365）')
    p = _leaf(actions, 'projects', cmd_projects, 'rss.projects', '列出已授权并解析的项目依赖')
    p = _leaf(actions, 'filters', cmd_filters, 'rss.filters', '列出自定义静音规则')
    p = write('filter-add', '添加自定义静音规则（包含/排除关键词）')
    p.add_argument('--name', required=True, help='规则名称')
    p.add_argument('--include', required=True, help='包含关键词（逗号分隔，需全部匹配）')
    p.add_argument('--exclude', default='', help='排除关键词（逗号分隔，任一命中即不静音）')
    p = write('filter-remove', '删除静音规则（执行需 --yes）')
    p.add_argument('--id', type=_positive, required=True, help='规则 ID')
    p.add_argument('--yes', action='store_true', help='确认删除静音规则')
    p = write('archive-export', '导出完整本地归档到新 JSON 文件')
    p.add_argument('--file', required=True, help='尚不存在的 .json 文件路径')
    p = write('archive-import', '从 JSON 归档恢复到空库，或用 --merge 合并同步')
    p.add_argument('--file', required=True, help='归档 .json 文件路径')
    p.add_argument('--merge', action='store_true', help='与现有库合并（用于多端同步）')
    p = _leaf(actions, 'topics', cmd_topics, 'rss.topics', '列出专题')
    p = _leaf(actions, 'topic-events', cmd_topic_events, 'rss.topic-events', '列出专题中的事件')
    p.add_argument('--topic', type=_positive, required=True, help='专题 ID')
    p = write('topic-create', '创建专题')
    p.add_argument('--name', required=True, help='专题名称')
    p.add_argument('--description', default='', help='专题说明')
    p = write('topic-add', '将事件加入专题')
    p.add_argument('--topic', type=_positive, required=True, help='专题 ID')
    p.add_argument('--event', type=_positive, required=True, help='事件 ID')
    p.add_argument('--note', default='', help='专题内备注')
    p = write('topic-remove', '从专题移除事件（执行需 --yes）')
    p.add_argument('--topic', type=_positive, required=True, help='专题 ID')
    p.add_argument('--event', type=_positive, required=True, help='事件 ID')
    p.add_argument('--yes', action='store_true', help='确认移除')
    p = write('topic-delete', '删除专题（执行需 --yes）')
    p.add_argument('--id', type=_positive, required=True, help='专题 ID')
    p.add_argument('--yes', action='store_true', help='确认删除专题')
    p = write('topic-export', '导出专题为共享 JSON 包')
    p.add_argument('--topic', type=_positive, required=True, help='专题 ID')
    p.add_argument('--file', required=True, help='尚不存在的 .json 文件路径')
    p = write('topic-import', '导入共享专题包，合并缺失的订阅、文章与事件')
    p.add_argument('--file', required=True, help='专题 .json 文件路径')
    p.add_argument('--name', default='', help='导入后的专题名称（可选）')
