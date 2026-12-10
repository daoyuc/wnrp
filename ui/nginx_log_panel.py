# -*- coding: utf-8 -*-
"""日志面板（原 Nginx 日志面板升级版）：聚合「Nginx / PHP / 站点应用」三类日志源。

- 顶部「来源」下拉先选分组（Nginx / PHP / 某站点），再在「日志文件」下拉选具体文件
- 首次加载读取文件尾部（最多 256KB / 2000 行），之后增量追加
- 文件轮转（大小变小）自动重置为尾部读取
- 「自动跟随」勾选时随主窗口 tick 增量刷新
- 过滤框：关键字实时过滤显示（不区分大小写），匹配处高亮
- 行级统计：error / warn 行计数展示在状态栏
- 行内高亮：error 红、warn 橙、时间戳蓝、HTTP 4xx/5xx 高亮
"""
import os
import queue
import re
import threading
import tkinter as tk
from tkinter import ttk

from core import log_sources as logsrc
from core import process_utils as pu
from core.i18n import t
from core.nginx_manager import NginxManager
from . import theme
from . import widgets as w
from .window_utils import rearm_poll

TAIL_BYTES = 256 * 1024
MAX_LINES = 2000
_DEFAULT_PREFER = ("error.log", "access.log")

_TIME_RE = re.compile(r"\d{4}/\d{2}/\d{2} \d{2}:\d{2}:\d{2}")
_CODE_RE = re.compile(r"\s([45]\d{2})\s")
_ERR_WORDS = ("[error]", "[crit]", "[alert]", "[emerg]")
_WARN_WORDS = ("[warn]", "[notice]")


class LogPanel(ttk.Frame):
    def __init__(self, master, notify, nginx_mgr: NginxManager | None = None,
                 config=None, vhost_mgr=None):
        super().__init__(master, padding=8)
        self.notify = notify
        self.config = config
        self.vhost_mgr = vhost_mgr
        nginx_mgr = nginx_mgr or NginxManager()
        self._nginx_mgr = nginx_mgr
        self._queue: queue.Queue[tuple] = queue.Queue()
        self._busy = False
        self._offset = 0
        self._groups: dict[str, list[logsrc.LogSource]] = {}
        self._sources: list[logsrc.LogSource] = []
        self._lines: list[str] = []
        self._stats = {"err": 0, "warn": 0, "other": 0}
        self._size = 0
        self._mtime = 0.0
        self._build()
        self._schedule_source_load()

    # ------------------------------------------------------------------ #
    def _build(self) -> None:
        w.PageHeader(
            self, title=t("日志"),
            subtitle=t("Nginx / PHP / 站点日志统一查看"),
        )
        top = ttk.Frame(self)
        top.pack(fill="x", pady=(0, theme.PAD_SM))

        ttk.Label(top, text=t("来源："), style="Section.TLabel").pack(side="left")
        self.group_var = tk.StringVar()
        self.group_cb = ttk.Combobox(top, textvariable=self.group_var, state="readonly", width=16)
        self.group_cb.pack(side="left", padx=(0, theme.PAD_SM))
        self.group_cb.bind("<<ComboboxSelected>>", lambda e: self._on_group_selected())

        ttk.Label(top, text=t("日志文件："), style="Section.TLabel").pack(side="left")
        self.file_var = tk.StringVar()
        self.file_cb = ttk.Combobox(top, textvariable=self.file_var, state="readonly", width=22)
        self.file_cb.pack(side="left", padx=(0, theme.PAD_SM))
        self.file_cb.bind("<<ComboboxSelected>>", lambda e: self._on_file_selected())

        self.follow_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(top, text=t("自动跟随"), variable=self.follow_var).pack(
            side="left", padx=(0, theme.PAD_SM))

        ttk.Label(top, text=t("过滤："), style="Section.TLabel").pack(side="left")
        self.filter_var = tk.StringVar()
        filter_entry = ttk.Entry(top, textvariable=self.filter_var, width=16)
        self._filter_entry = filter_entry
        filter_entry.pack(side="left", padx=(0, theme.PAD_SM))
        filter_entry.bind("<KeyRelease>", lambda e: self._render_filtered())
        filter_entry.bind("<Return>", lambda e: self._render_filtered())
        filter_entry.bind("<Escape>", lambda e: (self.filter_var.set(""), self._render_filtered()))

        self.info_var = tk.StringVar(value="")
        ttk.Label(top, textvariable=self.info_var, style="SubTitle.TLabel").pack(
            side="left", padx=(theme.PAD_SM, 0))

        tb = w.Toolbar(
            self,
            secondary=[
                {"text": t("刷新"), "command": self.reload},
                {"text": t("清屏"), "command": self.clear_view},
                {"text": t("打开目录"), "command": self._open_dir},
            ],
        )
        (self.btn_reload, self.btn_clear, self.btn_open_dir) = tb.buttons

        wrap = ttk.Frame(self)
        wrap.pack(fill="both", expand=True)
        self.text = tk.Text(
            wrap, wrap="char", font=theme.mono(),
            background=theme.LOG_BG, foreground=theme.LOG_FG, relief="flat", padx=10, pady=8,
            state="disabled",
        )
        vsb = ttk.Scrollbar(wrap, orient="vertical", command=self.text.yview)
        self.text.configure(yscrollcommand=vsb.set)
        self.text.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self.text.tag_configure("err", foreground=theme.ERR)
        self.text.tag_configure("warn", foreground=theme.WARN)
        self.text.tag_configure("ts", foreground=theme.LOG_ACCENT)
        self.text.tag_configure("code4", foreground=theme.WARN)
        self.text.tag_configure("code5", foreground=theme.ERR)
        self.text.tag_configure("hl", background=theme.HL_BG)

    # ------------------------------------------------------------------ #
    def _schedule_source_load(self) -> None:
        self.info_var.set(t("正在枚举日志源…"))

        def worker():
            # worker 只入队：跨线程直接 after()/改控件在启动期会抛
            # "main thread is not in main loop"，且违反本仓库的线程约定
            try:
                groups = logsrc.collect(self.config, self.vhost_mgr)
                self._queue.put(("groups", groups))
            except Exception as e:  # noqa: BLE001
                self._queue.put(("groups_err", t("枚举日志源失败：{err}", err=e)))

        threading.Thread(target=worker, daemon=True).start()
        self._poll()

    def _apply_groups(self, groups: dict) -> None:
        self._groups = groups
        if not groups:
            self.group_cb.configure(values=[])
            self.file_cb.configure(values=[])
            self.info_var.set(t("暂无可用日志源，请确认 nginx / PHP / 站点已存在"))
            return
        # 优先恢复上次选择，否则默认 Nginx 组（再退化为首个组）
        last = (self.config.get_setting("log_last_source", "") if self.config else "")
        last_group, last_label = (last.split("::", 1) if "::" in last else ("", ""))
        if last_group in groups:
            group = last_group
        else:
            group = t("Nginx") if t("Nginx") in groups else next(iter(groups))
        self.group_cb.configure(values=list(groups.keys()))
        self.group_var.set(group)
        self._populate_files(group, restore_label=last_label if group == last_group else "")

    def _on_group_selected(self) -> None:
        self._populate_files(self.group_var.get())

    def _populate_files(self, group: str, restore_label: str = "") -> None:
        self._sources = self._groups.get(group, [])
        labels = [s.label for s in self._sources]
        self.file_cb.configure(values=labels)
        if not labels:
            self.file_var.set("")
            self._reset_and_reload()
            return
        if restore_label and restore_label in labels:
            self.file_var.set(restore_label)
        elif self.file_var.get() not in labels:
            prefer = next((f for f in _DEFAULT_PREFER if f in labels), labels[0])
            self.file_var.set(prefer)
        self._reset_and_reload()

    def _on_file_selected(self) -> None:
        if self.config and self._sources:
            idx = self.file_cb.current()
            label = self._sources[idx].label if 0 <= idx < len(self._sources) else ""
            if label:
                self.config.set_setting(
                    "log_last_source", f"{self.group_var.get()}::{label}")
        self._reset_and_reload()

    def _current_source(self) -> logsrc.LogSource | None:
        idx = self.file_cb.current()
        if 0 <= idx < len(self._sources):
            return self._sources[idx]
        return None

    def _current_path(self) -> str | None:
        src = self._current_source()
        return src.path if src else None

    def _reset_and_reload(self) -> None:
        """切换文件：清空显示/缓存并重置偏移后重新加载。"""
        self._offset = 0
        self._lines = []
        self._stats = {"err": 0, "warn": 0, "other": 0}
        self._clear_text()
        self.reload()

    def clear_view(self) -> None:
        """清屏：仅清显示区，行缓存保留（后续增量/过滤仍基于缓存）。"""
        self._clear_text()

    def _clear_text(self) -> None:
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.configure(state="disabled")

    def _open_dir(self) -> None:
        path = self._current_path()
        target = os.path.dirname(path) if path else self._nginx_mgr.logs_dir
        pu.open_path(target)

    # ------------------------------------------------------------------ #
    def reload(self) -> None:
        if self._busy:
            return
        path = self._current_path()
        if not path or not os.path.exists(path):
            self.info_var.set(t("文件不存在"))
            return
        self._busy = True

        def worker():
            try:
                size = os.path.getsize(path)
                mtime = os.path.getmtime(path)
                # 文件轮转或首次加载 → 重新读尾部
                if self._offset == 0 or size < self._offset:
                    content = self._tail(path)
                    kind = "full"
                else:
                    with open(path, "rb") as f:
                        f.seek(self._offset)
                        content = f.read(size - self._offset).decode("utf-8", errors="replace")
                    kind = "incr"
                self._offset = size
                self._queue.put(("data", (kind, content, size, mtime)))
            except Exception as e:  # noqa: BLE001
                self._queue.put(("error", t("{name}：{text}", name=type(e).__name__, text=e)))

        threading.Thread(target=worker, daemon=True).start()
        self._poll()

    def _tail(self, path: str) -> str:
        """读取文件尾部（最多 TAIL_BYTES / MAX_LINES 行）。"""
        size = os.path.getsize(path)
        read_len = min(size, TAIL_BYTES)
        with open(path, "rb") as f:
            f.seek(size - read_len)
            data = f.read(read_len)
        text = data.decode("utf-8", errors="replace")
        if read_len < size:
            idx = text.find("\n")
            if idx >= 0:
                text = text[idx + 1:]  # 丢弃首行截断的半行
        lines = text.splitlines()
        return "\n".join(lines[-MAX_LINES:])

    def _poll(self) -> None:
        # 窗口销毁竞态：worker 仍在跑时关窗 → 取队列 / 续排都会 TclError
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        try:
            kind, payload = self._queue.get_nowait()
        except queue.Empty:
            rearm_poll(self, self._poll, 60)
            return
        if kind in ("groups", "groups_err"):
            # 日志源枚举结果：与文件内容读取互不干扰，不参与 _busy 状态
            if kind == "groups_err":
                self.info_var.set(payload)
            else:
                self._apply_groups(payload)
            rearm_poll(self, self._poll, 60)
            return
        self._busy = False
        if kind == "error":
            self.info_var.set(payload)
            return
        kind2, content, size, mtime = payload
        self._size, self._mtime = size, mtime
        if kind2 == "full":
            self._clear_text()
            self._lines = []
            self._stats = {"err": 0, "warn": 0, "other": 0}
        self._append_lines(content.splitlines())
        self._update_info()

    def _append_lines(self, lines: list[str]) -> None:
        """新增行：更新行缓存与统计，按过滤条件插入显示。"""
        if not lines:
            self._update_info()
            return
        self._lines.extend(lines)
        if len(self._lines) > MAX_LINES:
            self._lines = self._lines[-MAX_LINES:]
        for line in lines:
            cls = self._classify(line)
            self._stats[cls or "other"] += 1
        kw = self.filter_var.get().strip()
        self.text.configure(state="normal")
        for line in lines:
            if kw and kw.lower() not in line.lower():
                continue
            self._insert_line(line)
        self.text.see("end")
        self.text.configure(state="disabled")
        self._update_info()

    def _render_filtered(self) -> None:
        """过滤关键字变化：基于行缓存全量重绘。"""
        kw = self.filter_var.get().strip()
        self._clear_text()
        self.text.configure(state="normal")
        for line in self._lines:
            if kw and kw.lower() not in line.lower():
                continue
            self._insert_line(line)
        self.text.see("end")
        self.text.configure(state="disabled")
        self._update_info()

    # ------------------------------------------------------------------ #
    def _classify(self, line: str) -> str:
        """返回 err / warn / ''（普通行）。error 日志按级别词，access 按状态码。"""
        low = line.lower()
        if any(w in low for w in _ERR_WORDS):
            return "err"
        if any(w in low for w in _WARN_WORDS):
            return "warn"
        m = _CODE_RE.search(line)
        if m:
            return "err" if m.group(1)[0] == "5" else "warn"
        return ""

    def _insert_line(self, line: str) -> None:
        self.text.insert("end", line + "\n")
        start = self.text.index("end-1c")
        self._tag_line(start, line)

    def _tag_line(self, start: str, line: str) -> None:
        """单行着色：级别 / 时间戳 / HTTP 状态码 / 关键字高亮。"""
        cls = self._classify(line)
        if cls:
            self.text.tag_add(cls, start, "end-1c")
        m = _TIME_RE.search(line)
        if m:
            self.text.tag_add("ts", f"{start}+{m.start()}c", f"{start}+{m.end()}c")
        m = _CODE_RE.search(line)
        if m:
            code = m.group(1)
            tag = "code5" if code[0] == "5" else "code4"
            self.text.tag_add(tag, f"{start}+{m.start(1)}c", f"{start}+{m.end(1)}c")
        kw = self.filter_var.get().strip()
        if kw:
            low, k = line.lower(), kw.lower()
            pos, step = 0, len(k)
            while True:
                i = low.find(k, pos)
                if i < 0:
                    break
                self.text.tag_add("hl", f"{start}+{i}c", f"{start}+{i + step}c")
                pos = i + step

    # ------------------------------------------------------------------ #
    def _update_info(self) -> None:
        parts = []
        size_txt = (
            f"{self._size / 1024:.0f} KB" if self._size < 1024 * 1024
            else f"{self._size / 1024 / 1024:.1f} MB"
        )
        from datetime import datetime
        mt = datetime.fromtimestamp(self._mtime).strftime("%H:%M:%S")
        total = len(self._lines)
        parts.append(f"{size_txt} · {mt} · " + t("{n} 行", n=total))
        kw = self.filter_var.get().strip()
        if kw:
            shown = sum(1 for ln in self._lines if kw.lower() in ln.lower())
            parts.append(t("显示 {n}", n=shown))
        if self._stats["err"]:
            parts.append(t("错误 {n}", n=self._stats["err"]))
        if self._stats["warn"]:
            parts.append(t("警告 {n}", n=self._stats["warn"]))
        self.info_var.set(" · ".join(parts))

    # ------------------------------------------------------------------ #
    def auto_refresh(self) -> None:
        """主窗口 tick 调用：仅「自动跟随」勾选时增量刷新。"""
        if self.follow_var.get():
            self.reload()

    def refresh_theme(self) -> None:
        self.text.configure(background=theme.LOG_BG, foreground=theme.LOG_FG)
        self.text.tag_configure("err", foreground=theme.ERR)
        self.text.tag_configure("warn", foreground=theme.WARN)
        self.text.tag_configure("ts", foreground=theme.LOG_ACCENT)
        self.text.tag_configure("code4", foreground=theme.WARN)
        self.text.tag_configure("code5", foreground=theme.ERR)
        self.text.tag_configure("hl", background=theme.HL_BG)
