# -*- coding: utf-8 -*-
"""讯脉：先读本地缓存；仅在页面可见且有到期订阅时自动联网。"""
import os
import queue
import threading
import time
import tkinter as tk
import webbrowser
from functools import partial
from tkinter import filedialog, messagebox, simpledialog, ttk
from urllib.parse import urlsplit

from core.i18n import t
from core.plugins import settings as plugin_settings
from core.plugins.rss import MANIFEST, engine
from core.plugins.rss.context import local_context
from core.plugins.rss.service import Reader
from .. import theme, widgets as w
from ..window_utils import QueueDrainer, fit_window

_PAGE_SIZE = 50


def _date(stamp):
    if stamp:
        try:
            return time.strftime('%Y-%m-%d %H:%M', time.localtime(stamp))
        except (OSError, OverflowError, ValueError):
            pass
    return '—'


def _web_link(link):
    if not link or '\\' in link or any(c.isspace() or ord(c) < 32 for c in link):
        return False
    try:
        url = urlsplit(link)
        return (url.scheme in ('https', 'http') and bool(url.hostname)
                and url.username is None and url.port != 0)
    except ValueError:
        return False


def _export(reader, path):
    # 文件对话框不保证扩展名；最终排他创建由服务负责。
    if os.path.splitext(path)[1].lower() != '.opml' or os.path.lexists(path):
        raise ValueError(t('请选择新的 .opml 文件，不覆盖已有文件。'))
    return reader.export_opml(path)


def _snapshot(reader, feed_id, query, unread, offset):
    feeds = {row['id']: row for row in reader.feeds()}
    if feed_id not in feeds:
        feed_id = None
    page = partial(reader.articles, query=query, feed_id=feed_id,
                   unread=unread, limit=_PAGE_SIZE + 1)
    rows = page(offset=offset)
    if offset and not rows:  # 仅未读模式标记掉最后一条时，退回前一页
        offset -= _PAGE_SIZE
        rows = page(offset=offset)
    return feeds, feed_id, rows, offset


def _topics_snapshot(reader, topic_id, interests):
    feeds = {row['id']: row for row in reader.feeds()}
    topics = reader.topics()
    ids = {row['id'] for row in topics}
    if topic_id not in ids:
        topic_id = topics[0]['id'] if topics else None
    events = reader.topic_events(topic_id) if topic_id is not None else []
    return feeds, 'topics', {'topics': topics, 'topic_id': topic_id, 'events': events}


def _events_snapshot(reader, view, minutes, interests):
    feeds = {row['id']: row for row in reader.feeds()}
    if view == 'today':
        data = reader.today(minutes=minutes, interests=interests)
    elif view == 'events':
        data = reader.events(include_unchanged=True)
    elif view == 'bookmarks':
        data = reader.bookmarks()
    else:
        data = reader.related()
    return feeds, view, data


def _worker(out, key, job):
    # 不把控件或回调交给工作线程，窗口关闭后也不访问 Tcl。
    try:
        result = job()
    except Exception as exc:  # noqa: BLE001 - 网络、文件和数据库错误统一回主线程
        out.put((key, None, str(exc) or type(exc).__name__))
    else:
        out.put((key, result, ''))


def _tree(parent, columns):
    frame = ttk.Frame(parent)
    frame.pack(fill='both', expand=True)
    tree = ttk.Treeview(frame, show='headings', selectmode='browse', height=5,
                        columns=[key for key, _, _ in columns])
    for key, label, width in columns:
        tree.heading(key, text=label)
        tree.column(key, width=width, anchor='w', stretch=key == 'title')
    scroll = ttk.Scrollbar(frame, orient='vertical', command=tree.yview)
    tree.configure(yscrollcommand=scroll.set)
    scroll.pack(side='right', fill='y')
    tree.pack(fill='both', expand=True)
    return tree


class RssPanel(ttk.Frame):
    def __init__(self, master, config, notify):
        super().__init__(master, padding=theme.PAD_MD)
        self.config = config
        self.notify = notify
        self._queue = queue.Queue()
        self._drainer = QueueDrainer(self, self._queue, self._finish, active_ms=40)
        self._callbacks = {}
        self._pending = {}
        self._feeds = {}
        self._feed_id = None
        self._article_id = None
        self._article = None
        self._event_id = None
        self._event_detail = None
        self._event_rows = []
        self._event_remaining = 0
        self._topics = []
        self._topic_id = None
        self._view_code = 'all'
        self._view_var = tk.StringVar(self, value=t('全部文章'))
        self._topic_var = tk.StringVar(self)
        self._budget_var = tk.StringVar(self, value='5')
        self._offset = 0
        self._more = False
        self._query = ''
        self._search = tk.StringVar(self)
        self._unread = tk.BooleanVar(self)
        self._retry_after = 0.0
        self._dialog = False
        try:
            settings = plugin_settings.merged(config, MANIFEST)
            self._interval = max(0, int(settings['interval_minutes']))
            self._interests = list(settings.get('interests') or [])
            self._ai_settings = dict(settings.get('ai') or {})
        except (ValueError, TypeError, OverflowError):
            self._interval = MANIFEST.default_settings['interval_minutes']
            self._interests = []
            self._ai_settings = {}
        self._reader = Reader(context=local_context(config), ai_config=self._ai_settings)
        if hasattr(self._reader, 'ai_config'):
            self._reader.ai_config = self._ai_settings
        self._build()
        self._drainer.start()
        self.bind('<Map>', lambda _: self._load())

    def _build(self):
        header = w.PageHeader(self, title=t(MANIFEST.name), subtitle=t('就绪'))
        header.subtitle_lbl.configure(width=1)
        header.subtitle_lbl.pack_configure(fill='x')
        self._status = header.subtitle_var
        buttons = w.Toolbar(header.actions, primary=[
            {'text': t('添加订阅'), 'command': self._edit}], secondary=[
            {'text': t('刷新全部'), 'command': self.refresh},
            {'text': '', 'command': self._set_interval},
            {'text': t('导入 OPML'), 'command': self._import_opml},
            {'text': t('导出 OPML'), 'command': self._export_opml},
            {'text': t('AI 设置'), 'command': self._edit_ai_settings},
            {'text': t('新建专题'), 'command': self._topic_create},
            {'text': t('静音规则'), 'command': self._manage_filters},
            {'text': t('发现订阅'), 'command': self._discover_feed}]).buttons
        self._actions = buttons
        self._refresh_btn, self._interval_btn = buttons[1:3]

        sidebar = ttk.Frame(self)
        sidebar.pack(side='left', fill='y', padx=(0, theme.PAD_MD))
        edit = w.Toolbar(sidebar, secondary=[
            {'text': t('编辑'), 'command': lambda: self._edit(self._feeds[self._feed_id])},
            {'text': t('停用'), 'command': self._toggle_feed},
            {'text': t('删除'), 'command': self._remove}])
        self._feed_actions = edit.buttons
        for button in edit.buttons:
            button.configure(width=0)
            button.pack_configure(expand=True, fill='x')
        self._feed_info = ttk.Label(sidebar, style='PageSub.TLabel', wraplength=210)
        self._feed_info.pack(side='bottom', anchor='w', pady=(theme.PAD_SM, 0))
        self._sources = _tree(sidebar, [('title', t('订阅源'), 164), ('count', t('未读'), 56)])
        self._sources.bind('<<TreeviewSelect>>', self._select_feed)

        viewbar = ttk.Frame(self)
        viewbar.pack(fill='x', pady=(0, theme.PAD_SM))
        ttk.Label(viewbar, text=t('视图')).pack(side='left')
        self._view_combo = ttk.Combobox(
            viewbar, textvariable=self._view_var, state='readonly', width=12,
            values=[t('全部文章'), t('今日精选'), t('事件追踪'), t('环境相关'), t('收藏'),
                    t('专题')])
        self._view_combo.pack(side='left', padx=(theme.PAD_SM, theme.PAD_MD))
        self._view_combo.bind('<<ComboboxSelected>>', self._switch_view)
        ttk.Label(viewbar, text=t('阅读预算')).pack(side='left')
        self._budget_combo = ttk.Combobox(
            viewbar, textvariable=self._budget_var, state='readonly', width=4,
            values=['1', '5', '15'])
        self._budget_combo.pack(side='left', padx=(theme.PAD_SM, theme.PAD_XS))
        self._budget_combo.bind('<<ComboboxSelected>>', self._budget_changed)
        ttk.Label(viewbar, text=t('分钟')).pack(side='left')
        self._topic_label = ttk.Label(viewbar, text=t('专题'))
        self._topic_combo = ttk.Combobox(
            viewbar, textvariable=self._topic_var, state='readonly', width=16)
        self._topic_combo.bind('<<ComboboxSelected>>', self._topic_changed)

        search = ttk.Frame(self)
        search.pack(fill='x', pady=(0, theme.PAD_SM))
        ttk.Label(search, text=t('标题或正文')).pack(side='left')
        field = ttk.Entry(search, textvariable=self._search, width=12)
        field.pack(side='left', fill='x', expand=True, padx=theme.PAD_SM)
        field.bind('<Return>', self._filter)
        field.bind('<Escape>', self._clear_search)
        ttk.Button(search, text=t('搜索'), style='Toolbar.TButton', width=0,
                   command=self._filter).pack(side='left')
        ttk.Checkbutton(search, text=t('仅未读'), variable=self._unread,
                        command=self._filter).pack(side='left', padx=theme.PAD_SM)

        panes = ttk.Panedwindow(self, orient='vertical')
        panes.pack(fill='both', expand=True)
        top, bottom = ttk.Frame(panes), ttk.Frame(panes)
        panes.add(top, weight=1)
        panes.add(bottom, weight=2)
        self._items = _tree(top, [('title', t('文章标题'), 220), ('source', t('订阅源'), 116),
                                  ('date', t('发布时间'), 132)])
        self._items.bind('<<TreeviewSelect>>', self._select_article)
        bar = w.Toolbar(bottom, secondary=[
            {'text': t('上一页'), 'command': lambda: self._turn(-1)},
            {'text': t('下一页'), 'command': lambda: self._turn(1)}])
        self._prev, self._next = bar.buttons
        self._page = ttk.Label(bar.frame, style='PageSub.TLabel')
        self._page.pack(side='left', padx=theme.PAD_XS)
        self._open_btn = ttk.Button(bar.frame, text=t('打开原文'), style='Toolbar.TButton',
                                    command=self._open)
        self._open_btn.pack(side='right')
        self._mark_btn = ttk.Button(bar.frame, style='Toolbar.TButton', command=self._mark)
        self._mark_btn.pack(side='right', padx=theme.PAD_XS)
        self._ack_btn = ttk.Button(bar.frame, text=t('已了解'), style='Toolbar.TButton',
                                   command=self._acknowledge)
        self._ack_btn.pack(side='right', padx=theme.PAD_XS)
        self._watch_btn = ttk.Button(bar.frame, text=t('设置追踪'), style='Toolbar.TButton',
                                     command=self._watch)
        self._watch_btn.pack(side='right', padx=theme.PAD_XS)
        self._bookmark_btn = ttk.Button(bar.frame, text=t('收藏'), style='Toolbar.TButton',
                                        command=self._bookmark)
        self._bookmark_btn.pack(side='right', padx=theme.PAD_XS)
        self._more_btn = ttk.Button(bar.frame, text=t('多推荐'), style='Toolbar.TButton',
                                    command=lambda: self._feedback('more'))
        self._more_btn.pack(side='right', padx=theme.PAD_XS)
        self._less_btn = ttk.Button(bar.frame, text=t('少推荐'), style='Toolbar.TButton',
                                    command=lambda: self._feedback('less'))
        self._less_btn.pack(side='right', padx=theme.PAD_XS)
        self._ai_btn = ttk.Button(bar.frame, text=t('AI 简报'), style='Toolbar.TButton',
                                  command=self._ai_brief)
        self._ai_btn.pack(side='right', padx=theme.PAD_XS)
        self._topic_add_btn = ttk.Button(bar.frame, text=t('加入专题'), style='Toolbar.TButton',
                                         command=self._topic_add)
        self._topic_add_btn.pack(side='right', padx=theme.PAD_XS)
        for button in (*bar.buttons, self._mark_btn, self._open_btn, self._ack_btn, self._watch_btn,
                       self._bookmark_btn, self._more_btn, self._less_btn, self._ai_btn,
                       self._topic_add_btn):
            button.configure(width=0)
        self._event_buttons = [self._ack_btn, self._watch_btn, self._bookmark_btn,
                               self._more_btn, self._less_btn, self._ai_btn, self._topic_add_btn]
        self._body = tk.Text(bottom, wrap='word', height=5, width=1, relief='flat',
                             padx=theme.PAD_LG, pady=theme.PAD_MD, spacing2=3,
                             font=theme.font(theme.FS_SECTION), state='disabled')
        scroll = ttk.Scrollbar(bottom, orient='vertical', command=self._body.yview)
        scroll.pack(side='right', fill='y')
        self._body.configure(yscrollcommand=scroll.set)
        self._body.pack(fill='both', expand=True)
        self.refresh_theme()
        self._controls()

    def refresh_theme(self):
        for tree in (self._sources, self._items):
            tree.tag_configure('odd', background=theme.ROW_ALT)
            tree.tag_configure('even', background=theme.CARD_BG)
            tree.tag_configure('strong', font=theme.font(theme.FS_BODY, True))
            tree.tag_configure('error', foreground=theme.ERR)
            tree.tag_configure('off', foreground=theme.TEXT_DIM)
        self._body.configure(bg=theme.CARD_BG, fg=theme.TEXT, insertbackground=theme.TEXT)
        self._body.tag_configure('title', font=theme.font(theme.FS_SECTION + 2, True), spacing3=5)
        self._body.tag_configure('meta', foreground=theme.TEXT_DIM, spacing3=8)

    def _controls(self):
        busy = 'action' in self._callbacks or 'discover' in self._callbacks
        loading = 'page' in self._callbacks
        feed = self._feeds.get(self._feed_id)
        event_mode = self._view_code != 'all'
        if self._view_code == 'topics':
            for widget in (self._topic_label, self._topic_combo):
                if not widget.winfo_manager():
                    widget.pack(side='left', padx=(theme.PAD_SM, 0))
        else:
            for widget in (self._topic_label, self._topic_combo):
                widget.pack_forget()
        w.set_busy(self._actions, busy)
        w.set_busy(self._feed_actions, busy or not feed)
        self._feed_actions[1].configure(text=t('启用') if feed and not feed['enabled'] else t('停用'))
        self._interval_btn.configure(text=t('每 {n} 分钟', n=self._interval) if self._interval
                                     else t('手动刷新'))
        self._refresh_btn.configure(text=t('刷新订阅') if feed else t('刷新全部'))
        w.set_busy([self._refresh_btn], busy or bool(feed and not feed['enabled']))
        if event_mode:
            w.set_busy([self._prev, self._next], True)
            for button in self._event_buttons:
                if not button.winfo_manager():
                    button.pack(side='right', padx=theme.PAD_XS)
            detail = self._event_detail or {}
            w.set_busy([self._mark_btn], True)
            has_event = bool(self._event_id)
            w.set_busy(self._event_buttons,
                       busy or loading or 'ai' in self._callbacks or not has_event)
            self._bookmark_btn.configure(text=t('取消收藏') if detail.get('bookmarked') else t('收藏'))
            link = next((e.get('link') for e in detail.get('evidence', [])
                         if _web_link(e.get('link'))), '')
            w.set_busy([self._open_btn], 'open' in self._callbacks or not link)
            return
        for button in self._event_buttons:
            button.pack_forget()
        w.set_busy(self._event_buttons, True)
        w.set_busy([self._prev], loading or not self._offset)
        w.set_busy([self._next], loading or not self._more)
        item = self._article or {}
        self._mark_btn.configure(text=t('标为未读') if item.get('is_read') else t('标为已读'))
        w.set_busy([self._mark_btn], busy or loading or not item)
        w.set_busy([self._open_btn], 'open' in self._callbacks or not _web_link(item.get('link')))

    # 联网和写操作互斥，但不阻塞本地阅读。快速切换筛选/文章只保留最后一次请求。
    def _run(self, key, job, done):
        if key in self._callbacks:
            if key in ('page', 'detail'):
                self._pending[key] = (job, done)
            return
        self._callbacks[key] = done
        self._controls()
        threading.Thread(target=_worker, args=(self._queue, key, job), daemon=True).start()

    def _finish(self, message):
        key, result, error = message
        done = self._callbacks.pop(key)
        if key in self._pending:
            self._run(key, *self._pending.pop(key))
            return
        try:
            if error:
                self._status.set(t('操作失败：{err}', err=error))
                if key in ('detail', 'page'):
                    self._show(self._status.get())
                if key == 'page':
                    self._page.configure(text='—')
            else:
                done(result)
        finally:
            self._controls()

    def _change(self, job, success, *, refreshing=False):
        if 'action' in self._callbacks:
            return
        self._status.set(t('正在刷新订阅…') if refreshing else t('正在处理…'))

        def complete(result):
            self._status.set(success(result))
            self._load()

        self._run('action', job, complete)

    def auto_refresh(self):
        """主窗口定时调用；按源的上次检查时间决定是否发起刷新，服务再核对一次。"""
        if (not self._interval or not self.winfo_viewable() or self._dialog
                or 'action' in self._callbacks or 'page' in self._callbacks
                or time.monotonic() < self._retry_after):
            return
        cutoff = int(time.time()) - self._interval * 60
        if any(f['enabled'] and (f['last_checked'] or 0) <= cutoff for f in self._feeds.values()):
            self._retry_after = time.monotonic() + 30
            self.refresh(automatic=True)

    def refresh(self, *, automatic=False):
        target = None if automatic else self._feed_id
        job = partial(self._reader.refresh, feed_id=target,
                      due_minutes=self._interval if automatic else 0)
        self._change(job, lambda r: t('检查 {n} 个订阅 · 新增 {added} 篇 · 失败 {failed}',
                                       n=r['total'], added=r['added'], failed=r['failed']),
                     refreshing=True)

    def _switch_view(self, _event=None):
        labels = {
            t('全部文章'): 'all', t('今日精选'): 'today',
            t('事件追踪'): 'events', t('环境相关'): 'related',
            t('收藏'): 'bookmarks', t('专题'): 'topics',
        }
        code = labels.get(self._view_var.get(), 'all')
        if code == self._view_code:
            return
        self._view_code = code
        self._article_id = None
        self._article = None
        self._event_id = None
        self._event_detail = None
        self._offset = 0
        self._load()

    def _budget_changed(self, _event=None):
        if self._view_code == 'today':
            self._load()

    def _today_minutes(self):
        try:
            return max(1, min(60, int(self._budget_var.get())))
        except (ValueError, TypeError):
            return 5

    def _load(self):
        self._page.configure(text=t('正在加载…'))
        if self._view_code == 'all':
            self._run('page', partial(_snapshot, self._reader, self._feed_id, self._query,
                                      self._unread.get(), self._offset), self._render)
        elif self._view_code == 'topics':
            self._run('page', partial(_topics_snapshot, self._reader, self._topic_id,
                                      self._interests), self._render_events)
        else:
            self._run('page', partial(_events_snapshot, self._reader, self._view_code,
                                      self._today_minutes(), self._interests), self._render_events)

    def _render_events(self, snapshot):
        self._feeds, view, data = snapshot
        if self._feed_id not in self._feeds:
            self._feed_id = None
        if view == 'today':
            events = data['events']
            self._event_remaining = data['remaining_count']
        elif view == 'topics':
            self._topics = data['topics']
            self._topic_id = data['topic_id']
            events = data['events']
            self._event_remaining = 0
            self._sync_topic_combo()
        else:
            events = data
            self._event_remaining = 0
        self._event_rows = events
        count = sum(f['unread'] for f in self._feeds.values())
        self._sources.delete(*self._sources.get_children())
        self._sources.insert('', 'end', iid='all', values=(t('全部订阅'), count), tags=('strong',))
        for i, feed in enumerate(self._feeds.values()):
            label = ' / '.join(filter(None, (feed['group_name'], feed['title'] or feed['url'])))
            tags = ['even' if i % 2 else 'odd']
            if not feed['enabled']:
                label = t('[停用] {name}', name=label)
                tags.append('off')
            elif feed['last_error']:
                label = t('[失败] {name}', name=label)
                tags.append('error')
            self._sources.insert('', 'end', iid=str(feed['id']), values=(label, feed['unread']), tags=tags)
        selected = str(self._feed_id) if self._feed_id else 'all'
        self._sources.selection_set(selected)
        self._sources.focus(selected)
        self._sources.see(selected)
        feed = self._feeds.get(self._feed_id)
        if view == 'today':
            info = t('今日精选：预计 {seconds} 秒 · 还有 {left} 条未列入',
                     seconds=data['estimated_seconds'], left=data['remaining_count'])
        elif view == 'related':
            info = t('{n} 个相关事件', n=len(events))
        elif view == 'bookmarks':
            info = t('{n} 个收藏事件', n=len(events))
        elif view == 'topics':
            info = t('{n} 个专题 · {count} 个事件', n=len(self._topics), count=len(events))
        else:
            info = t('{n} 个事件 · {count} 篇未读', n=len(events), count=count)
        if feed and feed['last_error']:
            info += '\n' + feed['last_error'][:100]
        self._feed_info.configure(text=info, foreground=theme.ERR if feed and feed['last_error']
                                  else theme.TEXT_DIM)
        self._more = False
        self._page.configure(text=t('共 {n} 个事件', n=len(events)))
        self._items.delete(*self._items.get_children())
        for i, event in enumerate(events):
            iid = f"e{event['id']}"
            tags = ['odd' if i % 2 else 'even']
            if event['changed'] or event['watch_triggered']:
                tags.append('strong')
            title = event['title']
            if event.get('stage_label'):
                title = f"{title} · {event['stage_label']}"
            if event['watch_triggered']:
                title = t('[已触发] {title}', title=title)
            self._items.insert('', 'end', iid=iid, tags=tags,
                               values=(title, t('{n} 个来源', n=event['source_count']),
                                       _date(event['latest_published'])))
        if self._event_id and self._items.exists(f'e{self._event_id}'):
            iid = f'e{self._event_id}'
            self._items.selection_set(iid)
            self._items.focus(iid)
            self._items.see(iid)
            self._fetch_event(self._event_id)
        else:
            self._event_id = None
            self._event_detail = None
            if not events:
                if not self._feeds:
                    hint = t('添加 RSS / Atom 订阅或导入 OPML，开始阅读。')
                elif view == 'today':
                    hint = t('今天没有新的重要变化。')
                elif view == 'related':
                    hint = t('没有与本机 PHP 版本相关的事件。')
                elif view == 'bookmarks':
                    hint = t('暂无收藏事件。')
                elif view == 'topics':
                    hint = (t('该专题暂无事件。在事件详情中点击“加入专题”。')
                            if self._topics else t('暂无专题。点击“新建专题”创建。'))
                else:
                    hint = t('暂无事件。刷新订阅后，变化会在这里出现。')
            else:
                hint = t('选择事件，在此查看变化与来源证据。')
            self._show(hint)
        self._controls()
        self.auto_refresh()

    def _sync_topic_combo(self):
        names = [row['name'] for row in self._topics]
        self._topic_combo.configure(values=names)
        current = next((row['name'] for row in self._topics if row['id'] == self._topic_id), '')
        self._topic_var.set(current)

    def _topic_changed(self, _event=None):
        name = self._topic_var.get()
        topic = next((row for row in self._topics if row['name'] == name), None)
        if topic and topic['id'] != self._topic_id:
            self._topic_id = topic['id']
            self._event_id = None
            self._event_detail = None
            self._load()

    def _select_article(self, _event=None):
        if self._view_code != 'all':
            selection = self._items.selection()
            if selection and selection[0].startswith('e'):
                event_id = int(selection[0][1:])
                if event_id != self._event_id:
                    self._event_id = event_id
                    self._event_detail = None
                    self._show(t('正在加载…'))
                    self._fetch_event(event_id)
            return
        selection = self._items.selection()
        if selection and int(selection[0]) != self._article_id:
            self._article_id = int(selection[0])
            self._show(t('正在加载…'))
            self._fetch_article(self._article_id)

    def _fetch_event(self, event_id):
        def display(detail):
            if self._event_id == event_id:
                self._event_detail = detail
                self._show_event(detail)
        self._run('detail', partial(self._reader.changes, event_id), display)

    def _show_event(self, detail):
        self._event_detail = detail
        self._body.configure(state='normal')
        self._body.delete('1.0', 'end')
        title = detail['title']
        if detail.get('stage_label'):
            title += ' · ' + detail['stage_label']
        self._body.insert('end', title + '\n', 'title')
        meta = [t('{n} 个来源', n=detail['source_count']),
                t('{n} 篇文章', n=detail['article_count']),
                _date(detail['latest_published']), t('评分 {n}', n=detail['score'])]
        self._body.insert('end', '  ·  '.join(meta) + '\n', 'meta')
        brief = detail.get('brief') or {}
        if brief.get('summary'):
            self._body.insert('end', t('本地简报') + '\n', 'meta')
            self._body.insert('end', '  · ' + brief['summary'] + '\n')
            for point in (brief.get('key_points') or [])[:3]:
                self._body.insert('end', '  · ' + point + '\n')
            for diff in (brief.get('differences') or [])[:2]:
                self._body.insert('end', '  · ' + diff + '\n')
        if detail.get('ai_brief'):
            self._body.insert('end', t('AI 简报（仅供参考）') + '\n', 'meta')
            self._body.insert('end', detail['ai_brief'] + '\n')
        self._body.insert('end', t('本次变化') + '\n', 'meta')
        delta = detail.get('delta') or {}
        changes = delta.get('changes') or []
        if delta.get('new_event'):
            self._body.insert('end', '  · ' + t('首次发现的事件') + '\n')
        elif changes:
            for change in changes:
                field = change.get('field')
                before, after = change.get('from'), change.get('to')
                if field == 'version':
                    line = t('版本：{old} → {new}', old=before, new=after)
                elif field == 'stage':
                    line = t('阶段：{old} → {new}',
                             old=engine.stage_label(before), new=engine.stage_label(after))
                elif field == 'official_confirmed':
                    line = t('官方来源：{old} → {new}',
                             old=t('是') if before else t('否'), new=t('是') if after else t('否'))
                elif field == 'revisions':
                    line = t('原文修订：{old} → {new}', old=before, new=after)
                else:
                    line = f'{field}: {before} → {after}'
                self._body.insert('end', '  · ' + line + '\n')
        else:
            self._body.insert('end', '  · ' + t('没有新的实质变化。') + '\n')
        if delta.get('new_articles'):
            self._body.insert('end', '  · ' + t('新增 {n} 篇报道。', n=delta['new_articles']) + '\n')
        self._body.insert('end', t('推荐原因') + '\n', 'meta')
        for reason in detail.get('reasons') or []:
            text = reason['label']
            if reason.get('detail'):
                text += f" ({reason['detail']})"
            self._body.insert('end', f"  · {text}\n")
        env_reasons = detail.get('env_reasons') or []
        if env_reasons:
            self._body.insert('end', t('本机关联') + '\n', 'meta')
            series = ', '.join(sorted({str(r.get('series') or '') for r in env_reasons if r.get('series')}))
            if series:
                self._body.insert('end', '  · ' + t('本机 PHP 版本系列：{series}', series=series) + '\n')
            for item in env_reasons:
                if item.get('code') == 'project_dependency':
                    self._body.insert('end', '  · ' + t('项目依赖：{package}', package=item.get('package', '')) + '\n')
        if detail.get('bookmarked') and detail.get('bookmark_note'):
            self._body.insert('end', t('收藏备注') + '\n', 'meta')
            self._body.insert('end', '  · ' + detail['bookmark_note'] + '\n')
        watches = detail.get('watches') or []
        if watches:
            self._body.insert('end', t('追踪条件') + '\n', 'meta')
            for rule in watches:
                status = {'active': t('等待中'), 'triggered': t('已触发'),
                          'done': t('已完成')}.get(rule['status'], rule['status'])
                value = f" {rule['value']}" if rule.get('value') else ''
                self._body.insert('end', f"  · {rule['condition_label']}{value} [{status}]\n")
        evidence = detail.get('evidence') or []
        if evidence:
            self._body.insert('end', t('来源证据') + '\n', 'meta')
            for item in evidence:
                mark = t('官方') + ' · ' if item.get('official') else ''
                self._body.insert('end', f"  · {mark}{item.get('title', '')} — "
                                         f"{item.get('feed_title', '')}  {_date(item.get('published'))}\n")
        self._body.yview_moveto(0)
        self._body.configure(state='disabled')
        self._controls()

    def _acknowledge(self):
        if self._view_code != 'all' and self._event_id:
            self._change(partial(self._reader.acknowledge, self._event_id),
                         lambda _: t('已了解该事件'))

    def _watch(self):
        if self._view_code == 'all' or not self._event_id:
            return
        event = self._event_detail or next(
            (row for row in self._event_rows if row['id'] == self._event_id), {'title': ''})
        values = self._ask(_watch_dialog, event=event)
        if values is not None:
            condition, value = values
            self._change(partial(self._reader.watch, self._event_id, condition, value),
                         lambda r: t('已设置追踪'))

    def _bookmark(self):
        if self._view_code == 'all' or not self._event_id:
            return
        detail = self._event_detail or {}
        if detail.get('bookmarked'):
            self._change(partial(self._reader.unbookmark, self._event_id),
                         lambda _: t('已取消收藏'))
        else:
            self._change(partial(self._reader.bookmark, self._event_id),
                         lambda _: t('已收藏'))

    def _feedback(self, action):
        if self._view_code == 'all' or not self._event_id:
            return
        self._change(partial(self._reader.feedback, self._event_id, action),
                     lambda _: t('已记录反馈'))

    def _discover_feed(self):
        url = self._ask(simpledialog.askstring, title=t('发现订阅'),
                        prompt=t('输入网站首页地址'))
        if not url:
            return
        self._status.set(t('正在发现订阅…'))
        self._run('discover', partial(self._reader.discover, url.strip()), self._discover_done)

    def _discover_done(self, candidates):
        if not candidates:
            self._status.set(t('未发现 RSS / Atom 订阅地址'))
            return
        chosen = self._ask(_pick_candidate_dialog, candidates=candidates)
        if not chosen:
            self._status.set(t('已取消发现订阅'))
            return

        def added(result):
            self._feed_id = result['id']
            self._search.set('')
            self._query = ''
            self._offset = 0
            return t('已添加订阅')

        self._change(partial(self._reader.add, chosen), added)

    def _edit_ai_settings(self):
        values = self._ask(_ai_dialog, settings=self._ai_settings)
        if values is None:
            return
        try:
            plugin_settings.set(self.config, MANIFEST.key, 'ai', values)
        except Exception as exc:  # noqa: BLE001
            self._status.set(t('操作失败：{err}', err=exc))
            return
        self._ai_settings = dict(values)
        if hasattr(self._reader, 'ai_config'):
            self._reader.ai_config = self._ai_settings
        self._status.set(t('AI 设置已保存'))

    def _manage_filters(self):
        self._ask(_filters_dialog, reader=self._reader)
        self._status.set(t('静音规则已更新'))
        self._load()

    def _topic_create(self):
        values = self._ask(_topic_create_dialog)
        if values is None:
            return
        name, description = values

        def complete(result):
            self._status.set(t('已创建专题'))
            self._view_code = 'topics'
            self._view_var.set(t('专题'))
            self._topic_id = result['id']
            self._event_id = None
            self._event_detail = None
            self._load()

        self._run('action', partial(self._reader.topic_create, name,
                                    description=description), complete)

    def _topic_add(self):
        if self._view_code == 'all' or not self._event_id:
            return
        topics = self._reader.topics()
        if not topics:
            self._status.set(t('请先新建专题'))
            return
        topic_id = self._ask(_topic_pick_dialog, topics=topics)
        if topic_id is None:
            return
        self._change(partial(self._reader.topic_add, topic_id, self._event_id, note=''),
                     lambda _: t('已加入专题'))

    def _ai_brief(self):
        if self._view_code == 'all' or not self._event_id:
            return
        if not self._ai_settings.get('enabled'):
            self._status.set(t('请先在 AI 设置中启用并配置'))
            return
        event_id = self._event_id

        def show(result):
            if self._event_id != event_id:
                return
            detail = dict(self._event_detail or {})
            detail['ai_brief'] = result.get('ai', '')
            self._event_detail = detail
            self._show_event(detail)

        self._run('ai', partial(self._reader.brief, event_id, use_ai=True), show)

    def _render(self, snapshot):
        self._feeds, self._feed_id, rows, self._offset = snapshot
        count = sum(f['unread'] for f in self._feeds.values())
        self._sources.delete(*self._sources.get_children())
        self._sources.insert('', 'end', iid='all', values=(t('全部订阅'), count), tags=('strong',))
        for i, feed in enumerate(self._feeds.values()):
            label = ' / '.join(filter(None, (feed['group_name'], feed['title'] or feed['url'])))
            tags = ['even' if i % 2 else 'odd']
            if not feed['enabled']:
                label = t('[停用] {name}', name=label)
                tags.append('off')
            elif feed['last_error']:
                label = t('[失败] {name}', name=label)
                tags.append('error')
            self._sources.insert('', 'end', iid=str(feed['id']), values=(label, feed['unread']), tags=tags)
        selected = str(self._feed_id) if self._feed_id else 'all'
        self._sources.selection_set(selected)
        self._sources.focus(selected)
        self._sources.see(selected)
        feed = self._feeds.get(self._feed_id)
        info = t('{n} 个订阅 · {count} 篇未读', n=len(self._feeds), count=count)
        if feed:
            info = t('上次检查：{date}', date=_date(feed['last_checked']))
            if feed['last_error']:
                info += '\n' + feed['last_error'][:100]
        self._feed_info.configure(text=info, foreground=theme.ERR if feed and feed['last_error']
                                  else theme.TEXT_DIM)
        self._more = len(rows) > _PAGE_SIZE
        self._page.configure(text=t('第 {n} 页', n=self._offset // _PAGE_SIZE + 1))
        self._items.delete(*self._items.get_children())
        for i, row in enumerate(rows[:_PAGE_SIZE]):
            tags = ['odd' if i % 2 else 'even']
            if not row['is_read']:
                tags.append('strong')
            self._items.insert('', 'end', iid=str(row['id']), tags=tags,
                               values=(row['title'], row['feed_title'], _date(row['published'])))
        if self._article_id and self._items.exists(str(self._article_id)):
            iid = str(self._article_id)
            self._items.selection_set(iid)
            self._items.focus(iid)
            self._items.see(iid)
            self._fetch_article(self._article_id)
        else:
            self._article_id = None
            hint = t('选择文章，在此阅读。') if rows else t('没有匹配的文章。')
            if not self._feeds:
                hint = t('添加 RSS / Atom 订阅或导入 OPML，开始阅读。')
            elif not rows and not self._query and not self._unread.get():
                hint = t('暂无文章。刷新已启用的订阅以获取内容。')
            self._show(hint)
        self.auto_refresh()

    def _select_feed(self, _event=None):
        selection = self._sources.selection()
        if selection:
            key = None if selection[0] == 'all' else int(selection[0])
            if key != self._feed_id:
                self._feed_id = key
                self._filter()

    def _filter(self, _event=None):
        self._query = self._search.get().strip()
        self._offset = 0
        self._article_id = None
        self._load()

    def _clear_search(self, _event=None):
        self._search.set('')
        self._filter()

    def _turn(self, direction):
        self._offset = max(0, self._offset + direction * _PAGE_SIZE)
        self._article_id = None
        self._load()

    def _fetch_article(self, article_id):
        def display(item):
            if self._article_id == article_id:
                self._show(item['body'] or t('此文章没有正文。'), item)
        self._run('detail', partial(self._reader.article, article_id), display)

    def _show(self, text, item=None):
        if item == self._article and item:
            return
        self._article = item
        self._body.configure(state='normal')
        self._body.delete('1.0', 'end')
        if item:
            self._body.insert('end', item['title'] + '\n', 'title')
            meta = [item['feed_title'], _date(item['published'])]
            if _web_link(item['link']):
                meta.append(urlsplit(item['link']).hostname)
            self._body.insert('end', '  ·  '.join(meta) + '\n', 'meta')
        self._body.insert('end', text)
        self._body.yview_moveto(0)
        self._body.configure(state='disabled')
        self._controls()

    def _mark(self):
        if self._view_code != 'all':
            return
        item = self._article
        if item:
            self._change(partial(self._reader.mark, item['id'], is_read=not item['is_read']),
                         lambda _: t('已标为未读') if item['is_read'] else t('已标为已读'))

    def _open(self):
        if self._view_code != 'all':
            detail = self._event_detail or {}
            link = next((e.get('link') for e in detail.get('evidence', [])
                         if _web_link(e.get('link'))), '')
        else:
            link = (self._article or {}).get('link')
        if _web_link(link):
            self._run('open', partial(webbrowser.open, link),
                      lambda ok: None if ok else self._status.set(t('无法打开浏览器。')))

    def _ask(self, dialog, **options):
        # 文件/确认对话框也运行 Tk 事件循环；避免后台 tick 抢先占用写操作。
        self._dialog = True
        try:
            return dialog(parent=self, **options)
        finally:
            self._dialog = False

    def _set_interval(self):
        minutes = self._ask(simpledialog.askinteger, title=t('刷新间隔'),
                            prompt=t('仅在此页可见时刷新。输入分钟数，0 表示手动。'),
                            initialvalue=self._interval, minvalue=0)
        if minutes is not None:
            try:
                plugin_settings.set(self.config, MANIFEST.key, 'interval_minutes', minutes)
            except Exception as exc:  # noqa: BLE001
                self._status.set(t('操作失败：{err}', err=exc))
                return
            self._interval = minutes
            self._controls()
            self.auto_refresh()

    def _edit(self, feed=None):
        values = self._ask(_edit_dialog, feed=feed)
        if values is None:
            return
        if feed:
            self._change(partial(self._reader.update, feed['id'], **values), lambda _: t('订阅已更新'))
        else:
            def added(result):
                self._feed_id = result['id']
                self._search.set('')
                self._query = ''
                self._offset = 0
                return t('已添加订阅')
            self._change(partial(self._reader.add, **values), added)

    def _toggle_feed(self):
        feed = self._feeds[self._feed_id]
        self._change(partial(self._reader.update, feed['id'], enabled=not feed['enabled']),
                     lambda _: t('订阅已更新'))

    def _remove(self):
        feed = self._feeds[self._feed_id]
        if self._ask(messagebox.askyesno, title=t('删除订阅'), default='no',
                     message=t('删除“{name}”及其全部本地文章？此操作无法撤销。', name=feed['title'])):
            self._change(partial(self._reader.remove, feed['id']), lambda _: t('订阅已删除'))

    def _import_opml(self):
        path = self._ask(filedialog.askopenfilename, title=t('导入 OPML'),
                         filetypes=[('OPML', '*.opml *.xml')])
        if path:
            self._change(partial(self._reader.import_opml, path),
                         lambda r: t('导入 {added} 个订阅 · 跳过 {skipped} 个',
                                     added=r['added'], skipped=r['skipped']))

    def _export_opml(self):
        path = self._ask(filedialog.asksaveasfilename, title=t('导出 OPML'),
                         filetypes=[('OPML', '*.opml')], defaultextension='.opml',
                         confirmoverwrite=False)
        if path:
            self._change(partial(_export, self._reader, path),
                         lambda r: t('已导出 {count} 个订阅', count=r['count']))


def _edit_dialog(parent, feed):
    win = tk.Toplevel(parent)
    win.title(t('编辑订阅') if feed else t('添加订阅'))
    win.transient(parent.winfo_toplevel())
    frame = ttk.Frame(win, padding=theme.PAD_LG)
    frame.pack(fill='both', expand=True)
    frame.columnconfigure(1, weight=1)
    entries = {}
    data = feed or {}
    for i, (key, name, value) in enumerate((
            ('url', t('订阅地址'), data.get('url', '')),
            ('title', t('标题（可选）'), data.get('custom_title', data.get('title', ''))),
            ('group_name', t('分组（可选）'), data.get('group_name', '')))):
        ttk.Label(frame, text=name).grid(row=i, column=0, sticky='w', padx=(0, theme.PAD_MD))
        entry = ttk.Entry(frame, width=44)
        entry.grid(row=i, column=1, sticky='ew', pady=theme.PAD_XS)
        entry.insert(0, value)
        entries[key] = entry
    error = ttk.Label(frame, foreground=theme.ERR)
    error.grid(row=3, column=0, columnspan=2, sticky='w')
    result = {}

    def save(_event=None):
        values = {k: entry.get().strip() for k, entry in entries.items()}
        if not _web_link(values['url']):
            error.configure(text=t('请输入有效的 HTTP 或 HTTPS 订阅地址。'))
            entries['url'].focus_set()
            return
        result.update(values)
        win.destroy()

    controls = ttk.Frame(frame)
    controls.grid(row=4, column=0, columnspan=2, sticky='e')
    ttk.Button(controls, text=t('取消'), command=win.destroy).pack(side='left', padx=theme.PAD_SM)
    ttk.Button(controls, text=t('保存'), command=save, style='Accent.TButton').pack(side='left')
    win.bind('<Escape>', lambda _: win.destroy())
    win.bind('<Return>', save)
    fit_window(win, parent.winfo_toplevel())
    win.grab_set()
    entries['url'].focus_set()
    win.wait_window()
    return result or None


def _watch_dialog(parent, event):
    win = tk.Toplevel(parent)
    win.title(t('设置追踪'))
    win.transient(parent.winfo_toplevel())
    frame = ttk.Frame(win, padding=theme.PAD_LG)
    frame.pack(fill='both', expand=True)
    frame.columnconfigure(1, weight=1)
    codes = list(engine.CONDITIONS)
    labels = [t(engine.CONDITIONS[code]) for code in codes]
    ttk.Label(frame, text=event.get('title', '')).grid(
        row=0, column=0, columnspan=2, sticky='w', pady=(0, theme.PAD_MD))
    ttk.Label(frame, text=t('触发条件')).grid(row=1, column=0, sticky='w', padx=(0, theme.PAD_MD))
    combo = ttk.Combobox(frame, state='readonly', values=labels, width=28)
    combo.current(0)
    combo.grid(row=1, column=1, sticky='ew', pady=theme.PAD_XS)
    ttk.Label(frame, text=t('条件值（版本号或提醒时间）')).grid(
        row=2, column=0, sticky='w', padx=(0, theme.PAD_MD))
    entry = ttk.Entry(frame, width=30)
    entry.grid(row=2, column=1, sticky='ew', pady=theme.PAD_XS)
    error = ttk.Label(frame, foreground=theme.ERR)
    error.grid(row=3, column=0, columnspan=2, sticky='w')
    result = {}

    def save(_event=None):
        code = codes[labels.index(combo.get())]
        value = entry.get().strip()
        if code in ('version_gte', 'remind_at') and not value:
            error.configure(text=t('请填写条件值。'))
            entry.focus_set()
            return
        result['values'] = (code, value)
        win.destroy()

    controls = ttk.Frame(frame)
    controls.grid(row=4, column=0, columnspan=2, sticky='e')
    ttk.Button(controls, text=t('取消'), command=win.destroy).pack(side='left', padx=theme.PAD_SM)
    ttk.Button(controls, text=t('保存'), command=save, style='Accent.TButton').pack(side='left')
    win.bind('<Escape>', lambda _: win.destroy())
    win.bind('<Return>', save)
    fit_window(win, parent.winfo_toplevel())
    win.grab_set()
    combo.focus_set()
    win.wait_window()
    return result.get('values')


def _ai_dialog(parent, settings):
    win = tk.Toplevel(parent)
    win.title(t('AI 设置'))
    win.transient(parent.winfo_toplevel())
    frame = ttk.Frame(win, padding=theme.PAD_LG)
    frame.pack(fill='both', expand=True)
    frame.columnconfigure(1, weight=1)
    enabled = tk.BooleanVar(value=bool(settings.get('enabled')))
    ttk.Checkbutton(frame, text=t('启用 AI 增强'), variable=enabled).grid(
        row=0, column=0, columnspan=2, sticky='w', pady=(0, theme.PAD_MD))
    endpoint = ttk.Entry(frame, width=48)
    endpoint.insert(0, settings.get('endpoint', ''))
    model = ttk.Entry(frame, width=48)
    model.insert(0, settings.get('model', ''))
    timeout = ttk.Entry(frame, width=10)
    timeout.insert(0, str(settings.get('timeout', 20)))
    for row, (label, widget) in enumerate((
            (t('API 地址'), endpoint), (t('模型名称'), model), (t('超时（秒）'), timeout)), start=1):
        ttk.Label(frame, text=label).grid(row=row, column=0, sticky='w', padx=(0, theme.PAD_MD))
        widget.grid(row=row, column=1, sticky='ew', pady=theme.PAD_XS)
    ttk.Label(frame, text=t('API 密钥只从环境变量 PHPVM_RSS_AI_KEY 读取，不保存到配置。'),
              style='PageSub.TLabel', wraplength=420).grid(
        row=4, column=0, columnspan=2, sticky='w', pady=theme.PAD_SM)
    error = ttk.Label(frame, foreground=theme.ERR)
    error.grid(row=5, column=0, columnspan=2, sticky='w')
    result = {}

    def save(_event=None):
        url = endpoint.get().strip()
        name = model.get().strip()
        try:
            seconds = int(timeout.get().strip() or 20)
        except ValueError:
            seconds = 0
        if url and not _web_link(url):
            error.configure(text=t('请输入有效的 HTTP 或 HTTPS API 地址。'))
            endpoint.focus_set()
            return
        if enabled.get() and (not url or not name):
            error.configure(text=t('启用 AI 时需要填写 API 地址和模型名称。'))
            return
        if not 5 <= seconds <= 120:
            error.configure(text=t('超时需在 5 至 120 秒之间。'))
            timeout.focus_set()
            return
        result['values'] = {'enabled': bool(enabled.get()), 'endpoint': url,
                            'model': name, 'timeout': seconds}
        win.destroy()

    controls = ttk.Frame(frame)
    controls.grid(row=6, column=0, columnspan=2, sticky='e')
    ttk.Button(controls, text=t('取消'), command=win.destroy).pack(side='left', padx=theme.PAD_SM)
    ttk.Button(controls, text=t('保存'), command=save, style='Accent.TButton').pack(side='left')
    win.bind('<Escape>', lambda _: win.destroy())
    win.bind('<Return>', save)
    fit_window(win, parent.winfo_toplevel())
    win.grab_set()
    endpoint.focus_set()
    win.wait_window()
    return result.get('values')


def _filters_dialog(parent, reader):
    win = tk.Toplevel(parent)
    win.title(t('静音规则'))
    win.transient(parent.winfo_toplevel())
    frame = ttk.Frame(win, padding=theme.PAD_LG)
    frame.pack(fill='both', expand=True)
    frame.columnconfigure(0, weight=1)
    tree = ttk.Treeview(frame, show='headings', height=8, selectmode='browse',
                        columns=['name', 'include', 'exclude'])
    for key, label, width in (('name', t('规则名称'), 100), ('include', t('包含关键词'), 130),
                              ('exclude', t('排除关键词'), 120)):
        tree.heading(key, text=label)
        tree.column(key, width=width, anchor='w', stretch=key == 'name')
    tree.grid(row=0, column=0, columnspan=3, sticky='nsew')
    for row, (label, width) in enumerate((
            (t('规则名称'), 22), (t('包含关键词'), 22), (t('排除关键词'), 22)), start=1):
        ttk.Label(frame, text=label).grid(row=row, column=0, sticky='w', pady=theme.PAD_XS)
    entries = {}
    for row, key in enumerate(('name', 'include', 'exclude'), start=1):
        entry = ttk.Entry(frame, width=22)
        entry.grid(row=row, column=1, sticky='ew', pady=theme.PAD_XS)
        entries[key] = entry
    error = ttk.Label(frame, foreground=theme.ERR)
    error.grid(row=4, column=0, columnspan=3, sticky='w', pady=(theme.PAD_XS, 0))

    def reload_rules():
        tree.delete(*tree.get_children())
        for rule in reader.filters():
            tree.insert('', 'end', iid=str(rule['id']),
                        values=(rule['name'], rule['include_text'], rule['exclude_text']))

    def add_rule(_event=None):
        try:
            reader.add_filter(entries['name'].get().strip(), entries['include'].get().strip(),
                              exclude_text=entries['exclude'].get().strip())
        except Exception as exc:  # noqa: BLE001
            error.configure(text=t('操作失败：{err}', err=exc))
            return
        for entry in entries.values():
            entry.delete(0, 'end')
        error.configure(text='')
        reload_rules()

    def remove_rule():
        selected = tree.selection()
        if not selected:
            error.configure(text=t('请选择要删除的规则'))
            return
        if not messagebox.askyesno(t('删除'), t('删除所选静音规则？'), parent=win):
            return
        try:
            reader.remove_filter(int(selected[0]))
        except Exception as exc:  # noqa: BLE001
            error.configure(text=t('操作失败：{err}', err=exc))
            return
        error.configure(text='')
        reload_rules()

    controls = ttk.Frame(frame)
    controls.grid(row=5, column=0, columnspan=3, sticky='e', pady=(theme.PAD_MD, 0))
    ttk.Button(controls, text=t('添加规则'), command=add_rule,
               style='Accent.TButton').pack(side='left', padx=(0, theme.PAD_SM))
    ttk.Button(controls, text=t('删除所选'), command=remove_rule).pack(side='left', padx=(0, theme.PAD_SM))
    ttk.Button(controls, text=t('关闭'), command=win.destroy).pack(side='left')
    win.bind('<Return>', add_rule)
    win.bind('<Escape>', lambda _: win.destroy())
    fit_window(win, parent.winfo_toplevel())
    win.grab_set()
    reload_rules()
    entries['name'].focus_set()
    win.wait_window()


def _pick_candidate_dialog(parent, candidates):
    win = tk.Toplevel(parent)
    win.title(t('选择订阅源'))
    win.transient(parent.winfo_toplevel())
    frame = ttk.Frame(win, padding=theme.PAD_LG)
    frame.pack(fill='both', expand=True)
    ttk.Label(frame, text=t('选择订阅源')).pack(anchor='w', pady=(0, theme.PAD_SM))
    listing = tk.Listbox(frame, height=8, width=80, selectmode='browse',
                         bg=theme.CARD_BG, fg=theme.TEXT, exportselection=False)
    listing.pack(fill='both', expand=True)
    for row in candidates:
        title = f" {row['title']}" if row.get('title') else ''
        listing.insert('end', f"{row['url']}{title} [{row['type']}]")
    listing.selection_set(0)
    result = {}

    def save(_event=None):
        selected = listing.curselection()
        if selected:
            result['url'] = candidates[selected[0]]['url']
        win.destroy()

    controls = ttk.Frame(frame)
    controls.pack(fill='x', pady=(theme.PAD_MD, 0))
    ttk.Button(controls, text=t('添加所选'), command=save,
               style='Accent.TButton').pack(side='right')
    ttk.Button(controls, text=t('取消'), command=win.destroy).pack(side='right', padx=(0, theme.PAD_SM))
    listing.bind('<Double-Button-1>', save)
    win.bind('<Return>', save)
    win.bind('<Escape>', lambda _: win.destroy())
    fit_window(win, parent.winfo_toplevel())
    win.grab_set()
    listing.focus_set()
    win.wait_window()
    return result.get('url')


def _topic_create_dialog(parent):
    win = tk.Toplevel(parent)
    win.title(t('新建专题'))
    win.transient(parent.winfo_toplevel())
    frame = ttk.Frame(win, padding=theme.PAD_LG)
    frame.pack(fill='both', expand=True)
    frame.columnconfigure(1, weight=1)
    ttk.Label(frame, text=t('专题名称')).grid(row=0, column=0, sticky='w', padx=(0, theme.PAD_MD))
    name = ttk.Entry(frame, width=36)
    name.grid(row=0, column=1, sticky='ew', pady=theme.PAD_XS)
    ttk.Label(frame, text=t('专题说明')).grid(row=1, column=0, sticky='w', padx=(0, theme.PAD_MD))
    description = ttk.Entry(frame, width=36)
    description.grid(row=1, column=1, sticky='ew', pady=theme.PAD_XS)
    error = ttk.Label(frame, foreground=theme.ERR)
    error.grid(row=2, column=0, columnspan=2, sticky='w')
    result = {}

    def save(_event=None):
        value = name.get().strip()
        if not value:
            error.configure(text=t('专题名称不能为空'))
            name.focus_set()
            return
        result['values'] = (value, description.get().strip())
        win.destroy()

    controls = ttk.Frame(frame)
    controls.grid(row=3, column=0, columnspan=2, sticky='e')
    ttk.Button(controls, text=t('取消'), command=win.destroy).pack(side='left', padx=theme.PAD_SM)
    ttk.Button(controls, text=t('保存'), command=save, style='Accent.TButton').pack(side='left')
    win.bind('<Escape>', lambda _: win.destroy())
    win.bind('<Return>', save)
    fit_window(win, parent.winfo_toplevel())
    win.grab_set()
    name.focus_set()
    win.wait_window()
    return result.get('values')


def _topic_pick_dialog(parent, topics):
    win = tk.Toplevel(parent)
    win.title(t('加入专题'))
    win.transient(parent.winfo_toplevel())
    frame = ttk.Frame(win, padding=theme.PAD_LG)
    frame.pack(fill='both', expand=True)
    frame.columnconfigure(1, weight=1)
    ttk.Label(frame, text=t('选择专题')).grid(row=0, column=0, sticky='w', padx=(0, theme.PAD_MD))
    names = [row['name'] for row in topics]
    combo = ttk.Combobox(frame, state='readonly', values=names, width=28)
    combo.current(0)
    combo.grid(row=0, column=1, sticky='ew', pady=theme.PAD_XS)
    result = {}

    def save(_event=None):
        result['topic_id'] = next((row['id'] for row in topics if row['name'] == combo.get()), None)
        win.destroy()

    controls = ttk.Frame(frame)
    controls.grid(row=1, column=0, columnspan=2, sticky='e')
    ttk.Button(controls, text=t('取消'), command=win.destroy).pack(side='left', padx=theme.PAD_SM)
    ttk.Button(controls, text=t('保存'), command=save, style='Accent.TButton').pack(side='left')
    win.bind('<Escape>', lambda _: win.destroy())
    win.bind('<Return>', save)
    fit_window(win, parent.winfo_toplevel())
    win.grab_set()
    combo.focus_set()
    win.wait_window()
    return result.get('topic_id')
