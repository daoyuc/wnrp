"""讯脉：本地 RSS / Atom 阅读器。插件发现时不访问网络、数据库或解析库。"""
from ..base import PluginSpec

MANIFEST = PluginSpec(
    key="rss",
    name="讯脉 · RSS",
    panel=("ui.plugins.rss_panel", "RssPanel"),
    default_settings={"interval_minutes": 30, "interests": [], "projects": [],
                      "ai": {"enabled": False, "endpoint": "", "model": "", "timeout": 20}},
    platforms=("win32", "darwin", "linux"),
    description="订阅 RSS / Atom，离线阅读和搜索文章，导入导出 OPML",
)
