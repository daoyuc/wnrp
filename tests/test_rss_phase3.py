"""阶段 3：FTS5 搜索、项目依赖关联、反馈排序、收藏、修订历史与回顾。"""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.plugins.rss import service
from core.plugins.rss.context import local_context, match_event
from tests.fakes import FakeConfig

URL = 'https://www.php.net/feed.atom'


def _article(uid, title, body='', published=100):
    return {'uid': uid, 'title': title, 'body': body, 'link': 'https://example.org/' + uid,
            'published': published}


class Phase3Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.context = {
            'php_versions': [{'name': 'php85', 'series': '8.5', 'installed': True}],
            'projects': [{'path': str(self.root / 'app'),
                          'packages': ['laravel/framework', 'phpunit/phpunit']}],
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

    def refresh(self, title, articles):
        self.current_parse = {'title': title, 'articles': articles}
        self.reader.refresh()

    def test_fts_search_and_revision_history(self):
        self.reader.add(URL)
        self.refresh('PHP', [_article('one', 'PHP 8.5.0 Released!', 'first searchable text', 100)])
        article = self.reader.articles()[0]
        self.assertEqual(len(self.reader.articles(query='PHP')), 1)
        self.assertEqual(len(self.reader.articles(query='searchable')), 1)
        self.assertEqual(self.reader.articles(query='absent'), [])
        db = sqlite3.connect(self.reader.path)
        try:
            self.assertIsNotNone(db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='article_fts'").fetchone())
        finally:
            db.close()
        self.refresh('PHP', [_article('one', 'PHP 8.5.0 Released!', 'corrected new text', 100)])
        self.assertEqual(self.reader.articles(query='searchable'), [])
        self.assertEqual(len(self.reader.articles(query='corrected')), 1)
        history = self.reader.revisions(article['id'])
        self.assertEqual(len(history['versions']), 2)
        self.assertEqual(history['versions'][0]['body'], 'first searchable text')
        self.assertEqual(history['versions'][1]['body'], 'corrected new text')
        with self.assertRaises(ValueError):
            self.reader.revisions(999)

    def test_feedback_ranking_bookmark_and_review(self):
        self.reader.add(URL)
        self.refresh('PHP', [
            _article('php', 'PHP 8.5.0 Released!', 'local php', 100),
            _article('other', 'Redis 8.4.0 Released!', 'other', 200),
        ])
        events = {e['title']: e for e in self.reader.events(now=500)}
        php = events['PHP 8.5.0']
        redis = events['Redis 8.4.0']
        before = php['score']
        self.reader.feedback(php['id'], 'less', dry_run=True)
        self.assertEqual(self.reader.events(now=500)[0]['score'], before)
        self.assertTrue(self.reader.feedback(php['id'], 'less', now=500)['dry_run'] is False)
        after = next(e for e in self.reader.events(now=500) if e['id'] == php['id'])
        self.assertLess(after['score'], before)
        self.assertTrue(any(r['code'] == 'feedback_less' for r in after['reasons']))
        self.reader.feedback(php['id'], 'more', now=500)
        after = next(e for e in self.reader.events(now=500) if e['id'] == php['id'])
        self.assertTrue(any(r['code'] == 'feedback_more' for r in after['reasons']))
        with self.assertRaises(ValueError):
            self.reader.feedback(php['id'], 'bad')

        self.reader.bookmark(php['id'], note='upgrade later', dry_run=True, now=500)
        self.assertEqual(self.reader.bookmarks(), [])
        self.reader.bookmark(php['id'], note='upgrade later', now=500)
        self.reader.bookmark(redis['id'], now=500)
        marks = self.reader.bookmarks(now=500)
        self.assertEqual(len(marks), 2)
        self.assertEqual(next(m for m in marks if m['id'] == php['id'])['bookmark_note'],
                         'upgrade later')
        self.reader.unbookmark(redis['id'], dry_run=True)
        self.assertEqual(len(self.reader.bookmarks()), 2)
        self.reader.unbookmark(redis['id'])
        self.assertEqual(len(self.reader.bookmarks()), 1)
        with self.assertRaises(ValueError):
            self.reader.unbookmark(redis['id'])

        review = self.reader.review(days=7, now=1000)
        self.assertEqual((review['total_events'], review['changed_events'],
                          review['feedback_more'], review['bookmarks']), (2, 2, 1, 1))
        with self.assertRaises(ValueError):
            self.reader.review(days=0)

    def test_project_context_and_related(self):
        project = self.root / 'app'
        project.mkdir()
        (project / 'composer.json').write_text(json.dumps({
            'require': {'php': '^8.2', 'laravel/framework': '^12.0'},
            'require-dev': {'phpunit/phpunit': '^12.0'},
        }), encoding='utf-8')
        bad = self.root / 'bad'
        bad.mkdir()
        (bad / 'composer.json').write_text('{bad', encoding='utf-8')
        config = FakeConfig(settings={'plugin_settings': {'rss': {'projects': [
            str(project), str(bad), str(self.root / 'missing')]}}})
        ctx = local_context(config)
        self.assertEqual(ctx['projects'][0]['packages'], ['laravel/framework', 'phpunit/phpunit'])
        self.assertEqual(len(ctx['projects']), 1)
        reasons = match_event({'software': 'laravel/framework', 'version': '12.1.0'}, ctx)
        self.assertTrue(any(r['code'] == 'project_dependency' and
                            r['package'] == 'laravel/framework' for r in reasons))
        self.assertEqual(match_event({'software': 'Redis', 'version': '8.4.0'}, ctx), [])
        self.reader.context = ctx
        self.reader.add('https://github.com/laravel/framework/releases.atom')
        self.refresh('Laravel Framework', [_article('l1', 'v12.1.0', 'release', 100)])
        related = self.reader.related(now=500)
        self.assertEqual(len(related), 1)
        self.assertTrue(any(r['code'] == 'project_dependency' for r in related[0]['env_reasons']))

    def test_v2_database_upgrades_to_feedback_and_fts(self):
        self.reader.add(URL)
        self.refresh('PHP', [_article('one', 'PHP 8.5.0 Released!', 'body', 100)])
        db = sqlite3.connect(self.reader.path)
        try:
            db.executescript('''
                DROP TABLE feedback; DROP TABLE bookmarks;
                PRAGMA user_version=2;
            ''')
            db.commit()
        finally:
            db.close()
        reopened = service.Reader(self.reader.path, context=self.context)
        event = reopened.events()[0]
        reopened.bookmark(event['id'], note='x')
        self.assertEqual(len(reopened.bookmarks()), 1)
        self.assertEqual(len(reopened.articles(query='PHP')), 1)
