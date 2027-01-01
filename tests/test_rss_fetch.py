"""离线验证讯脉：模拟 DNS、套接字与 TLS；HTTP 报文和源正文走真实解析器。"""
import importlib.util
import io
import socket
import ssl
import sys
import unittest
from unittest import mock

from core.plugins.rss import fetcher, parser

URL = "https://feeds.example.org/news/feed.xml"
DATE = "Wed, 01 Jan 2025 00:00:00 GMT"


def _dns(*ips):
    return [(socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_STREAM,
             socket.IPPROTO_TCP, "", (ip, 443)) for ip in ips]


class FetchTest(unittest.TestCase):
    def setUp(self):
        self.dns = self._mock("socket.getaddrinfo")
        self.dns.return_value = _dns("8.8.8.8")
        self.socket = self._mock("socket.socket")
        self.tls = self._mock("ssl.create_default_context").return_value
        self.tls.wrap_socket.side_effect = lambda sock, **kwargs: sock

    def _mock(self, target):
        patch = mock.patch(target)
        self.addCleanup(patch.stop)
        return patch.start()

    def _reply(self, *responses):
        socks = []
        for response in responses:
            sock = mock.Mock()
            sock.makefile.return_value = io.BytesIO(b"HTTP/1.1 " + response)
            socks.append(sock)
        self.socket.side_effect = socks
        return socks

    def test_normalize_offline(self):
        self.assertEqual(fetcher.normalize_url(" HTTPS://Feeds.Example.Org.:443/news/feed.xml#test "), URL)
        self.assertEqual(fetcher.normalize_url("http://例子.com:80/源?q=1&n=%2B"),
                         "http://xn--fsqu00a.com/%E6%BA%90?q=1&n=%2B")
        self.assertEqual(fetcher.normalize_url("https://[2606:4700:4700::1111]:8443"),
                         "https://[2606:4700:4700::1111]:8443/")
        self.dns.assert_not_called()

    def test_reject_invalid_or_nonpublic_literals_before_dns(self):
        for address in ("file:///test", "ftp://example.org", "//example.org", "https://",
                        "https://name:secret@example.org", "https://@example.org", "http://localhost",
                        "http://foo.local", "http://127.0.0.1", "http://127.1", "http://0x7f000001",
                        "http://169.254.1.1", "http://100.64.0.1", "http://10.1.1.1", "http://[::1]",
                        "http://[::ffff:127.0.0.1]", "http://[fe80::1%25lo]", "http://[ff02::1]",
                        "http://224.0.0.1", "http://[v1.example.com]", "http://example.org:0",
                        "http://example.org:65536",
                        "http://example.org:abc", "http://bad..com", "http://example.org/\r\nx"):
            with self.subTest(address=address), self.assertRaises(ValueError) as caught:
                fetcher.fetch(address)
            self.assertNotIn("secret", str(caught.exception))
        self.dns.assert_not_called()
        self.socket.assert_not_called()

    def test_mixed_dns_results_blocked(self):
        self.dns.return_value = _dns("8.8.8.8", "fd00::1")
        with self.assertRaises(ValueError):
            fetcher.fetch(URL)
        self.socket.assert_not_called()

    def test_pinned_connection_tls_and_response(self):
        sock, = self._reply(b'200 OK\r\nContent-Type: application/xml\r\nETag: "a"\r\n'
                            b'Content-Length: 4\r\n\r\nbody')
        result = fetcher.fetch(URL + "?n=1", '"old"', DATE)
        self.assertEqual(result, {"status": 200, "body": b"body", "url": URL + "?n=1",
                                  "etag": '"a"', "modified": "", "content_type": "application/xml"})
        self.dns.assert_called_once()
        sock.connect.assert_called_once_with(("8.8.8.8", 443))
        sock.settimeout.assert_called_once_with(fetcher.TIMEOUT)
        self.tls.wrap_socket.assert_called_once_with(sock, server_hostname="feeds.example.org")
        request = sock.sendall.call_args.args[0]
        self.assertIn(b"GET /news/feed.xml?n=1 HTTP/1.1\r\nHost: feeds.example.org\r\n", request)
        self.assertIn(b'If-None-Match: "old"', request)
        self.assertIn(b"If-Modified-Since: " + DATE.encode(), request)
        sock.close.assert_called()

    def test_ipv6_only_dns_result_falls_back_to_ipv4(self):
        self.dns.side_effect = [_dns("2606:4700::1111"), _dns("8.8.8.8")]
        sock, = self._reply(b"200 OK\r\nContent-Type: application/rss+xml\r\n\r\nxml")
        result = fetcher.fetch("https://feeds.example.org/news/feed.xml")
        self.assertEqual(result['body'], b'xml')
        sock.connect.assert_called_once_with(("8.8.8.8", 443))
        self.assertEqual(self.dns.call_count, 2)

    def test_dual_stack_prefers_ipv4_and_falls_back_on_connect_error(self):
        self.dns.return_value = _dns("2606:4700:4700::1111", "8.8.8.8")
        sock, = self._reply(b"200 OK\r\n\r\nxml")
        self.socket.side_effect = [OSError(), sock]
        response = fetcher.fetch("http://feeds.example.org:8080/news")
        self.assertEqual(response["body"], b"xml")
        self.tls.wrap_socket.assert_not_called()
        sock.connect.assert_called_once_with(("2606:4700:4700::1111", 8080))
        self.assertIn(b"Host: feeds.example.org:8080", sock.sendall.call_args.args[0])

    def test_304_relative_redirect_and_cache(self):
        first, second = self._reply(b"302 Found\r\nLocation: next\r\nSet-Cookie: k=v\r\n\r\n",
                                    b"304 Not Modified\r\n\r\n")
        result = fetcher.fetch(URL, '"old"', DATE)
        self.assertEqual(result["status"], 304)
        self.assertEqual(result["url"], "https://feeds.example.org/news/next")
        self.assertEqual((result["body"], result["etag"], result["modified"]), (b"", '"old"', DATE))
        self.assertEqual(self.dns.call_count, 2)
        first.close.assert_called()
        request = second.sendall.call_args.args[0]
        self.assertIn(b"If-None-Match:", request)
        self.assertNotIn(b"Cookie:", request)

    def test_cross_origin_redirect_strips_validators(self):
        _, second = self._reply(b"301 Moved\r\nLocation: https://cdn.example.org/f\r\n\r\n",
                                b"200 OK\r\n\r\nxml")
        fetcher.fetch(URL, '"old"', DATE)
        self.assertNotIn(b"If-", second.sendall.call_args.args[0])

    def test_revalidate_dns_and_reject_downgrade(self):
        for target in (b"/other", b"http://example.org", b"https://192.168.1.1"):
            self.dns.side_effect = [_dns("8.8.8.8"), _dns("127.0.0.1")]
            self._reply(b"307 Redirect\r\nLocation: " + target + b"\r\n\r\n")
            with self.subTest(target=target), self.assertRaises(ValueError):
                fetcher.fetch(URL)

    def test_redirect_limit(self):
        self._reply(*([b"308 Redirect\r\nLocation: /loop\r\n\r\n"] * (fetcher.MAX_REDIRECTS + 1)))
        with self.assertRaises(ValueError):
            fetcher.fetch(URL)

    @mock.patch.object(fetcher, "MAX_BODY", 4)
    def test_response_limits_and_safe_errors(self):
        for response in (b"200 OK\r\n\r\nlarge", b"200 OK\r\nContent-Length: 10\r\n\r\n",
                         b"200 OK\r\nContent-Length: 4\r\n\r\nx", b"200 OK\r\nContent-Encoding: gzip\r\n\r\nx",
                         b"503 secret\r\n\r\n", b"secret\r\n"):
            self._reply(response)
            with self.subTest(response=response), self.assertRaises(ValueError) as caught:
                fetcher.fetch(URL + "?token=secret")
            self.assertNotIn("secret", str(caught.exception))

    def test_tls_failure_no_insecure_retry(self):
        self.tls.wrap_socket.side_effect = ssl.SSLCertVerificationError("secret")
        sock, = self._reply(b"200 OK\r\n\r\n")
        with self.assertRaisesRegex(ValueError, "TLS") as caught:
            fetcher.fetch(URL)
        self.assertNotIn("secret", str(caught.exception))
        sock.sendall.assert_not_called()
        sock.close.assert_called()

    def test_header_injection_and_timeout(self):
        with self.assertRaises(ValueError):
            fetcher.fetch(URL, '"x"\r\nCookie: secret')
        self.dns.assert_not_called()
        self.socket.return_value.makefile.side_effect = TimeoutError("secret")
        with self.assertRaises(ValueError) as caught:
            fetcher.fetch(URL)
        self.assertNotIn("secret", str(caught.exception))


class OptionalDependencyTest(unittest.TestCase):
    def test_missing_feedparser_only_breaks_parse(self):
        with mock.patch.dict(sys.modules, {"feedparser": None}):
            self.assertEqual(fetcher.normalize_url(URL), URL)
            with self.assertRaisesRegex(RuntimeError, "pip install"):
                parser.parse(b"<rss/>", URL)


@unittest.skipUnless(importlib.util.find_spec("feedparser"), "未安装可选依赖 feedparser")
class ParseTest(unittest.TestCase):
    def test_rss_html_dates_encoding_and_stable_guid(self):
        xml = f'''<rss version="2.0"><channel><title>中文 &amp; 新闻</title>
          <item><title>报道</title><guid isPermaLink="false">id-1</guid><link>../post</link>
          <pubDate>{DATE}</pubDate><description><![CDATA[<p>一 &amp; 二</p>
          <script>hidden()</script><style>.foo{{}}</style><p>第<b>二</b>段</p>]]></description></item>
          <item><guid isPermaLink="false">id-1</guid><title>重复</title></item>
        </channel></rss>'''
        parsed = parser.parse(xml.encode("gbk"), URL, "application/rss+xml; charset=gbk")
        self.assertEqual(parsed["title"], "中文 & 新闻")
        article, = parsed["articles"]
        self.assertEqual(article["title"], "报道")
        self.assertEqual(article["body"], "一 & 二\n第二段")
        self.assertEqual(article["link"], "https://feeds.example.org/post")
        self.assertEqual(article["published"], 1735689600)
        revised = parser.parse(xml.replace("报道", "修改").encode(), URL)
        self.assertEqual(revised["articles"][0]["uid"], article["uid"])

    def test_atom_content_xml_base_and_updated(self):
        xml = b'''<feed xmlns="http://www.w3.org/2005/Atom"><title>Atom</title>
          <entry xml:base="https://example.org/blog/"><id>urn:item:42</id><title>A</title>
          <link href="post#42"/><updated>2025-01-01T08:00:00+08:00</updated>
          <summary>short</summary><content type="html">&lt;p&gt;Full text&lt;/p&gt;</content></entry>
          <entry><title>B</title><link href="javascript:bad"/></entry></feed>'''
        first, second = parser.parse(xml, URL)["articles"]
        self.assertEqual(first["body"], "Full text")
        self.assertEqual(first["link"], "https://example.org/blog/post#42")
        self.assertEqual(first["published"], 1735689600)
        self.assertEqual((second["link"], second["published"]), ("", 0))

    def test_fallback_identity_and_empty_channel(self):
        xml = b"<rss><channel><title>T</title><item><description>Text</description></item></channel></rss>"
        first = parser.parse(xml, URL)
        self.assertEqual(first, parser.parse(xml, URL))
        self.assertTrue(first["articles"][0]["uid"])
        empty = b"<rss><channel><title>Empty</title></channel></rss>"
        self.assertEqual(parser.parse(empty, URL), {"title": "Empty", "articles": []})

    def test_invalid_sources_never_opened_as_paths_or_urls(self):
        import feedparser
        with mock.patch.object(feedparser.api, "open", create=True) as file_open, \
                mock.patch.object(feedparser.http, "get") as http_get:
            for data in (b"", b"secret.xml", b"https://example.org/?secret", b"<html>secret</html>",
                         b"<rss><channel><title>secret</title>", b"<!DOCTYPE rss><rss/>"):
                with self.subTest(data=data), self.assertRaises(ValueError) as caught:
                    parser.parse(data, URL)
                self.assertNotIn("secret", str(caught.exception))
            file_open.assert_not_called()
            http_get.assert_not_called()
