"""阶段 7：归档合并导入与多端状态同步。"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.plugins.rss import service

URL = 'https://www.php.net/feed.atom'


def _article(uid, title, body='', published=100):
    return {'uid': uid, 'title': title, 'body': body,
            'link': 'https://example.org/' + uid, 'published': published}


class Phase7Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.context = {'php_versions': [{'name': 'php85', 'series': '8.5', 'installed': True}],
                        'projects': []}
        self.parse = patch.object(service.parser, 'parse', side_effect=self._parse).start()
        patch.object(service.fetcher, 'fetch', side_effect=lambda url, *a: {
            'status': 200, 'url': url, 'body': b'feed', 'etag': '', 'modified': '',
        }).start()
        self.addCleanup(patch.stopall)
        self.current_parse = {'title': 'PHP', 'articles': []}

    def _parse(self, body, url, content_type=''):
        return self.current_parse

    def seed(self, reader, read=False):
        reader.add(URL)
        self.current_parse = {'title': 'PHP', 'articles': [
            _article('one', 'PHP 8.5.0 Released!', 'php release notes', 200)]}
        reader.refresh()
        event = reader.events(now=500)[0]
        article = reader.articles()[0]
        if read:
            reader.mark(article['id'], True)
        return event['id'], article['id']

    def test_merge_archive_syncs_state_without_duplicates(self):
        source = service.Reader(self.root / 'source.db', context=self.context)
        event_id, _ = self.seed(source, read=True)
        source.acknowledge(event_id, now=500)
        source.watch(event_id, 'stable_release', now=500)
        source.bookmark(event_id, note='remote note', now=500)
        source.feedback(event_id, 'more', now=500)
        source.add_filter('No noise', 'noise', now=500)
        topic = source.topic_create('Upgrade', now=500)
        source.topic_add(topic['id'], event_id, note='shared', now=500)
        path = self.root / 'sync.json'
        source.export_archive(path, now=500)

        target = service.Reader(self.root / 'target.db', context=self.context)
        target_event, _ = self.seed(target, read=False)
        target.bookmark(target_event, note='local old', now=100)
        preview = target.import_archive(path, merge=True, dry_run=True)
        self.assertTrue(preview['merge'])
        self.assertEqual(target.articles()[0]['is_read'], 0)
        result = target.import_archive(path, merge=True, now=600)
        self.assertTrue(result['merge'])
        self.assertEqual(len(target.feeds()), 1)
        self.assertEqual(len(target.articles()), 1)
        self.assertEqual(len(target.events()), 1)
        self.assertEqual(target.articles()[0]['is_read'], 1)
        self.assertEqual(target.bookmarks()[0]['bookmark_note'], 'remote note')
        self.assertTrue(target.changes(target_event, now=600)['known'])
        self.assertEqual(len(target.watches()), 1)
        self.assertEqual(target.filters()[0]['name'], 'No noise')
        self.assertEqual(target.topics()[0]['name'], 'Upgrade')
        self.assertEqual(target.topic_events(target.topics()[0]['id'])[0]['topic_note'], 'shared')
        self.assertTrue(any(r['code'] == 'feedback_more' for r in target.events(now=600)[0]['reasons']))
        self.assertEqual(len(target.articles(query='PHP')), 1)

        target.bookmark(target_event, note='local newer', now=900)
        target.acknowledge(target_event, now=900)
        target.import_archive(path, merge=True, now=1000)
        self.assertEqual(target.bookmarks()[0]['bookmark_note'], 'local newer')
        self.assertEqual(target.changes(target_event, now=1000)['known_state']['article_ids'],
                         [target.articles()[0]['id']])
        with self.assertRaises(ValueError):
            target.import_archive(path, merge=False)
