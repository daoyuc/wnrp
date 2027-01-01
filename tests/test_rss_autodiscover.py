"""添加网站域名时的自动订阅发现与地址解析。"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.plugins.rss import service

SITE = 'https://frostming.com/'
FEED = 'https://frostming.com/feed.xml'
HTML = b'''<!DOCTYPE html><html><head>
<link rel="alternate" type="application/rss+xml" title="frostming" href="/feed.xml">
</head><body>Home</body></html>'''
RSS = b'''<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>frostming</title>
<item><title>First post</title><link>https://frostming.com/p/1</link>
<guid>post-1</guid><pubDate>Thu, 01 Jan 2026 00:00:00 GMT</pubDate>
<description>Hello world</description></item>
</channel></rss>'''


class AutoDiscoverTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'rss.db'
        self.reader = service.Reader(self.path, context={'php_versions': [], 'projects': []})
        self.responses = {
            SITE: {'status': 200, 'url': SITE, 'body': HTML,
                   'content_type': 'text/html; charset=utf-8', 'etag': 'html-1', 'modified': ''},
            FEED: {'status': 200, 'url': FEED, 'body': RSS,
                   'content_type': 'application/rss+xml', 'etag': 'rss-1', 'modified': ''},
        }
        patcher = patch.object(service.fetcher, 'fetch', side_effect=self._fetch)
        self.fetch = patcher.start()
        self.addCleanup(patcher.stop)

    def _fetch(self, url, etag='', modified=''):
        row = self.responses.get(url)
        if row is None:
            raise AssertionError(f'Unexpected fetch: {url}')
        if etag and etag == row.get('etag'):
            return {'status': 304, 'url': url, 'body': b'',
                    'content_type': row['content_type'], 'etag': etag, 'modified': modified}
        return row

    def test_site_domain_is_resolved_to_feed_and_reused(self):
        feed_id = self.reader.add(SITE)['id']
        report = self.reader.refresh(feed_id)
        self.assertEqual((report['added'], report['failed']), (1, 0))
        feeds = self.reader.feeds()
        self.assertEqual(feeds[0]['url'], FEED)
        self.assertEqual(feeds[0]['title'], 'frostming')
        self.assertEqual(len(self.reader.articles()), 1)
        # 第二次刷新直接使用已发现的 feed 地址，不再访问首页。
        self.fetch.reset_mock()
        self.assertEqual(self.reader.refresh(feed_id)['failed'], 0)
        self.fetch.assert_called_once_with(FEED, 'rss-1', '')

    def test_html_without_feed_link_reports_clear_error(self):
        html = b'<!DOCTYPE html><html><head><title>Site</title></head><body>x</body></html>'
        self.responses[SITE] = {'status': 200, 'url': SITE, 'body': html,
                                'content_type': 'text/html', 'etag': '', 'modified': ''}
        self.reader.add(SITE)
        report = self.reader.refresh()
        self.assertEqual(report['failed'], 1)
        self.assertIn('网页中未找到可用的 RSS / Atom 订阅地址', report['errors'][0])
        self.assertEqual(self.reader.feeds()[0]['last_error'], report['errors'][0].split(': ', 1)[1])

    def test_candidate_already_subscribed_does_not_overwrite_url(self):
        self.reader.add(FEED)
        self.reader.add(SITE)
        self.assertEqual(self.reader.refresh()['failed'], 0)
        feeds = {row['url'] for row in self.reader.feeds()}
        self.assertEqual(feeds, {SITE, FEED})
