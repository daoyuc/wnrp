# -*- coding: utf-8 -*-
"""「下载 PHP 版本」对话框：官方源候选列表 → 自动适配 → 下载安装。

- 候选列表：releases.json 为主源 + archives/ 补充 7.x 旧版，标注 已安装/可更新/可安装
- 线程安全模式：默认 NTS（FastCGI 官方推荐），可手动切换 TS
- 更新内容：选中版本后在列表下方展示 php.net 官方更新日志——「可更新」显示
  已装版本 → 最新版之间的全部变更（含安全修复统计），「可安装」显示该版本说明
- 下载进度条 + 阶段文字；完成后回调刷新版本列表
"""
import queue
import threading
import time
import tkinter as tk
import tkinter.ttk as ttk
import webbrowser
from tkinter import messagebox

from core import run_log
from core.config import Config
from core.i18n import t
from core.php_changelog import (
    LINE_COMPONENT,
    LINE_ITEM,
    LINE_SECURITY,
    LINE_VERSION,
    changelog_url,
    notes_for_upgrade,
    summarize,
    view_lines,
)
from core.php_downloader import (
    build_candidates,
    detect_arch,
    version_key,
)
from core.php_installer import default_port_for, install, install_dir_for
from core.php_manager import PhpManager
from . import theme
from .window_utils import fit_window, rearm_poll

STATE_INSTALLED = t("已安装")
STATE_UPDATE = t("可更新")
STATE_READY = t("可安装")


def state_for(installed_display: str, cand_version: str) -> tuple[str, str]:
    """已装版本号 + 候选版本号 → (状态文案, treeview tag)。

    目录已存在但解析出的版本号低于候选 → 「可更新」；display 为空（php -v
    解析失败）或比较失败时保守判「已安装」，绝不误导成可更新。
    """
    disp = (installed_display or "").strip()
    if disp:
        try:
            if version_key(disp) < version_key(cand_version):
                return STATE_UPDATE, "update"
        except TypeError:  # 版本串含非数字段，无法可靠比较
            pass
    return STATE_INSTALLED, "installed"

# 进度阶段 → 界面文案
_STAGE_TEXT = {
    "下载": t("正在下载"),
    "校验": t("正在校验 SHA-256"),
    "解压": t("正在解压"),
    "落盘": t("正在落盘到目标目录"),
    "生成配置": t("正在生成 php.ini"),
    "验证": t("正在运行 php -v 验证"),
}


def _load_worker(q, php_mgr):
    """后台拉候选列表 + 解析已装版本号（只持有队列与 PhpManager，不持有对话框）。"""
    try:
        candidates = build_candidates(include_legacy=True)
        versions = php_mgr.scan_versions()
        # 解析已装版本号（php -v，带 mtime 缓存 + 并发）：scan_versions 不解析，
        # display 恒为空串会让旧版本永远显示「已安装」而看不到「可更新」
        php_mgr.resolve(refresh_status=False)
        installed = {v.name: v.display for v in versions}
        q.put(("loaded", candidates, installed))
    except Exception as e:  # noqa: BLE001
        q.put(("load_error", f"{type(e).__name__}: {e}"))


def _notes_worker(q, seq, series, latest, base):
    """后台取更新日志，结果以 ("notes", …) 回投队列（联网失败只提示，不影响安装）。"""
    try:
        notes = notes_for_upgrade(series, base, latest)
        q.put(("notes", seq, latest, base, notes, ""))
    except Exception as e:  # noqa: BLE001
        q.put(("notes", seq, latest, base, [], f"{type(e).__name__}: {e}"))


class DownloadDialog(tk.Toplevel):
    """下载并安装新版 PHP 的模态对话框。"""

    def __init__(self, master, php_mgr: PhpManager, config: Config, on_installed=None):
        super().__init__(master)
        self.php_mgr = php_mgr
        self.config = config
        self.on_installed = on_installed

        self.arch = detect_arch()
        self.ts_mode = tk.StringVar(value="nts")
        self.queue = queue.Queue()
        self._candidates = []
        self._installed = {}        # name -> display（已装版本号，可能为空串）
        self._selected = None       # 当前选中的 SeriesCandidate
        self._selected_state = STATE_READY
        self._busy = False
        self._busy_t0 = 0.0             # 本轮安装开始时刻（进度文本显示耗时）
        self._last_progress = None      # 最近一次进度消息（poll 空转时重绘以刷新耗时）
        self._stop = threading.Event()   # 置位后 worker 中断下载
        self._pending_close = False      # 取消后自动关窗
        self._indeterminate = False      # 进度条是否处于不确定模式
        self._notes_seq = 0              # 更新内容请求序号（只采纳最新一次，丢弃过期结果）
        self._notes_key = None           # 最近一次请求的 (系列, 已装版本, 目标版本)，去重用

        self.title(t("下载 PHP 版本"))
        self.resizable(True, True)
        self.transient(master)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind("<Escape>", lambda _e: self._on_close())

        self._build_ui()
        self._center()
        self._start_load()
        self.after(80, self._poll)

    # ------------------------------------------------------------------ UI #
    def _build_ui(self):
        st = theme.setup_style(self)
        root = ttk.Frame(self, style="Card.TFrame", padding=18)
        root.pack(fill="both", expand=True)

        # 标题区
        head = ttk.Frame(root, style="Card.TFrame")
        head.pack(fill="x", pady=(0, 12))
        ttk.Label(head, text=t("下载 PHP 版本"), style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            head,
            text=t("数据源 windows.php.net，自动适配当前系统架构"),
            style="SubTitle.TLabel",
        ).pack(anchor="w", pady=(2, 0))
        arch_badge = tk.Label(
            head, text=t("本机 {arch}", arch=self.arch.upper()),
            bg=theme.PRIMARY_LIGHT, fg=theme.TEXT, font=(theme.FONT, 9, "bold"),
            padx=12, pady=4,
        )
        arch_badge.pack(side="right", anchor="n")

        # 候选列表区
        list_frame = ttk.Frame(root, style="Card.TFrame")
        # 候选列表固定 5 行高度（可滚动）；窗口多出来的空间全部让给下方「更新内容」
        list_frame.pack(fill="x", pady=(0, 12))
        self._hint_bar = ttk.Frame(list_frame, style="Card.TFrame")
        self._hint_bar.pack(fill="x", pady=(0, 6))
        self._hint = ttk.Label(self._hint_bar, text=t("正在获取可用版本…"),
                               style="SubTitle.TLabel", anchor="w")
        self._hint.pack(side="left")
        self._retry_btn = ttk.Button(self._hint_bar, text=t("重试"),
                                     command=self._on_retry)
        self._retry_btn.pack(side="right")
        self._retry_btn.pack_forget()

        cols = ("series", "installed", "ts", "compiler", "size", "state")
        widths = {"series": 110, "installed": 100, "ts": 60, "compiler": 80,
                  "size": 80, "state": 100}
        self._tree = ttk.Treeview(
            list_frame, columns=cols, show="headings", selectmode="browse",
            height=5,
        )
        col_text = {"series": t("最新版本"), "installed": t("本机版本"),
                    "ts": t("线程"), "compiler": t("编译器"),
                    "size": t("大小"), "state": t("状态")}
        for col in cols:
            self._tree.heading(col, text=col_text[col])
            self._tree.column(col, width=widths[col], anchor="w" if col == "series" else "center",
                              stretch=col in ("series",))
        self._tree.tag_configure("installed", foreground=theme.GRAY)
        self._tree.tag_configure("update", foreground=theme.WARN, font=(theme.FONT, 9, "bold"))
        self._tree.tag_configure("ready", foreground=theme.TEXT)
        vsb = ttk.Scrollbar(list_frame, orient="vertical", command=self._tree.yview)
        self._tree.configure(yscrollcommand=vsb.set)
        self._tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self._tree.bind("<<TreeviewSelect>>", self._on_select)

        # 更新内容区：选中版本的官方更新日志（升级时为「已装 → 最新」的累计变更）
        notes_box = ttk.Frame(root, style="Card.TFrame")
        notes_box.pack(fill="both", expand=True, pady=(0, 12))
        notes_head = ttk.Frame(notes_box, style="Card.TFrame")
        notes_head.pack(fill="x", pady=(0, 4))
        ttk.Label(notes_head, text=t("更新内容"), style="Section.TLabel").pack(side="left")
        self._btn_changelog = ttk.Button(notes_head, text=t("官方完整日志"),
                                         command=self._open_changelog)
        self._btn_changelog.pack(side="right")
        self._btn_changelog.state(["disabled"])
        self._notes_summary = ttk.Label(notes_box, text=t("选择一个版本查看更新内容"),
                                        style="SubTitle.TLabel", anchor="w")
        self._notes_summary.pack(fill="x", pady=(0, 4))
        notes_wrap = ttk.Frame(notes_box, style="Card.TFrame")
        notes_wrap.pack(fill="both", expand=True)
        self._notes = tk.Text(
            notes_wrap, height=8, wrap="word", font=(theme.FONT, 9),
            background=theme.PANEL_ALT, foreground=theme.TEXT, relief="flat",
            padx=10, pady=6, state="disabled", cursor="arrow",
        )
        notes_vsb = ttk.Scrollbar(notes_wrap, orient="vertical", command=self._notes.yview)
        self._notes.configure(yscrollcommand=notes_vsb.set)
        notes_vsb.pack(side="right", fill="y")
        self._notes.pack(side="left", fill="both", expand=True)
        self._notes.tag_configure(
            LINE_VERSION, font=(theme.FONT, 10, "bold"), foreground=theme.PRIMARY,
            spacing1=8, spacing3=2)
        self._notes.tag_configure(
            LINE_COMPONENT, font=(theme.FONT, 9, "bold"), foreground=theme.TEXT,
            spacing1=4)
        self._notes.tag_configure(LINE_ITEM, lmargin1=14, lmargin2=24)
        self._notes.tag_configure(
            LINE_SECURITY, lmargin1=14, lmargin2=24, foreground=theme.WARN)
        self._notes.tag_configure("hint", foreground=theme.GRAY)

        # 配置区（卡片）
        cfg = ttk.Frame(root, style="Card.TFrame", relief="solid", padding=12)
        cfg.pack(fill="x", pady=(0, 12))
        ttk.Label(cfg, text=t("安装配置"), style="Section.TLabel").grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 8))

        ttk.Label(cfg, text=t("线程安全模式："), style="SubTitle.TLabel").grid(
            row=1, column=0, sticky="w")
        ts_frame = ttk.Frame(cfg, style="Card.TFrame")
        ts_frame.grid(row=1, column=1, sticky="w")
        for val, label in (("nts", t("NTS（FastCGI 推荐）")), ("ts", t("TS（线程安全）"))):
            rb = tk.Radiobutton(
                ts_frame, text=label, value=val, variable=self.ts_mode,
                command=self._on_ts_change, bg=theme.CARD_BG, fg=theme.TEXT,
                activebackground=theme.CARD_BG, activeforeground=theme.TEXT,
                selectcolor=theme.CARD_BG, font=(theme.FONT, 9),
                highlightthickness=0, bd=0,
            )
            rb.pack(side="left", padx=(0, 14))

        self._summary = ttk.Label(cfg, text=t("请选择一个版本"), style="SubTitle.TLabel",
                                  background=theme.CARD_BG, anchor="w")
        self._summary.grid(row=2, column=0, columnspan=3, sticky="w", pady=(8, 0))

        # 进度区（进度条 + 取消按钮同一行，保证不挤占底部操作区）
        prog = ttk.Frame(root, style="Card.TFrame")
        prog.pack(fill="x", pady=(0, 12))
        bar_row = ttk.Frame(prog, style="Card.TFrame")
        bar_row.pack(fill="x")
        self._prog = ttk.Progressbar(bar_row, maximum=100, mode="determinate")
        self._prog.pack(side="left", fill="x", expand=True)
        self._btn_cancel = ttk.Button(bar_row, text=t("取消"), command=self._on_cancel)
        self._prog_text = ttk.Label(prog, text="", style="SubTitle.TLabel", anchor="w")
        self._prog_text.pack(fill="x", pady=(4, 0))

        # 操作区：先于内容区分配空间（side=bottom），保证右下角按钮始终可见
        actions = ttk.Frame(root, style="Card.TFrame")
        actions.pack(side="bottom", fill="x", before=head)
        self._btn_install = ttk.Button(actions, text=t("开始下载"), style="Accent.TButton",
                                       command=self._on_install)
        self._btn_install.pack(side="right")
        ttk.Button(actions, text=t("关闭"), command=self._on_close).pack(side="right", padx=(0, 10))
        self._btn_install.state(["disabled"])

    def _center(self):
        """按屏幕可用工作区收敛窗口大小并居中，保证右下角按钮可见。"""
        fit_window(self, self.master, width=820, height=820,
                   min_width=640, min_height=600)

    # ---------------------------------------------------------- 加载候选列表 #
    def _start_load(self):
        # 线程变量不能叫 t：会遮蔽模块级的 i18n 函数 t()（整个函数域内变局部变量）
        th = threading.Thread(target=_load_worker, args=(self.queue, self.php_mgr),
                              daemon=True)
        th.start()

    def _on_retry(self):
        self._retry_btn.pack_forget()
        self._hint.config(text=t("正在获取可用版本…"))
        self._start_load()

    def _state_for(self, cand) -> tuple[str, str]:
        name = install_dir_for(cand.series)
        if name not in self._installed:
            return STATE_READY, "ready"
        return state_for(self._installed.get(name, ""), cand.version)

    def _render_candidates(self):
        self._tree.delete(*self._tree.get_children())
        updatable = 0
        for cand in self._candidates:
            name = install_dir_for(cand.series)
            pkg = cand.package("nts", self.arch) or cand.package("ts", self.arch)
            if pkg is None:
                continue
            state, tag = self._state_for(cand)
            if state == STATE_UPDATE:
                updatable += 1
            ts = "NTS" if pkg.ts_mode == "nts" else "TS"
            local = (self._installed.get(name) or "").strip()
            if name in self._installed and not local:
                local = t("已安装")  # php -v 解析失败：只知道目录在
            self._tree.insert(
                "", "end",
                iid=cand.series,
                values=(cand.version, local or "-", ts, pkg.compiler.upper(),
                        pkg.size or "-", state),
                tags=(tag,),
            )
        if self._candidates:
            text = t("共 {n} 个可用版本（含历史归档）", n=len(self._candidates))
            if updatable:
                text += " · " + t("{k} 个已装版本可更新", k=updatable)
            self._hint.config(text=text)
        else:
            self._hint.config(text=t("暂无可安装的版本"))

    def _on_select(self, _evt=None):
        sel = self._tree.selection()
        if not sel:
            self._selected = None
            self._btn_install.state(["disabled"])
            self._summary.config(text=t("请选择一个版本"))
            self._notes_seq += 1  # 作废在途的更新内容请求
            self._notes_key = None
            self._set_notes_text([], t("选择一个版本查看更新内容"))
            self._btn_changelog.state(["disabled"])
            return
        series = sel[0]
        cand = next((c for c in self._candidates if c.series == series), None)
        if cand is None:
            return
        self._selected = cand
        self._selected_state = self._state_for(cand)[0]
        if self._selected_state == STATE_INSTALLED:
            self._btn_install.state(["disabled"])
        else:
            self._btn_install.state(["!disabled"])
        self._update_summary()
        self._load_notes(cand)

    # ------------------------------------------------------------ 更新内容 #
    def _load_notes(self, cand):
        """后台拉取选中版本的官方更新日志（升级取「已装 → 最新」的累计变更）。"""
        state = self._selected_state
        installed = (self._installed.get(install_dir_for(cand.series)) or "").strip()
        base = installed if state == STATE_UPDATE else None
        key = (cand.series, base, cand.version)
        self._btn_changelog.state(["!disabled"])
        if key == self._notes_key:
            return  # 同一选择的重复事件（selection_set 会触发 <<TreeviewSelect>>）
        self._notes_key = key
        self._notes_seq += 1
        seq = self._notes_seq
        self._notes_summary.config(text=t("正在获取 PHP {ver} 的更新内容…", ver=cand.version))
        self._set_notes_text([], "")
        # worker 只持有队列、不持有对话框：对话框先于 worker 结束时，
        # 若线程是最后一个引用者，Tk 变量会在非主线程析构并触发 Tcl 异步句柄崩溃
        threading.Thread(
            target=_notes_worker,
            args=(self.queue, seq, cand.series, cand.version, base),
            daemon=True).start()

    def _handle_notes(self, seq, latest, base, notes, err):
        if seq != self._notes_seq:
            return  # 用户已切换选择：丢弃过期结果
        if err:
            self._notes_key = None  # 失败不缓存：再次选中同一版本时允许重试
            self._notes_summary.config(
                text=t("获取更新内容失败：{err}（可点「官方完整日志」在浏览器查看）", err=err))
            self._set_notes_text([], "")
            return
        if not notes:
            self._notes_summary.config(text=t("官方日志中暂无 PHP {ver} 的更新说明", ver=latest))
            self._set_notes_text([], "")
            return
        info = summarize(notes)
        head = (t("PHP {old} → {new}", old=base, new=latest) if base
                else t("PHP {new}", new=latest))
        text = head + " · " + t("{v} 个版本 · {i} 条变更", v=info["versions"], i=info["items"])
        if info["security"]:
            text += " · " + t("含 {n} 条安全修复", n=info["security"])
        self._notes_summary.config(text=text)
        self._set_notes_text(view_lines(notes), "")

    def _set_notes_text(self, lines, placeholder: str):
        """重绘更新内容文本框（只读；按行类型套样式）。"""
        w = self._notes
        w.configure(state="normal")
        w.delete("1.0", "end")
        if placeholder:
            w.insert("end", placeholder, "hint")
        for kind, text in lines:
            if kind in (LINE_ITEM, LINE_SECURITY):
                w.insert("end", "• " + text + "\n", kind)
            else:
                w.insert("end", text + "\n", kind)
        w.configure(state="disabled")
        w.yview_moveto(0)

    def _open_changelog(self):
        """在浏览器打开官方完整更新日志（定位到选中版本）。"""
        cand = self._selected
        if cand is None:
            return
        try:
            webbrowser.open(changelog_url(cand.version))
        except Exception as e:  # noqa: BLE001
            run_log.error("ui", t("无法打开浏览器：{err}", err=e))

    def _on_ts_change(self):
        if self._selected:
            self._update_summary()

    def _update_summary(self):
        cand = self._selected
        if cand is None:
            self._summary.config(text=t("请选择一个版本"))
            return
        name = install_dir_for(cand.series)
        port = default_port_for(name, self.config)
        pkg = cand.package(self.ts_mode.get(), self.arch)
        if pkg is None:
            pkg = cand.package("ts" if self.ts_mode.get() == "nts" else "nts", self.arch)
        size = pkg.size if pkg else "-"
        if self._selected_state == STATE_UPDATE:
            inst = self._installed.get(name, "?")
            status = t("（已装 {old}，可更新到 {new}）", old=inst, new=cand.version)
        elif self._selected_state == STATE_INSTALLED:
            status = t("（已安装 {inst}）", inst=self._installed.get(name, cand.version))
        else:
            status = t("（全新安装）")
        self._summary.config(
            text=t("将安装 PHP {ver} {ts} → 目录 {name}，默认端口 {port}，包大小 {size}{status}",
                   ver=cand.version, ts=self.ts_mode.get().upper(), name=name,
                   port=port, size=size, status=status)
        )

    # ------------------------------------------------------------ 下载安装 #
    def _on_install(self):
        cand = self._selected
        if cand is None or self._busy:
            return
        if self._selected_state == STATE_INSTALLED:
            messagebox.showinfo(t("提示"), t("该版本已安装，请选择其他版本。"), parent=self)
            return
        pkg = cand.package(self.ts_mode.get(), self.arch)
        if pkg is None:
            messagebox.showerror(t("错误"), t("该版本在当前架构下没有可用安装包。"), parent=self)
            return
        self._set_busy(True)
        self._busy_t0 = time.monotonic()
        self._stop.clear()
        self._pending_close = False
        self._reset_progress()
        self._prog_text.config(text=f"{t('正在下载')}… 0%")
        self._btn_cancel.pack(side="right", padx=(8, 0))
        self._btn_cancel.state(["!disabled"])
        # 同上：不能叫 t（遮蔽 i18n 函数会让前面对话框文案的 t() 报 UnboundLocalError）
        th = threading.Thread(target=self._install_worker, args=(pkg,), daemon=True)
        th.start()

    def _install_worker(self, pkg):
        try:
            result = install(pkg, self.config, progress=self._on_progress,
                             stop_event=self._stop)
            self.queue.put(("installed", result))
        except Exception as e:  # noqa: BLE001
            self.queue.put(("install_error", f"{type(e).__name__}: {e}"))

    def _on_progress(self, stage: str, ratio: float | None, detail: str = ""):
        self.queue.put(("progress", stage, ratio, detail))

    def _on_cancel(self):
        """请求中断下载（worker 在下一个数据块边界退出，最迟一个读超时）。"""
        if not self._busy:
            return
        self._stop.set()
        self._btn_cancel.state(["disabled"])
        self._prog_text.config(text=t("正在取消…"))

    # ------------------------------------------------------------ 事件轮询 #
    def _poll(self):
        # 窗口销毁竞态：安装 worker 仍在跑时关窗 → 取队列 / 续排都会 TclError
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        while True:
            try:
                msg = self.queue.get_nowait()
            except queue.Empty:
                break
            try:
                kind = msg[0]
                if kind == "loaded":
                    _, candidates, installed = msg
                    self._candidates = candidates
                    self._installed = installed
                    self._render_candidates()
                    if candidates:
                        # 默认选中：优先已装且「可更新」的最新系列，其次第一个未安装的版本
                        pick = next((c for c in candidates
                                     if self._state_for(c)[0] == STATE_UPDATE), None)
                        if pick is None:
                            pick = next((c for c in candidates
                                         if install_dir_for(c.series) not in installed), None)
                        if pick is not None:
                            self._tree.selection_set(pick.series)
                            self._tree.see(pick.series)
                            self._on_select()
                elif kind == "load_error":
                    _, err = msg
                    self._hint.config(text=t("获取版本列表失败：{err}（请检查网络后重试）", err=err))
                    self._tree.delete(*self._tree.get_children())
                    self._retry_btn.pack(side="right")
                elif kind == "notes":
                    self._handle_notes(*msg[1:])
                elif kind == "progress":
                    self._render_progress(*msg[1:])
                elif kind == "installed":
                    self._handle_result(msg[1])
                elif kind == "install_error":
                    self._finish_failed(t("安装失败：{err}", err=msg[1]))
            except Exception as e:  # noqa: BLE001 - 单条消息失败只丢这一条
                # 不放开 busy 会让弹窗永久停在「安装中」，这里先恢复交互再上报
                self._set_busy(False)
                self._reset_progress()
                self._hint.config(text=t("内部错误：{err}", err=e))
                run_log.error("ui", t("内部错误：{err}", err=e))
        # 队列空转时也按最近一条消息重绘：耗时持续跳动，连接 / 停滞期不再是死寂的 0%
        if self._busy and self._last_progress:
            self._render_progress(*self._last_progress)
        rearm_poll(self, self._poll)

    def _render_progress(self, stage: str, ratio: float | None, detail: str = ""):
        if self._stop.is_set():
            return  # 已请求取消：保留「正在取消…」提示，不被残留进度覆盖
        self._last_progress = (stage, ratio, detail)
        elapsed = (f" · {time.monotonic() - self._busy_t0:.0f}s"
                   if self._busy_t0 else "")
        base = _STAGE_TEXT.get(stage, stage)
        suffix = f" {detail}" if detail else ""
        if ratio is None:
            # 大小未知 / 不确定阶段：用滚动条表示「仍在进行」，不再伪装成 100%
            self._set_indeterminate(True)
            self._prog_text.config(text=f"{base}…{elapsed}{suffix}")
        else:
            self._set_indeterminate(False)
            pct = max(0.0, min(100.0, ratio * 100))
            self._prog.configure(value=pct)
            self._prog_text.config(text=f"{base}… {pct:.1f}%{elapsed}{suffix}")

    def _set_indeterminate(self, on: bool):
        """切换进度条确定 / 滚动模式（避免总大小未知时进度条卡在 100%）。"""
        if on == self._indeterminate:
            return
        self._indeterminate = on
        if on:
            self._prog.configure(mode="indeterminate")
            self._prog.start(15)
        else:
            self._prog.stop()
            self._prog.configure(mode="determinate")

    def _reset_progress(self):
        self._set_indeterminate(False)
        self._prog.configure(mode="determinate", value=0)
        self._prog_text.config(text="")
        self._hide_cancel()

    def _hide_cancel(self):
        self._btn_cancel.pack_forget()

    def _finish_failed(self, text: str):
        """失败收尾：解除 busy、复位进度，必要时（用户已请求关闭）直接关窗。"""
        self._set_busy(False)
        self._reset_progress()
        if self._pending_close:
            self._safe_destroy()
            return
        messagebox.showerror(t("安装失败"), text, parent=self)

    def _handle_result(self, result):
        self._set_busy(False)
        self._reset_progress()
        if getattr(result, "cancelled", False):
            # 用户取消不是错误：不弹错误框，按需关窗
            if self._pending_close:
                self._safe_destroy()
            return
        if result.ok:
            msg = (f"{result.message}\n\n"
                   + t("已自动完成：ini 配置生成、端口分配（{port}）。", port=result.port)
                   + "\n" + t("可在主界面直接启动该版本。"))
            messagebox.showinfo(t("安装完成"), msg, parent=self)
            if callable(self.on_installed):
                try:
                    self.on_installed()
                except Exception:  # noqa: BLE001
                    pass
            self._safe_destroy()
        else:
            if self._pending_close:
                self._safe_destroy()
                return
            messagebox.showerror(t("安装失败"), result.message, parent=self)

    # ---------------------------------------------------------------- 辅助 #
    def _set_busy(self, busy: bool):
        self._busy = busy
        state = ["disabled"] if busy else ["!disabled"]
        if not busy and (self._selected is None or self._selected_state == STATE_INSTALLED):
            state = ["disabled"]
        self._btn_install.state(state)
        self._tree.state(["disabled"] if busy else ["!disabled"])

    def _on_close(self):
        if self._busy:
            # 真卡住时不能把用户锁在窗里：允许取消后关闭
            if not messagebox.askyesno(
                t("提示"), t("下载安装进行中，是否取消并关闭？"), parent=self
            ):
                return
            self._pending_close = True
            self._on_cancel()
            return
        self._safe_destroy()

    def _safe_destroy(self):
        if self.winfo_exists():
            self.destroy()
