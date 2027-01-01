"""仅从内存中的响应解析 RSS/Atom，返回可直接存储的纯文本。"""
import calendar
import hashlib
import io
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from ...i18n import t
from .fetcher import MAX_BODY, normalize_url


class _Text(HTMLParser):
    _blocks = {"br", "div", "p", "pre", "li", "tr", "blockquote", "hr",
               "h1", "h2", "h3", "h4", "h5", "h6"}

    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = ""

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.hidden = tag
        elif tag in self._blocks:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag == self.hidden:
            self.hidden = ""
        elif tag in self._blocks:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def _text(value: str) -> str:
    parser = _Text()
    parser.feed(value or "")
    parser.close()
    lines = (" ".join(line.split()) for line in "".join(parser.parts).splitlines())
    return "\n".join(filter(None, lines))


def _link(base: str, link: str) -> str:
    if not link:
        return ""
    try:
        absolute = urljoin(base, link)
        normalized = normalize_url(absolute)
        # 订阅地址忽略锚点，但不同文章可能共用一个页面。
        fragment = urlsplit(absolute).fragment
        return normalized + ("#" + fragment if fragment else "")
    except ValueError:
        return ""


def _article(entry, url: str) -> dict | None:
    title = _text(entry.get("title", "")).replace("\n", " ")
    content = next((part["value"] for part in entry.get("content", [])
                    if part.get("value") and part.get("type", "text/plain") in
                    ("text/plain", "text/html", "application/xhtml+xml")), "")
    body = _text(content) or _text(entry.get("summary", ""))
    link = _link(url, entry.get("link", ""))
    if not (title or body or link):
        return None
    date = entry.get("published_parsed") or entry.get("updated_parsed")
    published = calendar.timegm(date) if date else 0
    # 优先源自己的 GUID/Atom ID，正文修订不产生新文章；无日期时不用本机当前时间。
    identity = entry.get("id") or link or f"{title}\0{published}\0{body}"
    return {
        "uid": hashlib.sha256(identity.encode("utf-8")).hexdigest(),
        "title": title or body.partition("\n")[0][:100] or link,
        "body": body, "link": link, "published": published,
    }


def parse(body: bytes, url: str, content_type: str = "") -> dict:
    """允许编码修正和错误的 MIME 标记，不把损坏的 XML 或错误页面当作刷新成功。"""
    try:
        import feedparser
    except ImportError:
        raise RuntimeError(t('缺少 RSS 解析依赖，请运行 {cmd}',
                             cmd='python -m pip install "feedparser>=6.0.11,<7"')) from None

    if not isinstance(body, bytes) or not body or len(body) > MAX_BODY:
        raise ValueError(t("订阅源内容为空或过大"))
    if b"<!DOCTYPE" in body.replace(b"\0", b"").upper():
        raise ValueError(t("不支持带 DTD 的订阅源"))
    headers = {"content-location": url, "content-type": content_type or "application/xml"}
    try:
        # 不能直接传入 str 或 bytes：feedparser 会尝试把内容当作 URL 或文件名打开。
        result = feedparser.parse(io.BytesIO(body), response_headers=headers,
                                  resolve_relative_uris=False, sanitize_html=True)
        if not result.get("version", "").startswith(("rss", "atom")):
            raise ValueError
        if result.bozo and not isinstance(result.get("bozo_exception"),
                                          (feedparser.CharacterEncodingOverride, feedparser.NonXMLContentType)):
            raise ValueError
        title = _text(result.feed.get("title", "")).replace("\n", " ")
        articles = {}
        for entry in result.entries:
            article = _article(entry, url)
            if article:
                articles.setdefault(article["uid"], article)
        if not title and not articles:
            raise ValueError
        return {"title": title, "articles": list(articles.values())}
    except Exception:
        # 第三方解析异常可能包含原文或带令牌的链接，不写入刷新记录。
        raise ValueError(t("无法解析为有效的 RSS / Atom 订阅源")) from None
