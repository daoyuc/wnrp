"""讯脉服务：使用临时私有库和离线响应，不访问订阅网站。"""
import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.plugins.rss import service

URL = 'https://example.org/feed'


def _response(url, etag='', modified=''):
    return dict(status=200, body=b'feed', url=url, etag='"v1"', modified='yesterday')


def _parsed(body, url, content_type):
    return dict(title='Tech', articles=[
        dict(uid='two', link=url, title='PHP', body='新功能 100%', published=200),
        dict(uid='one', link=url, title='旧版', body='Laravel', published=100),
    ])


class IntegrationTest(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec('feedparser'), 'feedparser unavailable')
    def test_atom_to_offline_reader(self):
        xml = '''<feed xmlns="http://www.w3.org/2005/Atom"><title>发布记录</title>
            <entry><id>urn:release:1</id><title>v1.0</title><link href="/release"/>
            <content type="html">&lt;p&gt;新增搜索&lt;/p&gt;</content></entry></feed>'''
        response = {**_response(URL), 'body': xml.encode(), 'content_type': 'application/atom+xml'}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'rss.db'
            reader = service.Reader(path)
            reader.add(URL)
            with patch.object(service.fetcher, 'fetch', return_value=response):
                self.assertEqual(1, reader.refresh()['added'])
                self.assertEqual(0, reader.refresh()['added'])
            offline = service.Reader(path)
            row, = offline.articles(query='搜索')
            self.assertEqual(row['feed_title'], '发布记录')
            self.assertEqual(row['link'], 'https://example.org/release')
            self.assertEqual(offline.article(row['id'])['body'], '新增搜索')


class ReaderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / 'cache' / 'rss.db'
        self.reader = service.Reader(self.db)
        for module, name, effect in [(service.fetcher, 'fetch', _response),
                                     (service.parser, 'parse', _parsed)]:
            p = patch.object(module, name, side_effect=effect)
            setattr(self, name, p.start())
            self.addCleanup(p.stop)

    def opml(self, entries):
        path = self.root / 'in.opml'
        path.write_text('<opml><body>' + entries + '</body></opml>', encoding='utf-8')
        return path

    def test_read_and_preview_do_not_create_any_file_or_fetch(self):
        reader = self.reader
        self.assertEqual([], reader.feeds())
        self.assertEqual([], reader.articles())
        reader.add(URL, dry_run=True)
        path = self.opml(f'<outline xmlUrl="{URL}"/>')
        self.assertEqual(1, reader.import_opml(path, True)['added'])
        out = self.root / 'out.opml'
        reader.export_opml(out, True)
        reader.refresh(dry_run=True)
        self.assertFalse(self.db.parent.exists())
        self.assertFalse(out.exists())
        self.fetch.assert_not_called()

    def test_opml_groups_duplicates_errors_and_no_overwrite(self):
        path = self.opml(f'''<outline text="技术"><outline text="A &amp; B">
            <outline text="示例" xmlUrl="{URL}"/><outline xmlUrl="{URL}"/>
            <outline xmlUrl="file:///bad"/></outline></outline>''')
        r = self.reader
        self.assertEqual(2, r.import_opml(path)['skipped'])
        self.assertEqual(0, r.import_opml(path)['added'])
        self.assertEqual('技术 / A & B', r.feeds()[0]['group_name'])
        out = self.root / 'out.opml'
        self.assertEqual(1, r.export_opml(out)['count'])
        other = service.Reader(self.root / 'other.db')
        other.import_opml(out)
        self.assertEqual(r.feeds(), other.feeds())
        with self.assertRaises(FileExistsError):
            r.export_opml(out)
        with self.assertRaises(ValueError):
            r.export_opml(self.root / 'bad.txt')
        for data in ('<!DOCTYPE opml><opml><body/></opml>', '<rss/>', '<opml><body>'):
            path.write_text(data, encoding='utf-8')
            with self.assertRaises(ValueError):
                r.import_opml(path)
        self.fetch.assert_not_called()

    def test_cache_edit_search_mark_delete(self):
        r = self.reader
        key = r.add(URL)['id']
        with self.assertRaises(ValueError):
            r.add(URL + '#fragment')
        self.assertEqual(1, r.refresh(dry_run=True)['total'])
        self.fetch.assert_not_called()
        self.assertEqual(2, r.refresh()['added'])
        self.assertEqual(0, r.refresh(due_minutes=30)['total'])
        self.assertEqual('Tech', r.feeds()[0]['title'])
        self.assertEqual('旧版', r.articles(feed_id=key, limit=1, offset=1)[0]['title'])
        article = r.articles(query='php')[0]
        self.assertEqual([article], r.articles(query='%'))
        self.assertEqual([article], r.articles(query='新功能'))
        aid = article['id']
        r.mark(aid, dry_run=True)
        self.assertEqual(2, r.feeds()[0]['unread'])
        r.mark(aid)
        self.assertEqual(1, len(r.articles(unread=True)))
        updated = _parsed(None, URL, '')
        updated['articles'][0]['body'] = '修订版'
        self.parse.side_effect = [updated]
        self.assertEqual(0, r.refresh(key)['added'])
        self.fetch.assert_called_with(URL, '"v1"', 'yesterday')
        reopened = service.Reader(self.db)
        self.assertEqual(1, reopened.article(aid)['is_read'])
        self.assertEqual('修订版', reopened.article(aid)['body'])
        self.fetch.side_effect = [TimeoutError('timeout'), {'status': 304}]
        self.assertEqual(1, r.refresh()['failed'])
        self.assertEqual('timeout', r.feeds()[0]['last_error'])
        self.assertEqual(0, r.refresh()['failed'])
        self.assertEqual('', r.feeds()[0]['last_error'])
        self.assertEqual(2, len(r.articles()))
        r.update(key, title='Custom', enabled=False, dry_run=True)
        self.assertEqual('Tech', r.feeds()[0]['title'])
        r.update(key, enabled=False)
        self.assertEqual(0, r.refresh()['total'])
        r.update(key, url=URL + '2', title='Custom', enabled=True)
        self.fetch.side_effect = [{'status': 304}]
        r.refresh()
        self.fetch.assert_called_with(URL + '2', '', '')
        self.assertEqual('Custom', r.feeds()[0]['title'])
        self.assertEqual(2, r.remove(key, dry_run=True)['articles'])
        self.assertEqual(2, r.remove(key)['articles'])
        self.assertEqual([], r.articles())
        with self.assertRaises(ValueError):
            r.article(aid)

    def test_new_validators_on_not_modified_do_not_touch_articles(self):
        self.reader.add(URL)
        self.reader.refresh()
        self.fetch.side_effect = [{'status': 304, 'etag': 'updated'}, {'status': 304}]
        self.reader.refresh()
        self.reader.refresh()
        self.fetch.assert_called_with(URL, 'updated', 'yesterday')
        self.parse.assert_called_once()
        self.assertEqual(2, self.reader.feeds()[0]['unread'])

    def test_discard_inflight_after_edit(self):
        key = self.reader.add(URL)['id']

        def change(*args):
            self.reader.update(key, url=URL + '2')
            return _response(URL)

        self.fetch.side_effect = change
        self.assertEqual(0, self.reader.refresh()['added'])
        self.assertEqual([], self.reader.articles())
        self.assertEqual(0, self.reader.feeds()[0]['last_checked'])

    def test_hundred_feeds_isolate_one_failure_and_dedupe(self):
        path = self.opml(''.join(f'<outline xmlUrl="{URL}/{i}"/>' for i in range(100)))
        self.assertEqual(100, self.reader.import_opml(path)['added'])

        def mixed(url, *args):
            if url.endswith('/5'):
                raise ValueError('bad feed')
            return _response(url)

        self.fetch.side_effect = mixed
        report = self.reader.refresh()
        self.assertEqual((100, 198, 1), (report['total'], report['added'], report['failed']))
        self.assertEqual(0, self.reader.refresh()['added'])
        self.assertEqual(198, len(self.reader.articles(limit=500)))
        self.assertEqual(1, sum(bool(r['last_error']) for r in self.reader.feeds()))
