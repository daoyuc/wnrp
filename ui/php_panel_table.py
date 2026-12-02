# -*- coding: utf-8 -*-
"""PHP 页版本列表：行渲染、筛选、点击与选中态。"""
import os
import threading
import time
import tkinter as tk
from core.i18n import t
from core.php_manager import PhpVersion
from .php_panel_consts import COLUMNS, _PENDING

#: 「开机自启」列的序号（Treeview 的 identify_column 用 #N 表示，从 1 起算）
_AUTOSTART_COL = [c[0] for c in COLUMNS].index("autostart") + 1

#: 勾选 / 未勾选的字形（Tk 默认字体均可渲染，与状态列的 ●○ 风格一致）
_CHECKED, _UNCHECKED = "☑", "☐"

#: 重复点击同一版本的抑制窗口（双击会触发两次 Button-1，避免来回翻转）
_TOGGLE_DEBOUNCE = 0.4

#: 配置文件列前缀：该版本还没有生效的 php.ini（需先「初始化 php.ini」）
_MISSING_MARK = "⚠ "


class PhpTableMixin:
    """PHP 页版本列表：行渲染、筛选、点击与选中态。由 PhpPanel 组合使用（见 php_panel.py）。"""

    def _row(self, v: PhpVersion, i: int) -> tuple[tuple, list[str]]:
        """单行数据 + 标记：指标取自该版本 ini（按 mtime 缓存，心跳刷新只做 stat）。

        指标不在主线程读取：缓存未命中时先显示占位（…），由后台线程补算后
        再刷新这一行 —— 否则首屏要为每个版本同步读一次 ini / 探测 xdebug。
        配置文件缺失时路径前加 ⚠（该行需先「初始化 php.ini」），指标列显示 —。
        """
        if v.running:
            dot, tag = "●", "dot_run"
        elif v.error:
            dot, tag = "!", "dot_err"  # 二进制跑不起来（如 Homebrew 升级后缺动态库）
        else:
            dot, tag = "○", "dot_stop"
        disp = t("不可用") if v.error else (v.display or "—")
        target = self.php_mgr.ini_target(v)
        cell = self._ini_cell(target)
        ready = self.php_mgr.ini_ready(v)
        m = self._cached_metrics(v) if ready else None
        if not ready:
            ini = _MISSING_MARK + cell
            keys = {}
            ext_cell = debug_cell = "—"
        elif m is None:
            ini = cell
            keys = {}
            ext_cell = debug_cell = _PENDING
        else:
            ini = cell
            keys = m.get("keys") or {}
            ext_cell = str(len(m.get("exts") or []))
            debug_cell = t("开") if m.get("xdebug") else t("关")
        mark = _CHECKED if v.name in self._autostart else _UNCHECKED
        return (
            (dot, v.name, disp, mark, v.port, v.pid if v.pid else "—",
             keys.get("memory_limit") or "—",
             keys.get("upload_max_filesize") or "—",
             keys.get("max_execution_time") or "—",
             ext_cell, debug_cell, ini),
            [tag, "odd" if i % 2 else "even"],
        )

    # ------------------------------------------------------------------ #
    # 常用指标：底部详情栏 + 列表行（按 ini 的 mtime 缓存，避免心跳重复读盘）
    # ------------------------------------------------------------------ #
    @staticmethod
    def _ini_cell(target: str) -> str:
        """配置文件列的紧凑显示：末两级（如 ``8.5/php.ini`` / ``php82/php.ini``）。"""
        parent = os.path.basename(os.path.dirname(target or ""))
        name = os.path.basename(target or "")
        return f"{parent}/{name}" if parent else name

    def _render(self, versions: list[PhpVersion]) -> None:
        self._versions = versions
        self._reload_autostart()
        self._apply_filter()

    def _apply_filter(self) -> None:
        """按搜索框过滤版本列表；空列表显示空态。"""
        q = (self._filter_var.get() or "").strip().lower()
        if q:
            shown = [v for v in self._versions
                     if q in v.name.lower()
                     or q in (v.display or "").lower()
                     or q in str(v.port)]
        else:
            shown = list(self._versions)
        self._name_to_iid.clear()
        self.tree.delete(*self.tree.get_children())
        if not shown:
            self.tree.master.pack_forget()
            if self._versions and q:
                self._empty.set_text(
                    t("无匹配版本"),
                    t("试试清空搜索，或换个关键字"),
                )
            else:
                self._empty.set_text(
                    t("未发现 PHP 版本"),
                    t("将 PHP 放进环境根目录，或使用「更多 → 下载新版本」"),
                )
            self._empty.show()
            self._filter_count.configure(
                text=t("显示 {n} / {total}", n=0, total=len(self._versions))
                if q else "")
            self._update_buttons()
            return
        self._empty.hide()
        if not self.tree.master.winfo_ismapped():
            self.tree.master.pack(fill="both", expand=True)
        for i, v in enumerate(shown):
            values, tags = self._row(v, i)
            iid = self.tree.insert("", "end", values=values, tags=tags)
            self._name_to_iid[v.name] = iid
        # 指标列先占位，后台补算（首屏不在这里读 ini）
        self._request_metrics(shown)
        self._filter_count.configure(
            text=t("显示 {n} / {total}", n=len(shown), total=len(self._versions))
            if q else "")
        self._update_buttons()

    def _apply_status(self, results: dict) -> None:
        changed = False
        by_name = {x.name: x for x in self._versions}  # 一次建表，避免逐条线性查找
        for name, (running, pid) in results.items():
            v = by_name.get(name)
            if v and (v.running != running or v.pid != pid):
                v.running, v.pid = running, pid
                changed = True
        if changed:
            self._update_rows()

    def _refresh_row(self, name: str) -> None:
        def worker():
            v = next((x for x in self._versions if x.name == name), None)
            if v is None:
                return
            try:
                v.running, v.pid = self.php_mgr.get_status(v, fast=True)
            except Exception:  # noqa: BLE001
                pass
            self._queue.put(("row", v))

        threading.Thread(target=worker, daemon=True).start()
        self._start_drain()

    def _update_rows(self) -> None:
        self._reload_autostart()
        for i, v in enumerate(self._versions):
            iid = self._name_to_iid.get(v.name)
            if not iid:
                continue
            values, tags = self._row(v, i)
            self.tree.item(iid, values=values, tags=tags)
        self._request_metrics(self._versions)
        self._update_buttons()

    # ------------------------------------------------------------------ #
    # 辅助
    # ------------------------------------------------------------------ #
    def _selected(self) -> PhpVersion | None:
        sel = self.tree.selection()
        if not sel:
            return None
        for v in self._versions:
            if self._name_to_iid.get(v.name) == sel[0]:
                return v
        return None

    def _update_buttons(self) -> None:
        has_sel = self._selected() is not None and not self._busy
        for b in (self.btn_start, self.btn_stop, self.btn_restart, self.btn_port,
                  self.btn_ini, self.btn_edit, self.btn_check, self.btn_debug):
            b.configure(state="normal" if has_sel else "disabled")
        # 「初始化 php.ini」在「更多」菜单里：仅选中且缺 ini 时可用
        v = self._selected()
        need_ini = v is not None and not self.php_mgr.ini_ready(v)
        if self._overflow_menu is not None:
            try:
                self._overflow_menu.entryconfigure(
                    self._overflow_init_idx,
                    state="normal" if (need_ini and not self._busy) else "disabled")
            except tk.TclError:
                pass
        # 选中项变化 / 状态刷新后，同步底部常用指标
        self._update_metrics_bar()

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.btn_refresh.configure(state="disabled" if busy else "normal")
        if busy:
            self.notify(t("进行中…"))
        self._update_buttons()

    def _on_tree_click(self, event) -> str | None:
        """点击「开机自启」列 → 切换该版本标记；其它列交给默认行为。"""
        if self.tree.identify_region(event.x, event.y) != "cell":
            return None
        if self.tree.identify_column(event.x) != f"#{_AUTOSTART_COL}":
            return None
        iid = self.tree.identify_row(event.y)
        name = next((n for n, i in self._name_to_iid.items() if i == iid), "")
        if not name:
            return None
        now = time.monotonic()
        # 双击会触发两次 Button-1：同一版本的重复点击只认第一次，避免来回翻转
        if (self._last_toggle and self._last_toggle[0] == name
                and now - self._last_toggle[1] < _TOGGLE_DEBOUNCE):
            return "break"
        self._last_toggle = (name, now)
        self._toggle_autostart(name)
        return "break"  # 勾选与选中行是两件事：不改变当前选中

    def _on_double_click(self, event) -> None:
        """双击行为不变（查看配置）；落在勾选列上时不弹窗。"""
        if (self.tree.identify_region(event.x, event.y) == "cell"
                and self.tree.identify_column(event.x) == f"#{_AUTOSTART_COL}"):
            return
        self._view_ini()
