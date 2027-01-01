"""阶段 5：静音规则、完整归档导出/恢复与 schema v4 迁移。"""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.plugins.rss import service

URL = 'https://www.php.net/feed.atom'


def _article(uid, title, body='', published=100):
    return {'uid': uid, 'title': title, 'body': body,
            'link': 'https://example.org/' + uid, 'published': published}


class Phase5Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.context = {
            'php_versions': [{'name': 'php85', 'series': '8.5', 'installed': True}],
            'projects': [],
        }
        self.reader = service.Reader(self.root / 'rss.db', context=self.context)
        self.parse = patch.object(service.parser, 'parse', side_effect=self._parse).start()
        patch.object(service.fetcher, 'fetch', side_effect=lambda url, *a: {
            'status': 200, 'url': url, 'body': b'feed', 'etag': '', 'modified': '',
        }).start()
        self.addCleanup(patch.stopall)
        self.current_parse = {'title': 'PHP', 'articles': []}

    def _parse(self, body, url, content_type=''):
        return self.current_parse

    def seed(self):
        self.reader.add(URL)
        self.current_parse = {'title': 'PHP', 'articles': [
            _article('php', 'PHP 8.5.0 Released!', 'php release notes', 200),
            _article('redis', 'Redis 8.4.0 Released!', 'redis release notes', 100),
        ]}
        self.reader.refresh()
        events = {e['title']: e for e in self.reader.events(now=500)}
        return events['PHP 8.5.0']['id'], events['Redis 8.4.0']['id']

    def test_filters_mute_events_and_remove(self):
        php_id, redis_id = self.seed()
        self.assertEqual(len(self.reader.events(now=500)), 2)
        preview = self.reader.add_filter('No Redis', 'redis', dry_run=True)
        self.assertTrue(preview['dry_run'])
        self.assertEqual(self.reader.filters(), [])
        rule = self.reader.add_filter('No Redis', 'redis', now=500)
        events = self.reader.events(now=500)
        self.assertEqual([e['id'] for e in events], [php_id])
        all_events = self.reader.events(now=500, include_muted=True)
        muted = next(e for e in all_events if e['id'] == redis_id)
        self.assertTrue(muted['muted'])
        self.assertEqual(muted['matched_filters'], ['No Redis'])
        self.assertEqual([e['id'] for e in self.reader.today(5, now=500)['events']], [php_id])
        self.assertTrue(self.reader.related(now=500))
        self.reader.add_filter('No PHP', 'php', now=500)
        self.assertEqual(self.reader.related(now=500), [])
        self.assertEqual(self.reader.today(5, now=500)['events'], [])
        with self.assertRaises(ValueError):
            self.reader.add_filter('', 'x')
        with self.assertRaises(ValueError):
            self.reader.add_filter('name', '')
        self.reader.remove_filter(rule['id'], dry_run=True)
        self.assertEqual(len(self.reader.filters()), 2)
        self.reader.remove_filter(rule['id'])
        self.assertEqual(len(self.reader.filters()), 1)
        with self.assertRaises(ValueError):
            self.reader.remove_filter(rule['id'])

    def test_archive_round_trip_and_empty_target_only(self):
        php_id, redis_id = self.seed()
        self.reader.acknowledge(php_id, now=500)
        self.reader.watch(php_id, 'stable_release', now=500)
        self.reader.bookmark(redis_id, note='later', now=500)
        self.reader.feedback(php_id, 'more', now=500)
        self.reader.add_filter('No noisy', 'noisy', now=500)
        path = self.root / 'backup.json'
        preview = self.reader.export_archive(path, dry_run=True)
        self.assertTrue(preview['dry_run'])
        self.assertFalse(path.exists())
        result = self.reader.export_archive(path, now=500)
        self.assertEqual(result['counts']['feeds'], 1)
        self.assertEqual(result['counts']['events'], 2)
        with self.assertRaises(FileExistsError):
            self.reader.export_archive(path)
        with self.assertRaises(ValueError):
            self.reader.export_archive(self.root / 'backup.txt')
        other = service.Reader(self.root / 'other.db', context=self.context)
        self.assertTrue(other.import_archive(path, dry_run=True)['dry_run'])
        self.assertFalse((self.root / 'other.db').exists())
        restored = other.import_archive(path)
        self.assertEqual(restored['counts']['filters'], 1)
        self.assertEqual(len(other.feeds()), 1)
        self.assertEqual(len(other.articles(query='PHP')), 1)
        self.assertEqual(len(other.events()), 2)
        self.assertTrue(other.changes(php_id, now=500)['known'])
        self.assertEqual(len(other.watches()), 1)
        self.assertEqual(other.bookmarks()[0]['bookmark_note'], 'later')
        self.assertEqual(other.filters()[0]['name'], 'No noisy')
        with self.assertRaises(ValueError):
            other.import_archive(path)
        bad = self.root / 'bad.json'
        bad.write_text('{bad', encoding='utf-8')
        with self.assertRaises(ValueError):
            service.Reader(self.root / 'third.db').import_archive(bad)

    def test_v3_database_upgrades_filters_table(self):
        self.reader.add(URL)
        db = sqlite3.connect(self.reader.path)
        try:
            db.executescript('DROP TABLE filters; PRAGMA user_version=3;')
            db.commit()
        finally:
            db.close()
        reopened = service.Reader(self.reader.path, context=self.context)
        self.assertEqual(reopened.filters(), [])
        reopened.add_filter('No test', 'test')
        self.assertEqual(len(reopened.filters()), 1)
