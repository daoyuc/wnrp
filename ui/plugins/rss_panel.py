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
from core.plugins.rss import MANIFEST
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
        self._reader = Reader()
        self._queue = queue.Queue()
        self._drainer = QueueDrainer(self, self._queue, self._finish, active_ms=40)
        self._callbacks = {}
        self._pending = {}
        self._feeds = {}
        self._feed_id = None
        self._article_id = None
        self._article = None
        self._offset = 0
        self._more = False
        self._query = ''
        self._search = tk.StringVar(self)
        self._unread = tk.BooleanVar(self)
        self._retry_after = 0.0
        self._dialog = False
        try:
            self._interval = max(0, int(plugin_settings.merged(config, MANIFEST)['interval_minutes']))
        except (ValueError, TypeError, OverflowError):
            self._interval = MANIFEST.default_settings['interval_minutes']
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
            {'text': t('导出 OPML'), 'command': self._export_opml}]).buttons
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
        for button in (*bar.buttons, self._mark_btn, self._open_btn):
            button.configure(width=0)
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
        busy = 'action' in self._callbacks
        loading = 'page' in self._callbacks
        feed = self._feeds.get(self._feed_id)
        w.set_busy(self._actions, busy)
        w.set_busy(self._feed_actions, busy or not feed)
        self._feed_actions[1].configure(text=t('启用') if feed and not feed['enabled'] else t('停用'))
        self._interval_btn.configure(text=t('每 {n} 分钟', n=self._interval) if self._interval
                                     else t('手动刷新'))
        self._refresh_btn.configure(text=t('刷新订阅') if feed else t('刷新全部'))
        w.set_busy([self._refresh_btn], busy or bool(feed and not feed['enabled']))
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

    def _load(self):
        self._page.configure(text=t('正在加载…'))
        self._run('page', partial(_snapshot, self._reader, self._feed_id, self._query,
                                  self._unread.get(), self._offset), self._render)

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

    def _select_article(self, _event=None):
        selection = self._items.selection()
        if selection and int(selection[0]) != self._article_id:
            self._article_id = int(selection[0])
            self._show(t('正在加载…'))
            self._fetch_article(self._article_id)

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
        item = self._article
        if item:
            self._change(partial(self._reader.mark, item['id'], is_read=not item['is_read']),
                         lambda _: t('已标为未读') if item['is_read'] else t('已标为已读'))

    def _open(self):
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
