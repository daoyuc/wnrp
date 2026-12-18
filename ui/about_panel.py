# -*- coding: utf-8 -*-
"""关于页：展示 Gearbox 产品说明、版本与环境路径信息。"""
import os
from tkinter import ttk

from core import app_paths, updater
from core.config import Config, IS_WIN, WNRP_ROOT
from core.i18n import t
from . import theme
from . import widgets as w
from .layout import ScrolledFrame, auto_wrap, scrolled_frame

WRAP_PAD_PAGE = 44
WRAP_PAD_HALF_FIELD = 200


class AboutPanel(ttk.Frame):
    """「关于」导航页（只读展示产品与环境信息）。"""

    scroll: ScrolledFrame

    def __init__(self, master, config: Config, *, app_title: str = ""):
        super().__init__(master, style="Card.TFrame")
        self.config = config
        title = app_title or t("Gearbox · PHP 版本管理器")
        sc = scrolled_frame(self, padding=theme.PAD_XL, style="Card.TFrame")
        self.scroll = sc
        frame = sc.content
        base = sc.canvas

        w.PageHeader(
            frame, title=title,
            subtitle=t("管理 {root} 下多个 PHP 版本的启动 / 停止 / 重启 / 状态 / 端口 / 配置，"
                       "并附带 Nginx 与 Redis 管理。", root=WNRP_ROOT),
        )

        info = ttk.LabelFrame(frame, text=t("环境信息"), padding=12,
                              style="Card.TLabelframe")
        info.pack(fill="x")
        rows = [
            (t("Gearbox 版本"), f"v{updater.current_version()}"),
            (t("环境根目录"), WNRP_ROOT),
            (t("PHP FastCGI 配置"), t("各版本目录内的 php.ini（CLI 与 FastCGI 共用）")),
            (t("FastCGI 监听"), t("127.0.0.1:端口（按版本配置，见 PHP 版本管理页）")),
            (t("Nginx 前缀"), os.path.join(WNRP_ROOT, "nginx")),
            (t("配置持久化"), self.config.config_path),
            (t("数据目录"), app_paths.data_dir()),
        ]
        if IS_WIN:
            rows.insert(5, (t("隐藏启动器"), os.path.join(WNRP_ROOT, "RunHiddenConsole.exe")))
        for i, (k, v) in enumerate(rows):
            ttk.Label(info, text=f"{k}：", style="CardBold.TLabel").grid(
                row=i, column=0, sticky="nw", padx=(theme.PAD_XS, theme.PAD_XS), pady=3
            )
            auto_wrap(
                ttk.Label(info, text=v, style="CardDim.TLabel"),
                base, pad=WRAP_PAD_HALF_FIELD,
            ).grid(row=i, column=1, sticky="w", pady=3)

        auto_wrap(
            ttk.Label(
                frame,
                text=t("提示：在 PHP 页改端口后会弹出「一键同步」对话框，"
                       "把引用旧端口的站点配置改到新端口并校验 nginx。\n"
                       "Gearbox 按端口精确启停，不会像旧的 start_phpXX.bat 那样误杀其它版本进程。"),
                style="SubTitle.TLabel",
            ),
            base, pad=WRAP_PAD_PAGE,
        ).pack(anchor="w", pady=(theme.PAD_LG, 0))
        sc.bind_wheel()

    def refresh_theme(self) -> None:
        self.scroll.canvas.configure(background=theme.CARD_BG)
