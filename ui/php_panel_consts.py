# -*- coding: utf-8 -*-
"""共享常量（由 php_panel 拆分生成）。"""
from core.i18n import t

#: 列表列：状态 / 标识 / 端口进程 + 4 项最常用的 ini 指标 + 扩展数 / 调试开关。
#: 完整指标与路径放在下方「常用指标」栏，避免列过宽挤占比较视图。
#: 列宽按「默认窗口（1080）下不出现横向截断」取值：新增勾选列后收窄了指标列与
#: 配置文件列（标题实测 48px、典型值 「128M」33px / 「8.5/php.ini」61px）
COLUMNS = [
    ("status", t("状态"), 64, "center"),
    ("name", t("版本目录"), 105, "w"),
    ("ver", t("PHP 版本"), 85, "center"),
    ("autostart", t("开机自启"), 60, "center"),
    ("port", t("端口"), 68, "center"),
    ("pid", "PID", 78, "center"),
    ("mem", t("内存上限"), 76, "center"),
    ("upload", t("上传上限"), 76, "center"),
    ("maxtime", t("执行时限"), 76, "center"),
    ("ext", t("扩展"), 68, "center"),
    ("debug", t("调试"), 64, "center"),
    ("ini", t("配置文件"), 140, "w"),
]

#: 指标列占位：指标由后台线程读取，首帧先显示占位而不是阻塞界面
_PENDING = "…"
