# -*- coding: utf-8 -*-
"""讯脉面板：隔离临时库、浏览器、网络及配置；不运行主窗口。"""
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from core.i18n import t
from tests import tk_support
from tests.fakes import FakeConfig

if tk_support.tk is not None:
    from ui.plugins import rss_panel as rss


@unittest.skipIf(tk_support.tk is None, 'Tk unavailable')
class RssGuardTest(unittest.TestCase):
    def test_only_absolute_web_links(self):
        for url in ('https://example.org/x', 'http://example.org:8080'):
            self.assertTrue(rss._web_link(url))
        for url in ('', None, 'file:///x', 'javascript:void(0)', 'data:,test', '//host',
                    'https:///path', 'https://[bad', 'https://u:p@host', 'https://a\nb'):
            with self.subTest(url=url):
                self.assertFalse(rss._web_link(url))

    def test_export_rejects_existing_or_wrong_suffix_before_service(self):
        reader = mock.Mock()
        with tempfile.TemporaryDirectory() as tmp:
            existing = Path(tmp) / 'existing.opml'
            existing.write_bytes(b'original')
            for path in (existing, Path(tmp) / 'wrong.xml'):
                with self.assertRaises(ValueError):
                    rss._export(reader, str(path))
            reader.export_opml.assert_not_called()
            self.assertEqual(existing.read_bytes(), b'original')


@unittest.skipUnless(tk_support.has_display(), 'Tk display unavailable')
class RssPanelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        paused = tk_support.gc_paused()
        paused.__enter__()
        cls.addClassCleanup(paused.__exit__, None, None, None)
        try:
            cls.root = tk_support.new_root()
        except tk_support.tk.TclError as exc:
            raise unittest.SkipTest(str(exc)) from exc
        cls.addClassCleanup(tk_support.destroy_root, cls.root)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.reader = rss.Reader(self.folder / 'test.db')
        self.reader.refresh = mock.Mock(return_value={'total': 1, 'added': 0, 'failed': 0, 'errors': []})
        self.config = FakeConfig()
        with mock.patch.object(rss, 'Reader', return_value=self.reader):
            self.panel = rss.RssPanel(self.root, self.config, mock.Mock())
        self.addCleanup(self.panel.destroy)
        self.browser = mock.patch.object(rss.webbrowser, 'open', return_value=True)
        self.open = self.browser.start()
        self.addCleanup(self.browser.stop)

    def finish(self):
        # 不运行 mainloop 或 sleep。让 Tk 先处理 Treeview 的选择事件，再交付工作线程消息。
        for _ in range(20):
            self.root.update()
            if not self.panel._callbacks:
                return
            self.panel._finish(self.panel._queue.get(timeout=5))
        self.fail('RSS panel did not become idle')

    def test_empty_and_feed_lifecycle(self):
        p = self.panel
        p._load()
        self.finish()
        self.assertIn('OPML', p._body.get('1.0', 'end'))
        self.assertTrue(p._feed_actions[0].instate(['disabled']))
        values = dict(url='https://example.org/rss', title='Demo', group_name='Tools')
        with mock.patch.object(rss, '_edit_dialog', return_value=values):
            p._edit()
            self.finish()
        self.assertEqual(p._feed_id, self.reader.feeds()[0]['id'])
        with mock.patch.object(rss, '_edit_dialog', return_value=dict(values, title='Edited')):
            p._edit(p._feeds[p._feed_id])
            self.finish()
        self.assertEqual(self.reader.feeds()[0]['title'], 'Edited')
        p._toggle_feed()
        self.finish()
        self.assertFalse(self.reader.feeds()[0]['enabled'])
        self.assertTrue(p._refresh_btn.instate(['disabled']))
        with mock.patch.object(rss.messagebox, 'askyesno', side_effect=[False, True]):
            p._remove()
            self.assertTrue(self.reader.feeds())
            p._remove()
            self.finish()
        self.assertFalse(self.reader.feeds())
        self.assertEqual(p._sources.selection(), ('all',))
        self.reader.refresh.assert_not_called()

    def test_theme_and_disabled_source(self):
        p = self.panel
        self.addCleanup(rss.theme.set_mode, rss.theme.current_mode())
        for mode in ('light', 'dark'):
            rss.theme.set_mode(mode)
            p.refresh_theme()
            self.assertEqual(p._body.cget('bg'), rss.theme.CARD_BG)
        feed = self.reader.add('https://example.org/feed')
        self.reader.update(feed['id'], enabled=False)
        with mock.patch.object(p, 'winfo_viewable', return_value=True):
            p._load()
            self.finish()
            p.auto_refresh()
        self.reader.refresh.assert_not_called()

    def test_opml_round_trip(self):
        p = self.panel
        self.reader.add('https://example.org/feed', title='Example')
        path = str(self.folder / 'test.opml')
        with mock.patch.object(rss.filedialog, 'asksaveasfilename', return_value=path):
            p._export_opml()
            self.finish()
        self.assertTrue(Path(path).is_file())
        self.reader.remove(self.reader.feeds()[0]['id'])
        with mock.patch.object(rss.filedialog, 'askopenfilename', return_value=path):
            p._import_opml()
            self.finish()
        self.assertEqual(list(p._feeds.values())[0]['title'], 'Example')
        self.reader.refresh.assert_not_called()

    def test_visible_due_only_and_manual_override(self):
        p = self.panel
        feed = self.reader.add('https://example.org/feed')
        p._load()
        self.finish()
        p.auto_refresh()
        self.reader.refresh.assert_not_called()
        with mock.patch.object(p, 'winfo_viewable', return_value=True):
            p._feeds[feed['id']]['last_checked'] = rss.time.time()
            p.auto_refresh()
            self.reader.refresh.assert_not_called()
            p._feeds[feed['id']]['last_checked'] = 0
            p.auto_refresh()
            p.auto_refresh()
            self.finish()
            self.reader.refresh.assert_called_once_with(feed_id=None, due_minutes=30)
            with mock.patch.object(rss.simpledialog, 'askinteger', return_value=0):
                p._set_interval()
            self.assertEqual(self.config.settings['plugin_settings']['rss']['interval_minutes'], 0)
            p._retry_after = 0
            p.auto_refresh()
            self.assertEqual(self.reader.refresh.call_count, 1)
            p._sources.selection_set(str(feed['id']))
            self.finish()
            p.refresh()
            self.finish()
            self.reader.refresh.assert_called_with(feed_id=feed['id'], due_minutes=0)
            p._sources.selection_set('all')
            self.finish()
            self.assertIsNone(p._feed_id)

    def test_search_paging_detail_open_and_mark(self):
        p = self.panel
        self.reader.add('https://example.org/feed')
        rows = [dict(id=i + 1, title=f'Article {i}', feed_title='News', link='https://example.org/x',
                     published=1700000000, is_read=False) for i in range(rss._PAGE_SIZE + 1)]
        self.reader.articles = mock.Mock(side_effect=lambda **kw: rows[kw['offset']:][:kw['limit']])
        self.reader.article = mock.Mock(side_effect=lambda i: dict(rows[i - 1], body='Text only'))
        self.reader.mark = mock.Mock()
        p._search.set('   Article  ')
        p._unread.set(True)
        p._filter()
        self.finish()
        self.assertEqual(len(p._items.get_children()), rss._PAGE_SIZE)
        self.assertTrue(p._prev.instate(['disabled']))
        p._next.invoke()
        self.finish()
        self.reader.articles.assert_called_with(query='Article', unread=True, feed_id=None,
                                                limit=rss._PAGE_SIZE + 1, offset=rss._PAGE_SIZE)
        self.assertTrue(p._next.instate(['disabled']))
        last = rows[-1]
        p._items.selection_set(str(last['id']))
        self.finish()
        self.assertIn('Text only', p._body.get('1.0', 'end'))
        self.open.assert_not_called()
        p._open_btn.invoke()
        self.finish()
        self.open.assert_called_once_with(last['link'])
        p._mark_btn.invoke()
        self.finish()
        self.reader.mark.assert_called_once_with(last['id'], is_read=True)
        p._clear_search()
        self.finish()
        self.assertEqual(p._offset, 0)
        self.assertFalse(p._article)
        self.assertTrue(p._open_btn.instate(['disabled']))

    def test_slow_refresh_keeps_local_search_available_and_recovers_from_error(self):
        p = self.panel
        release = threading.Event()
        worker_ids = []

        def slow(**kwargs):
            worker_ids.append(threading.get_ident())
            release.wait(5)
            raise RuntimeError('offline')

        self.reader.refresh.side_effect = slow
        p.refresh()
        try:
            self.assertTrue(p._refresh_btn.instate(['disabled']))
            p._search.set('old')
            p._filter()
            p._search.set('new')
            p._filter()
            for _ in range(2):
                message = p._queue.get(timeout=3)
                self.assertEqual(message[0], 'page')
                p._finish(message)
            self.assertEqual(p._query, 'new')
        finally:
            release.set()
        self.finish()
        self.assertNotEqual(worker_ids, [threading.get_ident()])
        self.assertIn('offline', p._status.get())
        self.assertFalse(p._refresh_btn.instate(['disabled']))
        self.assertEqual(p._mark_btn.cget('text'), t('标为已读'))

    def test_event_views_today_ack_watch_and_evidence(self):
        p = self.panel
        event = {
            'id': 7, 'title': 'PHP 8.5.0', 'software': 'PHP', 'version': '8.5.0',
            'stage': 'stable', 'stage_label': t('正式版'), 'stage_rank': 4,
            'official_confirmed': True, 'article_count': 2, 'source_count': 2,
            'latest_published': 1700000000, 'revisions': 0, 'known': False,
            'changed': True, 'new_articles': 2,
            'delta': {'known': False, 'changed': True, 'new_event': True, 'material': True,
                      'new_articles': 2, 'new_article_ids': [1, 2],
                      'changes': [{'field': 'new_event', 'from': None, 'to': 'PHP 8.5.0'}]},
            'watch_triggered': False, 'watches': [], 'env_reasons': [
                {'code': 'local_php_series', 'series': '8.5', 'name': 'php85'}],
            'score': 75, 'reasons': [{'code': 'environment', 'label': t('与本机 PHP 版本有关'),
                                      'points': 20, 'detail': '8.5'}],
            'estimated_seconds': 30,
        }
        detail = dict(event, evidence=[
            {'article_id': 1, 'title': 'PHP 8.5.0 Released!', 'link': 'https://www.php.net/1',
             'published': 1700000000, 'feed_title': 'PHP', 'official': True}],
            watches=[{'id': 1, 'condition_label': t('正式版发布'), 'value': '',
                      'status': 'active', 'event_id': 7}],
            state={}, known_state=None, snapshots=[])
        self.reader.events = mock.Mock(return_value=[event])
        self.reader.today = mock.Mock(return_value={
            'minutes': 5, 'budget_seconds': 300, 'estimated_seconds': 30,
            'events': [event], 'remaining_count': 1, 'total_events': 2})
        self.reader.related = mock.Mock(return_value=[event])
        self.reader.changes = mock.Mock(return_value=detail)
        self.reader.acknowledge = mock.Mock(return_value={'event_id': 7, 'dry_run': False})
        self.reader.watch = mock.Mock(return_value={'id': 2, 'event_id': 7, 'status': 'active'})
        self.reader.bookmark = mock.Mock(return_value={'event_id': 7, 'dry_run': False})
        self.reader.unbookmark = mock.Mock(return_value={'event_id': 7, 'dry_run': False})
        self.reader.feedback = mock.Mock(return_value={'event_id': 7, 'dry_run': False})
        self.reader.bookmarks = mock.Mock(return_value=[event])
        p._view_var.set(t('今日精选'))
        p._switch_view()
        self.finish()
        self.assertEqual(p._view_code, 'today')
        self.assertEqual(p._items.get_children(), ('e7',))
        self.assertIn(t('今日精选'), p._feed_info.cget('text'))
        self.assertFalse(p._ack_btn.instate(['!disabled']))
        p._items.selection_set('e7')
        p._select_article()
        self.finish()
        self.assertIn('PHP 8.5.0 Released!', p._body.get('1.0', 'end'))
        self.assertTrue(p._ack_btn.instate(['!disabled']))
        self.assertTrue(p._open_btn.instate(['!disabled']))
        p._ack_btn.invoke()
        self.finish()
        self.reader.acknowledge.assert_called_once_with(7)
        p._items.selection_set('e7')
        p._select_article()
        self.finish()
        with mock.patch.object(rss, '_watch_dialog', return_value=('stable_release', '')):
            p._watch_btn.invoke()
            self.finish()
        self.reader.watch.assert_called_once_with(7, 'stable_release', '')
        p._bookmark_btn.invoke()
        self.finish()
        self.reader.bookmark.assert_called_once_with(7)
        p._items.selection_set('e7')
        p._select_article()
        self.finish()
        p._more_btn.invoke()
        self.finish()
        self.reader.feedback.assert_called_once_with(7, 'more')
        p._items.selection_set('e7')
        p._select_article()
        self.finish()
        p._open_btn.invoke()
        self.finish()
        self.open.assert_called_once_with('https://www.php.net/1')
        p._view_var.set(t('环境相关'))
        p._switch_view()
        self.finish()
        self.assertEqual(p._view_code, 'related')
        self.reader.related.assert_called_once()
        p._view_var.set(t('事件追踪'))
        p._switch_view()
        self.finish()
        self.assertEqual(p._view_code, 'events')
        self.reader.events.assert_called_once_with(include_unchanged=True)
        p._view_var.set(t('收藏'))
        p._switch_view()
        self.finish()
        self.assertEqual(p._view_code, 'bookmarks')
        self.reader.bookmarks.assert_called_once()
        p._view_var.set(t('全部文章'))
        p._switch_view()
        self.finish()
        self.assertEqual(p._view_code, 'all')
        self.assertFalse(p._ack_btn.winfo_manager())

    def test_ai_settings_dialog_and_brief_button(self):
        p = self.panel
        values = {'enabled': True, 'endpoint': 'http://127.0.0.1:11434/v1/chat/completions',
                  'model': 'local-model', 'timeout': 20}
        with mock.patch.object(rss, '_ai_dialog', return_value=values):
            p._edit_ai_settings()
        self.assertEqual(self.config.settings['plugin_settings']['rss']['ai'], values)
        self.assertEqual(p._ai_settings, values)
        self.assertEqual(p._reader.ai_config, values)
        self.assertIn(t('AI 设置已保存'), p._status.get())

        event = {
            'id': 7, 'title': 'PHP 8.5.0', 'software': 'PHP', 'version': '8.5.0',
            'stage': 'stable', 'stage_label': t('正式版'), 'stage_rank': 4,
            'official_confirmed': True, 'article_count': 1, 'source_count': 1,
            'latest_published': 1700000000, 'revisions': 0, 'known': False,
            'changed': True, 'new_articles': 1,
            'delta': {'known': False, 'changed': True, 'new_event': True, 'material': True,
                      'new_articles': 1, 'new_article_ids': [1],
                      'changes': [{'field': 'new_event', 'from': None, 'to': 'PHP 8.5.0'}]},
            'watch_triggered': False, 'watches': [], 'env_reasons': [],
            'score': 30, 'reasons': [], 'estimated_seconds': 30,
        }
        detail = dict(event, evidence=[], brief={'summary': 'local'}, bookmarked=False,
                      bookmark_note='', known_state=None, snapshots=[])
        self.reader.events = mock.Mock(return_value=[event])
        self.reader.changes = mock.Mock(return_value=detail)
        self.reader.brief = mock.Mock(return_value={'ai': 'AI summary', 'mode': 'local+ai'})
        p._view_var.set(t('事件追踪'))
        p._switch_view()
        self.finish()
        p._items.selection_set('e7')
        p._select_article()
        self.finish()
        p._ai_btn.invoke()
        self.finish()
        self.reader.brief.assert_called_once_with(7, use_ai=True)
        self.assertIn('AI summary', p._body.get('1.0', 'end'))
        self.reader.brief.reset_mock()
        p._ai_settings = {'enabled': False}
        p._ai_btn.invoke()
        self.reader.brief.assert_not_called()
        self.assertIn(t('请先在 AI 设置中启用并配置'), p._status.get())

    def test_topics_view_create_and_add_event(self):
        p = self.panel
        event = {
            'id': 7, 'title': 'PHP 8.5.0', 'software': 'PHP', 'version': '8.5.0',
            'stage': 'stable', 'stage_label': t('正式版'), 'stage_rank': 4,
            'official_confirmed': True, 'article_count': 1, 'source_count': 1,
            'latest_published': 1700000000, 'revisions': 0, 'known': False,
            'changed': True, 'new_articles': 1,
            'delta': {'known': False, 'changed': True, 'new_event': True, 'material': True,
                      'new_articles': 1, 'new_article_ids': [1],
                      'changes': [{'field': 'new_event', 'from': None, 'to': 'PHP 8.5.0'}]},
            'watch_triggered': False, 'watches': [], 'env_reasons': [],
            'score': 30, 'reasons': [], 'estimated_seconds': 30,
        }
        self.reader.topics = mock.Mock(return_value=[
            {'id': 1, 'name': 'Upgrade', 'description': '', 'event_count': 1}])
        self.reader.topic_events = mock.Mock(return_value=[event])
        self.reader.topic_add = mock.Mock(return_value={'topic_id': 1, 'event_id': 7,
                                                        'note': '', 'dry_run': False})
        self.reader.topic_create = mock.Mock(return_value={'id': 2, 'name': 'New',
                                                           'description': 'desc'})
        p._view_var.set(t('专题'))
        p._switch_view()
        self.finish()
        self.assertEqual(p._view_code, 'topics')
        self.assertEqual(p._topic_id, 1)
        self.assertEqual(p._topic_var.get(), 'Upgrade')
        self.assertTrue(p._topic_combo.winfo_manager())
        self.assertEqual(p._items.get_children(), ('e7',))
        self.assertIn(t('{n} 个专题 · {count} 个事件', n=1, count=1), p._feed_info.cget('text'))
        p._items.selection_set('e7')
        p._select_article()
        self.finish()
        with mock.patch.object(rss, '_topic_pick_dialog', return_value=1):
            p._topic_add_btn.invoke()
            self.finish()
        self.reader.topic_add.assert_called_once_with(1, 7, note='')
        with mock.patch.object(rss, '_topic_create_dialog', return_value=('New', 'desc')):
            p._topic_create()
            self.finish()
        self.reader.topic_create.assert_called_once_with('New', description='desc')
        self.assertEqual(p._view_code, 'topics')

    def test_discover_dialog_adds_selected_feed(self):
        p = self.panel
        self.reader.discover = mock.Mock(return_value=[
            {'url': 'https://example.org/feed.xml', 'title': 'Blog', 'type': 'application/rss+xml'}])
        with mock.patch.object(rss.simpledialog, 'askstring', return_value='https://example.org/'), \
                mock.patch.object(rss, '_pick_candidate_dialog',
                                  return_value='https://example.org/feed.xml') as picker:
            p._discover_feed()
            self.finish()
        picker.assert_called_once()
        feeds = self.reader.feeds()
        self.assertEqual(len(feeds), 1)
        self.assertEqual(feeds[0]['url'], 'https://example.org/feed.xml')
        self.assertEqual(p._feed_id, feeds[0]['id'])
        self.reader.discover.return_value = []
        with mock.patch.object(rss.simpledialog, 'askstring', return_value='https://example.org/'):
            p._discover_feed()
            self.finish()
        self.assertIn(t('未发现 RSS / Atom 订阅地址'), p._status.get())

    def test_manage_filters_opens_dialog_and_reloads(self):
        p = self.panel
        with mock.patch.object(rss, '_filters_dialog') as dialog, \
                mock.patch.object(p, '_load') as load:
            p._manage_filters()
            dialog.assert_called_once_with(parent=p, reader=p._reader)
            load.assert_called_once()
        self.assertIn(t('静音规则已更新'), p._status.get())

    def test_event_buttons_available_after_selecting_even_if_detail_fails(self):
        p = self.panel
        event = {
            'id': 9, 'title': 'PHP 8.5.0', 'software': 'PHP', 'version': '8.5.0',
            'stage': 'stable', 'stage_label': t('正式版'), 'stage_rank': 4,
            'official_confirmed': True, 'article_count': 1, 'source_count': 1,
            'latest_published': 1700000000, 'revisions': 0, 'known': False,
            'changed': True, 'new_articles': 1,
            'delta': {'known': False, 'changed': True, 'new_event': True, 'material': True,
                      'new_articles': 1, 'new_article_ids': [1],
                      'changes': [{'field': 'new_event', 'from': None, 'to': 'PHP 8.5.0'}]},
            'watch_triggered': False, 'watches': [], 'env_reasons': [],
            'score': 30, 'reasons': [], 'estimated_seconds': 30,
        }
        self.reader.events = mock.Mock(return_value=[event])
        self.reader.changes = mock.Mock(side_effect=RuntimeError('detail failed'))
        p._view_var.set(t('事件追踪'))
        p._switch_view()
        self.finish()
        self.assertEqual(p._items.get_children(), ('e9',))
        p._items.selection_set('e9')
        p._select_article()
        self.finish()
        self.assertEqual(p._event_id, 9)
        for button in p._event_buttons:
            self.assertTrue(button.winfo_manager())
            self.assertFalse(button.instate(['disabled']))
        self.assertIn('detail failed', p._status.get())
