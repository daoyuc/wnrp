"""阶段 2：事件归组、增量、条件追踪、环境关联与时间预算。"""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.plugins.rss import engine, service
from core.plugins.rss.context import match_event

URL = 'https://www.php.net/feed.atom'


def _article(uid, title, body='', published=100):
    return {'uid': uid, 'title': title, 'body': body, 'link': 'https://example.org/' + uid,
            'published': published}


def _parsed(title, articles):
    return {'title': title, 'articles': articles}


class EventTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.reader = service.Reader(self.root / 'rss.db', context={
            'php_versions': [{'name': 'php85', 'series': '8.5', 'installed': True},
                             {'name': 'php82', 'series': '8.2', 'installed': True}],
        })
        self.fetch = patch.object(service.fetcher, 'fetch', side_effect=lambda url, *a: {
            'status': 200, 'url': url, 'body': b'feed', 'etag': '', 'modified': '',
        }).start()
        self.addCleanup(patch.stopall)
        self.parse = patch.object(service.parser, 'parse', side_effect=self._parse).start()

    def _parse(self, body, url, content_type=''):
        return self.current_parse

    def add_feed(self, url=URL, title='', group=''):
        return self.reader.add(url, title=title, group_name=group)['id']

    def refresh(self, title, articles):
        self.current_parse = _parsed(title, articles)
        self.reader.refresh()

    def test_extract_release_and_topic_conservatively(self):
        php = engine.extract_event(
            {'title': 'PHP 8.6.0RC7 available for testing'},
            {'url': URL, 'title': 'PHP.net news & announcements'})
        self.assertEqual((php['software'], php['version'], php['stage']),
                         ('PHP', '8.6.0', 'rc'))
        self.assertEqual(php['event_key'], 'release:php:8.6')
        self.assertTrue(php['official'])
        stable = engine.extract_event(
            {'title': 'PHP 8.6.0 Released!'}, {'url': URL, 'title': 'PHP'})
        self.assertEqual(stable['event_key'], php['event_key'])
        self.assertEqual(stable['stage'], 'stable')
        laravel = engine.extract_event(
            {'title': 'v13.50.0'},
            {'url': 'https://github.com/laravel/framework/releases.atom',
             'title': 'Release notes from framework'})
        self.assertEqual((laravel['software'], laravel['version'], laravel['stage']),
                         ('laravel/framework', '13.50.0', 'stable'))
        self.assertTrue(laravel['official'])
        topic = engine.extract_event(
            {'title': 'Redis 新特性获得补充说明'}, {'url': 'https://example.org/feed'})
        same = engine.extract_event(
            {'title': 'Redis 新特性获得补充说明'}, {'url': 'https://other.org/feed'})
        self.assertEqual(topic['event_key'], same['event_key'])
        date_like = engine.extract_event({'title': '2026.01 roadmap'}, {})
        self.assertTrue(date_like['event_key'].startswith('topic:'))

    def test_group_delta_ack_today_and_stable_watch(self):
        self.add_feed()
        self.add_feed('https://github.com/php/php-src/releases.atom', title='PHP releases')
        self.refresh('PHP', [_article('rc', 'PHP 8.6.0RC7 available for testing', 'RC')])
        events = self.reader.events()
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual((event['article_count'], event['source_count'], event['stage']),
                         (2, 2, 'rc'))
        self.assertFalse(event['known'])
        self.assertTrue(event['changed'])
        today = self.reader.today(5, now=1000)
        self.assertEqual([e['id'] for e in today['events']], [event['id']])
        self.assertTrue(any(r['code'] == 'new' for r in today['events'][0]['reasons']))
        rule = self.reader.watch(event['id'], 'stable_release')
        self.assertEqual(rule['status'], 'active')
        self.reader.acknowledge(event['id'], now=1000)
        self.assertEqual(self.reader.today(5, now=1001)['events'], [])
        self.current_parse = _parsed('PHP', [
            _article('stable', 'PHP 8.6.0 Released!', 'final', 2000)])
        self.reader.refresh()
        event = self.reader.events()[0]
        self.assertTrue(event['changed'])
        self.assertTrue(event['watch_triggered'])
        self.assertEqual(event['delta']['new_articles'], 2)
        fields = {c['field'] for c in event['delta']['changes']}
        self.assertIn('stage', fields)
        self.assertEqual(self.reader.watches(event['id'])[0]['status'], 'triggered')
        changes = self.reader.changes(event['id'], now=2000)
        self.assertEqual(len(changes['evidence']), 4)
        self.assertGreaterEqual(len(changes['snapshots']), 2)
        self.assertTrue(any(r['code'] == 'watch' for r in changes['reasons']))
        self.assertEqual(len(self.reader.today(5, now=2001)['events']), 1)
        self.reader.acknowledge(event['id'], now=2001)
        self.assertEqual(self.reader.today(5, now=2002)['events'], [])
        self.assertEqual(self.reader.watches(event['id'])[0]['status'], 'done')

    def test_revision_watch_and_duplicate_topic_suppression(self):
        self.add_feed()
        self.refresh('News', [_article('one', 'PHP 8.5.0 Released!', 'first')])
        event = self.reader.events()[0]
        self.assertTrue(self.reader.related())
        self.assertTrue(any(r['code'] == 'environment' for r in event['reasons']))
        self.reader.watch(event['id'], 'new_revision')
        self.reader.acknowledge(event['id'], now=1000)
        self.current_parse = _parsed('News', [_article('one', 'PHP 8.5.0 Released!', 'corrected')])
        self.reader.refresh()
        event = self.reader.events()[0]
        self.assertEqual(event['revisions'], 1)
        self.assertTrue(event['changed'])
        self.assertTrue(event['watch_triggered'])
        self.assertIn('revisions', {c['field'] for c in event['delta']['changes']})
        self.assertTrue(self.reader.related())

        self.refresh('News', [_article('topic1', 'Redis 新特性获得补充说明', 'a')])
        topic = next(e for e in self.reader.events() if 'Redis' in e['title'])
        self.reader.acknowledge(topic['id'], now=3000)
        second = self.add_feed('https://other.example.org/feed', title='Other')
        self.current_parse = _parsed('Other', [_article('topic2', 'Redis 新特性获得补充说明', 'a')])
        self.reader.refresh(feed_id=second)
        topic = next(e for e in self.reader.events() if 'Redis' in e['title'])
        self.assertEqual(topic['article_count'], 2)
        self.assertFalse(topic['changed'])
        self.assertEqual(topic['delta']['new_articles'], 1)
        self.assertNotIn(topic['id'], [e['id'] for e in self.reader.today(10, now=3001)['events']])

    def test_other_conditions_and_dry_run_and_unwatch(self):
        self.add_feed()
        self.refresh('News', [_article('one', 'PHP 8.5.0RC1 available', 'x', 100)])
        event = self.reader.events()[0]
        dry = self.reader.watch(event['id'], 'version_gte', '8.5.1', dry_run=True)
        self.assertTrue(dry['dry_run'])
        self.assertEqual(dry['status'], 'active')
        rule = self.reader.watch(event['id'], 'version_gte', '8.5.0')
        self.assertEqual(rule['status'], 'triggered')
        source = self.reader.watch(event['id'], 'source_confirmed', 'php.net')
        self.assertEqual(source['status'], 'triggered')
        future = self.reader.watch(event['id'], 'remind_at', '2000', now=1000)
        self.assertEqual(future['status'], 'active')
        self.assertEqual(len(self.reader.check_watches(now=2000, dry_run=True)), 1)
        self.assertEqual(len(self.reader.check_watches(now=2000)), 1)
        self.assertEqual(self.reader.unwatch(rule['id'], dry_run=True)['dry_run'], True)
        self.assertTrue(self.reader.unwatch(rule['id'])['id'])
        with self.assertRaises(ValueError):
            self.reader.watch(event['id'], 'version_gte', 'bad')
        with self.assertRaises(ValueError):
            self.reader.watch(event['id'], 'unknown')
        with self.assertRaises(ValueError):
            self.reader.watch(event['id'], 'stable_release', 'x')

    def test_context_match_only_installed_same_series(self):
        ctx = {'php_versions': [{'name': 'php85', 'series': '8.5', 'installed': True},
                                {'name': 'php82', 'series': '8.2', 'installed': False}]}
        self.assertTrue(match_event({'software': 'PHP', 'version': '8.5.1'}, ctx))
        self.assertFalse(match_event({'software': 'PHP', 'version': '8.2.0'}, ctx))
        self.assertFalse(match_event({'software': 'Laravel', 'version': '8.5.0'}, ctx))


class MigrationTests(unittest.TestCase):
    def test_phase1_database_upgrades_and_builds_events(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'rss.db'
            db = sqlite3.connect(path)
            db.executescript('''
                CREATE TABLE feeds (id INTEGER PRIMARY KEY AUTOINCREMENT, url TEXT NOT NULL UNIQUE,
                  title TEXT NOT NULL DEFAULT '', source_title TEXT NOT NULL DEFAULT '',
                  group_name TEXT NOT NULL DEFAULT '', enabled INTEGER NOT NULL DEFAULT 1,
                  etag TEXT NOT NULL DEFAULT '', modified TEXT NOT NULL DEFAULT '',
                  last_checked INTEGER NOT NULL DEFAULT 0, last_error TEXT NOT NULL DEFAULT '',
                  revision INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE articles (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  feed_id INTEGER NOT NULL REFERENCES feeds(id) ON DELETE CASCADE,
                  uid TEXT NOT NULL, title TEXT NOT NULL, link TEXT NOT NULL, body TEXT NOT NULL,
                  published INTEGER NOT NULL, is_read INTEGER NOT NULL DEFAULT 0,
                  UNIQUE(feed_id, uid));
                INSERT INTO feeds(url,title) VALUES('https://www.php.net/feed.atom','PHP');
                INSERT INTO articles(feed_id,uid,title,link,body,published)
                  VALUES(1,'1','PHP 8.5.0 Released!','https://php.net','body',100);
                PRAGMA user_version=1;
            ''')
            db.close()
            reader = service.Reader(path, context={'php_versions': []})
            events = reader.events()
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]['version'], '8.5.0')
            self.assertEqual(reader.article(1)['title'], 'PHP 8.5.0 Released!')
