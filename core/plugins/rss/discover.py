"""从网页 HTML 的 link rel=alternate 中保守发现订阅地址。"""
from html.parser import HTMLParser
from urllib.parse import urljoin

from .fetcher import normalize_url

_FEED_TYPES = {
    'application/rss+xml', 'application/atom+xml', 'application/rdf+xml',
    'application/feed+json', 'application/json',
}


class _Links(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.items = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() != 'link':
            return
        values = {str(k).lower(): (v or '').strip() for k, v in attrs}
        rel = values.get('rel', '').lower().split()
        kind = values.get('type', '').lower().split(';')[0].strip()
        href = values.get('href', '')
        if 'alternate' in rel and kind in _FEED_TYPES and href:
            self.items.append((href, values.get('title', ''), kind))


def _decode(body):
    for encoding in ('utf-8-sig', 'gb18030'):
        try:
            return body.decode(encoding)
        except UnicodeDecodeError:
            continue
    return body.decode('utf-8', errors='replace')


def discover(body, base_url, content_type=''):
    """返回 [{url,title,type}]；无法发现时返回空列表，不执行脚本或访问外链。"""
    if not isinstance(body, bytes) or not body:
        return []
    kind = (content_type or '').split(';')[0].strip().lower()
    stripped = body.lstrip()[:256].lower()
    if kind in _FEED_TYPES or stripped.startswith((b'<rss', b'<feed', b'<?xml')):
        try:
            url = normalize_url(base_url)
        except ValueError:
            return []
        return [{'url': url, 'title': '', 'type': kind or 'application/xml'}]
    parser = _Links()
    try:
        parser.feed(_decode(body))
        parser.close()
    except Exception:  # noqa: BLE001 - 损坏 HTML 不阻断其他订阅源操作
        return []
    found, seen = [], set()
    for href, title, kind in parser.items:
        try:
            url = normalize_url(urljoin(base_url, href))
        except ValueError:
            continue
        if url in seen:
            continue
        seen.add(url)
        found.append({'url': url, 'title': title[:300], 'type': kind})
    return found
