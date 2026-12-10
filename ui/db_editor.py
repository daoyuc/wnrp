# -*- coding: utf-8 -*-
"""SQLyog 风格多标签 SQL 编辑器控件（语法高亮 / 快捷键 / 历史 / 模板）。"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable

from core.i18n import t

from . import theme
from .db_sql_utils import (
    extract_statement_at,
    format_sql,
    split_statements,
    tokenize_sql,
)

# 语法高亮配色（浅色 / 深色各一套，保证对比度）
_SYNTAX_COLORS = {
    "light": {
        "keyword": "#1D4ED8",
        "function": "#7C3AED",
        "string": "#15803D",
        "comment": "#6B7280",
        "number": "#B45309",
    },
    "dark": {
        "keyword": "#60A5FA",
        "function": "#C084FC",
        "string": "#4ADE80",
        "comment": "#9CA3AF",
        "number": "#FBBF24",
    },
}

_MAX_HISTORY = 40

# 通用快速模板（只读安全语句）
_QUICK_TEMPLATES: tuple[tuple[str, str], ...] = (
    ("SELECT 模板", "SELECT *\nFROM table_name\nWHERE 1 = 1\nLIMIT 100;"),
    ("聚合统计", "SELECT col, COUNT(*) AS cnt\nFROM table_name\nGROUP BY col\nORDER BY cnt DESC\nLIMIT 50;"),
    ("MySQL 查看所有表", "SHOW TABLES;"),
    ("MySQL 查看进程", "SHOW PROCESSLIST;"),
    ("MySQL 查看变量", "SHOW VARIABLES LIKE '%char%';"),
    ("SQLite 查看所有表", "SELECT name, type, sql\nFROM sqlite_master\nWHERE type IN ('table', 'view')\nORDER BY name;"),
)


def apply_sql_highlight(text_widget: tk.Text) -> None:
    """对任意 ``tk.Text`` 立即执行一次 SQL 语法着色。"""
    content = text_widget.get("1.0", "end-1c")
    for tag in ("keyword", "function", "string", "comment", "number"):
        text_widget.tag_remove(tag, "1.0", "end")
    if not content or len(content) > 60000:
        return
    for kind, start, end in tokenize_sql(content):
        text_widget.tag_add(kind, f"1.0+{start}c", f"1.0+{end}c")


def configure_sql_text_theme(text_widget: tk.Text) -> None:
    """按当前明/暗主题刷新 ``tk.Text`` 基础底色与 SQL 语法标签色。"""
    colors = _SYNTAX_COLORS["dark" if theme.is_dark() else "light"]
    text_widget.configure(
        background=theme.CARD_BG,
        foreground=theme.TEXT,
        insertbackground=theme.TEXT,
        selectbackground=theme.SELECT_BG,
        selectforeground=theme.TEXT,
        highlightbackground=theme.BORDER,
        highlightcolor=theme.PRIMARY,
    )
    text_widget.tag_configure("keyword", foreground=colors["keyword"],
                              font=theme.mono(10, bold=True))
    text_widget.tag_configure("function", foreground=colors["function"],
                              font=theme.mono(10))
    text_widget.tag_configure("string", foreground=colors["string"])
    text_widget.tag_configure("comment", foreground=colors["comment"],
                              font=(theme.MONO_FONT, 10, "italic"))
    text_widget.tag_configure("number", foreground=colors["number"])


class SqlEditorPane(ttk.Frame):
    """多标签 SQL 查询编辑器（SQLyog 顶部右侧面板）。"""

    def __init__(
        self,
        master,
        *,
        on_run_statements: Callable[[list[str]], None],
        on_status: Callable[[str], None] | None = None,
    ):
        super().__init__(master)
        self._on_run = on_run_statements
        self._on_status = on_status
        self._tab_seq = 0
        self._tabs: dict[str, tk.Text] = {}
        self._hl_jobs: dict[str, str] = {}
        self._history: list[str] = []
        self._context_var = tk.StringVar(value=t("未选择连接"))
        self._readwrite = False
        self._build()

    # ------------------------------------------------------------------ #
    def _build(self) -> None:
        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(0, theme.PAD_XS))

        self.btn_run = ttk.Button(
            bar, text=t("▶ 执行 (F9)"), style="Accent.TButton",
            command=self.run_current,
        )
        self.btn_run.pack(side="left")

        self.btn_run_all = ttk.Button(
            bar, text=t("▶▶ 全部 (Shift+F9)"), style="Toolbar.TButton",
            command=self.run_all,
        )
        self.btn_run_all.pack(side="left", padx=(theme.PAD_XS, 0))

        ttk.Button(
            bar, text=t("+ 新建标签"), style="Toolbar.TButton",
            command=lambda: self.new_tab(),
        ).pack(side="left", padx=(theme.PAD_SM, 0))

        ttk.Button(
            bar, text=t("关闭标签"), style="Toolbar.TButton",
            command=self.close_current_tab,
        ).pack(side="left", padx=(theme.PAD_XS, 0))

        ttk.Button(
            bar, text=t("格式化"), style="Toolbar.TButton",
            command=self.format_current,
        ).pack(side="left", padx=(theme.PAD_SM, 0))

        ttk.Button(
            bar, text=t("清空"), style="Toolbar.TButton",
            command=self.clear_current,
        ).pack(side="left", padx=(theme.PAD_XS, 0))

        # 模板菜单
        tpl_mb = ttk.Menubutton(bar, text=t("模板"), style="Toolbar.TButton")
        tpl_menu = tk.Menu(tpl_mb, tearoff=0)
        tpl_mb["menu"] = tpl_menu
        for label, sql in _QUICK_TEMPLATES:
            tpl_menu.add_command(
                label=t(label),
                command=lambda s=sql: self.set_sql(s, replace=False),
            )
        tpl_mb.pack(side="left", padx=(theme.PAD_SM, 0))

        # 历史菜单
        self._hist_mb = ttk.Menubutton(bar, text=t("历史"), style="Toolbar.TButton")
        self._hist_menu = tk.Menu(self._hist_mb, tearoff=0)
        self._hist_mb["menu"] = self._hist_menu
        self._hist_mb.pack(side="left", padx=(theme.PAD_XS, 0))
        self._rebuild_history_menu()

        # 右侧当前连接 / 库上下文标签
        ttk.Label(
            bar, textvariable=self._context_var, style="PageSub.TLabel",
        ).pack(side="right", padx=(theme.PAD_SM, 0))
        # 访问模式徽标（只读 / 读写）：放在上下文标签左侧，读写时红色强调
        self._mode_label = ttk.Label(bar, text=t("只读模式"), style="ModeRO.TLabel")
        self._mode_label.pack(side="right", padx=(theme.PAD_SM, 0))

        # 多标签 Notebook
        self._nb = ttk.Notebook(self)
        self._nb.pack(fill="both", expand=True)

        self._tab_menu = tk.Menu(self._nb, tearoff=0)
        self._tab_menu.add_command(label=t("新建查询标签"), command=lambda: self.new_tab())
        self._tab_menu.add_command(label=t("关闭当前标签"), command=self.close_current_tab)
        self._nb.bind("<Button-3>", self._on_tab_right_click)
        self._nb.bind("<Button-2>", self._on_tab_right_click)

        # 默认打开第一个查询标签
        self.new_tab(
            initial_sql="-- " + t("在此输入 SQL，按 F9 / Ctrl+Enter 执行当前语句，Shift+F9 执行全部；只读模式仅允许查询") + "\n",
        )

    # ------------------------------------------------------------------ #
    def set_context(self, text: str) -> None:
        self._context_var.set(text or t("未选择连接"))

    def set_busy(self, busy: bool) -> None:
        state = "disabled" if busy else "normal"
        self.btn_run.configure(state=state)
        self.btn_run_all.configure(state=state)

    def new_tab(self, *, title: str = "", initial_sql: str = "") -> tk.Text:
        self._tab_seq += 1
        tab_title = title or t("查询 {n}", n=self._tab_seq)
        frame = ttk.Frame(self._nb)
        txt = tk.Text(
            frame,
            wrap="none",
            undo=True,
            maxundo=80,
            font=theme.mono(10),
            relief="flat",
            borderwidth=1,
            highlightthickness=1,
            padx=8,
            pady=6,
            height=7,
        )
        ysb = ttk.Scrollbar(frame, orient="vertical", command=txt.yview)
        xsb = ttk.Scrollbar(frame, orient="horizontal", command=txt.xview)
        txt.configure(yscrollcommand=ysb.set, xscrollcommand=xsb.set)
        ysb.pack(side="right", fill="y")
        xsb.pack(side="bottom", fill="x")
        txt.pack(side="left", fill="both", expand=True)

        tab_id = str(frame)
        self._tabs[tab_id] = txt
        self._nb.add(frame, text=tab_title)
        self._nb.select(frame)

        configure_sql_text_theme(txt)
        self._apply_access_border(txt)
        if initial_sql:
            txt.insert("1.0", initial_sql)
            apply_sql_highlight(txt)

        # 快捷键绑定（Control 与 macOS Command 均支持）
        txt.bind("<F9>", lambda _e: (self.run_current(), "break")[1])
        txt.bind("<Shift-F9>", lambda _e: (self.run_all(), "break")[1])
        txt.bind("<Control-Return>", lambda _e: (self.run_current(), "break")[1])
        txt.bind("<Command-Return>", lambda _e: (self.run_current(), "break")[1])
        txt.bind("<Control-Shift-Return>", lambda _e: (self.run_all(), "break")[1])
        txt.bind("<Command-Shift-Return>", lambda _e: (self.run_all(), "break")[1])
        txt.bind("<Control-l>", lambda _e: (self.format_current(), "break")[1])
        txt.bind("<Control-L>", lambda _e: (self.format_current(), "break")[1])
        txt.bind("<Command-l>", lambda _e: (self.format_current(), "break")[1])
        txt.bind("<Command-L>", lambda _e: (self.format_current(), "break")[1])
        txt.bind("<Control-t>", lambda _e: (self.new_tab(), "break")[1])
        txt.bind("<Control-T>", lambda _e: (self.new_tab(), "break")[1])
        txt.bind("<Command-t>", lambda _e: (self.new_tab(), "break")[1])
        txt.bind("<Command-T>", lambda _e: (self.new_tab(), "break")[1])
        txt.bind("<Control-w>", lambda _e: (self.close_current_tab(), "break")[1])
        txt.bind("<Control-W>", lambda _e: (self.close_current_tab(), "break")[1])
        txt.bind("<Command-w>", lambda _e: (self.close_current_tab(), "break")[1])
        txt.bind("<Command-W>", lambda _e: (self.close_current_tab(), "break")[1])
        txt.bind("<KeyRelease>", lambda _e, tid=tab_id: self._schedule_highlight(tid))
        txt.bind("<<Paste>>", lambda _e, tid=tab_id: self._schedule_highlight(tid))
        return txt

    def close_current_tab(self) -> None:
        if len(self._nb.tabs()) <= 1:
            self.clear_current()
            return
        cur = self._nb.select()
        if not cur:
            return
        job = self._hl_jobs.pop(cur, None)
        if job:
            try:
                self.after_cancel(job)
            except tk.TclError:
                pass
        self._tabs.pop(cur, None)
        self._nb.forget(cur)

    def active_text(self) -> tk.Text | None:
        cur = self._nb.select()
        if not cur:
            return None
        return self._tabs.get(cur)

    def tab_count(self) -> int:
        return len(self._nb.tabs())

    def set_sql(self, sql: str, *, replace: bool = True, new_tab: bool = False,
                title: str = "") -> None:
        if new_tab:
            txt = self.new_tab(title=title, initial_sql=sql)
            txt.focus_set()
            return
        txt = self.active_text()
        if txt is None:
            txt = self.new_tab(title=title, initial_sql=sql)
            txt.focus_set()
            return
        if replace:
            txt.delete("1.0", "end")
            txt.insert("1.0", sql)
        else:
            existing = txt.get("1.0", "end-1c")
            prefix = "\n\n" if existing.strip() else ""
            txt.insert("end", prefix + sql)
        apply_sql_highlight(txt)
        txt.focus_set()

    def clear_current(self) -> None:
        txt = self.active_text()
        if txt is not None:
            txt.delete("1.0", "end")

    def format_current(self) -> None:
        txt = self.active_text()
        if txt is None:
            return
        raw = txt.get("1.0", "end-1c")
        formatted = format_sql(raw)
        if formatted:
            txt.delete("1.0", "end")
            txt.insert("1.0", formatted)
            apply_sql_highlight(txt)

    def current_statement(self) -> str:
        """返回选中文本；若无选中，则返回光标所在的单条 SQL（SQLyog F9 语义）。"""
        txt = self.active_text()
        if txt is None:
            return ""
        try:
            selected = txt.get("sel.first", "sel.last").strip()
            if selected:
                return selected
        except tk.TclError:
            pass
        full = txt.get("1.0", "end-1c")
        if not full.strip():
            return ""
        prefix = txt.get("1.0", "insert")
        return extract_statement_at(full, len(prefix))

    def all_statements(self) -> list[str]:
        txt = self.active_text()
        if txt is None:
            return []
        full = txt.get("1.0", "end-1c")
        return [stmt for _s, _e, stmt in split_statements(full)]

    def run_current(self) -> None:
        stmt = self.current_statement()
        if not stmt:
            if self._on_status:
                self._on_status(t("请输入要执行的 SQL"))
            return
        # 若用户选中了多条语句，按分号切开逐条执行
        parts = [s for _a, _b, s in split_statements(stmt)] or [stmt]
        self._on_run(parts)

    def run_all(self) -> None:
        stmts = self.all_statements()
        if not stmts:
            if self._on_status:
                self._on_status(t("请输入要执行的 SQL"))
            return
        self._on_run(stmts)

    def push_history(self, sql: str) -> None:
        s = (sql or "").strip()
        if not s:
            return
        if s in self._history:
            self._history.remove(s)
        self._history.insert(0, s)
        if len(self._history) > _MAX_HISTORY:
            self._history = self._history[:_MAX_HISTORY]
        self._rebuild_history_menu()

    def refresh_theme(self) -> None:
        for txt in self._tabs.values():
            configure_sql_text_theme(txt)
            self._apply_access_border(txt)
            apply_sql_highlight(txt)

    def set_access(self, readwrite: bool) -> None:
        """切换编辑区的访问模式提示：读写模式下徽标变红、编辑区描红边（ADR 47）。"""
        self._readwrite = bool(readwrite)
        if self._readwrite:
            self._mode_label.configure(text=t("读写模式 · 写入需确认"), style="ModeRW.TLabel")
        else:
            self._mode_label.configure(text=t("只读模式"), style="ModeRO.TLabel")
        for txt in self._tabs.values():
            self._apply_access_border(txt)

    def _apply_access_border(self, txt: tk.Text) -> None:
        if self._readwrite:
            txt.configure(highlightbackground=theme.ERR, highlightcolor=theme.ERR,
                          highlightthickness=2)
        else:
            txt.configure(highlightbackground=theme.BORDER,
                          highlightcolor=theme.PRIMARY, highlightthickness=1)

    # ------------------------------------------------------------------ #
    def _rebuild_history_menu(self) -> None:
        self._hist_menu.delete(0, "end")
        if not self._history:
            self._hist_menu.add_command(
                label=t("暂无查询历史"), state="disabled",
            )
            return
        for sql in self._history[:20]:
            one_line = " ".join(sql.split())
            label = one_line if len(one_line) <= 64 else one_line[:61] + "…"
            self._hist_menu.add_command(
                label=label,
                command=lambda s=sql: self.set_sql(s, replace=True),
            )

    def _schedule_highlight(self, tab_id: str) -> None:
        prev = self._hl_jobs.pop(tab_id, None)
        if prev:
            try:
                self.after_cancel(prev)
            except tk.TclError:
                pass
        try:
            self._hl_jobs[tab_id] = self.after(
                60, lambda tid=tab_id: self._do_highlight(tid),
            )
        except tk.TclError:
            pass

    def _do_highlight(self, tab_id: str) -> None:
        self._hl_jobs.pop(tab_id, None)
        txt = self._tabs.get(tab_id)
        if txt is not None:
            try:
                if txt.winfo_exists():
                    apply_sql_highlight(txt)
            except tk.TclError:
                pass

    def _on_tab_right_click(self, event) -> None:
        try:
            self._tab_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._tab_menu.grab_release()
