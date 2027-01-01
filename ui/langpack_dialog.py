# -*- coding: utf-8 -*-
"""语言包管理对话框：浏览可下载目录、安装 / 更新 / 卸载语言包。

下载与网络目录读取在后台线程执行，结果经 queue 回主线程（遵守并发契约，
不跨线程操作 Tk 控件）。安装 / 卸载成功后会回调设置页刷新语言下拉。
"""
from __future__ import annotations

import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from core import langpacks
from core.i18n import t
from . import theme
from .window_utils import QueueDrainer, fit_window

COLUMNS = (
    ("name", t("语言"), 190, "w"),
    ("code", t("代码"), 80, "w"),
    ("version", t("版本"), 110, "w"),
    ("status", t("状态"), 120, "w"),
)


class LangPackDialog(tk.Toplevel):
    """「语言包」对话框：目录浏览 + 安装 / 更新 / 卸载。"""

    def __init__(self, master, config, on_changed=None):
        super().__init__(master)
        self.config_obj = config
        self.on_changed = on_changed
        self._catalog: dict[str, dict] = {}
        self._installed: dict[str, dict] = {}
        self._catalog_error = ""
        self._index_url = langpacks.catalog_url()
        self._busy = False
        self._queue: queue.Queue = queue.Queue()
        self._drainer = QueueDrainer(
            self, self._queue, lambda item: self._dispatch(*item),
            active_ms=80, idle_ms=400, use_mapped=False,
        )

        self.title(t("语言包"))
        self.configure(bg=theme.CARD_BG)
        self.transient(master)

        header = ttk.Frame(self, padding=(16, 14, 16, 4))
        header.pack(fill="x")
        ttk.Label(header, text=t("语言包"), style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            header,
            text=t("下载语言包后可在「界面语言」中选择；安装或卸载后需重启 Gearbox 生效。"),
            style="SubTitle.TLabel",
            wraplength=600,
            justify="left",
        ).pack(anchor="w", pady=(4, 0))

        wrap = ttk.Frame(self)
        wrap.pack(fill="both", expand=True, padx=16, pady=(10, 0))
        self.tree = ttk.Treeview(
            wrap, columns=[c[0] for c in COLUMNS], show="headings",
            selectmode="browse",
        )
        for col, text, width, anchor in COLUMNS:
            self.tree.heading(col, text=text)
            self.tree.column(col, width=width, anchor=anchor,
                             stretch=(col == "name"), minwidth=60)
        vsb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._sync_buttons())

        btns = ttk.Frame(self, padding=(16, 10, 16, 14))
        btns.pack(side="bottom", fill="x")
        self._status = ttk.Label(btns, text="", style="SubTitle.TLabel")
        self._status.pack(side="left", fill="x", expand=True)
        ttk.Button(btns, text=t("关闭"), command=self.destroy).pack(side="right")
        self._btn_remove = ttk.Button(
            btns, text=t("卸载"), command=self._remove_selected)
        self._btn_remove.pack(side="right", padx=(0, theme.PAD_SM))
        self._btn_install = ttk.Button(
            btns, text=t("安装"), style="Accent.TButton",
            command=self._install_selected)
        self._btn_install.pack(side="right", padx=(0, theme.PAD_SM))
        self._btn_refresh = ttk.Button(
            btns, text=t("刷新"), command=self._fetch_catalog)
        self._btn_refresh.pack(side="right", padx=(0, theme.PAD_SM))

        self.bind("<Escape>", lambda _e: self.destroy())
        fit_window(self, master, width=680, height=440, min_width=560, min_height=320)
        self._drainer.start()
        self._reload_local()
        self._fetch_catalog()

    # ------------------------------------------------------------------ #
    def _dispatch(self, kind: str, payload) -> None:
        if kind == "catalog":
            self._catalog = {e["code"]: e for e in payload}
            self._catalog_error = ""
            self._busy = False
            self._render()
            self._set_status(t("目录中共有 {n} 个可下载语言包", n=len(self._catalog)))
        elif kind == "installed":
            info = payload
            self._busy = False
            self._reload_local()
            if self.on_changed:
                try:
                    self.on_changed()
                except tk.TclError:
                    pass
            verb = t("已更新语言包") if info.get("updated") else t("已安装语言包")
            self._set_status(
                t("{verb}：{name}（{code} {version}），重启 Gearbox 后生效",
                  verb=verb, name=info.get("name", ""),
                  code=info.get("code", ""), version=info.get("version", ""))
            )
            self._sync_buttons()
        elif kind == "error":
            self._busy = False
            self._catalog_error = str(payload)
            self._set_status(self._catalog_error)
            self._sync_buttons()

    def _set_status(self, text: str) -> None:
        try:
            if self.winfo_exists():
                self._status.configure(text=text)
        except tk.TclError:
            pass

    def _reload_local(self) -> None:
        try:
            self._installed = {m["code"]: m for m in langpacks.installed_meta()}
        except Exception:  # noqa: BLE001 —— 列表失败只影响展示
            self._installed = {}
        self._render()

    def _render(self) -> None:
        selected = self._selected_code()
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        codes = sorted(
            set(self._catalog) | set(self._installed),
            key=lambda c: (
                str((self._catalog.get(c) or self._installed.get(c, {})).get("name", c)).lower(),
                c,
            ),
        )
        for i, code in enumerate(codes):
            cat = self._catalog.get(code)
            inst = self._installed.get(code)
            name = (cat or inst or {}).get("name", code)
            version = (cat or {}).get("version") or (inst or {}).get("version", "")
            if inst and cat and inst.get("version") != cat.get("version"):
                state = t("可更新")
            elif inst:
                state = t("已安装")
            elif cat:
                state = t("可下载")
            else:
                state = ""
            self.tree.insert(
                "", "end", iid=code,
                values=(name, code, version, state),
                tags=("odd" if i % 2 else "even",),
            )
        self.tree.tag_configure("odd", background=theme.ROW_ALT)
        self.tree.tag_configure("even", background=theme.CARD_BG)
        if selected and self.tree.exists(selected):
            self.tree.selection_set(selected)
        self._sync_buttons()

    def _selected_code(self) -> str:
        try:
            sel = self.tree.selection()
        except tk.TclError:
            return ""
        return sel[0] if sel else ""

    def _sync_buttons(self) -> None:
        code = self._selected_code()
        inst = self._installed.get(code)
        cat = self._catalog.get(code)
        if self._busy:
            self._btn_refresh.configure(state="disabled")
            self._btn_install.configure(state="disabled")
            self._btn_remove.configure(state="disabled")
            return
        self._btn_refresh.configure(state="normal")
        can_install = bool(cat and (not inst or inst.get("version") != cat.get("version")))
        if not code:
            self._btn_install.configure(text=t("安装"), state="disabled")
        elif can_install:
            self._btn_install.configure(
                text=t("更新") if inst else t("安装"), state="normal")
        else:
            self._btn_install.configure(
                text=t("已是最新") if inst else t("安装"), state="disabled")
        self._btn_remove.configure(
            state="normal" if inst else "disabled",
            text=t("卸载"))

    # ------------------------------------------------------------------ #
    def _fetch_catalog(self) -> None:
        if self._busy:
            return
        self._busy = True
        self._index_url = langpacks.catalog_url()
        index_url = self._index_url
        self._set_status(t("正在获取语言包目录…"))
        self._sync_buttons()

        def worker():
            try:
                self._queue.put(("catalog", langpacks.load_catalog(index_url)))
            except langpacks.LangpackError as e:
                self._queue.put(("error", str(e)))
            except Exception as e:  # noqa: BLE001
                self._queue.put(("error", str(e)))

        threading.Thread(target=worker, daemon=True).start()

    def _install_selected(self) -> None:
        code = self._selected_code()
        if not code or self._busy:
            return
        self._busy = True
        self._sync_buttons()
        self._set_status(t("正在下载并安装语言包…"))
        catalog = list(self._catalog.values()) or None
        index_url = self._index_url

        def worker():
            try:
                info = langpacks.install_pack(
                    code, catalog=catalog, index_url=index_url)
                self._queue.put(("installed", info))
            except langpacks.LangpackError as e:
                self._queue.put(("error", str(e)))
            except Exception as e:  # noqa: BLE001
                self._queue.put(("error", str(e)))

        threading.Thread(target=worker, daemon=True).start()

    def _remove_selected(self) -> None:
        code = self._selected_code()
        inst = self._installed.get(code)
        if not inst or self._busy:
            return
        if not messagebox.askyesno(
            t("卸载语言包"),
            t("确定卸载语言包「{name}」？", name=inst.get("name", code)),
            parent=self,
        ):
            return
        try:
            langpacks.remove_pack(code)
        except langpacks.LangpackError as e:
            messagebox.showerror(t("卸载语言包"), str(e), parent=self)
            return
        was_active = self.config_obj.get_setting("lang") == code
        if was_active:
            try:
                self.config_obj.set_lang(None)
            except Exception:  # noqa: BLE001 —— 配置保存失败不阻断卸载结果展示
                pass
        self._reload_local()
        if self.on_changed:
            try:
                self.on_changed()
            except tk.TclError:
                pass
        if was_active:
            self._set_status(
                t("已卸载语言包：{name}（{code}）；已恢复跟随系统，重启后生效",
                  name=inst.get("name", code), code=code))
        else:
            self._set_status(
                t("已卸载语言包：{name}（{code}）",
                  name=inst.get("name", code), code=code))
        self._sync_buttons()
