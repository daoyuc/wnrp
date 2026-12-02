# -*- coding: utf-8 -*-
"""PHP 官方更新日志（ChangeLog）解析：回答「这个版本相比我已装的更新了什么」。

数据源：php.net 的 ``ChangeLog-<主版本>.php``（官方发布说明的权威页面，
按 ``<section class="version" id="8.4.28">`` 分版本、按组件分组列出每条变更）。
纯标准库实现（``html.parser``），只读联网，不写任何本机文件：

- :func:`fetch_major` 拉取并解析一个主版本页（进程内缓存，避免对话框反复切换时重复下载 ~900KB）；
- :func:`notes_for_upgrade` 取「已装版本（不含）→ 目标版本（含）」之间的全部版本说明；
- :func:`summarize` 汇总版本数 / 条目数 / 安全相关（CVE）条目数，供界面与 CLI 共用。

页面结构改版时只会让解析结果变少（宁可空也不抛），调用方据此回落到「打开官方页面」。
"""
import re
import threading
import time
from dataclasses import dataclass, field
from html.parser import HTMLParser

from .i18n import t
from .php_downloader import http_get, version_key

CHANGELOG_URL = "https://www.php.net/ChangeLog-{major}.php"
# 官方页内锚点（浏览器打开时直接定位到该版本）
CHANGELOG_ANCHOR_URL = CHANGELOG_URL + "#{version}"
# 主版本页的内存缓存时长（秒）：页面一天只在发布日变化，1 小时足够新鲜
CACHE_TTL = 3600
# 一次升级最多展示的版本数（跨度很大时只给最新的若干个，避免长文淹没重点）
MAX_VERSIONS = 40
# 通用分组名：顶层条目没有组件标题时归入此组
GENERAL = "General"

# 安全编号：CVE（MITRE）与 GHSA（GitHub Security Advisory，php-src 近年的安全修复常只带它）
_CVE_RE = re.compile(r"CVE-\d{4}-\d{4,}|GHSA(?:-[0-9a-z]{4}){3}", re.IGNORECASE)
_FULL_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")


@dataclass
class ReleaseNotes:
    """单个正式版本的更新说明。"""
    version: str                 # "8.4.28"
    date: str = ""               # "2026-11-19"（官方页 datetime 属性；未知为空）
    # [(组件名, [条目文本])]：保持官方页顺序（Core / CLI / Standard …）
    sections: list[tuple[str, list[str]]] = field(default_factory=list)

    @property
    def item_count(self) -> int:
        return sum(len(items) for _, items in self.sections)

    @property
    def security_count(self) -> int:
        return sum(1 for _, items in self.sections for i in items if is_security(i))


def is_security(item: str) -> bool:
    """条目是否与安全相关（含 CVE / GHSA 编号）。"""
    return bool(_CVE_RE.search(item or ""))


# --------------------------------------------------------------------------- #
# HTML 解析
# --------------------------------------------------------------------------- #
class _ChangelogParser(HTMLParser):
    """逐版本抽取「组件 → 条目」。

    官方结构：``<ul><li>Core:<ul><li>条目…</li></ul></li>…</ul>``，即
    ul 深度 1 的 li 是组件、深度 2 的 li 是条目，更深的嵌套并入上一条条目文本。
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.releases: dict[str, ReleaseNotes] = {}
        self._cur: ReleaseNotes | None = None
        self._depth = 0                 # 当前版本内 ul 嵌套深度
        self._comp = ""                 # 当前组件名
        self._comp_buf: list[str] = []  # 组件标题文本（嵌套 ul 之前）
        self._comp_has_ul = False
        self._item_buf: list[str] | None = None
        self._items: list[str] = []     # 当前组件已收集条目
        self._comp_open = False

    # ---- 辅助 ----
    @staticmethod
    def _clean(parts: list[str]) -> str:
        return re.sub(r"\s+", " ", "".join(parts)).strip()

    def _flush_component(self) -> None:
        if self._cur is None or not self._comp_open:
            return
        title = self._clean(self._comp_buf).rstrip(":：").strip()
        if self._items:
            self._cur.sections.append((title or GENERAL, list(self._items)))
        elif title and not self._comp_has_ul:
            # 顶层 li 自身就是一条说明（没有嵌套组件列表）
            self._cur.sections.append((GENERAL, [title]))
        self._comp_open = False
        self._comp_buf = []
        self._items = []
        self._comp_has_ul = False

    # ---- HTMLParser 回调 ----
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "section" and "version" in (a.get("class") or "").split():
            vid = (a.get("id") or "").strip()
            self._cur = ReleaseNotes(version=vid) if vid else None
            self._depth = 0
            self._comp_open = False
            return
        if self._cur is None:
            return
        if tag == "time" and "releasedate" in (a.get("class") or ""):
            self._cur.date = (a.get("datetime") or "").strip()
        elif tag == "ul":
            self._depth += 1
            if self._depth == 2:
                self._comp_has_ul = True
        elif tag == "li":
            if self._depth == 1:
                self._flush_component()
                self._comp_open = True
            elif self._depth == 2:
                self._item_buf = []

    def handle_endtag(self, tag):
        if self._cur is None:
            return
        if tag == "section":
            self._flush_component()
            if _FULL_VERSION_RE.match(self._cur.version):
                self.releases[self._cur.version] = self._cur
            self._cur = None
        elif tag == "ul":
            self._depth = max(0, self._depth - 1)
        elif tag == "li":
            if self._depth == 2 and self._item_buf is not None:
                text = self._clean(self._item_buf)
                if text:
                    self._items.append(text)
                self._item_buf = None
            elif self._depth == 1:
                self._flush_component()

    def handle_data(self, data):
        if self._cur is None:
            return
        if self._item_buf is not None:
            self._item_buf.append(data)
        elif self._depth == 1 and self._comp_open and not self._comp_has_ul:
            self._comp_buf.append(data)


def parse_changelog(html: str) -> dict[str, ReleaseNotes]:
    """解析一个主版本 ChangeLog 页，返回 ``{完整版本号: ReleaseNotes}``。

    只收正式版（``x.y.z``）：``8.6.0`` 这类尚未发布的开发中条目没有 RC/alpha
    后缀时同样会被收入，由调用方按候选版本号范围裁剪。
    """
    parser = _ChangelogParser()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:  # noqa: BLE001 —— 页面结构异常：保留已解析部分
        pass
    return parser.releases


# --------------------------------------------------------------------------- #
# 拉取与缓存
# --------------------------------------------------------------------------- #
_cache: dict[int, tuple[float, dict[str, ReleaseNotes]]] = {}
_cache_lock = threading.Lock()


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()


def fetch_major(major: int, timeout: int = 25) -> dict[str, ReleaseNotes]:
    """拉取并解析 ``ChangeLog-<major>.php``（带 :data:`CACHE_TTL` 内存缓存）。

    网络 / 解码失败抛异常（由调用方转成友好提示）；页面能打开但解析出 0 个版本
    视为结构异常，同样抛 ``RuntimeError``，避免界面把「解析失败」误报成「没有更新」。
    """
    now = time.time()
    with _cache_lock:
        hit = _cache.get(major)
        if hit and now - hit[0] < CACHE_TTL:
            return hit[1]
    raw = http_get(CHANGELOG_URL.format(major=major), timeout)
    releases = parse_changelog(raw.decode("utf-8", errors="replace"))
    if not releases:
        raise RuntimeError(t("更新日志页面结构无法识别"))
    with _cache_lock:
        _cache[major] = (now, releases)
    return releases


def changelog_url(version: str) -> str:
    """某版本在官方 ChangeLog 页的锚点链接（主版本取自版本号第一段）。"""
    version = core_version(version) or ""
    try:
        major = int(version.split(".")[0])
    except ValueError:
        major = 8
    return CHANGELOG_ANCHOR_URL.format(major=major, version=version)


# --------------------------------------------------------------------------- #
# 查询
# --------------------------------------------------------------------------- #
def latest_in_series(releases: dict[str, ReleaseNotes], series: str) -> str | None:
    """日志页里 ``series`` 系列的最高版本号；该系列没有任何版本时返回 None。"""
    prefix = series + "."
    versions = [v for v in releases if v.startswith(prefix)]
    if not versions:
        return None
    try:
        return max(versions, key=version_key)
    except TypeError:
        return None


def core_version(version: str | None) -> str | None:
    """去掉打包后缀，取 ``x.y.z``：候选版本号可能带发行后缀（如 ``8.5.12-1``），
    官方日志只按 ``8.5.12`` 记录；无法识别时原样返回。"""
    if not version:
        return None
    m = re.match(r"\d+\.\d+\.\d+", str(version).strip())
    return m.group(0) if m else str(version).strip()


def select_notes(releases: dict[str, ReleaseNotes], series: str,
                 installed: str | None, latest: str,
                 max_versions: int = MAX_VERSIONS) -> list[ReleaseNotes]:
    """从已解析结果里挑出 ``series`` 系列内 ``(installed, latest]`` 的版本，新到旧排序。

    - ``installed`` 为空：只返回 ``latest`` 这一版（「这个版本带来了什么」）；
    - ``installed`` 不低于 ``latest``：同样只返回 ``latest``（已是最新时看当前版本说明）；
    - 其它系列、未发布条目（高于 ``latest``）一律过滤。
    """
    installed, latest = core_version(installed), core_version(latest) or ""
    prefix = series + "."
    pool = [n for v, n in releases.items()
            if v.startswith(prefix) and _FULL_VERSION_RE.match(v)]
    try:
        top = version_key(latest)
        pool = [n for n in pool if version_key(n.version) <= top]
        base = version_key(installed) if installed else None
        if base is not None and base < top:
            pool = [n for n in pool if version_key(n.version) > base]
        else:
            pool = [n for n in pool if n.version == latest]
        pool.sort(key=lambda n: version_key(n.version), reverse=True)
    except TypeError:  # 版本串含非数字段：无法可靠比较
        pool = [n for n in pool if n.version == latest]
    return pool[:max(1, int(max_versions))]


def notes_for_upgrade(series: str, installed: str | None, latest: str,
                      timeout: int = 25) -> list[ReleaseNotes]:
    """联网取「已装 → 最新」的更新说明（对话框 worker / CLI 共用入口）。"""
    try:
        major = int(series.split(".")[0])
    except (ValueError, AttributeError):
        raise ValueError(t("非法版本系列：{series}", series=repr(series)))
    return select_notes(fetch_major(major, timeout), series, installed, latest)


def summarize(notes: list[ReleaseNotes]) -> dict:
    """汇总统计：版本数 / 条目数 / 安全相关条目数 / 涉及组件（出现频次降序）。"""
    comps: dict[str, int] = {}
    for n in notes:
        for name, items in n.sections:
            comps[name] = comps.get(name, 0) + len(items)
    return {
        "versions": len(notes),
        "items": sum(n.item_count for n in notes),
        "security": sum(n.security_count for n in notes),
        "components": [k for k, _ in sorted(comps.items(), key=lambda kv: -kv[1])],
    }


#: ``view_lines`` 的行类型（界面按它选样式；纯数据，core 不依赖任何 UI 库）
LINE_VERSION = "version"
LINE_COMPONENT = "component"
LINE_ITEM = "item"
LINE_SECURITY = "security"


def view_lines(notes: list[ReleaseNotes]) -> list[tuple[str, str]]:
    """展平成 ``[(行类型, 文本)]``：版本标题 → 组件 → 条目（安全相关条目单独着色）。

    对话框与 CLI 的文本输出共用同一份排版，避免两处各自拼装而漂移。
    """
    out: list[tuple[str, str]] = []
    for n in notes:
        head = f"PHP {n.version}" + (f" · {n.date}" if n.date else "")
        if n.security_count:
            head += " · " + t("{n} 条安全修复", n=n.security_count)
        out.append((LINE_VERSION, head))
        for name, items in n.sections:
            out.append((LINE_COMPONENT, name))
            for item in items:
                out.append((LINE_SECURITY if is_security(item) else LINE_ITEM, item))
    return out


def notes_to_dict(n: ReleaseNotes) -> dict:
    """CLI / JSON 输出用的稳定字段（字段名英文，契约稳定）。"""
    return {
        "version": n.version,
        "date": n.date,
        "items": n.item_count,
        "security": n.security_count,
        "sections": [{"component": name, "items": list(items)}
                     for name, items in n.sections],
        "url": changelog_url(n.version),
    }
