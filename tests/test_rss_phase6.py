"""阶段 6：专题管理、共享专题包合并导入与 schema v5 迁移。"""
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


class Phase6Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.context = {'php_versions': [{'name': 'php85', 'series': '8.5', 'installed': True}],
                        'projects': []}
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
            _article('redis', 'Redis 8.4.0 Released!', 'redis release notes', 100)]}
        self.reader.refresh()
        events = {e['title']: e for e in self.reader.events(now=500)}
        return events['PHP 8.5.0']['id'], events['Redis 8.4.0']['id']

    def test_topic_lifecycle(self):
        php_id, redis_id = self.seed()
        preview = self.reader.topic_create('Upgrade', description='PHP upgrade', dry_run=True)
        self.assertTrue(preview['dry_run'])
        self.assertEqual(self.reader.topics(), [])
        topic = self.reader.topic_create('Upgrade', description='PHP upgrade', now=500)
        self.assertEqual(topic['name'], 'Upgrade')
        with self.assertRaises(ValueError):
            self.reader.topic_create('Upgrade')
        self.assertTrue(self.reader.topic_add(topic['id'], php_id, note='check notes',
                                              dry_run=True)['dry_run'])
        self.assertEqual(self.reader.topic_events(topic['id']), [])
        self.reader.topic_add(topic['id'], php_id, note='check notes', now=500)
        self.reader.topic_add(topic['id'], redis_id, now=500)
        events = self.reader.topic_events(topic['id'], now=500)
        self.assertEqual({e['id'] for e in events}, {php_id, redis_id})
        note = next(e for e in events if e['id'] == php_id)
        self.assertEqual(note['topic_note'], 'check notes')
        self.assertEqual(self.reader.topics()[0]['event_count'], 2)
        self.reader.topic_remove(topic['id'], redis_id, dry_run=True)
        self.assertEqual(len(self.reader.topic_events(topic['id'])), 2)
        self.reader.topic_remove(topic['id'], redis_id)
        self.assertEqual(len(self.reader.topic_events(topic['id'])), 1)
        with self.assertRaises(ValueError):
            self.reader.topic_remove(topic['id'], redis_id)
        with self.assertRaises(ValueError):
            self.reader.topic_add(topic['id'], 9999)
        self.reader.topic_delete(topic['id'], dry_run=True)
        self.assertEqual(len(self.reader.topics()), 1)
        self.reader.topic_delete(topic['id'])
        self.assertEqual(self.reader.topics(), [])

    def test_topic_share_export_import_merges_without_duplicates(self):
        php_id, redis_id = self.seed()
        topic = self.reader.topic_create('Upgrade', description='PHP upgrade', now=500)
        self.reader.topic_add(topic['id'], php_id, note='read this', now=500)
        path = self.root / 'topic.json'
        preview = self.reader.topic_export(topic['id'], path, dry_run=True)
        self.assertTrue(preview['dry_run'])
        self.assertFalse(path.exists())
        result = self.reader.topic_export(topic['id'], path, now=500)
        self.assertEqual(result['counts']['events'], 1)
        with self.assertRaises(FileExistsError):
            self.reader.topic_export(topic['id'], path)
        with self.assertRaises(ValueError):
            self.reader.topic_export(topic['id'], self.root / 'topic.txt')
        other = service.Reader(self.root / 'other.db', context=self.context)
        self.assertTrue(other.topic_import(path, dry_run=True)['dry_run'])
        self.assertFalse((self.root / 'other.db').exists())
        imported = other.topic_import(path, now=600)
        self.assertEqual(imported['events'], 1)
        self.assertEqual(len(other.topics()), 1)
        self.assertEqual(len(other.feeds()), 1)
        self.assertEqual(len(other.articles(query='PHP')), 1)
        self.assertEqual(len(other.events()), 1)
        imported_events = other.topic_events(imported['topic_id'], now=600)
        self.assertEqual(imported_events[0]['id'], php_id)
        self.assertEqual(imported_events[0]['topic_note'], 'read this')
        with self.assertRaises(ValueError):
            other.topic_import(path)
        merged = other.topic_import(path, name='Shared copy', now=700)
        self.assertEqual(merged['name'], 'Shared copy')
        self.assertEqual(len(other.feeds()), 1)
        self.assertEqual(len(other.articles()), 1)
        self.assertEqual(len(other.events()), 1)
        self.assertEqual(len(other.topics()), 2)
        bad = self.root / 'bad-topic.json'
        bad.write_text('{bad', encoding='utf-8')
        with self.assertRaises(ValueError):
            service.Reader(self.root / 'third.db').topic_import(bad)

    def test_v4_database_upgrades_topics_table(self):
        self.reader.add(URL)
        db = sqlite3.connect(self.reader.path)
        try:
            db.executescript('DROP TABLE topic_events; DROP TABLE topics; PRAGMA user_version=4;')
            db.commit()
        finally:
            db.close()
        reopened = service.Reader(self.reader.path, context=self.context)
        self.assertEqual(reopened.topics(), [])
        topic = reopened.topic_create('New')
        self.assertEqual(reopened.topics()[0]['name'], 'New')
        self.assertEqual(topic['id'], 1)
