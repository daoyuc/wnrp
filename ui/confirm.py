# -*- coding: utf-8 -*-
"""跨面板共用的确认文案与对话框。

破坏性动作（全部停止等）必须走这里，避免总览 / 设置 / 托盘各写一份而漂移。
"""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from core.i18n import t
from . import theme
from .window_utils import fit_window

# 与 messagebox 标题一致，便于测试与文案扫描
STOP_ALL_TITLE = "全部停止"
STOP_ALL_BODY = (
    "将停止 Nginx、全部 PHP 版本、Redis 与 MySQL，"
    "本机站点会全部不可访问。\n确定继续？"
)


def confirm_stop_all(parent: tk.Misc | None = None) -> bool:
    """全部停止前的统一确认；用户取消返回 False。"""
    return bool(messagebox.askyesno(
        t(STOP_ALL_TITLE),
        t(STOP_ALL_BODY),
        parent=parent,
    ))


def offer_restart_now(parent: tk.Misc | None, *, title: str, detail: str) -> bool:
    """改动需重启才生效时：说明原因并询问是否立即重启。

    返回 True 表示用户选择立即重启（调用方负责执行重启）。
    """
    return bool(messagebox.askyesno(
        title,
        detail + "\n\n" + t("立即重启 Gearbox 以使改动生效？"),
        parent=parent,
    ))


def offer_php_restart(parent: tk.Misc | None, *, name: str, detail: str,
                      running: bool = True) -> bool:
    """ini / 调优写入后：若该 PHP 在跑，询问是否立即重启该版本。

    未运行时只 showinfo，返回 False（调用方无需再启停）。
    """
    if not running:
        messagebox.showinfo(t("保存成功"), detail, parent=parent)
        return False
    return bool(messagebox.askyesno(
        t("保存成功"),
        detail + "\n\n" + t("已写入，立即重启 [{name}]？", name=name),
        parent=parent,
    ))


def confirm_redis_danger(parent: tk.Misc | None, *, cmd: str, db: int,
                         flush: bool = False) -> bool:
    """危险 Redis 命令确认：展示解析后的命令与目标 DB；FLUSH* 还需勾选知晓。"""
    win = tk.Toplevel(parent)
    win.title(t("危险命令确认"))
    win.configure(bg=theme.BG)
    win.resizable(False, False)
    if parent is not None:
        win.transient(parent.winfo_toplevel())
    result = {"ok": False}

    body = ttk.Frame(win, padding=(16, 14))
    body.pack(fill="both", expand=True)
    ttk.Label(
        body,
        text=t("将在 DB{db} 执行：\n{cmd}", db=db, cmd=cmd),
        justify="left",
        wraplength=420,
    ).pack(anchor="w")
    ack_var = tk.BooleanVar(value=False)
    if flush:
        ttk.Checkbutton(
            body,
            text=t("我知道会清空该库（或全部库）的数据"),
            variable=ack_var,
        ).pack(anchor="w", pady=(12, 0))

    btns = ttk.Frame(body)
    btns.pack(fill="x", pady=(16, 0))

    def _yes() -> None:
        if flush and not ack_var.get():
            messagebox.showwarning(
                t("危险命令确认"),
                t("请先勾选「我知道会清空…」再继续。"),
                parent=win,
            )
            return
        result["ok"] = True
        win.destroy()

    def _no() -> None:
        win.destroy()

    ttk.Button(btns, text=t("取消"), command=_no).pack(side="right")
    ttk.Button(btns, text=t("确定执行"), style="Danger.TButton",
               command=_yes).pack(side="right", padx=(0, 8))
    win.bind("<Escape>", lambda _e: _no())
    win.protocol("WM_DELETE_WINDOW", _no)
    fit_window(win, parent.winfo_toplevel() if parent is not None else None)
    win.grab_set()
    win.wait_window()
    return bool(result["ok"])
