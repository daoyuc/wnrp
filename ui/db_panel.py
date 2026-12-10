# -*- coding: utf-8 -*-
"""「数据库」页：SQLyog 风格对象浏览器 + 多标签 SQL 编辑器 + 多页签结果区。

契约（主窗口 / 主题系统）：

- ``auto_refresh()``：只重载本地连接清单，不探测远端库；
- ``refresh_theme()``：主题切换时重设 Treeview 斑马纹、编辑器与 DDL 语法着色。

安全边界：库操作全部在 worker 线程并经 ``QueueDrainer`` 回主线程；密码只经对话框
内存传入 facade，不写日志、不进命令行；写路径仅在连接为读写模式时开放（ADR 47），
只开放 DML（INSERT / UPDATE / DELETE），DDL 不开放；每次写入先落审计再执行（ADR 28）。
"""
from __future__ import annotations

import datetime
import os
import queue
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from core.db import facade
from core.db.base import ACCESS_READONLY, ACCESS_READWRITE, DriverError
from core.i18n import t

from . import theme
from . import widgets as w
from .db_editor import (
    SqlEditorPane,
    apply_sql_highlight,
    configure_sql_text_theme,
)
from .db_sql_utils import (
    export_rows_csv,
    format_row_insert,
    format_row_json,
    format_row_tsv,
    generate_sql,
    sort_rows,
)
from .layout import scrolled_frame
from .window_utils import QueueDrainer, bind_context_menu, fit_window, work_area

_BUSY_TIMEOUT = 60.0
_DEFAULT_PAGE = 100
_PAGE_SIZES = ("100", "200", "500")
# 会改库的动作：失败时不自动重跑（多语句可能已部分执行），只引导先信任 SSH 主机指纹
_WRITE_ACTIONS = frozenset({"sql_batch", "row_update", "row_delete"})

# 筛选控件：展示名 → facade DSL 算子（底层仍走 col=op:value）
_FILTER_OPS: tuple[tuple[str, str], ...] = (
    ("等于", "eq"),
    ("不等于", "ne"),
    ("包含", "like"),
    ("为空", "isnull"),
    ("非空", "notnull"),
)
_FILTER_OP_BY_LABEL = {lab: op for lab, op in _FILTER_OPS}
_NULL_OPS = frozenset({"isnull", "notnull"})


class DbPanel(ttk.Frame):
    """SQLyog 风格数据库连接、多标签 SQL 编辑器与只读浏览面板。"""

    def __init__(self, master, notify):
        super().__init__(master, padding=8)
        self.notify = notify
        self._queue: queue.Queue = queue.Queue()
        self._busy = False
        self._busy_since = 0.0
        self._connections: list[dict] = []
        self._selected: dict | None = None
        self._database = tk.StringVar(value="")
        self._current_table = ""
        self._tree_filter = tk.StringVar(value="")

        # 对象浏览器缓存（按 (cid, db) 存表清单，按 (cid, db, tbl) 存结构缓存）
        self._node_meta: dict[str, dict] = {}
        self._tables_cache: dict[tuple[str, str], list[dict]] = {}
        self._table_info_cache: dict[tuple[str, str, str], dict] = {}

        # 表数据筛选与结果集状态
        self._filter_col = tk.StringVar(value="")
        self._filter_op = tk.StringVar(value=t("等于"))
        self._filter_val = tk.StringVar(value="")
        self._page_size_var = tk.StringVar(value=str(_DEFAULT_PAGE))
        self._status = tk.StringVar(value=t("就绪"))
        self._grid_info = tk.StringVar(value="")
        self._offset = 0
        self._has_more = False
        self._grid_mode = "table"  # "table" | "sql"
        self._grid_columns: list[str] = []
        self._grid_rows: list[list] = []
        self._sort_col: str | None = None
        self._sort_desc = False
        self._ctx_row_iid: str = ""
        self._ctx_col_idx: int = 0

        # 消息历史
        self._msg_sql_by_iid: dict[str, str] = {}

        # 审计页延迟加载
        self._audit_tab_index: int | None = None
        self._audit_loaded = False

        self._build()
        self._drainer = QueueDrainer(
            self, self._queue, self._on_bg_item,
            active_ms=80, idle_ms=400,
        )
        self._drainer.start()
        self.reload()

    # ------------------------------------------------------------------ #
    # 界面构建（SQLyog 三区布局：左对象树 + 右上多标签编辑器 + 右下多页签结果）
    # ------------------------------------------------------------------ #
    def _build(self) -> None:
        header = w.PageHeader(
            self, title=t("数据库"),
            subtitle=t("连接清单与浏览（MySQL / SQLite）；默认只读，可切换为读写模式"),
        )
        ttk.Label(header.actions, textvariable=self._status,
                  style="PageSub.TLabel").pack(side="left",
                                               padx=(0, theme.PAD_SM))
        tb = w.Toolbar(
            self,
            primary=[{"text": t("新增连接"), "command": self._on_add}],
            secondary=[
                {"text": t("编辑"), "command": self._on_edit},
                {"text": t("测试连接"), "command": self._on_test},
                {"text": t("刷新"), "command": self.reload},
            ],
            overflow=[{"text": t("删除"), "command": self._on_remove}],
        )
        (self.btn_add, self.btn_edit, self.btn_test,
         self.btn_reload) = tb.buttons

        body = ttk.PanedWindow(self, orient="horizontal")
        body.pack(fill="both", expand=True, pady=(theme.PAD_SM, 0))

        # ---- 左侧：SQLyog 对象浏览器 ----
        left = ttk.Frame(body)
        body.add(left, weight=1)
        lhead = ttk.Frame(left)
        lhead.pack(fill="x")
        ttk.Label(lhead, text=t("对象浏览器"),
                  style="Section.TLabel").pack(side="left")
        self._ccount = ttk.Label(lhead, text="", style="CardDim.TLabel")
        self._ccount.pack(side="right")

        # 表 / 视图快速过滤框
        srow = ttk.Frame(left)
        srow.pack(fill="x", pady=(theme.PAD_XS, theme.PAD_XS))
        self._tree_filter_entry = ttk.Entry(
            srow, textvariable=self._tree_filter,
        )
        self._tree_filter_entry.pack(side="left", fill="x", expand=True)
        self._tree_filter_entry.bind("<Escape>", lambda _e: self._tree_filter.set(""))
        ttk.Button(
            srow, text="×", width=2, style="Toolbar.TButton",
            command=lambda: self._tree_filter.set(""),
        ).pack(side="left", padx=(theme.PAD_XS, 0))
        self._tree_filter.trace_add("write", lambda *_a: self._apply_tree_filter())

        owrap = ttk.Frame(left)
        owrap.pack(fill="both", expand=True)
        self._otree = ttk.Treeview(
            owrap, columns=("meta",),
            show="tree headings", selectmode="browse", height=18,
        )
        self._otree.heading("#0", text=t("对象"))
        self._otree.heading("meta", text=t("信息"))
        self._otree.column("#0", width=180, minwidth=120)
        self._otree.column("meta", width=130, stretch=False, anchor="e")
        osb = ttk.Scrollbar(owrap, orient="vertical", command=self._otree.yview)
        osb.pack(side="right", fill="y")
        self._otree.configure(yscrollcommand=osb.set)
        self._otree.pack(side="left", fill="both", expand=True)

        self._otree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self._otree.bind("<<TreeviewOpen>>", self._on_tree_open)
        self._otree.bind("<Double-1>", self._on_tree_double_click)
        bind_context_menu(self._otree, self._on_tree_right_click)
        self._tree_menu = tk.Menu(self._otree, tearoff=0)

        # ---- 右侧：上下分栏（上：多标签 SQL 编辑器；下：结果 / 结构 / 消息 / 审计） ----
        right = ttk.PanedWindow(body, orient="vertical")
        body.add(right, weight=3)

        self._editor = SqlEditorPane(
            right,
            on_run_statements=self._run_sql_statements,
            on_status=lambda msg: self._status.set(msg),
        )
        right.add(self._editor, weight=2)

        bottom = ttk.Frame(right)
        right.add(bottom, weight=3)

        self._nb = ttk.Notebook(bottom)
        self._nb.pack(fill="both", expand=True)
        self._nb.bind("<<NotebookTabChanged>>", self._on_detail_tab)

        # ---- 结果页签 1：结果 / 表数据 ----
        data_tab = ttk.Frame(self._nb, padding=4)
        self._nb.add(data_tab, text=t("结果 / 数据"))

        frow = ttk.Frame(data_tab)
        frow.pack(fill="x")
        ttk.Label(frow, text=t("筛选"), style="PageSub.TLabel").pack(side="left")
        self._filter_col_cb = ttk.Combobox(
            frow, textvariable=self._filter_col, width=14, state="readonly",
        )
        self._filter_col_cb.pack(side="left", padx=(theme.PAD_XS, theme.PAD_XS))
        self._filter_op_cb = ttk.Combobox(
            frow, textvariable=self._filter_op, width=8, state="readonly",
            values=[lab for lab, _op in _FILTER_OPS],
        )
        self._filter_op_cb.pack(side="left", padx=(0, theme.PAD_XS))
        self._filter_op_cb.bind(
            "<<ComboboxSelected>>", lambda _e: self._sync_filter_value_state())
        self._filter_val_entry = ttk.Entry(
            frow, textvariable=self._filter_val, width=16)
        self._filter_val_entry.pack(
            side="left", padx=(0, theme.PAD_SM), fill="x", expand=True)
        self._filter_val_entry.bind("<Return>", lambda _e: self._load_rows())
        self._filter_val_entry.bind("<Escape>", lambda _e: self._filter_val.set(""))
        ttk.Button(frow, text=t("查询"), command=self._load_rows,
                   style="Accent.TButton").pack(side="left")
        ttk.Button(frow, text=t("清除"), command=self._clear_filter,
                   style="Toolbar.TButton").pack(
                       side="left", padx=(theme.PAD_XS, 0))
        ttk.Label(frow, text=t("每页"), style="PageSub.TLabel").pack(
            side="left", padx=(theme.PAD_SM, theme.PAD_XS))
        self._page_cb = ttk.Combobox(
            frow, textvariable=self._page_size_var, values=_PAGE_SIZES,
            width=5, state="readonly",
        )
        self._page_cb.pack(side="left")
        ttk.Button(frow, text=t("导出 CSV"), command=self._export_csv,
                   style="Toolbar.TButton").pack(
                       side="left", padx=(theme.PAD_SM, 0))

        dwrap = ttk.Frame(data_tab)
        dwrap.pack(fill="both", expand=True, pady=(theme.PAD_XS, 0))
        self._dtree = ttk.Treeview(dwrap, show="headings", height=10)
        dsb_y = ttk.Scrollbar(dwrap, orient="vertical", command=self._dtree.yview)
        dsb_x = ttk.Scrollbar(dwrap, orient="horizontal", command=self._dtree.xview)
        self._dtree.configure(yscrollcommand=dsb_y.set, xscrollcommand=dsb_x.set)
        dsb_y.pack(side="right", fill="y")
        dsb_x.pack(side="bottom", fill="x")
        self._dtree.pack(side="left", fill="both", expand=True)
        self._dtree.bind("<Double-1>", self._on_grid_double_click)
        bind_context_menu(self._dtree, self._on_grid_right_click)

        self._grid_menu = tk.Menu(self._dtree, tearoff=0)
        # 行级写操作：下标 0 / 1 固定，由 _sync_row_ops_state 统一启停
        self._grid_menu.add_command(
            label=t("编辑所选行…"), command=self._on_row_edit, state="disabled")
        self._grid_menu.add_command(
            label=t("删除所选行…"), command=self._on_row_delete, state="disabled")
        self._grid_menu.add_separator()
        self._grid_menu.add_command(
            label=t("复制单元格"), command=self._copy_ctx_cell)
        self._grid_menu.add_command(
            label=t("复制整行 (TSV)"), command=self._copy_ctx_row_tsv)
        self._grid_menu.add_command(
            label=t("复制整行 (JSON)"), command=self._copy_ctx_row_json)
        self._grid_menu.add_command(
            label=t("复制为 INSERT 语句"), command=self._copy_ctx_row_insert)
        self._grid_menu.add_command(
            label=t("查看完整内容"), command=self._view_ctx_cell)
        self._grid_menu.add_separator()
        self._grid_menu.add_command(
            label=t("导出全部为 CSV…"), command=self._export_csv)

        pager = ttk.Frame(data_tab)
        pager.pack(fill="x", pady=(theme.PAD_XS, 0))
        ttk.Label(pager, textvariable=self._grid_info,
                  style="PageSub.TLabel").pack(side="left")
        self.btn_next = ttk.Button(pager, text=t("下一页 ▶"), state="disabled",
                                   command=lambda: self._page(1))
        self.btn_next.pack(side="right")
        self.btn_prev = ttk.Button(pager, text=t("◀ 上一页"), state="disabled",
                                   command=lambda: self._page(-1))
        self.btn_prev.pack(side="right", padx=(0, theme.PAD_XS))
        # 行级写操作：仅读写模式 + 表数据 + 有主键时可用（见 _sync_row_ops_state）
        self.btn_row_delete = ttk.Button(
            pager, text=t("删除所选行"), state="disabled",
            style="DangerOutline.TButton", command=self._on_row_delete)
        self.btn_row_delete.pack(side="right", padx=(0, theme.PAD_SM))
        self.btn_row_edit = ttk.Button(
            pager, text=t("编辑所选行"), state="disabled",
            style="Toolbar.TButton", command=self._on_row_edit)
        self.btn_row_edit.pack(side="right", padx=(0, theme.PAD_XS))

        # ---- 结果页签 2：结构 / 索引 / DDL ----
        struct_tab = ttk.Frame(self._nb, padding=4)
        self._nb.add(struct_tab, text=t("结构 / DDL"))
        spane = ttk.PanedWindow(struct_tab, orient="vertical")
        spane.pack(fill="both", expand=True)

        # 上：列 + 索引（水平分栏）
        scols_pane = ttk.PanedWindow(spane, orient="horizontal")
        spane.add(scols_pane, weight=3)

        col_frame = ttk.Frame(scols_pane)
        scols_pane.add(col_frame, weight=3)
        ttk.Label(col_frame, text=t("列定义"),
                  style="Section.TLabel").pack(anchor="w")
        cwrap = ttk.Frame(col_frame)
        cwrap.pack(fill="both", expand=True)
        self._coltree = ttk.Treeview(
            cwrap,
            columns=("type", "null", "pk", "default", "extra"),
            show="tree headings", height=8,
        )
        self._coltree.heading("#0", text=t("列名"))
        self._coltree.heading("type", text=t("类型"))
        self._coltree.heading("null", text=t("可空"))
        self._coltree.heading("pk", text="PK")
        self._coltree.heading("default", text=t("默认"))
        self._coltree.heading("extra", text=t("额外"))
        self._coltree.column("#0", width=115)
        self._coltree.column("type", width=115)
        self._coltree.column("null", width=45, stretch=False)
        self._coltree.column("pk", width=36, stretch=False)
        self._coltree.column("default", width=90)
        self._coltree.column("extra", width=80)
        csb = ttk.Scrollbar(cwrap, orient="vertical", command=self._coltree.yview)
        csb.pack(side="right", fill="y")
        self._coltree.configure(yscrollcommand=csb.set)
        self._coltree.pack(side="left", fill="both", expand=True)

        idx_frame = ttk.Frame(scols_pane)
        scols_pane.add(idx_frame, weight=2)
        ttk.Label(idx_frame, text=t("索引"),
                  style="Section.TLabel").pack(anchor="w")
        iwrap = ttk.Frame(idx_frame)
        iwrap.pack(fill="both", expand=True)
        self._idxtree = ttk.Treeview(
            iwrap,
            columns=("column", "unique", "type"),
            show="tree headings", height=8,
        )
        self._idxtree.heading("#0", text=t("索引名"))
        self._idxtree.heading("column", text=t("列名"))
        self._idxtree.heading("unique", text=t("唯一"))
        self._idxtree.heading("type", text=t("类型"))
        self._idxtree.column("#0", width=115)
        self._idxtree.column("column", width=95)
        self._idxtree.column("unique", width=45, stretch=False)
        self._idxtree.column("type", width=65, stretch=False)
        isb = ttk.Scrollbar(iwrap, orient="vertical", command=self._idxtree.yview)
        isb.pack(side="right", fill="y")
        self._idxtree.configure(yscrollcommand=isb.set)
        self._idxtree.pack(side="left", fill="both", expand=True)

        # 下：DDL 预览
        ddl_frame = ttk.Frame(spane)
        spane.add(ddl_frame, weight=2)
        dhead = ttk.Frame(ddl_frame)
        dhead.pack(fill="x")
        ttk.Label(dhead, text=t("建表 DDL"),
                  style="Section.TLabel").pack(side="left")
        ttk.Button(dhead, text=t("复制 DDL"), style="Toolbar.TButton",
                   command=self._copy_ddl).pack(side="right")
        ddl_wrap = ttk.Frame(ddl_frame)
        ddl_wrap.pack(fill="both", expand=True, pady=(theme.PAD_XS, 0))
        self._ddl_text = tk.Text(
            ddl_wrap, wrap="none", font=theme.mono(9), height=6,
            relief="flat", borderwidth=1, highlightthickness=1,
            padx=6, pady=4, state="disabled",
        )
        ddlsb_y = ttk.Scrollbar(ddl_wrap, orient="vertical",
                                command=self._ddl_text.yview)
        ddlsb_x = ttk.Scrollbar(ddl_wrap, orient="horizontal",
                                command=self._ddl_text.xview)
        self._ddl_text.configure(yscrollcommand=ddlsb_y.set,
                                 xscrollcommand=ddlsb_x.set)
        ddlsb_y.pack(side="right", fill="y")
        ddlsb_x.pack(side="bottom", fill="x")
        self._ddl_text.pack(side="left", fill="both", expand=True)

        # ---- 结果页签 3：消息 / 执行历史 ----
        msg_tab = ttk.Frame(self._nb, padding=4)
        self._nb.add(msg_tab, text=t("消息 / 历史"))
        mwrap = ttk.Frame(msg_tab)
        mwrap.pack(fill="both", expand=True)
        self._msgtree = ttk.Treeview(
            mwrap,
            columns=("ctx", "status", "rows", "ms", "detail"),
            show="tree headings", height=10,
        )
        self._msgtree.heading("#0", text=t("时间"))
        self._msgtree.heading("ctx", text=t("连接 / 库"))
        self._msgtree.heading("status", text=t("状态"))
        self._msgtree.heading("rows", text=t("行数"))
        self._msgtree.heading("ms", text=t("耗时"))
        self._msgtree.heading("detail", text=t("SQL / 消息"))
        self._msgtree.column("#0", width=78, stretch=False)
        self._msgtree.column("ctx", width=130)
        self._msgtree.column("status", width=58, stretch=False)
        self._msgtree.column("rows", width=58, stretch=False, anchor="e")
        self._msgtree.column("ms", width=70, stretch=False, anchor="e")
        self._msgtree.column("detail", width=360)
        msb = ttk.Scrollbar(mwrap, orient="vertical", command=self._msgtree.yview)
        msb.pack(side="right", fill="y")
        self._msgtree.configure(yscrollcommand=msb.set)
        self._msgtree.pack(side="left", fill="both", expand=True)
        self._msgtree.bind("<Double-1>", self._on_msg_double_click)
        bind_context_menu(self._msgtree, self._on_msg_right_click)

        self._msg_menu = tk.Menu(self._msgtree, tearoff=0)
        self._msg_menu.add_command(
            label=t("载入到编辑器"), command=self._load_msg_to_editor)
        self._msg_menu.add_command(
            label=t("复制 SQL"), command=self._copy_msg_sql)
        self._msg_menu.add_separator()
        self._msg_menu.add_command(
            label=t("清空消息"), command=self._clear_messages)

        # ---- 结果页签 4：审计 ----
        audit_tab = ttk.Frame(self._nb, padding=4)
        self._nb.add(audit_tab, text=t("审计"))
        self._audit_tab_index = self._nb.index("end") - 1
        self._audit_body = ttk.Frame(audit_tab)
        self._audit_body.pack(fill="both", expand=True)
        self._atree = ttk.Treeview(
            self._audit_body,
            columns=("kind", "conn", "result", "preview"),
            show="tree headings", height=10,
        )
        self._atree.heading("#0", text=t("时间"))
        self._atree.heading("kind", text=t("类型"))
        self._atree.heading("conn", text=t("连接"))
        self._atree.heading("result", text=t("结果"))
        self._atree.heading("preview", text=t("摘要"))
        self._atree.column("#0", width=140)
        self._atree.column("kind", width=100)
        self._atree.column("conn", width=100)
        self._atree.column("result", width=60, stretch=False)
        self._atree.column("preview", width=200)
        self._audit_empty = w.EmptyState(
            self._audit_body,
            title=t("还没有写操作记录"),
            hint=t("读写模式下的增删改会记录在这里（只读查询不记录）。"),
        )
        self._audit_empty.show()
        ttk.Button(audit_tab, text=t("刷新审计"), command=self._load_audit,
                   style="Toolbar.TButton").pack(anchor="e", pady=(theme.PAD_XS, 0))

        self.refresh_theme()

    # ------------------------------------------------------------------ #
    # 生命周期与主题钩子
    # ------------------------------------------------------------------ #
    def auto_refresh(self) -> None:
        """定时刷新空操作：避免周期性重建对象树导致已展开节点缩回，由用户手动刷新。"""
        return

    def focus_search(self) -> None:
        """Cmd/Ctrl+F 聚焦对象浏览器过滤框。"""
        entry = getattr(self, "_tree_filter_entry", None)
        if entry is not None and entry.winfo_exists():
            entry.focus_set()
            entry.selection_range(0, "end")

    def refresh_theme(self) -> None:
        for tree in (getattr(self, "_otree", None),
                     getattr(self, "_dtree", None),
                     getattr(self, "_coltree", None),
                     getattr(self, "_idxtree", None),
                     getattr(self, "_msgtree", None),
                     getattr(self, "_atree", None)):
            if tree is None:
                continue
            tree.tag_configure("odd", background=theme.ROW_ALT)
        if getattr(self, "_otree", None) is not None:
            # 读写连接在对象树里标红，和只读连接一眼可分（ADR 47）
            self._otree.tag_configure("rw", foreground=theme.ERR)
        if getattr(self, "_msgtree", None) is not None:
            self._msgtree.tag_configure("ok", foreground=theme.OK)
            self._msgtree.tag_configure("err", foreground=theme.ERR)
        if getattr(self, "_ddl_text", None) is not None:
            configure_sql_text_theme(self._ddl_text)
            apply_sql_highlight(self._ddl_text)
        if getattr(self, "_editor", None) is not None:
            self._editor.refresh_theme()

    def reload(self) -> None:
        """重载本地连接清单（不探测远端库）。"""
        try:
            out = facade.list_connections()
        except Exception as e:  # noqa: BLE001
            self.notify(str(e), "error")
            return
        self._connections = list(out.get("connections") or [])
        self._render_connections()
        self._status.set(t("已加载 {n} 个连接", n=len(self._connections)))

    # ------------------------------------------------------------------ #
    # 对象浏览器：连接 → 数据库 → 表/视图 → 列 / 索引
    # ------------------------------------------------------------------ #
    def _conn_iid(self, cid: str) -> str:
        return f"conn:{cid}"

    def _db_iid(self, cid: str, db: str) -> str:
        return f"db:{cid}:{db}"

    def _tbl_iid(self, cid: str, db: str, table: str) -> str:
        return f"tbl:{cid}:{db}:{table}"

    def _render_connections(self) -> None:
        keep_cid = str(self._selected["id"]) if self._selected else ""
        self._otree.delete(*self._otree.get_children())
        self._node_meta.clear()
        self._tables_cache.clear()
        self._table_info_cache.clear()

        for c in self._connections:
            cid = str(c["id"])
            iid = self._conn_iid(cid)
            engine = (c.get("engine") or "").lower()
            eng_tag = f"{engine}+ssh" if (engine == "mysql" and c.get("ssh_enabled")) else engine
            rw = facade.access_mode_of(c) == ACCESS_READWRITE
            label = c.get("name") or cid
            self._node_meta[iid] = {"kind": "conn", "cid": cid, "conn": c}
            self._otree.insert(
                "", "end", iid=iid,
                text=f"⚠ {label}" if rw else label,
                values=(f"{eng_tag} · {t('读写') if rw else t('只读')}",),
                tags=("rw",) if rw else (),
            )
            # 放一个占位子节点，使节点显示可展开箭头
            ph = f"ph:{iid}"
            self._node_meta[ph] = {"kind": "placeholder", "parent": iid}
            self._otree.insert(iid, "end", iid=ph, text=t("展开以加载…"))

        self._ccount.configure(text=str(len(self._connections)))
        if keep_cid and self._otree.exists(self._conn_iid(keep_cid)):
            self._otree.selection_set(self._conn_iid(keep_cid))
            self._sync_context_from_node(self._conn_iid(keep_cid))
        elif self._connections:
            first_iid = self._conn_iid(str(self._connections[0]["id"]))
            self._otree.selection_set(first_iid)
            self._sync_context_from_node(first_iid)
        else:
            self._selected = None
            self._database.set("")
            self._current_table = ""
            self._update_context_label()

    def _find_conn(self, cid: str) -> dict | None:
        return next((c for c in self._connections if str(c["id"]) == cid), None)

    def _sync_context_from_node(self, iid: str) -> None:
        meta = self._node_meta.get(iid) or {}
        kind = meta.get("kind")
        cid = meta.get("cid")
        if cid:
            self._selected = self._find_conn(cid)
        if kind == "conn":
            conn = self._selected or {}
            if conn.get("engine") == "sqlite":
                self._database.set("main")
            else:
                self._database.set(conn.get("database") or "")
            self._current_table = ""
        elif kind == "db":
            self._database.set(meta.get("db") or "")
            self._current_table = ""
        elif kind in ("table", "col_grp", "idx_grp", "col", "idx"):
            self._database.set(meta.get("db") or "")
            self._current_table = meta.get("table") or ""
        self._update_context_label()

    def _update_context_label(self) -> None:
        # 访问模式徽标与行级写入按钮随当前连接联动（ADR 47）
        self._editor.set_access(self._selected_is_rw())
        self._sync_row_ops_state()
        if self._selected is None:
            self._editor.set_context(t("未选择连接"))
            return
        name = self._selected.get("name") or self._selected.get("id")
        eng = self._selected.get("engine") or ""
        db = self._database.get().strip()
        ctx = f"{name} ({eng})"
        if db:
            ctx += f" / {db}"
        self._editor.set_context(ctx)

    def _selected_is_rw(self) -> bool:
        return self._selected is not None and facade.access_mode_of(self._selected) == ACCESS_READWRITE

    def _row_ops_available(self) -> bool:
        """行级写入只在：读写连接 + 表数据页 + 该表有主键 时可用（无主键无法安全定位行）。"""
        if not self._selected_is_rw() or self._grid_mode != "table" or not self._current_table:
            return False
        key = (str(self._selected["id"]), self._database.get().strip(), self._current_table)
        info = self._table_info_cache.get(key) or {}
        return any(c.get("primary_key") for c in info.get("columns") or [])

    def _sync_row_ops_state(self) -> None:
        state = "normal" if self._row_ops_available() else "disabled"
        for name in ("btn_row_edit", "btn_row_delete"):
            btn = getattr(self, name, None)
            if btn is not None:
                btn.configure(state=state)
        menu = getattr(self, "_grid_menu", None)
        if menu is not None:
            menu.entryconfigure(0, state=state)
            menu.entryconfigure(1, state=state)

    def _on_tree_select(self, _event=None) -> None:
        sel = self._otree.selection()
        if not sel:
            return
        self._sync_context_from_node(sel[0])

    def _on_tree_open(self, _event=None) -> None:
        focus = self._otree.focus()
        if not focus:
            return
        meta = self._node_meta.get(focus) or {}
        children = self._otree.get_children(focus)
        has_placeholder = (
            len(children) == 1
            and (self._node_meta.get(children[0]) or {}).get("kind") == "placeholder"
        )
        if not has_placeholder:
            return
        kind = meta.get("kind")
        self._sync_context_from_node(focus)
        if kind == "conn":
            self._load_databases_for_conn(meta["cid"])
        elif kind == "db":
            self._load_tables_for_db(meta["cid"], meta["db"])
        elif kind in ("col_grp", "idx_grp"):
            self._load_table_info_for_tree(meta["cid"], meta["db"], meta["table"])

    def _on_tree_double_click(self, event) -> None:
        iid = self._otree.identify_row(event.y)
        if not iid:
            return
        meta = self._node_meta.get(iid) or {}
        kind = meta.get("kind")
        self._sync_context_from_node(iid)
        if kind == "table":
            self._open_table(meta["cid"], meta["db"], meta["table"], switch_to=0)

    def _on_tree_right_click(self, event) -> None:
        iid = self._otree.identify_row(event.y)
        if not iid:
            return
        self._otree.selection_set(iid)
        self._sync_context_from_node(iid)
        meta = self._node_meta.get(iid) or {}
        kind = meta.get("kind")

        self._tree_menu.delete(0, "end")
        if kind == "conn":
            cid = meta["cid"]
            self._tree_menu.add_command(
                label=t("测试连接"), command=self._on_test)
            self._tree_menu.add_command(
                label=t("刷新数据库"),
                command=lambda: self._load_databases_for_conn(cid))
            self._tree_menu.add_separator()
            self._tree_menu.add_command(
                label=t("编辑"), command=self._on_edit)
            self._tree_menu.add_command(
                label=t("删除"), command=self._on_remove)
        elif kind == "db":
            cid, db = meta["cid"], meta["db"]
            self._tree_menu.add_command(
                label=t("刷新表"),
                command=lambda: self._load_tables_for_db(cid, db))
            self._tree_menu.add_command(
                label=t("新建查询标签"),
                command=lambda: self._editor.new_tab(title=db))
        elif kind == "table":
            cid, db, tbl = meta["cid"], meta["db"], meta["table"]
            self._tree_menu.add_command(
                label=t("打开表数据"),
                command=lambda: self._open_table(cid, db, tbl, switch_to=0))
            self._tree_menu.add_command(
                label=t("查看结构 / DDL"),
                command=lambda: self._open_table(cid, db, tbl, switch_to=1))
            self._tree_menu.add_separator()
            self._tree_menu.add_command(
                label=t("生成 SELECT 语句"),
                command=lambda: self._insert_table_sql("select", cid, db, tbl))
            self._tree_menu.add_command(
                label=t("生成 COUNT(*) 语句"),
                command=lambda: self._insert_table_sql("count", cid, db, tbl))
            self._tree_menu.add_command(
                label=t("生成 INSERT 模板"),
                command=lambda: self._insert_table_sql("insert", cid, db, tbl))
            self._tree_menu.add_command(
                label=t("生成 EXPLAIN 语句"),
                command=lambda: self._insert_table_sql("explain", cid, db, tbl))
            self._tree_menu.add_separator()
            self._tree_menu.add_command(
                label=t("复制表名"),
                command=lambda: self._copy_text(tbl, t("已复制表名：{name}", name=tbl)))
            self._tree_menu.add_command(
                label=t("刷新表"),
                command=lambda: self._load_tables_for_db(cid, db))
        else:
            return

        try:
            self._tree_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._tree_menu.grab_release()

    def _apply_tree_filter(self) -> None:
        """按过滤关键字实时重新渲染所有已加载数据库的表节点。"""
        for (cid, db), tables in list(self._tables_cache.items()):
            self._populate_db_tables(cid, db, tables)

    def _populate_conn_databases(self, cid: str, names: list[str]) -> None:
        conn_iid = self._conn_iid(cid)
        if not self._otree.exists(conn_iid):
            return
        for ch in self._otree.get_children(conn_iid):
            self._otree.delete(ch)
        for db in names:
            db_iid = self._db_iid(cid, db)
            self._node_meta[db_iid] = {"kind": "db", "cid": cid, "db": db}
            self._otree.insert(conn_iid, "end", iid=db_iid, text=db,
                               values=(t("库"),))
            ph = f"ph:{db_iid}"
            self._node_meta[ph] = {"kind": "placeholder", "parent": db_iid}
            self._otree.insert(db_iid, "end", iid=ph, text=t("展开以加载…"))
        self._otree.item(conn_iid, open=True)

    def _populate_db_tables(self, cid: str, db: str, tables: list[dict]) -> None:
        db_iid = self._db_iid(cid, db)
        if not self._otree.exists(db_iid):
            return
        kw = self._tree_filter.get().strip().lower()
        for ch in self._otree.get_children(db_iid):
            self._otree.delete(ch)
        shown = 0
        for tbl in tables:
            name = tbl.get("name") or ""
            if kw and kw not in name.lower():
                continue
            shown += 1
            kind = tbl.get("kind") or "table"
            rows = tbl.get("rows_approx")
            meta_txt = (t("视图") if kind == "view" else "")
            if rows is not None:
                meta_txt = f"{meta_txt} {rows}".strip() if meta_txt else str(rows)
            tbl_iid = self._tbl_iid(cid, db, name)
            self._node_meta[tbl_iid] = {
                "kind": "table", "cid": cid, "db": db, "table": name,
                "table_kind": kind,
            }
            self._otree.insert(db_iid, "end", iid=tbl_iid, text=name,
                               values=(meta_txt,))
            # 列 / 索引 懒加载分组节点
            col_grp = f"col_grp:{cid}:{db}:{name}"
            idx_grp = f"idx_grp:{cid}:{db}:{name}"
            self._node_meta[col_grp] = {
                "kind": "col_grp", "cid": cid, "db": db, "table": name,
            }
            self._node_meta[idx_grp] = {
                "kind": "idx_grp", "cid": cid, "db": db, "table": name,
            }
            self._otree.insert(tbl_iid, "end", iid=col_grp, text=t("列"))
            self._otree.insert(tbl_iid, "end", iid=idx_grp, text=t("索引"))
            for grp in (col_grp, idx_grp):
                ph = f"ph:{grp}"
                self._node_meta[ph] = {"kind": "placeholder", "parent": grp}
                self._otree.insert(grp, "end", iid=ph, text=t("展开以加载…"))
        self._otree.item(db_iid, open=True)
        # 顺手在库节点右侧标出表数
        self._otree.item(db_iid, values=(t("{n} 表", n=shown),))

    def _populate_table_children(self, cid: str, db: str, table: str,
                                 info: dict) -> None:
        col_grp = f"col_grp:{cid}:{db}:{table}"
        idx_grp = f"idx_grp:{cid}:{db}:{table}"
        if self._otree.exists(col_grp):
            for ch in self._otree.get_children(col_grp):
                self._otree.delete(ch)
            for col in info.get("columns") or []:
                cname = col.get("name") or ""
                ctype = col.get("type") or ""
                pk = " PK" if col.get("primary_key") else ""
                ciid = f"col:{cid}:{db}:{table}:{cname}"
                self._node_meta[ciid] = {
                    "kind": "col", "cid": cid, "db": db, "table": table,
                    "column": cname,
                }
                self._otree.insert(col_grp, "end", iid=ciid,
                                   text=f"{cname}{pk}", values=(ctype,))
        if self._otree.exists(idx_grp):
            for ch in self._otree.get_children(idx_grp):
                self._otree.delete(ch)
            for i, idx in enumerate(info.get("indexes") or []):
                iname = idx.get("name") or ""
                icol = idx.get("column") or ""
                uniq = " U" if idx.get("unique") else ""
                iiid = f"idx:{cid}:{db}:{table}:{i}:{iname}"
                self._node_meta[iiid] = {
                    "kind": "idx", "cid": cid, "db": db, "table": table,
                }
                self._otree.insert(idx_grp, "end", iid=iiid,
                                   text=f"{iname}{uniq}", values=(icol,))

    # ------------------------------------------------------------------ #
    # 连接 CRUD
    # ------------------------------------------------------------------ #
    def _require_conn(self) -> dict | None:
        if self._selected is None:
            self.notify(t("请先选择一个连接"), "error")
            return None
        return self._selected

    def _confirm_readwrite(self, name: str, new_mode: str | None, *,
                           previous_mode: str) -> bool:
        """从只读切到读写（或新建为读写）前的显式确认；其它情况直接放行（ADR 47）。"""
        if new_mode != ACCESS_READWRITE or previous_mode == ACCESS_READWRITE:
            return True
        return messagebox.askyesno(
            t("切换为读写模式"),
            t("连接「{name}」将允许 INSERT / UPDATE / DELETE 直接修改数据库。\n"
              "每次写入都会先记录审计；无 WHERE 的整表删改需二次确认。\n\n"
              "确认切换为读写模式？", name=name),
            icon="warning",
            parent=self.winfo_toplevel(),
        )

    def _on_add(self) -> None:
        data = connection_dialog(self, None)
        if data is None:
            return
        password = data.pop("password", "")
        ssh_password = data.pop("ssh_password", "")
        ssh_passphrase = data.pop("ssh_passphrase", "")
        if not self._confirm_readwrite(data.get("name") or "", data.get("access_mode"),
                                       previous_mode=ACCESS_READONLY):
            return
        try:
            out = facade.add_connection(
                data,
                password=password,
                ssh_password=ssh_password,
                ssh_passphrase=ssh_passphrase,
                confirm=True,  # UI 已确认（上一步）；facade 仍会校验
            )
        except (ValueError, KeyError) as e:
            self.notify(str(e), "error")
            return
        self.reload()
        cid = str(out["connection"]["id"])
        ciid = self._conn_iid(cid)
        if self._otree.exists(ciid):
            self._otree.selection_set(ciid)
            self._sync_context_from_node(ciid)
        self._status.set(t("已新增连接：{name}", name=out["connection"]["name"]))

    def _on_edit(self) -> None:
        conn = self._require_conn()
        if conn is None:
            return
        data = connection_dialog(self, conn)
        if data is None:
            return
        password = data.pop("password", None)
        ssh_password = data.pop("ssh_password", None)
        ssh_passphrase = data.pop("ssh_passphrase", None)
        if not self._confirm_readwrite(conn.get("name") or "", data.get("access_mode"),
                                       previous_mode=facade.access_mode_of(conn)):
            return
        try:
            out = facade.update_connection(
                conn["id"], data,
                password=password if password is not None else None,
                ssh_password=ssh_password if ssh_password is not None else None,
                ssh_passphrase=ssh_passphrase if ssh_passphrase is not None else None,
                confirm=True,  # UI 已确认（上一步）；facade 仍会校验
            )
        except (ValueError, KeyError) as e:
            self.notify(str(e), "error")
            return
        self.reload()
        self._status.set(t("已更新连接：{name}", name=out["connection"]["name"]))

    def _on_remove(self) -> None:
        conn = self._require_conn()
        if conn is None:
            return
        if not messagebox.askyesno(
                t("删除连接"),
                t("确定删除连接 {name}？", name=conn.get("name")),
                parent=self.winfo_toplevel()):
            return
        try:
            facade.remove_connection(conn["id"], yes=True)
        except (ValueError, KeyError) as e:
            self.notify(str(e), "error")
            return
        self._selected = None
        self.reload()
        self._clear_grid()
        self._clear_structure()
        self._status.set(t("已删除连接"))

    def _on_test(self) -> None:
        conn = self._require_conn()
        if conn is None:
            return
        self._status.set(t("正在测试连接…"))
        self._start_bg("test", {"cid": str(conn["id"])})

    # ------------------------------------------------------------------ #
    # 对象与数据加载动作
    # ------------------------------------------------------------------ #
    def _load_databases_for_conn(self, cid: str) -> None:
        conn = self._find_conn(cid)
        if conn is None:
            return
        if conn.get("engine") == "sqlite":
            self._populate_conn_databases(cid, ["main"])
            self._load_tables_for_db(cid, "main")
            return
        self._start_bg("databases", {"cid": cid})

    def _load_tables_for_db(self, cid: str, db: str) -> None:
        self._start_bg("tables", {"cid": cid, "database": db})

    def _load_table_info_for_tree(self, cid: str, db: str, table: str) -> None:
        cached = self._table_info_cache.get((cid, db, table))
        if cached is not None:
            self._populate_table_children(cid, db, table, cached)
            return
        self._start_bg("table_info", {
            "cid": cid, "database": db, "table": table, "render_tab": False,
        })

    def _open_table(self, cid: str, db: str, table: str, *,
                    switch_to: int = 0) -> None:
        self._selected = self._find_conn(cid)
        self._database.set(db)
        self._current_table = table
        self._offset = 0
        self._grid_mode = "table"
        self._clear_filter()
        self._update_context_label()
        self._nb.select(switch_to)
        self._start_bg("open_table", {
            "cid": cid,
            "database": db,
            "table": table,
            "filters": "",
            "limit": self._page_limit(),
            "offset": 0,
        })

    def _load_rows(self) -> None:
        conn = self._require_conn()
        if conn is None or not self._current_table:
            return
        self._grid_mode = "table"
        self._start_bg("rows", {
            "cid": str(conn["id"]),
            "database": self._database.get().strip(),
            "table": self._current_table,
            "filters": self._compose_filter(),
            "limit": self._page_limit(),
            "offset": self._offset,
        })

    def _run_sql_statements(self, statements: list[str]) -> None:
        conn = self._require_conn()
        if conn is None:
            return
        db = self._database.get().strip()
        if conn.get("engine") == "mysql" and not db:
            # 某些语句如 SHOW DATABASES 不需要 database，允许继续
            pass
        allow_full = False
        writes = [s for s in statements
                  if facade.classify_sql(s).get("kind") == "write"]
        if writes:
            # 写入门禁（ADR 47）：只读连接直接拒绝；读写连接逐条确认，整表语句二次确认
            if not self._selected_is_rw():
                self.notify(t("当前连接为只读模式；请先在「编辑连接」中切换为读写模式"), "error")
                return
            if not self._confirm_write_statements(conn, writes):
                return
            full = [s for s in writes if facade.classify_sql(s).get("full_table")]
            if full:
                if not messagebox.askyesno(
                        t("整表操作"),
                        t("以下 {n} 条语句没有 WHERE，将影响整张表。确认执行？",
                          n=len(full)),
                        icon="warning", parent=self.winfo_toplevel()):
                    return
                allow_full = True
        self._grid_mode = "sql"
        self._sync_row_ops_state()
        self._start_bg("sql_batch", {
            "cid": str(conn["id"]),
            "conn_name": conn.get("name") or conn["id"],
            "database": db,
            "statements": list(statements),
            "limit": self._page_limit(),
            "allow_full_table": allow_full,
        })

    def _confirm_write_statements(self, conn: dict, writes: list[str]) -> bool:
        preview = "\n".join(
            (" ".join(s.split())[:120] + ("…" if len(" ".join(s.split())) > 120 else ""))
            for s in writes[:5]
        )
        more = t("\n……另有 {n} 条", n=len(writes) - 5) if len(writes) > 5 else ""
        return messagebox.askyesno(
            t("执行写入"),
            t("即将在「{name}」执行 {n} 条写入语句（每条会先记录审计）：\n\n{preview}{more}\n\n确认执行？",
              name=conn.get("name") or "", n=len(writes), preview=preview, more=more),
            icon="warning", parent=self.winfo_toplevel(),
        )

    def _insert_table_sql(self, kind: str, cid: str, db: str, table: str) -> None:
        conn = self._find_conn(cid) or {}
        info = self._table_info_cache.get((cid, db, table)) or {}
        cols = [c.get("name", "") for c in info.get("columns") or [] if c.get("name")]
        sql = generate_sql(
            kind, table, database=db, columns=cols,
            engine=conn.get("engine") or "mysql",
        )
        self._editor.set_sql(sql, replace=True)

    def _page_limit(self) -> int:
        try:
            n = int(self._page_size_var.get())
            return max(10, min(n, 1000))
        except ValueError:
            return _DEFAULT_PAGE

    def _page(self, delta: int) -> None:
        if self._grid_mode != "table":
            return
        step = self._page_limit()
        nxt = self._offset + delta * step
        if nxt < 0:
            nxt = 0
        if delta > 0 and not self._has_more:
            return
        self._offset = nxt
        self._load_rows()

    def _load_audit(self) -> None:
        self._start_bg("audit", {})

    def _on_detail_tab(self, _event=None) -> None:
        """切到审计页时再拉记录（无写能力时多数为空，避免启动时抢 worker）。"""
        idx = self._audit_tab_index
        if idx is None:
            return
        try:
            if self._nb.index(self._nb.select()) != idx:
                return
        except tk.TclError:
            return
        if not self._audit_loaded:
            self._audit_loaded = True
            self._load_audit()

    # ------------------------------------------------------------------ #
    # 筛选条件构造（保留原有契约）
    # ------------------------------------------------------------------ #
    def _clear_filter(self) -> None:
        self._filter_col.set("")
        self._filter_op.set(t("等于"))
        self._filter_val.set("")
        self._sync_filter_value_state()

    def _sync_filter_value_state(self) -> None:
        op = _FILTER_OP_BY_LABEL.get(self._filter_op.get(), "eq")
        state = "disabled" if op in _NULL_OPS else "normal"
        entry = getattr(self, "_filter_val_entry", None)
        if entry is not None:
            entry.configure(state=state)

    def _compose_filter(self) -> str:
        """把列 / 条件 / 值控件合成 facade 认识的 DSL 字符串。"""
        col = self._filter_col.get().strip()
        if not col:
            return ""
        op = _FILTER_OP_BY_LABEL.get(self._filter_op.get(), "eq")
        if op in _NULL_OPS:
            return f"{col}={op}:"
        val = self._filter_val.get()
        if op == "like" and val and "%" not in val and "_" not in val:
            val = f"%{val}%"
        return f"{col}={op}:{val}"

    def _set_filter_columns(self, names: list[str]) -> None:
        cb = getattr(self, "_filter_col_cb", None)
        if cb is None:
            return
        cb["values"] = names
        cur = self._filter_col.get()
        if cur and cur not in names:
            self._filter_col.set("")

    # ------------------------------------------------------------------ #
    # 后台 worker + QueueDrainer 回调
    # ------------------------------------------------------------------ #
    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        if busy:
            self._busy_since = time.monotonic()
        self._editor.set_busy(busy)

    def _start_bg(self, action: str, params: dict) -> None:
        if self._busy:
            if time.monotonic() - self._busy_since > _BUSY_TIMEOUT:
                self._set_busy(False)
            else:
                self.notify(t("请等待当前操作完成"), "warn")
                return
        self._set_busy(True)

        def worker() -> None:
            try:
                if action == "test":
                    payload = facade.test_connection(
                        params["cid"],
                        trust_ssh=bool(params.get("trust_ssh", False)),
                    )
                elif action == "databases":
                    payload = facade.list_databases(params["cid"])
                elif action == "tables":
                    payload = facade.list_tables(
                        params["cid"], database=params.get("database", ""),
                    )
                elif action == "table_info":
                    payload = facade.table_info(
                        params["cid"], params["table"],
                        database=params.get("database", ""),
                    )
                elif action == "open_table":
                    info = facade.table_info(
                        params["cid"], params["table"],
                        database=params.get("database", ""),
                    )
                    rows = facade.select_rows(
                        params["cid"], params["table"],
                        database=params.get("database", ""),
                        filters=params.get("filters") or "",
                        limit=params.get("limit", _DEFAULT_PAGE),
                        offset=params.get("offset", 0),
                    )
                    payload = {"info": info, "rows": rows}
                elif action == "rows":
                    payload = facade.select_rows(
                        params["cid"], params["table"],
                        database=params.get("database", ""),
                        filters=params.get("filters") or "",
                        limit=params.get("limit", _DEFAULT_PAGE),
                        offset=params.get("offset", 0),
                    )
                elif action == "sql_batch":
                    results = []
                    for stmt in params.get("statements") or []:
                        t0 = time.perf_counter()
                        try:
                            if facade.classify_sql(stmt).get("kind") == "write":
                                # 写入：UI 已逐条确认（confirm=True）；facade 仍做只读 / 整表 / 审计校验
                                wres = facade.execute_sql_write(
                                    params["cid"], stmt,
                                    database=params.get("database", ""),
                                    confirm=True,
                                    allow_full_table=bool(params.get("allow_full_table")),
                                )
                                results.append({
                                    "ok": True, "sql": stmt, "write": True,
                                    "affected_rows": wres.get("affected_rows", 0),
                                    "elapsed_ms": wres.get("duration_ms", 0),
                                    "warnings": wres.get("warnings") or [],
                                })
                            else:
                                res = facade.query_sql(
                                    params["cid"], stmt,
                                    database=params.get("database", ""),
                                    limit=params.get("limit", _DEFAULT_PAGE),
                                )
                                results.append({"ok": True, "sql": stmt, "data": res})
                        except (DriverError, KeyError, ValueError, OSError) as e:
                            ms = round((time.perf_counter() - t0) * 1000, 1)
                            results.append({
                                "ok": False, "sql": stmt,
                                "error": str(e), "error_kind": getattr(e, "kind", "failed"),
                                "elapsed_ms": ms,
                            })
                            break
                    payload = {"results": results}
                elif action == "row_update":
                    payload = facade.update_row(
                        params["cid"], params["table"],
                        database=params.get("database", ""),
                        pk=params["pk"], values=params["values"],
                        confirm=True,  # 已在 UI 层确认
                    )
                elif action == "row_delete":
                    payload = facade.delete_rows(
                        params["cid"], params["table"],
                        database=params.get("database", ""),
                        pks=params["pks"], confirm=True,  # 已在 UI 层确认
                    )
                elif action == "audit":
                    payload = facade.list_audit(limit=100)
                else:
                    payload = {"error": f"unknown action {action}"}
                self._queue.put((action, params, payload))
            except (DriverError, KeyError, ValueError, OSError) as e:
                kind = getattr(e, "kind", "failed")
                self._queue.put((action, params, {"error": str(e), "error_kind": kind}))
            except Exception as e:  # noqa: BLE001
                self._queue.put((action, params, {"error": str(e)}))

        threading.Thread(target=worker, daemon=True, name=f"db-{action}").start()

    def _on_bg_item(self, item: tuple) -> None:
        action, params, payload = item
        self._set_busy(False)
        self._apply(action, params, payload)

    def _offer_host_trust(self, action: str, params: dict, payload: dict) -> None:
        """写入类动作遇到未信任的 SSH 主机指纹：弹窗确认后只跑 test 动作去信任指纹。

        不自动重跑写入（失败发生在隧道建立阶段，但多语句批次可能已有前序语句执行成功）。
        """
        if action not in _WRITE_ACTIONS or params.get("trust_ssh"):
            return
        failure = payload if payload.get("error_kind") else next(
            (r for r in payload.get("results") or []
             if not r.get("ok") and r.get("error_kind")), None)
        if not failure or failure.get("error_kind") != "ssh_host_key":
            return
        if messagebox.askyesno(
                t("信任 SSH 主机指纹"),
                str(failure.get("error") or "") + "\n\n"
                + t("是否先信任该 SSH 主机指纹？信任后请重新执行本次操作（写入不会自动重跑）。"),
                parent=self.winfo_toplevel()):
            self._start_bg("test", {"cid": params.get("cid", ""), "trust_ssh": True})

    def _apply(self, action: str, params: dict, payload: dict) -> None:
        self._offer_host_trust(action, params, payload)
        if payload.get("error") and action != "test":
            self._status.set(payload["error"])
            self.notify(payload["error"], "error")
            self._append_message(
                ctx=self._ctx_short(), ok=False, rows=0, ms=0,
                detail=payload["error"], sql="",
            )
            return

        if action == "test":
            if not payload.get("ok"):
                msg = payload.get("error") or t("连接测试失败")
                if (payload.get("error_kind") == "no_tool"
                        and "paramiko" in msg.lower()):
                    if messagebox.askyesno(
                        t("缺少依赖 paramiko"),
                        msg + "\n\n" + t("是否立即打开终端执行安装命令？"),
                        parent=self.winfo_toplevel(),
                    ):
                        from core import ssh_manager
                        ssh_manager.open_install_terminal()
                if (payload.get("error_kind") == "ssh_host_key"
                        and not params.get("trust_ssh")):
                    if messagebox.askyesno(
                        t("信任 SSH 主机指纹"),
                        msg + "\n\n" + t("是否信任该 SSH 主机指纹并重试连接？"),
                        parent=self.winfo_toplevel(),
                    ):
                        self._start_bg("test", {**params, "trust_ssh": True})
                        return
                self._status.set(msg)
                self.notify(msg, "error")
                return
            ms = payload.get("elapsed_ms")
            extra = payload.get("server") or payload.get("path") or ""
            self._status.set(t("连接成功 · {ms} ms · {extra}",
                               ms=ms, extra=extra))
            self.notify(t("连接成功"), "ok")
            return

        if action == "databases":
            cid = params["cid"]
            names = payload.get("databases") or []
            self._populate_conn_databases(cid, names)
            self._status.set(t("已加载 {n} 个数据库", n=len(names)))
            return

        if action == "tables":
            cid = params["cid"]
            db = params.get("database", "")
            tables = payload.get("tables") or []
            self._tables_cache[(cid, db)] = tables
            self._populate_db_tables(cid, db, tables)
            self._status.set(t("已加载 {n} 张表", n=len(tables)))
            return

        if action == "table_info":
            cid = params["cid"]
            db = params.get("database", "")
            tbl = params["table"]
            self._table_info_cache[(cid, db, tbl)] = payload
            self._populate_table_children(cid, db, tbl, payload)
            if params.get("render_tab", True):
                self._render_structure(payload)
            return

        if action == "open_table":
            cid = params["cid"]
            db = params.get("database", "")
            tbl = params["table"]
            info = payload.get("info") or {}
            rows_payload = payload.get("rows") or {}
            self._table_info_cache[(cid, db, tbl)] = info
            self._populate_table_children(cid, db, tbl, info)
            self._render_structure(info)
            self._render_grid(rows_payload, mode="table")
            self._append_message(
                ctx=f"{self._ctx_short()}",
                ok=True,
                rows=len(rows_payload.get("rows") or []),
                ms=rows_payload.get("elapsed_ms") or 0,
                detail=rows_payload.get("sql") or f"SELECT * FROM {tbl}",
                sql=rows_payload.get("sql") or "",
            )
            return

        if action == "rows":
            self._render_grid(payload, mode="table")
            self._append_message(
                ctx=self._ctx_short(),
                ok=True,
                rows=len(payload.get("rows") or []),
                ms=payload.get("elapsed_ms") or 0,
                detail=payload.get("sql") or "",
                sql=payload.get("sql") or "",
            )
            return

        if action == "sql_batch":
            results = payload.get("results") or []
            ctx = params.get("conn_name") or ""
            if params.get("database"):
                ctx += f" / {params['database']}"
            last_ok = None
            had_error = False
            wrote = 0
            for item in results:
                stmt = item.get("sql") or ""
                if item.get("ok") and item.get("write"):
                    wrote += 1
                    n = int(item.get("affected_rows") or 0)
                    self._editor.push_history(stmt)
                    self._append_message(
                        ctx=ctx, ok=True, rows=n,
                        ms=item.get("elapsed_ms") or 0,
                        detail=t("影响 {n} 行 · ", n=n) + stmt, sql=stmt,
                    )
                    for w in item.get("warnings") or []:
                        self.notify(w, "warn")
                    continue
                if item.get("ok"):
                    data = item.get("data") or {}
                    last_ok = data
                    self._editor.push_history(stmt)
                    self._append_message(
                        ctx=ctx, ok=True,
                        rows=len(data.get("rows") or []),
                        ms=data.get("elapsed_ms") or 0,
                        detail=stmt, sql=stmt,
                    )
                else:
                    had_error = True
                    err = item.get("error") or t("执行失败")
                    self._append_message(
                        ctx=ctx, ok=False, rows=0,
                        ms=item.get("elapsed_ms") or 0,
                        detail=f"{err}  |  {stmt}", sql=stmt,
                    )
                    self._status.set(err)
                    self.notify(err, "error")
                    self._nb.select(2)  # 切到「消息 / 历史」看错误
            if wrote:
                msg = t("已执行 {n} 条写入", n=wrote)
                self._status.set(msg)
                self.notify(msg, "ok")
            if last_ok is not None:
                self._render_grid(last_ok, mode="sql")
                if not had_error:
                    self._nb.select(0)  # 切到「结果 / 数据」
            elif wrote and not had_error:
                self._nb.select(2)  # 只有写入：切到「消息 / 历史」看影响行数
            return

        if action in ("row_update", "row_delete"):
            n = int(payload.get("affected_rows") or 0)
            sql = payload.get("sql") or ""
            self._append_message(
                ctx=self._ctx_short(), ok=True, rows=n,
                ms=payload.get("duration_ms") or 0,
                detail=t("影响 {n} 行 · ", n=n) + sql, sql=sql,
            )
            for w in payload.get("warnings") or []:
                self.notify(w, "warn")
            msg = t("已执行 · 影响 {n} 行", n=n)
            self._status.set(msg)
            self.notify(msg, "ok")
            # 刷新当前表数据，让界面与数据库一致
            self._load_rows()
            return

        if action == "audit":
            entries = payload.get("entries") or []
            self._atree.delete(*self._atree.get_children())
            for i, e in enumerate(entries):
                tag = ("odd",) if i % 2 else ()
                self._atree.insert(
                    "", "end", text=e.get("ts") or "",
                    values=(
                        e.get("kind") or "",
                        e.get("conn_name") or e.get("conn_id") or "",
                        e.get("result") or "",
                        (e.get("preview") or e.get("sql") or "")[:80],
                    ),
                    tags=tag,
                )
            self._show_audit_entries(bool(entries))
            self._status.set(t("审计 {n} 条", n=len(entries)))

    # ------------------------------------------------------------------ #
    # 结果网格 / 排序 / 右键菜单 / 单元格弹窗 / CSV 导出
    # ------------------------------------------------------------------ #
    def _render_grid(self, payload: dict, *, mode: str) -> None:
        cols = list(payload.get("columns") or [])
        rows = [list(r) for r in (payload.get("rows") or [])]
        self._grid_mode = mode
        self._sync_row_ops_state()
        self._grid_columns = cols
        self._grid_rows = rows
        self._sort_col = None
        self._sort_desc = False

        self._dtree.delete(*self._dtree.get_children())
        self._dtree["columns"] = cols
        for c in cols:
            self._dtree.heading(
                c, text=c,
                command=lambda col=c: self._sort_grid_by(col),
            )
            self._dtree.column(c, width=120, minwidth=60, anchor="w")
        if mode == "table" and cols and not self._filter_col_cb["values"]:
            self._set_filter_columns(list(cols))

        self._fill_grid_rows(rows)

        self._has_more = bool(payload.get("truncated"))
        is_table = mode == "table"
        self.btn_prev.configure(
            state="normal" if (is_table and self._offset > 0) else "disabled")
        self.btn_next.configure(
            state="normal" if (is_table and self._has_more) else "disabled")

        summary = (
            t("{n} 行 · {ms} ms",
              n=len(rows), ms=payload.get("elapsed_ms") or 0)
            + (t("（已截断）") if self._has_more else "")
        )
        self._status.set(summary)
        self._grid_info.set(summary)

    def _fill_grid_rows(self, rows: list[list]) -> None:
        self._dtree.delete(*self._dtree.get_children())
        for i, row in enumerate(rows):
            tag = ("odd",) if i % 2 else ()
            vals = ["" if v is None else str(v) for v in row]
            self._dtree.insert("", "end", iid=str(i), values=vals, tags=tag)

    def _sort_grid_by(self, col: str) -> None:
        if col not in self._grid_columns or not self._grid_rows:
            return
        idx = self._grid_columns.index(col)
        if self._sort_col == col:
            self._sort_desc = not self._sort_desc
        else:
            self._sort_col = col
            self._sort_desc = False
        self._grid_rows = sort_rows(self._grid_rows, idx, reverse=self._sort_desc)
        for c in self._grid_columns:
            arrow = (" ▼" if self._sort_desc else " ▲") if c == col else ""
            self._dtree.heading(
                c, text=f"{c}{arrow}",
                command=lambda cname=c: self._sort_grid_by(cname),
            )
        self._fill_grid_rows(self._grid_rows)

    def _identify_grid_cell(self, event) -> tuple[str, int]:
        row_iid = self._dtree.identify_row(event.y)
        col_id = self._dtree.identify_column(event.x)
        col_idx = 0
        if col_id and col_id.startswith("#"):
            try:
                col_idx = max(0, int(col_id[1:]) - 1)
            except ValueError:
                col_idx = 0
        return row_iid, col_idx

    def _on_grid_double_click(self, event) -> None:
        row_iid, col_idx = self._identify_grid_cell(event)
        if not row_iid:
            return
        self._ctx_row_iid = row_iid
        self._ctx_col_idx = col_idx
        self._view_ctx_cell()

    def _on_grid_right_click(self, event) -> None:
        row_iid, col_idx = self._identify_grid_cell(event)
        if not row_iid:
            return
        self._dtree.selection_set(row_iid)
        self._ctx_row_iid = row_iid
        self._ctx_col_idx = col_idx
        try:
            self._grid_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._grid_menu.grab_release()

    def _ctx_row_data(self) -> list | None:
        if not self._ctx_row_iid:
            return None
        try:
            idx = int(self._ctx_row_iid)
            if 0 <= idx < len(self._grid_rows):
                return self._grid_rows[idx]
        except ValueError:
            pass
        return None

    def _copy_ctx_cell(self) -> None:
        row = self._ctx_row_data()
        if row is None or self._ctx_col_idx >= len(row):
            return
        val = "" if row[self._ctx_col_idx] is None else str(row[self._ctx_col_idx])
        self._copy_text(val, t("已复制单元格"))

    def _copy_ctx_row_tsv(self) -> None:
        row = self._ctx_row_data()
        if row is None:
            return
        self._copy_text(format_row_tsv(row), t("已复制整行 (TSV)"))

    def _copy_ctx_row_json(self) -> None:
        row = self._ctx_row_data()
        if row is None:
            return
        self._copy_text(
            format_row_json(self._grid_columns, row),
            t("已复制整行 (JSON)"),
        )

    def _copy_ctx_row_insert(self) -> None:
        row = self._ctx_row_data()
        if row is None:
            return
        eng = (self._selected or {}).get("engine") or "mysql"
        sql = format_row_insert(
            self._current_table or "table_name",
            self._grid_columns, row, engine=eng,
        )
        self._copy_text(sql, t("已复制 INSERT 语句"))

    def _view_ctx_cell(self) -> None:
        row = self._ctx_row_data()
        if row is None or self._ctx_col_idx >= len(row):
            return
        col_name = (
            self._grid_columns[self._ctx_col_idx]
            if self._ctx_col_idx < len(self._grid_columns) else ""
        )
        val = "" if row[self._ctx_col_idx] is None else str(row[self._ctx_col_idx])
        _show_cell_dialog(self, col_name, val)

    # ------------------------------------------------------------------ #
    # 行级写入（读写模式，ADR 47）：按主键定位；每次写入由 facade 先落审计
    # ------------------------------------------------------------------ #
    def _current_key(self) -> tuple[str, str, str]:
        return (str(self._selected["id"]), self._database.get().strip(), self._current_table)

    def _grid_selected_rows(self) -> list[tuple[int, list]]:
        out: list[tuple[int, list]] = []
        for iid in self._dtree.selection():
            try:
                idx = int(iid)
            except ValueError:
                continue
            if 0 <= idx < len(self._grid_rows):
                out.append((idx, self._grid_rows[idx]))
        return out

    def _grid_pk_names(self) -> list[str]:
        info = self._table_info_cache.get(self._current_key()) or {}
        return [c.get("name") for c in info.get("columns") or [] if c.get("primary_key")]

    def _row_pk_of(self, row: list, pk_names: list[str]) -> dict:
        pos = {c: i for i, c in enumerate(self._grid_columns)}
        return {name: row[pos[name]] for name in pk_names if name in pos}

    def _on_row_edit(self) -> None:
        if not self._row_ops_available():
            return
        rows = self._grid_selected_rows()
        if len(rows) != 1:
            self.notify(t("请先选中一行再编辑"), "warn")
            return
        _idx, row = rows[0]
        info = self._table_info_cache.get(self._current_key()) or {}
        meta = {c.get("name"): c for c in info.get("columns") or []}
        fields = [
            {
                "name": name,
                "type": (meta.get(name) or {}).get("type") or "",
                "pk": bool((meta.get(name) or {}).get("primary_key")),
                "value": value,
            }
            for name, value in zip(self._grid_columns, row)
        ]
        changes = row_edit_dialog(self, table=self._current_table, fields=fields)
        if not changes:
            return
        pk = self._row_pk_of(row, self._grid_pk_names())
        if not messagebox.askyesno(
                t("更新数据"),
                t("将更新 {table} 中的 {n} 个字段（每次写入都会先记录审计）：\n{cols}\n\n确认执行？",
                  table=self._current_table, n=len(changes), cols=", ".join(changes)),
                icon="warning", parent=self.winfo_toplevel()):
            return
        cid, db, table = self._current_key()
        self._start_bg("row_update", {
            "cid": cid, "database": db, "table": table,
            "pk": pk, "values": changes,
        })

    def _on_row_delete(self) -> None:
        if not self._row_ops_available():
            return
        rows = self._grid_selected_rows()
        if not rows:
            self.notify(t("请先选中要删除的行"), "warn")
            return
        pk_names = self._grid_pk_names()
        pks = [self._row_pk_of(r, pk_names) for _i, r in rows]
        sample = "; ".join(
            ", ".join(f"{k}={v}" for k, v in pk.items()) for pk in pks[:3])
        if len(pks) > 3:
            sample += " …"
        if not messagebox.askyesno(
                t("删除数据"),
                t("将从 {table} 删除 {n} 行（按主键定位，不可撤销；每次写入都会先记录审计）。\n\n"
                  "主键：{sample}\n\n确认删除？",
                  table=self._current_table, n=len(pks), sample=sample),
                icon="warning", parent=self.winfo_toplevel()):
            return
        cid, db, table = self._current_key()
        self._start_bg("row_delete", {
            "cid": cid, "database": db, "table": table, "pks": pks,
        })

    def _export_csv(self) -> None:
        if not self._grid_columns:
            self.notify(t("当前没有可导出的结果"), "warn")
            return
        default_name = f"{self._current_table or 'query_result'}.csv"
        path = filedialog.asksaveasfilename(
            parent=self.winfo_toplevel(),
            title=t("导出 CSV"),
            initialfile=default_name,
            defaultextension=".csv",
            filetypes=[(t("CSV 文件"), "*.csv"), (t("所有文件"), "*.*")],
        )
        if not path:
            return
        try:
            n = export_rows_csv(path, self._grid_columns, self._grid_rows)
        except OSError as e:
            self.notify(str(e), "error")
            return
        self._status.set(t("已导出 {n} 行到 {path}", n=n, path=path))
        self.notify(t("已导出 {n} 行", n=n), "ok")

    # ------------------------------------------------------------------ #
    # 结构 / 索引 / DDL 渲染
    # ------------------------------------------------------------------ #
    def _render_structure(self, payload: dict) -> None:
        cols = payload.get("columns") or []
        self._coltree.delete(*self._coltree.get_children())
        names: list[str] = []
        for i, col in enumerate(cols):
            tag = ("odd",) if i % 2 else ()
            name = col.get("name") or ""
            if name:
                names.append(name)
            self._coltree.insert(
                "", "end", text=name,
                values=(
                    col.get("type") or "",
                    t("是") if col.get("nullable", True) else t("否"),
                    "✓" if col.get("primary_key") else "",
                    "" if col.get("default") is None else str(col["default"]),
                    col.get("extra") or "",
                ),
                tags=tag,
            )
        self._set_filter_columns(names)

        indexes = payload.get("indexes") or []
        self._idxtree.delete(*self._idxtree.get_children())
        for i, idx in enumerate(indexes):
            tag = ("odd",) if i % 2 else ()
            self._idxtree.insert(
                "", "end", text=idx.get("name") or "",
                values=(
                    idx.get("column") or "",
                    "✓" if idx.get("unique") else "",
                    idx.get("type") or "",
                ),
                tags=tag,
            )

        ddl = payload.get("ddl") or ""
        self._ddl_text.configure(state="normal")
        self._ddl_text.delete("1.0", "end")
        if ddl:
            self._ddl_text.insert("1.0", ddl)
            apply_sql_highlight(self._ddl_text)
        self._ddl_text.configure(state="disabled")

    def _copy_ddl(self) -> None:
        text = self._ddl_text.get("1.0", "end-1c").strip()
        if not text:
            self.notify(t("暂无 DDL 可复制"), "warn")
            return
        self._copy_text(text, t("已复制 DDL"))

    # ------------------------------------------------------------------ #
    # 消息 / 执行历史
    # ------------------------------------------------------------------ #
    def _ctx_short(self) -> str:
        if self._selected is None:
            return ""
        name = self._selected.get("name") or self._selected.get("id")
        db = self._database.get().strip()
        return f"{name}/{db}" if db else str(name)

    def _append_message(self, *, ctx: str, ok: bool, rows: int,
                        ms: float, detail: str, sql: str) -> None:
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        one_line = " ".join((detail or "").split())
        tag = ("ok",) if ok else ("err",)
        iid = self._msgtree.insert(
            "", 0, text=ts,
            values=(
                ctx,
                t("成功") if ok else t("错误"),
                str(rows) if ok else "—",
                f"{ms:.1f} ms" if ms else "—",
                one_line[:240],
            ),
            tags=tag,
        )
        if sql:
            self._msg_sql_by_iid[iid] = sql

    def _on_msg_double_click(self, _event=None) -> None:
        self._load_msg_to_editor()

    def _on_msg_right_click(self, event) -> None:
        iid = self._msgtree.identify_row(event.y)
        if iid:
            self._msgtree.selection_set(iid)
        try:
            self._msg_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._msg_menu.grab_release()

    def _load_msg_to_editor(self) -> None:
        sel = self._msgtree.selection()
        if not sel:
            return
        sql = self._msg_sql_by_iid.get(sel[0], "")
        if sql:
            self._editor.set_sql(sql, replace=True)

    def _copy_msg_sql(self) -> None:
        sel = self._msgtree.selection()
        if not sel:
            return
        sql = self._msg_sql_by_iid.get(sel[0], "")
        if sql:
            self._copy_text(sql, t("已复制 SQL"))

    def _clear_messages(self) -> None:
        self._msgtree.delete(*self._msgtree.get_children())
        self._msg_sql_by_iid.clear()

    # ------------------------------------------------------------------ #
    # 杂项工具
    # ------------------------------------------------------------------ #
    def _copy_text(self, text: str, notice: str) -> None:
        try:
            self.clipboard_clear()
            self.clipboard_append(text)
            self._status.set(notice)
        except tk.TclError:
            pass

    def _show_audit_entries(self, has_rows: bool) -> None:
        """无记录时显示 EmptyState，有记录时显示表格。"""
        empty = getattr(self, "_audit_empty", None)
        tree = getattr(self, "_atree", None)
        if empty is None or tree is None:
            return
        if has_rows:
            empty.hide()
            if not tree.winfo_ismapped():
                tree.pack(fill="both", expand=True)
        else:
            tree.pack_forget()
            empty.show()

    def _clear_grid(self) -> None:
        self._dtree.delete(*self._dtree.get_children())
        self._dtree["columns"] = ()
        self._grid_columns = []
        self._grid_rows = []
        self._offset = 0
        self._has_more = False
        self._grid_info.set("")
        self.btn_prev.configure(state="disabled")
        self.btn_next.configure(state="disabled")
        self._sync_row_ops_state()

    def _clear_structure(self) -> None:
        self._coltree.delete(*self._coltree.get_children())
        self._idxtree.delete(*self._idxtree.get_children())
        self._ddl_text.configure(state="normal")
        self._ddl_text.delete("1.0", "end")
        self._ddl_text.configure(state="disabled")
        self._set_filter_columns([])
        self._clear_filter()


# ---------------------------------------------------------------------- #
_BINARY_TYPE_HINTS = ("blob", "binary", "bit", "geometry", "point", "polygon")


def _is_binary_type(col_type: str) -> bool:
    low = (col_type or "").lower()
    return any(h in low for h in _BINARY_TYPE_HINTS)


def changed_row_values(state: list[dict]) -> dict:
    """纯函数：从弹窗状态得出真正改动的列（值为 None 表示设为 NULL）。

    每项：``name`` / ``orig``（库里显示值）/ ``orig_null``（原值是否 NULL）/ ``readonly``
    （主键或二进制列）/ ``text``（输入框文本）/ ``null``（NULL 复选框）。
    未改动的列不进结果，避免把显示值意外回写。
    """
    changes: dict = {}
    for s in state:
        if s.get("readonly"):
            continue
        if s.get("null"):
            if not s.get("orig_null"):
                changes[s["name"]] = None
            continue
        text = s.get("text") or ""
        if s.get("orig_null") or text != str(s.get("orig")):
            changes[s["name"]] = text
    return changes


def row_edit_dialog(parent, *, table: str, fields: list[dict]) -> dict | None:
    """行编辑弹窗：只返回真正改动的列（值为 None 表示设为 NULL）；取消或无改动返回 None。

    主键列与二进制列只读；``NULL`` 用复选框表达（显示值为 ``NULL`` 视为 NULL）。
    """
    win = tk.Toplevel(parent)
    win.title(t("编辑行 · {table}", table=table))
    win.configure(bg=theme.BG)
    win.transient(parent.winfo_toplevel())
    win.resizable(True, True)

    result: dict = {}
    entries: list[dict] = []

    def on_ok() -> None:
        state = [
            {**{k: e[k] for k in ("name", "orig", "orig_null", "readonly")},
             "text": e["var"].get(), "null": bool(e["null"].get())}
            for e in entries
        ]
        result["data"] = changed_row_values(state) or None
        win.destroy()

    def on_cancel() -> None:
        result["data"] = None
        win.destroy()

    # 底部按钮栏先 pack：窗口被压小或字段过多时按钮始终可见
    btns = ttk.Frame(win, padding=(theme.PAD_LG, theme.PAD_SM, theme.PAD_LG, theme.PAD_MD))
    btns.pack(side="bottom", fill="x")
    ttk.Button(btns, text=t("取消"), command=on_cancel).pack(side="right")
    ttk.Button(btns, text=t("确定"), command=on_ok,
               style="Accent.TButton").pack(side="right", padx=(0, theme.PAD_SM))

    hint = ttk.Label(
        win,
        text=t("只提交被修改的字段；主键用于定位行，不可修改；二进制列与多行文本只读。"),
        style="CardDim.TLabel",
        padding=(theme.PAD_LG, theme.PAD_MD, theme.PAD_LG, theme.PAD_XS),
    )
    hint.pack(side="top", anchor="w", fill="x")

    sc = scrolled_frame(win, padding=(theme.PAD_LG, theme.PAD_SM))
    body = sc.content
    body.columnconfigure(1, weight=1)

    first_editable = None
    for i, f in enumerate(fields):
        name = f.get("name") or ""
        ftype = f.get("type") or ""
        is_pk = bool(f.get("pk"))
        orig = f.get("value")
        orig_null = orig is None or str(orig) == "NULL"
        # 多行文本放不进单行输入框：编辑会丢换行，只读展示
        multiline = not orig_null and ("\n" in str(orig) or "\r" in str(orig))
        readonly = is_pk or _is_binary_type(ftype) or multiline
        label = name + ("  · PK" if is_pk else "") + (f"  [{ftype}]" if ftype else "")
        ttk.Label(body, text=label, anchor="e").grid(
            row=i, column=0, sticky="e", padx=(0, theme.PAD_SM), pady=theme.PAD_XS)
        var = tk.StringVar(value="" if orig_null else str(orig))
        ent = ttk.Entry(body, textvariable=var, width=44,
                        state="readonly" if readonly else "normal")
        ent.grid(row=i, column=1, sticky="we", pady=theme.PAD_XS)
        null_var = tk.BooleanVar(value=orig_null)
        if not readonly:
            if first_editable is None:
                first_editable = ent

            def _sync(_e=ent, _n=null_var) -> None:
                _e.configure(state="disabled" if _n.get() else "normal")

            ttk.Checkbutton(body, text="NULL", variable=null_var,
                            command=_sync).grid(row=i, column=2, padx=(theme.PAD_SM, 0))
            _sync()
        entries.append({
            "name": name, "orig": orig, "orig_null": orig_null,
            "var": var, "null": null_var, "readonly": readonly,
        })

    sc.bind_wheel()
    win.bind("<Escape>", lambda _e: on_cancel())
    win.bind("<Return>", lambda _e: on_ok())

    win.update_idletasks()
    _ax, _ay, _aw, ah = work_area(win)
    content_h = body.winfo_reqheight() + hint.winfo_reqheight() + btns.winfo_reqheight() + 24
    max_h = max(260, int(ah * 0.8))
    fit_window(win, parent.winfo_toplevel(), width=580,
               height=min(max(content_h, 260), max_h),
               min_width=460, min_height=240)
    if first_editable is not None:
        try:
            if str(first_editable.cget("state")) == "normal":
                first_editable.focus_set()
        except tk.TclError:
            pass
    win.grab_set()
    win.wait_window()
    return result.get("data")


def _show_cell_dialog(parent, col_name: str, value: str) -> None:
    """单元格完整内容查看弹窗（双击长文本 / JSON 时弹出）。"""
    win = tk.Toplevel(parent)
    win.title(t("单元格内容：{col}", col=col_name) if col_name else t("单元格内容"))
    win.configure(bg=theme.BG)
    win.transient(parent.winfo_toplevel())

    btns = ttk.Frame(win, padding=(8, 6))
    btns.pack(side="bottom", fill="x")
    ttk.Button(btns, text=t("关闭"), command=win.destroy).pack(side="right")

    copy_btn = ttk.Button(btns, text=t("复制"), style="Accent.TButton")

    def _copy() -> None:
        try:
            win.clipboard_clear()
            win.clipboard_append(value)
            copy_btn.configure(text=t("已复制"))
        except tk.TclError:
            return

        def _reset() -> None:
            try:
                if win.winfo_exists() and copy_btn.winfo_exists():
                    copy_btn.configure(text=t("复制"))
            except tk.TclError:
                pass

        try:
            win.after(1500, _reset)
        except tk.TclError:
            pass

    copy_btn.configure(command=_copy)
    copy_btn.pack(side="right", padx=(0, theme.PAD_SM))

    wrap = ttk.Frame(win, padding=(8, 8, 8, 0))
    wrap.pack(fill="both", expand=True)
    txt = tk.Text(
        wrap, wrap="word", font=theme.mono(10),
        background=theme.CARD_BG, foreground=theme.TEXT,
        insertbackground=theme.TEXT, selectbackground=theme.SELECT_BG,
        relief="flat", borderwidth=1, highlightthickness=1,
        highlightbackground=theme.BORDER,
        padx=8, pady=6,
    )
    ysb = ttk.Scrollbar(wrap, orient="vertical", command=txt.yview)
    txt.configure(yscrollcommand=ysb.set)
    ysb.pack(side="right", fill="y")
    txt.pack(side="left", fill="both", expand=True)
    txt.insert("1.0", value)
    txt.configure(state="disabled")

    win.bind("<Escape>", lambda _e: win.destroy())
    fit_window(win, parent.winfo_toplevel(), width=560, height=360,
               min_width=360, min_height=220)


def _form_row(win, row: int, label: str, var, show=None, width: int = 36):
    ttk.Label(win, text=label).grid(row=row, column=0, sticky="w",
                                    padx=(0, theme.PAD_SM), pady=theme.PAD_XS)
    entry = ttk.Entry(win, textvariable=var, width=width, show=show)
    entry.grid(row=row, column=1, sticky="we", pady=theme.PAD_XS)
    return entry


def connection_dialog(parent, conn: dict | None):
    """连接新增 / 编辑对话框（支持可选 SSH 隧道）；取消返回 None。

    编辑时密码 / SSH 密码 / 私钥口令留空表示不修改；返回的敏感键：
    - 新增：始终有（可为空串）；
    - 编辑：仅用户填写时带上，否则不出现（调用方传 ``None`` 给 facade）。
    """
    from core import ssh_store

    conn = conn or {}
    editing = bool(conn)
    win = tk.Toplevel(parent)
    win.title(t("编辑连接") if editing else t("新增连接"))
    win.configure(bg=theme.BG)
    win.transient(parent.winfo_toplevel())
    win.resizable(True, False)

    default_key = ssh_store.default_key_path()
    saved_ssh_hosts = [ssh_store.public(h) for h in ssh_store.load_hosts()]

    v = {
        "name": tk.StringVar(value=str(conn.get("name", ""))),
        "engine": tk.StringVar(value=str(conn.get("engine", "mysql"))),
        "host": tk.StringVar(value=str(conn.get("host", "127.0.0.1"))),
        "port": tk.StringVar(value=str(conn.get("port") or 3306)),
        "user": tk.StringVar(value=str(conn.get("user", "root"))),
        "password": tk.StringVar(),
        "database": tk.StringVar(value=str(conn.get("database", ""))),
        "socket": tk.StringVar(value=str(conn.get("socket", ""))),
        "mysql_cli": tk.StringVar(value=str(conn.get("mysql_cli", ""))),
        "path": tk.StringVar(value=str(conn.get("path", ""))),
        "ssh_enabled": tk.BooleanVar(value=bool(conn.get("ssh_enabled", False))),
        "ssh_host": tk.StringVar(value=str(conn.get("ssh_host", ""))),
        "ssh_port": tk.StringVar(value=str(conn.get("ssh_port") or "")),
        "ssh_user": tk.StringVar(value=str(conn.get("ssh_user", "root"))),
        "ssh_auth": tk.StringVar(value=str(conn.get("ssh_auth", "key") or "key")),
        "ssh_key_path": tk.StringVar(
            value=str(conn.get("ssh_key_path") or ("" if editing else default_key))
        ),
        "ssh_password": tk.StringVar(),
        "ssh_passphrase": tk.StringVar(),
        "access_mode": tk.StringVar(
            value=str(conn.get("access_mode") or "readonly")),
    }

    body = ttk.Frame(win, padding=(theme.PAD_LG, theme.PAD_MD))
    body.pack(fill="both", expand=True)

    # ---- 1. 基本信息 ---- #
    basic = ttk.LabelFrame(body, text=t("基本信息"), padding=(theme.PAD_MD, theme.PAD_SM))
    basic.pack(fill="x", pady=(0, theme.PAD_SM))
    basic.columnconfigure(1, weight=1)

    ttk.Label(basic, text=t("名称"), width=10, anchor="e").grid(
        row=0, column=0, sticky="e", padx=(0, theme.PAD_SM), pady=theme.PAD_XS)
    name_entry = ttk.Entry(basic, textvariable=v["name"])
    name_entry.grid(row=0, column=1, sticky="we", pady=theme.PAD_XS)

    ttk.Label(basic, text=t("引擎"), width=10, anchor="e").grid(
        row=1, column=0, sticky="e", padx=(0, theme.PAD_SM), pady=theme.PAD_XS)
    eng_bar = ttk.Frame(basic)
    eng_bar.grid(row=1, column=1, sticky="w", pady=theme.PAD_XS)
    ttk.Radiobutton(eng_bar, text="MySQL / MariaDB", variable=v["engine"],
                    value="mysql").pack(side="left", padx=(0, theme.PAD_MD))
    ttk.Radiobutton(eng_bar, text="SQLite", variable=v["engine"],
                    value="sqlite").pack(side="left")

    # 访问模式：默认只读；读写需显式选择（保存时由面板再次确认，ADR 47）
    ttk.Label(basic, text=t("访问模式"), width=10, anchor="e").grid(
        row=2, column=0, sticky="e", padx=(0, theme.PAD_SM), pady=theme.PAD_XS)
    acc_bar = ttk.Frame(basic)
    acc_bar.grid(row=2, column=1, sticky="w", pady=theme.PAD_XS)
    ttk.Radiobutton(acc_bar, text=t("只读（默认）"), variable=v["access_mode"],
                    value="readonly").pack(side="left", padx=(0, theme.PAD_MD))
    ttk.Radiobutton(acc_bar, text=t("读写（可增删改）"), variable=v["access_mode"],
                    value="readwrite").pack(side="left")
    acc_hint = ttk.Label(basic, text="", style="CardDim.TLabel", wraplength=440,
                         justify="left")
    acc_hint.grid(row=3, column=1, sticky="w", pady=(0, theme.PAD_XS))

    def _sync_access_hint(*_a) -> None:
        if v["access_mode"].get() == "readwrite":
            acc_hint.configure(
                text=t("读写模式：允许 INSERT / UPDATE / DELETE 直接改库；每次写入先记录审计。"),
                style="ModeRW.TLabel")
        else:
            acc_hint.configure(
                text=t("只读模式：仅允许查询（SELECT / SHOW / DESCRIBE / EXPLAIN）。"),
                style="CardDim.TLabel")

    v["access_mode"].trace_add("write", _sync_access_hint)
    _sync_access_hint()

    # 动态内容容器（保持底部按钮固定在最下方）
    dynamic_box = ttk.Frame(body)
    dynamic_box.pack(fill="x")

    # ---- 2a. MySQL 连接 ---- #
    mysql_grp = ttk.LabelFrame(dynamic_box, text=t("MySQL 连接"),
                               padding=(theme.PAD_MD, theme.PAD_SM))
    mysql_grp.columnconfigure(1, weight=1)

    ttk.Label(mysql_grp, text=t("主机"), width=10, anchor="e").grid(
        row=0, column=0, sticky="e", padx=(0, theme.PAD_SM), pady=theme.PAD_XS)
    hp_row = ttk.Frame(mysql_grp)
    hp_row.grid(row=0, column=1, sticky="we", pady=theme.PAD_XS)
    ttk.Entry(hp_row, textvariable=v["host"]).pack(side="left", fill="x", expand=True)
    ttk.Label(hp_row, text=t("端口")).pack(side="left", padx=(theme.PAD_SM, theme.PAD_XS))
    ttk.Entry(hp_row, textvariable=v["port"], width=8).pack(side="left")

    ttk.Label(mysql_grp, text=t("用户名"), width=10, anchor="e").grid(
        row=1, column=0, sticky="e", padx=(0, theme.PAD_SM), pady=theme.PAD_XS)
    ttk.Entry(mysql_grp, textvariable=v["user"]).grid(
        row=1, column=1, sticky="we", pady=theme.PAD_XS)

    ttk.Label(mysql_grp, text=t("密码"), width=10, anchor="e").grid(
        row=2, column=0, sticky="e", padx=(0, theme.PAD_SM), pady=theme.PAD_XS)
    pw_row = ttk.Frame(mysql_grp)
    pw_row.grid(row=2, column=1, sticky="we", pady=theme.PAD_XS)
    ttk.Entry(pw_row, textvariable=v["password"], show="*").pack(
        side="left", fill="x", expand=True)
    pw_hint = t("留空不修改") if editing else t("可留空")
    ttk.Label(pw_row, text=pw_hint, style="CardDim.TLabel").pack(
        side="left", padx=(theme.PAD_XS, 0))

    ttk.Label(mysql_grp, text=t("默认数据库"), width=10, anchor="e").grid(
        row=3, column=0, sticky="e", padx=(0, theme.PAD_SM), pady=theme.PAD_XS)
    ttk.Entry(mysql_grp, textvariable=v["database"]).grid(
        row=3, column=1, sticky="we", pady=theme.PAD_XS)

    # 高级选项（Socket / mysql 客户端）
    adv_row = ttk.Frame(mysql_grp)
    adv_row.grid(row=4, column=0, columnspan=2, sticky="we", pady=(theme.PAD_XS, 0))
    adv_row.columnconfigure(1, weight=1)
    adv_row.columnconfigure(3, weight=1)
    ttk.Label(adv_row, text="Socket", width=10, anchor="e").grid(
        row=0, column=0, sticky="e", padx=(0, theme.PAD_SM))
    ttk.Entry(adv_row, textvariable=v["socket"]).grid(row=0, column=1, sticky="we")
    ttk.Label(adv_row, text=t("mysql 客户端")).grid(
        row=0, column=2, sticky="e", padx=(theme.PAD_SM, theme.PAD_XS))
    ttk.Entry(adv_row, textvariable=v["mysql_cli"]).grid(row=0, column=3, sticky="we")

    # ---- 2b. SSH 隧道（仅 MySQL 显示，参考 Sequel Ace / TablePlus）---- #
    ssh_grp = ttk.LabelFrame(dynamic_box, text=t("SSH 隧道（可选）"),
                             padding=(theme.PAD_MD, theme.PAD_SM))

    ssh_head = ttk.Frame(ssh_grp)
    ssh_head.pack(fill="x", pady=(0, theme.PAD_XS))
    ttk.Checkbutton(
        ssh_head, text=t("通过 SSH 隧道连接（访问服务器内网数据库）"),
        variable=v["ssh_enabled"],
    ).pack(side="left")

    if saved_ssh_hosts:
        import_var = tk.StringVar(value="")
        host_map = {
            f"{h.get('name')} ({h.get('user')}@{h.get('host')})": h
            for h in saved_ssh_hosts
        }
        import_cb = ttk.Combobox(
            ssh_head, textvariable=import_var,
            values=list(host_map.keys()), state="readonly", width=22,
        )
        import_cb.pack(side="right")
        ttk.Label(ssh_head, text=t("从 SSH 导入"), style="CardDim.TLabel").pack(
            side="right", padx=(theme.PAD_SM, theme.PAD_XS))

        def _on_import_ssh(_e=None) -> None:
            picked = host_map.get(import_var.get())
            if not picked:
                return
            v["ssh_enabled"].set(True)
            v["ssh_host"].set(str(picked.get("host") or ""))
            v["ssh_port"].set(str(picked.get("port") or 22))
            v["ssh_user"].set(str(picked.get("user") or "root"))
            v["ssh_auth"].set(str(picked.get("auth") or "key"))
            if picked.get("key_path"):
                v["ssh_key_path"].set(str(picked.get("key_path")))

        import_cb.bind("<<ComboboxSelected>>", _on_import_ssh)

    ssh_form = ttk.Frame(ssh_grp)
    ssh_form.columnconfigure(1, weight=1)

    from core import ssh_manager
    if not ssh_manager.available():
        dep_row = ttk.Frame(ssh_grp)
        dep_row.pack(fill="x", pady=(0, theme.PAD_XS))
        ttk.Label(
            dep_row,
            text=t("未检测到 paramiko，SSH 隧道需先安装依赖"),
            style="CardDim.TLabel",
        ).pack(side="left")
        ttk.Button(
            dep_row,
            text=t("打开终端安装"),
            command=ssh_manager.open_install_terminal,
        ).pack(side="right")

    ttk.Label(ssh_form, text="SSH Host", width=10, anchor="e").grid(
        row=0, column=0, sticky="e", padx=(0, theme.PAD_SM), pady=theme.PAD_XS)
    sh_row = ttk.Frame(ssh_form)
    sh_row.grid(row=0, column=1, sticky="we", pady=theme.PAD_XS)
    ttk.Entry(sh_row, textvariable=v["ssh_host"]).pack(side="left", fill="x", expand=True)
    ttk.Label(sh_row, text="SSH Port").pack(side="left", padx=(theme.PAD_SM, theme.PAD_XS))
    ttk.Entry(sh_row, textvariable=v["ssh_port"], width=8).pack(side="left")

    ttk.Label(ssh_form, text="SSH User", width=10, anchor="e").grid(
        row=1, column=0, sticky="e", padx=(0, theme.PAD_SM), pady=theme.PAD_XS)
    ttk.Entry(ssh_form, textvariable=v["ssh_user"]).grid(
        row=1, column=1, sticky="we", pady=theme.PAD_XS)

    ttk.Label(ssh_form, text=t("认证方式"), width=10, anchor="e").grid(
        row=2, column=0, sticky="e", padx=(0, theme.PAD_SM), pady=theme.PAD_XS)
    auth_bar = ttk.Frame(ssh_form)
    auth_bar.grid(row=2, column=1, sticky="w", pady=theme.PAD_XS)
    ttk.Radiobutton(auth_bar, text=t("SSH 私钥"), variable=v["ssh_auth"],
                    value="key").pack(side="left", padx=(0, theme.PAD_MD))
    ttk.Radiobutton(auth_bar, text=t("SSH 密码"), variable=v["ssh_auth"],
                    value="password").pack(side="left")

    # 私钥行
    key_lbl = ttk.Label(ssh_form, text="SSH Key", width=10, anchor="e")
    key_row = ttk.Frame(ssh_form)
    ttk.Entry(key_row, textvariable=v["ssh_key_path"]).pack(
        side="left", fill="x", expand=True)

    def browse_key() -> None:
        init_dir = os.path.expanduser("~/.ssh")
        if not os.path.isdir(init_dir):
            init_dir = os.path.expanduser("~")
        path = filedialog.askopenfilename(
            parent=win, title=t("选择 SSH 私钥"), initialdir=init_dir)
        if path:
            v["ssh_key_path"].set(path)

    ttk.Button(key_row, text=t("浏览"), command=browse_key, width=7).pack(
        side="left", padx=(theme.PAD_XS, 0))

    pp_lbl = ttk.Label(ssh_form, text=t("私钥口令"), width=10, anchor="e")
    pp_row = ttk.Frame(ssh_form)
    ttk.Entry(pp_row, textvariable=v["ssh_passphrase"], show="*").pack(
        side="left", fill="x", expand=True)
    ttk.Label(pp_row, text=t("留空不修改") if editing else t("无口令可留空"),
              style="CardDim.TLabel").pack(side="left", padx=(theme.PAD_XS, 0))

    # 密码行
    spw_lbl = ttk.Label(ssh_form, text=t("SSH 密码"), width=10, anchor="e")
    spw_row = ttk.Frame(ssh_form)
    ttk.Entry(spw_row, textvariable=v["ssh_password"], show="*").pack(
        side="left", fill="x", expand=True)
    ttk.Label(spw_row, text=pw_hint, style="CardDim.TLabel").pack(
        side="left", padx=(theme.PAD_XS, 0))

    # ---- 2c. SQLite 文件 ---- #
    sqlite_grp = ttk.LabelFrame(dynamic_box, text=t("SQLite 文件"),
                                padding=(theme.PAD_MD, theme.PAD_SM))
    sqlite_grp.columnconfigure(1, weight=1)
    ttk.Label(sqlite_grp, text=t("数据库文件"), width=10, anchor="e").grid(
        row=0, column=0, sticky="e", padx=(0, theme.PAD_SM), pady=theme.PAD_XS)
    path_row = ttk.Frame(sqlite_grp)
    path_row.grid(row=0, column=1, sticky="we", pady=theme.PAD_XS)
    ttk.Entry(path_row, textvariable=v["path"]).pack(side="left", fill="x", expand=True)

    def browse_sqlite() -> None:
        path = filedialog.askopenfilename(
            parent=win, title=t("选择数据库文件"),
            filetypes=[
                (t("SQLite 数据库"), "*.sqlite *.sqlite3 *.db"),
                (t("所有文件"), "*.*"),
            ])
        if path:
            v["path"].set(path)

    ttk.Button(path_row, text=t("浏览"), command=browse_sqlite, width=7).pack(
        side="left", padx=(theme.PAD_XS, 0))

    def _sync_layout(*_a) -> None:
        is_sqlite = v["engine"].get() == "sqlite"
        if is_sqlite:
            mysql_grp.pack_forget()
            ssh_grp.pack_forget()
            sqlite_grp.pack(fill="x", pady=(0, theme.PAD_SM))
        else:
            sqlite_grp.pack_forget()
            mysql_grp.pack(fill="x", pady=(0, theme.PAD_SM))
            ssh_grp.pack(fill="x", pady=(0, theme.PAD_SM))
            if v["ssh_enabled"].get():
                ssh_form.pack(fill="x", pady=(theme.PAD_XS, 0))
                use_pw = v["ssh_auth"].get() == "password"
                if use_pw:
                    key_lbl.grid_forget()
                    key_row.grid_forget()
                    pp_lbl.grid_forget()
                    pp_row.grid_forget()
                    spw_lbl.grid(row=3, column=0, sticky="e",
                                 padx=(0, theme.PAD_SM), pady=theme.PAD_XS)
                    spw_row.grid(row=3, column=1, sticky="we", pady=theme.PAD_XS)
                else:
                    spw_lbl.grid_forget()
                    spw_row.grid_forget()
                    key_lbl.grid(row=3, column=0, sticky="e",
                                 padx=(0, theme.PAD_SM), pady=theme.PAD_XS)
                    key_row.grid(row=3, column=1, sticky="we", pady=theme.PAD_XS)
                    pp_lbl.grid(row=4, column=0, sticky="e",
                                padx=(0, theme.PAD_SM), pady=theme.PAD_XS)
                    pp_row.grid(row=4, column=1, sticky="we", pady=theme.PAD_XS)
            else:
                ssh_form.pack_forget()
        win.update_idletasks()
        _ax, _ay, aw, ah = work_area(win)
        req_h = min(max(win.winfo_reqheight(), 240), max(240, ah - 32))
        cur_w = min(max(win.winfo_width(), 540), max(480, aw - 32))
        win.geometry(f"{cur_w}x{req_h}")

    v["engine"].trace_add("write", _sync_layout)
    v["ssh_enabled"].trace_add("write", _sync_layout)
    v["ssh_auth"].trace_add("write", _sync_layout)

    result: dict = {}

    def on_ok() -> None:
        engine = v["engine"].get().strip()
        data: dict = {
            "name": v["name"].get().strip(),
            "engine": engine,
            "access_mode": v["access_mode"].get().strip() or "readonly",
        }
        if engine == "sqlite":
            data["path"] = v["path"].get().strip()
        else:
            data["host"] = v["host"].get().strip() or "127.0.0.1"
            try:
                data["port"] = int(v["port"].get().strip() or "3306")
            except ValueError:
                data["port"] = 3306
            data["user"] = v["user"].get().strip() or "root"
            data["database"] = v["database"].get().strip()
            data["socket"] = v["socket"].get().strip()
            data["mysql_cli"] = v["mysql_cli"].get().strip()
            ssh_on = bool(v["ssh_enabled"].get())
            data["ssh_enabled"] = ssh_on
            if ssh_on:
                data["ssh_host"] = v["ssh_host"].get().strip()
                try:
                    data["ssh_port"] = int(v["ssh_port"].get().strip() or "22")
                except ValueError:
                    data["ssh_port"] = 22
                data["ssh_user"] = v["ssh_user"].get().strip() or "root"
                data["ssh_auth"] = v["ssh_auth"].get().strip() or "key"
                data["ssh_key_path"] = v["ssh_key_path"].get().strip()
                spw = v["ssh_password"].get()
                spp = v["ssh_passphrase"].get()
                if editing:
                    if spw:
                        data["ssh_password"] = spw
                    if spp:
                        data["ssh_passphrase"] = spp
                else:
                    data["ssh_password"] = spw
                    data["ssh_passphrase"] = spp
        password = v["password"].get()
        if editing:
            if password:
                data["password"] = password
        else:
            data["password"] = password
        result["data"] = data
        win.destroy()

    def on_cancel() -> None:
        result["data"] = None
        win.destroy()

    btns = ttk.Frame(body)
    btns.pack(fill="x", pady=(theme.PAD_SM, 0))
    ttk.Button(btns, text=t("取消"), command=on_cancel).pack(side="right")
    ttk.Button(btns, text=t("确定"), command=on_ok,
               style="Accent.TButton").pack(side="right", padx=(0, theme.PAD_SM))

    _sync_layout()
    win.bind("<Escape>", lambda _e: on_cancel())
    fit_window(win, parent.winfo_toplevel(), width=540,
               height=max(win.winfo_reqheight(), 320),
               min_width=480, min_height=240)
    try:
        name_entry.focus_set()
    except tk.TclError:
        pass
    win.grab_set()
    win.wait_window()
    return result.get("data")
