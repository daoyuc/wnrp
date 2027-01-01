# -*- coding: utf-8 -*-
"""讯脉 CLI：走真实参数解析、JSON 渲染及临时 SQLite；用固定响应替代网络。"""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import cli
from cli_app import common
from core import i18n
from core.plugins.rss.service import Reader

URL = 'https://example.org/rss'


class RssCliTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.parser = cli.build_parser()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / 'data' / 'rss.db'
        self.addCleanup(i18n.set_language, i18n.current_language())
        self.addCleanup(common.set_root_parser, common.get_root_parser())
        self.patch('cli_app.build_parser', return_value=self.parser)
        self.patch('core.net_sim.recover_on_startup')
        self.reader = Reader(self.db, context={'php_versions': [
            {'name': 'php85', 'series': '8.5', 'installed': True}]})
        self.patch('cli_app.cmd_rss._reader', return_value=self.reader)
        self.fetch = self.patch('core.plugins.rss.fetcher.fetch', return_value={
            'status': 200, 'url': URL, 'body': b'<rss/>',
        })
        # CLI 契约测试不依赖可选的 feedparser，解析规则由采集测试覆盖。
        self.parse = self.patch('core.plugins.rss.parser.parse', return_value={
            'title': 'Example', 'articles': [{
                'uid': '1', 'title': 'First', 'link': 'https://example.org/1',
                'body': 'Offline content', 'published': 123,
            }],
        })

    def patch(self, name, **kwargs):
        patcher = mock.patch(name, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def run_cli(self, *args, code=0):
        with redirect_stdout(io.StringIO()) as out:
            result = cli.main(['rss', *args, '--json', '--lang', 'zh_CN'])
        self.assertEqual(result, code, out.getvalue())
        payload = json.loads(out.getvalue())
        self.assertEqual(payload['command'], 'rss.' + args[0])
        self.assertEqual(payload['ok'], code == 0)
        if code:
            self.assertTrue(payload['data']['error'])
        if '--dry-run' in args and not code:
            self.assertTrue(payload['data']['dry_run'])
        return payload['data']

    def test_first_preview_and_reads_do_not_create_database(self):
        self.assertEqual(self.run_cli('feeds')['feeds'], [])
        self.run_cli('add', '--url', URL, '--dry-run')
        self.run_cli('refresh', '--dry-run')
        self.run_cli('add', '--url', 'file:///rss', '--dry-run', code=1)
        self.assertFalse(self.db.parent.exists())
        self.fetch.assert_not_called()

    def test_modify_and_remove_require_explicit_target_and_confirmation(self):
        feed = self.run_cli('add', '--url', URL, '--title', 'PHP', '--group', 'Dev')
        target = ['--feed', str(feed['id'])]
        self.run_cli('update', *target, code=1)
        self.run_cli('update', *target, '--disable', '--dry-run')
        self.assertTrue(self.run_cli('feeds')['feeds'][0]['enabled'])
        self.run_cli('update', *target, '--disable')
        self.run_cli('update', *target, '--title', 'PHP 8', '--group', '')
        row = self.run_cli('feeds')['feeds'][0]
        self.assertEqual((row['title'], row['group_name'], row['enabled']), ('PHP 8', '', 0))
        self.run_cli('update', *target, '--enable')
        self.run_cli('remove', *target, '--dry-run')
        self.assertIn('--yes', self.run_cli('remove', *target, code=1)['error'])
        self.assertEqual(self.run_cli('feeds')['count'], 1)
        self.run_cli('remove', *target, '--yes')
        self.assertEqual(self.run_cli('feeds')['count'], 0)
        self.fetch.assert_not_called()

    def test_refresh_search_show_mark_and_cascade(self):
        feed = str(self.run_cli('add', '--url', URL)['id'])
        self.run_cli('refresh', '--feed', feed, '--dry-run')
        self.fetch.assert_not_called()
        self.assertEqual(self.run_cli('refresh', '--feed', feed)['added'], 1)
        query = ['articles', '--query', 'offline', '--feed', feed, '--limit', '1', '--unread']
        article = self.run_cli(*query)['articles'][0]
        self.assertEqual(self.run_cli(*query, '--offset', '1')['count'], 0)
        self.assertEqual(self.run_cli('articles', '--query', 'absent')['count'], 0)
        target = ['--id', str(article['id'])]
        self.assertIn('Offline content', self.run_cli('show', *target)['article']['body'])
        self.run_cli('mark', *target, '--dry-run')
        self.assertEqual(self.run_cli(*query)['count'], 1)
        self.run_cli('mark', *target)
        self.assertEqual(self.run_cli(*query)['count'], 0)
        self.run_cli('mark', *target, '--unread')
        self.assertEqual(self.run_cli('feeds')['feeds'][0]['unread'], 1)
        self.run_cli('remove', '--feed', feed, '--yes')
        self.run_cli('show', *target, code=1)
        self.fetch.assert_called_once()

    def test_partial_failure_reports_source_and_keeps_success(self):
        self.run_cli('add', '--url', URL)
        failed = self.run_cli('add', '--url', URL + '-broken')

        def response(url, *args):
            if url != URL:
                raise ValueError('offline')
            return self.fetch.return_value

        self.fetch.side_effect = response
        report = self.run_cli('refresh', code=1)
        self.assertEqual((report['total'], report['added'], report['failed']), (2, 1, 1))
        self.assertIn(str(failed['id']), report['errors'][0])
        self.assertIn('offline', report['error'])
        rows = self.run_cli('feeds')['feeds']
        self.assertEqual([row['id'] for row in rows if row['last_error']], [failed['id']])
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(['rss', 'feeds', '--lang', 'zh_CN']), 0)
        self.assertIn('offline', out.getvalue())

    def test_opml_preview_round_trip_and_no_overwrite(self):
        self.run_cli('add', '--url', URL, '--group', 'Dev')
        path = self.root / 'feeds.opml'
        dest = ['--file', str(path)]
        self.run_cli('export', *dest, '--dry-run')
        self.assertFalse(path.exists())
        self.assertEqual(self.run_cli('export', *dest)['count'], 1)
        before = path.read_bytes()
        self.run_cli('remove', '--feed', '1', '--yes')
        self.run_cli('export', *dest, code=1)
        self.assertEqual(path.read_bytes(), before)
        self.run_cli('export', '--file', str(self.root / 'feeds.txt'), code=1)
        self.assertEqual(self.run_cli('import', *dest, '--dry-run')['added'], 1)
        self.assertEqual(self.run_cli('feeds')['count'], 0)
        self.run_cli('import', *dest)
        self.assertEqual(self.run_cli('feeds')['feeds'][0]['group_name'], 'Dev')
        self.assertEqual(self.run_cli('import', *dest)['skipped'], 1)
        self.fetch.assert_not_called()

    def test_phase2_events_watch_today_changes_and_related(self):
        self.parse.return_value = {'title': 'PHP', 'articles': [{
            'uid': 'rc', 'title': 'PHP 8.5.0RC1 available for testing',
            'link': 'https://www.php.net/rc', 'body': 'candidate', 'published': 100,
        }]}
        self.run_cli('add', '--url', URL, '--title', 'PHP')
        self.run_cli('refresh')
        event = self.run_cli('events')['events'][0]
        self.assertEqual(event['version'], '8.5.0')
        self.assertEqual(event['stage'], 'rc')
        target = ['--event', str(event['id'])]
        preview = self.run_cli('watch', *target, '--when', 'stable_release', '--dry-run')
        self.assertTrue(preview['dry_run'])
        self.assertEqual(preview['status'], 'active')
        self.assertEqual(self.run_cli('watches')['count'], 0)
        rule = self.run_cli('watch', *target, '--when', 'stable_release')
        self.assertEqual(rule['status'], 'active')
        self.run_cli('ack', *target, '--dry-run')
        self.assertTrue(self.run_cli('events')['events'][0]['changed'])
        self.run_cli('ack', *target)
        self.assertFalse(self.run_cli('events')['events'][0]['changed'])
        self.assertEqual(self.run_cli('today', '--minutes', '5')['events'], [])
        self.assertEqual(self.run_cli('related')['count'], 1)
        self.assertEqual(self.run_cli('conditions')['count'], 6)
        self.parse.return_value = {'title': 'PHP', 'articles': [{
            'uid': 'stable', 'title': 'PHP 8.5.0 Released!',
            'link': 'https://www.php.net/stable', 'body': 'final', 'published': 200,
        }]}
        self.run_cli('refresh')
        event = self.run_cli('events', '--changed')['events'][0]
        self.assertTrue(event['watch_triggered'])
        self.assertEqual(self.run_cli('watches', *target)['watches'][0]['status'], 'triggered')
        detail = self.run_cli('changes', *target)['event']
        self.assertTrue(detail['evidence'])
        today = self.run_cli('today', '--minutes', '5', '--interest', 'PHP')
        self.assertEqual(today['events'][0]['id'], event['id'])
        self.run_cli('unwatch', '--id', str(rule['id']), code=1)
        self.run_cli('unwatch', '--id', str(rule['id']), '--dry-run')
        self.assertEqual(self.run_cli('watches')['count'], 1)
        self.run_cli('unwatch', '--id', str(rule['id']), '--yes')
        self.assertEqual(self.run_cli('watches')['count'], 0)
        self.run_cli('today', '--minutes', '61', code=1)

    def test_phase3_feedback_bookmarks_revisions_and_review(self):
        self.parse.return_value = {'title': 'PHP', 'articles': [{
            'uid': 'one', 'title': 'PHP 8.5.0 Released!', 'link': 'https://www.php.net/1',
            'body': 'body', 'published': 100,
        }]}
        self.run_cli('add', '--url', URL, '--title', 'PHP')
        self.run_cli('refresh')
        event = self.run_cli('events')['events'][0]
        article = self.run_cli('articles')['articles'][0]
        event_args = ['--event', str(event['id'])]
        self.run_cli('bookmark', *event_args, '--note', 'later', '--dry-run')
        self.assertEqual(self.run_cli('bookmarks')['count'], 0)
        self.run_cli('bookmark', *event_args, '--note', 'later')
        self.assertEqual(self.run_cli('bookmarks')['bookmarks'][0]['bookmark_note'], 'later')
        self.run_cli('unbookmark', *event_args, code=1)
        self.run_cli('unbookmark', *event_args, '--dry-run')
        self.assertEqual(self.run_cli('bookmarks')['count'], 1)
        self.run_cli('unbookmark', *event_args, '--yes')
        self.assertEqual(self.run_cli('bookmarks')['count'], 0)
        preview = self.run_cli('feedback', *event_args, '--action', 'less', '--dry-run')
        self.assertTrue(preview['dry_run'])
        self.run_cli('feedback', *event_args, '--action', 'less')
        event = self.run_cli('events')['events'][0]
        self.assertTrue(any(r['code'] == 'feedback_less' for r in event['reasons']))
        history = self.run_cli('revisions', '--article', str(article['id']))
        self.assertEqual(len(history['versions']), 1)
        review = self.run_cli('review', '--days', '7')
        self.assertEqual(review['feedback_less'], 1)
        self.assertEqual(self.run_cli('projects')['count'], 0)

    def test_phase4_brief_and_natural_watch(self):
        self.parse.return_value = {'title': 'PHP', 'articles': [{
            'uid': 'one', 'title': 'PHP 8.5.0 Released!', 'link': 'https://www.php.net/1',
            'body': 'parallel search release notes', 'published': 100,
        }]}
        self.run_cli('add', '--url', URL, '--title', 'PHP')
        self.run_cli('refresh')
        event = self.run_cli('events')['events'][0]
        args = ['--event', str(event['id'])]
        brief = self.run_cli('brief', *args, '--question', 'parallel')['brief']
        self.assertEqual(brief['mode'], 'local')
        self.assertIn('parallel search', brief['answer'])
        preview = self.run_cli('watch-natural', *args, '--text', '等正式版再告诉我', '--dry-run')
        self.assertTrue(preview['dry_run'])
        self.assertEqual(preview['condition'], 'stable_release')
        self.run_cli('watch-natural', *args, '--text', '版本达到 9.0.0 再提醒')
        self.assertEqual(self.run_cli('watches')['count'], 1)
        self.run_cli('brief', *args, '--ai', code=1)

    def test_phase5_filters_and_archive(self):
        self.parse.return_value = {'title': 'PHP', 'articles': [{
            'uid': 'one', 'title': 'PHP 8.5.0 Released!', 'link': 'https://www.php.net/1',
            'body': 'body', 'published': 100,
        }]}
        self.run_cli('add', '--url', URL, '--title', 'PHP')
        self.run_cli('refresh')
        self.assertEqual(self.run_cli('filters')['count'], 0)
        self.run_cli('filter-add', '--name', 'No PHP', '--include', 'php', '--dry-run')
        self.assertEqual(self.run_cli('filters')['count'], 0)
        rule = self.run_cli('filter-add', '--name', 'No PHP', '--include', 'php')
        self.assertEqual(self.run_cli('events')['count'], 0)
        self.assertEqual(self.run_cli('events', '--include-muted')['count'], 1)
        self.run_cli('filter-remove', '--id', str(rule['id']), code=1)
        self.run_cli('filter-remove', '--id', str(rule['id']), '--dry-run')
        self.run_cli('filter-remove', '--id', str(rule['id']), '--yes')
        self.assertEqual(self.run_cli('filters')['count'], 0)
        path = self.root / 'archive.json'
        self.run_cli('archive-export', '--file', str(path), '--dry-run')
        self.assertFalse(path.exists())
        exported = self.run_cli('archive-export', '--file', str(path))
        self.assertEqual(exported['counts']['feeds'], 1)
        self.run_cli('archive-export', '--file', str(path), code=1)
        self.run_cli('archive-import', '--file', str(path), code=1)
        preview = self.run_cli('archive-import', '--file', str(path), '--merge', '--dry-run')
        self.assertTrue(preview['merge'])
        merged = self.run_cli('archive-import', '--file', str(path), '--merge')
        self.assertTrue(merged['merge'])
        self.assertEqual(self.run_cli('feeds')['count'], 1)

    def test_phase6_topics_and_due_refresh_option(self):
        self.parse.return_value = {'title': 'PHP', 'articles': [{
            'uid': 'one', 'title': 'PHP 8.5.0 Released!', 'link': 'https://www.php.net/1',
            'body': 'body', 'published': 100,
        }]}
        self.run_cli('add', '--url', URL, '--title', 'PHP')
        self.run_cli('refresh', '--due-minutes', '30', '--dry-run')
        self.run_cli('refresh')
        event = self.run_cli('events')['events'][0]
        self.run_cli('topic-create', '--name', 'Upgrade', '--dry-run')
        self.assertEqual(self.run_cli('topics')['count'], 0)
        topic = self.run_cli('topic-create', '--name', 'Upgrade', '--description', 'PHP')
        self.run_cli('topic-add', '--topic', str(topic['id']), '--event', str(event['id']),
                     '--note', 'check', '--dry-run')
        self.run_cli('topic-add', '--topic', str(topic['id']), '--event', str(event['id']),
                     '--note', 'check')
        self.assertEqual(self.run_cli('topic-events', '--topic', str(topic['id']))['count'], 1)
        path = self.root / 'topic.json'
        self.run_cli('topic-export', '--topic', str(topic['id']), '--file', str(path), '--dry-run')
        self.assertFalse(path.exists())
        self.assertEqual(self.run_cli('topic-export', '--topic', str(topic['id']),
                                      '--file', str(path))['topic'], 'Upgrade')
        self.run_cli('topic-remove', '--topic', str(topic['id']), '--event', str(event['id']),
                     code=1)
        self.run_cli('topic-remove', '--topic', str(topic['id']), '--event', str(event['id']),
                     '--dry-run')
        self.run_cli('topic-remove', '--topic', str(topic['id']), '--event', str(event['id']),
                     '--yes')
        self.run_cli('topic-delete', '--id', str(topic['id']), code=1)
        self.run_cli('topic-delete', '--id', str(topic['id']), '--yes')
        self.assertEqual(self.run_cli('topics')['count'], 0)

    def test_phase8_discover(self):
        self.fetch.return_value = {
            'status': 200, 'url': 'https://example.org/blog/', 'content_type': 'text/html',
            'body': b'<link rel="alternate" type="application/rss+xml" href="/feed.xml">',
        }
        data = self.run_cli('discover', '--url', 'https://example.org/blog/')
        self.assertEqual(data['count'], 1)
        self.assertEqual(data['candidates'][0]['url'], 'https://example.org/feed.xml')

    def test_usage_errors_exit_two(self):
        for args in (['add'], ['remove', '--yes'], ['remove', '--feed', '1', '--y'],
                     ['show', '--id', '0'], ['refresh', '--feed', '-1'],
                     ['articles', '--offset', '-1'], ['export'], ['import'],
                     ['update', '--feed', '1', '--enable', '--disable'],
                     ['events', '--event', '0'], ['watch', '--event', '1', '--when', 'bad'],
                     ['unwatch', '--id', '0'], ['today', '--minutes', '0'],
                     ['feedback', '--event', '1', '--action', 'bad'],
                     ['bookmark', '--event', '0'], ['revisions', '--article', '0'],
                     ['review', '--days', '0'], ['brief', '--event', '0'],
                     ['filter-add', '--name', 'x'], ['filter-remove', '--id', '0'],
                     ['archive-export'], ['archive-import'], ['refresh', '--due-minutes', '-1'],
                     ['topic-create'], ['topic-add', '--topic', '1'],
                     ['topic-export', '--topic', '0', '--file', 'x.json'],
                     ['discover']):
            with self.subTest(args=args), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as raised:
                    self.parser.parse_args(['rss', *args])
                self.assertEqual(raised.exception.code, 2)


if __name__ == '__main__':
    unittest.main()
