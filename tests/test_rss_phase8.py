"""阶段 8：网页订阅地址发现。"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.plugins.rss import discover, service


class DiscoverTests(unittest.TestCase):
    def test_parse_html_relative_links_and_dedupe(self):
        html = b'''<html><head>
          <link rel="alternate" type="application/rss+xml" title="Blog" href="/feed.xml">
          <link rel="stylesheet" href="/style.css">
          <link rel="alternate" type="application/atom+xml" href="atom.xml">
          <link rel="alternate" type="application/rss+xml" href="/feed.xml">
          <link rel="alternate" type="application/feed+json" href="javascript:bad">
          <link rel="alternate" type="text/html" href="/page">
        </head></html>'''
        rows = discover.discover(html, 'https://example.org/blog/')
        self.assertEqual([r['url'] for r in rows], [
            'https://example.org/feed.xml', 'https://example.org/blog/atom.xml'])
        self.assertEqual(rows[0]['title'], 'Blog')
        self.assertEqual(discover.discover(b'<html><head></head></html>', 'https://example.org/'), [])

    def test_existing_feed_and_invalid_input(self):
        xml = b'<feed xmlns="http://www.w3.org/2005/Atom"><title>T</title></feed>'
        rows = discover.discover(xml, 'https://example.org/feed.atom')
        self.assertEqual(rows[0]['url'], 'https://example.org/feed.atom')
        self.assertEqual(discover.discover(b'', 'https://example.org/'), [])
        self.assertEqual(discover.discover(b'<rss/>', 'file:///bad'), [])
        self.assertEqual(discover.discover(
            b'<link rel="alternate" type="application/rss+xml" href="file:///x">',
            'https://example.org/'), [])


class DiscoverServiceTests(unittest.TestCase):
    def test_service_discovers_without_creating_database(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'rss.db'
            reader = service.Reader(path, context={})
            response = {'status': 200, 'url': 'https://example.org/blog/',
                        'content_type': 'text/html',
                        'body': b'<link rel="alternate" type="application/rss+xml" href="/feed.xml">'}
            with patch.object(service.fetcher, 'fetch', return_value=response):
                rows = reader.discover('https://example.org/blog/')
            self.assertEqual(rows[0]['url'], 'https://example.org/feed.xml')
            self.assertFalse(path.exists())
            with patch.object(service.fetcher, 'fetch', return_value={'status': 304}):
                with self.assertRaises(ValueError):
                    reader.discover('https://example.org/blog/')
            with self.assertRaises(ValueError):
                reader.discover('file:///local')
