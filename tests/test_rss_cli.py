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
        self.patch('cli_app.cmd_rss._reader', return_value=Reader(self.db))
        self.fetch = self.patch('core.plugins.rss.fetcher.fetch', return_value={
            'status': 200, 'url': URL, 'body': b'<rss/>',
        })
        # CLI 契约测试不依赖可选的 feedparser，解析规则由采集测试覆盖。
        self.patch('core.plugins.rss.parser.parse', return_value={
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

    def test_usage_errors_exit_two(self):
        for args in (['add'], ['remove', '--yes'], ['remove', '--feed', '1', '--y'],
                     ['show', '--id', '0'], ['refresh', '--feed', '-1'],
                     ['articles', '--offset', '-1'], ['export'], ['import'],
                     ['update', '--feed', '1', '--enable', '--disable']):
            with self.subTest(args=args), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as raised:
                    self.parser.parse_args(['rss', *args])
                self.assertEqual(raised.exception.code, 2)


if __name__ == '__main__':
    unittest.main()
