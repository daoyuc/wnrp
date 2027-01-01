"""阶段 4：本地简报、证据问答、自然语言追踪与可选 AI 适配器。"""
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.plugins.rss import ai, assist, service

URL = 'https://www.php.net/feed.atom'


def _article(uid, title, body='', published=100):
    return {'uid': uid, 'title': title, 'body': body,
            'link': 'https://example.org/' + uid, 'published': published}


class _Response:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, size=-1):
        return self.payload


class Phase4Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.reader = service.Reader(self.root / 'rss.db', context={'php_versions': []})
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
        self.reader.add('https://example.org/feed')
        self.current_parse = {'title': 'PHP', 'articles': [
            _article('stable', 'PHP 8.5.0 Released!',
                     'This release adds parallel search and fixes twelve bugs.', 200)]}
        self.reader.refresh(feed_id=1)
        self.current_parse = {'title': 'Other', 'articles': [
            _article('rc', 'PHP 8.5.0 RC1 available', 'release candidate for testing', 100)]}
        self.reader.refresh(feed_id=2)
        return self.reader.events(now=500)[0]['id']

    def test_local_brief_question_and_changes(self):
        event_id = self.seed()
        brief = self.reader.brief(event_id, question='parallel search', now=500)
        self.assertEqual(brief['mode'], 'local')
        self.assertIn('PHP 8.5.0', brief['summary'])
        self.assertTrue(brief['key_points'])
        self.assertTrue(brief['sources'])
        self.assertIn('parallel search', brief['answer'])
        self.assertTrue(any('阶段' in item for item in brief['differences']))
        missing = self.reader.brief(event_id, question='nonexistent-token', now=500)
        self.assertIn('没有找到', missing['answer'])
        detail = self.reader.changes(event_id, now=500)
        self.assertIn('summary', detail['brief'])

    def test_natural_language_watch_conditions(self):
        now = 1000000
        self.assertEqual(assist.parse_watch_text('等正式版再告诉我', now),
                         ('stable_release', ''))
        self.assertEqual(assist.parse_watch_text('版本达到 8.5.1 再提醒', now),
                         ('version_gte', '8.5.1'))
        self.assertEqual(assist.parse_watch_text('php.net 确认后提醒', now),
                         ('source_confirmed', 'php.net'))
        self.assertEqual(assist.parse_watch_text('原文有修订时提醒', now),
                         ('new_revision', ''))
        self.assertEqual(assist.parse_watch_text('有实质变化时提醒', now),
                         ('material_change', ''))
        self.assertEqual(assist.parse_watch_text('一周后再看', now),
                         ('remind_at', str(now + 7 * 86400)))
        self.assertEqual(assist.parse_watch_text('3天后提醒', now),
                         ('remind_at', str(now + 3 * 86400)))
        self.assertEqual(assist.parse_watch_text('明天提醒', now),
                         ('remind_at', str(now + 86400)))
        self.assertEqual(assist.parse_watch_text('2027-02-01 提醒', now),
                         ('remind_at', str(int(__import__('datetime').datetime(
                             2027, 2, 1).timestamp()))))
        for text in ('', '随便说点什么'):
            with self.assertRaises(ValueError):
                assist.parse_watch_text(text, now)
        event_id = self.seed()
        rule = self.reader.watch_natural(event_id, '版本达到 9.0.0 再提醒',
                                         dry_run=True, now=now)
        self.assertTrue(rule['dry_run'])
        self.assertEqual(rule['condition'], 'version_gte')
        self.assertEqual(rule['status'], 'active')
        self.assertEqual(self.reader.watches(), [])
        real = self.reader.watch_natural(event_id, '一周后再看', now=now)
        self.assertEqual((real['condition'], real['value']),
                         ('remind_at', str(now + 7 * 86400)))

    def test_ai_disabled_and_mocked_local_provider(self):
        event_id = self.seed()
        with self.assertRaises(ValueError):
            self.reader.brief(event_id, use_ai=True)
        with self.assertRaises(ValueError):
            ai.complete('prompt', {'enabled': False})
        settings = {'enabled': True, 'endpoint': 'http://127.0.0.1:11434/v1/chat/completions',
                    'model': 'local-model', 'timeout': 10}
        self.reader.ai_config = settings
        payload = json.dumps({'choices': [{'message': {'content': 'mocked answer'}}]}).encode()
        with patch.object(ai.urllib.request, 'urlopen', return_value=_Response(payload)) as call, \
                patch.dict(os.environ, {'PHPVM_RSS_AI_KEY': 'secret'}):
            result = self.reader.brief(event_id, question='parallel search', use_ai=True, now=500)
        self.assertEqual(result['mode'], 'local+ai')
        self.assertEqual(result['ai'], 'mocked answer')
        request = call.call_args.args[0]
        self.assertEqual(request.full_url, settings['endpoint'])
        self.assertEqual(request.get_header('Authorization'), 'Bearer secret')
        body = json.loads(request.data.decode('utf-8'))
        self.assertEqual(body['model'], 'local-model')
        self.assertIn('parallel search', body['messages'][1]['content'])
        with patch.object(ai.urllib.request, 'urlopen', return_value=_Response(b'not json')):
            with self.assertRaises(ValueError):
                self.reader.brief(event_id, use_ai=True)
        with patch.object(ai.urllib.request, 'urlopen', side_effect=OSError('secret')):
            with self.assertRaises(ValueError) as caught:
                ai.complete('prompt', settings)
            self.assertNotIn('secret', str(caught.exception))
