# -*- coding: utf-8 -*-
"""「项目启动器」页签：项目列表 + 站点 URL / 命令清单 + 一键打开浏览器 / 编辑器 / 终端。

契约（主窗口 / 主题系统）：

- ``auto_refresh()``：8 秒 tick 调用，扫描走 worker + queue，主线程只 drain；
- ``refresh_theme()``：主题切换时重设 Treeview 斑马纹配色。

安全边界：命令只来自内置模板白名单或用户手动添加的自定义命令；站点 URL 只来自
nginx vhost 的 ``server_name``；编辑器只来自内置探测或用户设置的模板，参数按 argv
传递。点击才打开一次，没有任何自动执行，也不读取 ``.phpvm.json`` 里的命令。
"""
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from core import run_log
from core.i18n import t
from core.plugins import settings as plugin_settings
from core.plugins.project_launcher import (commands, editor, projects,
                                          supported)
from .. import theme
from .. import widgets as w
from ..window_utils import bind_context_menu, fit_window, rearm_poll

_BUSY_TIMEOUT = 30.0   # 秒：扫描线程异常退出时的兜底解锁


class ProjectLauncherPanel(ttk.Frame):
    """项目启动器面板。"""

    def __init__(self, master, config, notify):
        super().__init__(master, padding=8)
        self.config = config
        self.notify = notify
        self._queue: queue.Queue = queue.Queue()
        self._busy = False
        self._busy_since = 0.0
        self._all: list = []
        self._view: list = []
        self._commands: list[dict] = []
        self._selected_key = ""
        self._selected_command = ""
        self._sort_key = "name"
        self._sort_rev = False
        self._cmd_sort = "label"
        self._cmd_rev = False
        self._search = tk.StringVar()
        self._status = tk.StringVar(value=t("就绪"))
        self._recent_only = tk.BooleanVar(
            value=bool(plugin_settings.get(config, projects.KEY,
                                           "recent_first", False)))
        if self._recent_only.get():
            self._sort_key = "recent"
        current = editor.template(config) or (editor.choices(config) or [""])[0]
        self._editor_var = tk.StringVar(value=current)
        self._build()
        self.refresh()
        self._poll()

    # ------------------------------------------------------------------ #
    # 构建
    # ------------------------------------------------------------------ #
    def _build(self) -> None:
        self._header = w.PageHeader(self, title=t("项目启动器"), subtitle=t("就绪"))
        self._status = self._header.subtitle_var

        tb = w.Toolbar(
            self,
            primary=[
                {"text": t("在浏览器打开"), "kind": "accent",
                 "command": self._on_browse},
            ],
            secondary=[
                {"text": t("在编辑器打开"), "command": self._on_editor},
                {"text": t("在终端运行"), "command": self._on_run},
                {"text": t("打开目录"), "command": self._on_open_dir},
                {"text": t("刷新"), "command": self.refresh},
                {"text": t("选择目录"), "command": self._on_pick_www},
            ],
            overflow=[
                {"text": t("添加命令"), "command": self._on_add},
                {"text": t("删除命令"), "command": self._on_remove},
            ],
        )
        (self._browse_btn, self._editor_btn, self._btn_run, self._btn_open_dir,
         self._btn_refresh, self._btn_www) = tb.buttons

        frow = ttk.Frame(self)
        frow.pack(fill="x", pady=(0, theme.PAD_SM))
        ttk.Label(frow, text=t("搜索"), style="PageSub.TLabel").pack(side="left")
        self._search_entry = ttk.Entry(frow, textvariable=self._search, width=22)
        self._search_entry.pack(side="left", padx=(theme.PAD_SM, theme.PAD_MD))
        self._search_entry.bind("<Escape>", lambda _e: self._search.set(""))
        ttk.Checkbutton(frow, text=t("最近使用优先"), variable=self._recent_only,
                        command=self._on_recent_only).pack(side="left")
        self._editor_box = ttk.Combobox(
            frow, textvariable=self._editor_var, width=14,
            values=editor.choices(self.config))
        self._editor_box.pack(side="right")
        self._editor_box.bind("<<ComboboxSelected>>", lambda e: self._save_editor())
        ttk.Label(frow, text=t("编辑器"), style="PageSub.TLabel").pack(
            side="right", padx=(0, theme.PAD_XS))
        self._search.trace_add("write", lambda *_: self._render_projects())

        self._body = ttk.Frame(self)
        self._body.pack(fill="both", expand=True)
        self._cols = ttk.Frame(self._body)
        self._cols.pack(fill="both", expand=True)

        left = ttk.Frame(self._cols)
        left.pack(side="left", fill="both", expand=True)
        ttk.Label(left, text=t("项目"), style="Section.TLabel").pack(anchor="w")
        self._ptree = ttk.Treeview(left, columns=("php", "domains"),
                                   show="tree headings", selectmode="browse",
                                   height=14)
        self._ptree.column("#0", width=170)
        self._ptree.column("php", width=80)
        self._ptree.column("domains", width=150)
        self._ptree.pack(fill="both", expand=True, side="left")
        psb = ttk.Scrollbar(left, orient="vertical", command=self._ptree.yview)
        psb.pack(side="right", fill="y")
        self._ptree.configure(yscrollcommand=psb.set)

        right = ttk.Frame(self._cols)
        right.pack(side="left", fill="both", expand=True,
                   padx=(theme.PAD_MD, 0))
        ttk.Label(right, text=t("命令"), style="Section.TLabel").pack(anchor="w")
        self._ctree = ttk.Treeview(right, columns=("command", "source"),
                                   show="tree headings", selectmode="browse",
                                   height=14)
        self._ctree.column("#0", width=150)
        self._ctree.column("command", width=210)
        self._ctree.column("source", width=70, anchor="center")
        self._ctree.pack(fill="both", expand=True, side="left")
        csb = ttk.Scrollbar(right, orient="vertical", command=self._ctree.yview)
        csb.pack(side="right", fill="y")
        self._ctree.configure(yscrollcommand=csb.set)

        self._empty = w.EmptyState(
            self._body, title=t("暂无项目"),
            hint=t("站点地址来自站点映射（vhost）配置"),
            action_text=t("选择目录"), command=self._on_pick_www,
        )

        if not supported():
            ttk.Label(self, text=t("当前平台不支持"),
                      style="CardDim.TLabel").pack(side="right",
                                                   padx=(0, theme.PAD_MD))

        self._menu = tk.Menu(self, tearoff=False)
        self._ptree.bind("<<TreeviewSelect>>", lambda e: self._render_commands())
        self._ptree.bind("<Double-1>", lambda e: self._on_browse())
        bind_context_menu(self._ptree, self._show_menu)
        self._ctree.bind("<Double-1>", lambda e: self._on_run())
        self._refresh_headings()
        self.refresh_theme()

    def _refresh_headings(self) -> None:
        heads = (("#0", t("项目"), "name"), ("php", t("PHP"), "php"),
                 ("domains", t("域名"), "domains"))
        for column, base, key in heads:
            label = base
            if self._sort_key == key:
                label += " ▼" if self._sort_rev else " ▲"
            self._ptree.heading(column, text=label,
                                command=lambda k=key: self._sort_by(k))
        cmd_heads = (("#0", t("命令"), "label"), ("command", t("命令行"), "command"),
                     ("source", t("来源"), ""))
        for column, base, key in cmd_heads:
            if key:
                self._ctree.heading(column, text=base,
                                    command=lambda k=key: self._sort_cmd(k))
            else:
                self._ctree.heading(column, text=base)

    def _sort_by(self, key: str) -> None:
        if key == self._sort_key:
            self._sort_rev = not self._sort_rev
        else:
            self._sort_key, self._sort_rev = key, False
        self._recent_only.set(key == "recent")
        self._refresh_headings()
        self._render_projects()

    def _sort_cmd(self, key: str) -> None:
        if key == self._cmd_sort:
            self._cmd_rev = not self._cmd_rev
        else:
            self._cmd_sort, self._cmd_rev = key, False
        self._render_commands()

    def _on_recent_only(self) -> None:
        self._sort_key = "recent" if self._recent_only.get() else "name"
        self._sort_rev = False
        plugin_settings.set(self.config, projects.KEY, "recent_first",
                            bool(self._recent_only.get()))
        self._refresh_headings()
        self._render_projects()

    def _save_editor(self) -> None:
        saved, err = editor.set_template(self.config, self._editor_var.get())
        if err:
            self.notify(err, "error")
            return
        self._status.set(t("编辑器已设为：{name}", name=saved or t("自动")))

    # ------------------------------------------------------------------ #
    # 数据刷新（worker + 队列回主线程）
    # ------------------------------------------------------------------ #
    def auto_refresh(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        if self._busy:
            return
        self._busy = True
        self._busy_since = time.time()
        threading.Thread(target=self._worker, daemon=True).start()

    def _worker(self) -> None:
        try:
            found = projects.scan(self.config)
            self._queue.put(("data", found))
        except Exception as e:  # noqa: BLE001
            self._queue.put(("error", f"{type(e).__name__}: {e}"))

    def _poll(self) -> None:
        while True:
            try:
                msg = self._queue.get_nowait()
            except queue.Empty:
                break
            kind = msg[0]
            if kind == "data":
                self._busy = False
                self._all = msg[1]
                self._render_projects()
                self._status.set(t("共 {n} 个项目（{dir}）", n=len(self._all),
                                   dir=projects.resolve_www_dir(self.config)))
            elif kind == "error":
                self._busy = False
                self._status.set(t("扫描失败"))
                run_log.error("plugin",
                              t("项目启动器扫描失败：{err}", err=msg[1]))
            elif kind == "launch":
                result = msg[1]
                if result.get("ok"):
                    self._touch_recent(result.get("cwd", ""))
                    self._status.set(t("已打开终端：{cmd}",
                                       cmd=result.get("command", "")))
                else:
                    self._status.set(t("打开终端失败：{err}",
                                       err=result.get("error", "")))
                    self.notify(t("打开终端失败"), "error")
            elif kind == "browse":
                result = msg[1]
                if result.get("ok"):
                    self._touch_recent_by_name(result.get("project", ""))
                    self._status.set(t("已打开站点：{url}",
                                       url=result.get("url", "")))
                else:
                    self._status.set(t("打开浏览器失败：{err}",
                                       err=result.get("error", "")))
                    self.notify(t("打开浏览器失败"), "error")
            elif kind == "editor":
                result = msg[1]
                if result.get("ok"):
                    self._touch_recent_by_name(result.get("project", ""))
                    self._status.set(t("已用编辑器打开：{name}",
                                       name=result.get("project", "")))
                else:
                    self._status.set(t("打开编辑器失败：{err}",
                                       err=result.get("error", "")))
                    self.notify(t("打开编辑器失败"), "error")
            else:
                run_log.warning("plugin", t("未知的面板消息：{kind}", kind=kind))
        if self._busy and time.time() - self._busy_since > _BUSY_TIMEOUT:
            self._busy = False
            run_log.warning("plugin", t("项目扫描超时，已解锁刷新"))
        rearm_poll(self, self._poll, 150)

    # ------------------------------------------------------------------ #
    # 渲染
    # ------------------------------------------------------------------ #
    def refresh_theme(self) -> None:
        for tree in (getattr(self, "_ptree", None), getattr(self, "_ctree", None)):
            if tree is None:
                continue
            tree.tag_configure("odd", background=theme.ROW_ALT)
            tree.tag_configure("even", background=theme.CARD_BG)

    def _render_projects(self) -> None:
        q = self._search.get().strip()
        recent = projects.recent_keys(self.config)
        view = [p for p in self._all if projects.match_query(p, q)]
        self._view = projects.arrange(view, self._sort_key, self._sort_rev, recent)
        recent_set = set(recent)
        self._ptree.delete(*self._ptree.get_children())
        for i, p in enumerate(self._view):
            name = f"★ {p.name}" if p.key in recent_set else p.name
            if not projects.root_exists(p):
                name += t("（目录缺失）")
            self._ptree.insert(
                "", "end", iid=p.key, text=name,
                values=(p.php or "—", " ".join(p.domains) or "—"),
                tags=("odd" if i % 2 else "even",))

        if self._view:
            self._empty.hide()
            if not self._cols.winfo_ismapped():
                self._cols.pack(fill="both", expand=True)
            # 注意：部分 Tk 版本里 ``exists("")`` 返回真，空 key 会选中空串（无选中），
            # 必须先判空，否则首屏命令列表为空。
            key = (self._selected_key
                   if self._selected_key and self._ptree.exists(self._selected_key)
                   else self._view[0].key)
            self._selected_key = key
            self._ptree.selection_set(key)
            self._ptree.see(key)
        else:
            self._cols.pack_forget()
            self._empty.set_text(
                t("没有匹配的项目") if q else t("暂无项目"),
                t("站点地址来自站点映射（vhost）配置"),
            )
            self._empty.show()
        self._render_commands()

    def _render_commands(self) -> None:
        project = self._selected_project()
        items = commands.for_project(self.config, project) if project else []
        q = self._search.get().strip().lower()
        if q:
            items = [c for c in items
                     if q in str(c["label"]).lower()
                     or q in str(c["command"]).lower()
                     or q in t(c["label"]).lower()]
        if self._cmd_sort == "command":
            items.sort(key=lambda c: str(c["command"]).lower(), reverse=self._cmd_rev)
        elif self._cmd_rev:
            items.reverse()
        self._commands = items
        self._ctree.delete(*self._ctree.get_children())
        for i, c in enumerate(items):
            self._ctree.insert(
                "", "end", iid=c["id"], text=t(c["label"]),
                values=(c["command"], t("内置") if c["builtin"] else t("自定义")),
                tags=("odd" if i % 2 else "even",))
        children = self._ctree.get_children()
        if children:
            keep = self._selected_command
            self._ctree.selection_set(keep if keep in children else children[0])
            self._selected_command = self._ctree.selection()[0]
        btn = getattr(self, "_browse_btn", None)
        if btn is not None:
            btn.configure(state="normal" if projects.site_urls(project)
                          else "disabled")

    def _selected_project(self):
        sel = self._ptree.selection()
        if not sel:
            return None
        self._selected_key = sel[0]
        return next((p for p in self._view if p.key == sel[0]), None)

    def _selected_command(self) -> dict | None:
        sel = self._ctree.selection()
        if not sel:
            return None
        self._selected_command = sel[0]
        return commands.find(self._commands, sel[0])

    # ------------------------------------------------------------------ #
    # 最近使用
    # ------------------------------------------------------------------ #
    def _touch_recent(self, root: str) -> None:
        project = next((p for p in self._all
                        if p.key == projects.norm_key(root)), None)
        if project is not None:
            projects.touch_recent(self.config, project)
            self._render_projects()

    def _touch_recent_by_name(self, name: str) -> None:
        project = next((p for p in self._all if p.name == name), None)
        if project is not None:
            projects.touch_recent(self.config, project)
            self._render_projects()

    # ------------------------------------------------------------------ #
    # 操作
    # ------------------------------------------------------------------ #
    def _on_pick_www(self) -> None:
        current = projects.resolve_www_dir(self.config)
        start = current if os.path.isdir(current) else os.path.expanduser("~")
        path = filedialog.askdirectory(parent=self, initialdir=start,
                                       title=t("选择项目扫描目录"))
        if not path:
            return
        saved, err = projects.set_www_dir(self.config, path)
        if err:
            self.notify(err, "error")
            return
        self._status.set(t("已切换扫描目录：{path}", path=saved))
        self.refresh()

    def _show_menu(self, event) -> None:
        """项目列表右键：打开站点 / 编辑器 / 目录，或逐个选择域名、复制 URL。"""
        iid = self._ptree.identify_row(event.y)
        if iid:
            self._ptree.selection_set(iid)
        project = self._selected_project()
        if project is None:
            return
        self._menu.delete(0, "end")
        self._menu.add_command(label=t("在浏览器打开"), command=self._on_browse)
        self._menu.add_command(label=t("在编辑器打开"), command=self._on_editor)
        self._menu.add_command(label=t("打开目录"), command=self._on_open_dir)
        self._menu.add_separator()
        self._menu.add_command(label=t("复制项目路径"),
                               command=lambda: self._copy(project.root))
        urls = projects.site_urls(project)
        if urls:
            self._menu.add_separator()
            for url in urls:
                self._menu.add_command(
                    label=url, command=lambda u=url: self._browse_url(u))
            self._menu.add_separator()
            self._menu.add_command(label=t("复制站点 URL"),
                                   command=lambda u=urls[0]: self._copy(u))
        try:
            self._menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._menu.grab_release()

    def _copy(self, text: str) -> None:
        self.clipboard_clear()
        self.clipboard_append(text)
        self._status.set(t("已复制：{text}", text=text))

    def _on_browse(self) -> None:
        project = self._selected_project()
        if project is None:
            return
        urls = projects.site_urls(project)
        if not urls:
            msg = t("该项目没有可访问的站点（需在站点映射里配置域名）")
            self._status.set(msg)
            self.notify(msg, "warn")
            return
        self._browse_url(urls[0])

    def _browse_url(self, url: str) -> None:
        project = self._selected_project()
        if project is None:
            return
        self._status.set(t("正在打开浏览器…"))

        def worker():
            try:
                result = commands.open_site(project, url)
            except Exception as e:  # noqa: BLE001
                result = {"ok": False, "error": f"{type(e).__name__}: {e}"}
            self._queue.put(("browse", result))

        threading.Thread(target=worker, daemon=True).start()

    def _on_editor(self) -> None:
        project = self._selected_project()
        if project is None:
            return
        self._status.set(t("正在打开编辑器…"))

        def worker():
            try:
                result = editor.open_project(project, self.config)
            except Exception as e:  # noqa: BLE001
                result = {"ok": False, "error": f"{type(e).__name__}: {e}"}
            self._queue.put(("editor", result))

        threading.Thread(target=worker, daemon=True).start()

    def _on_run(self) -> None:
        if not supported():
            self.notify(t("当前平台不支持"), "warn")
            return
        project = self._selected_project()
        command = self._selected_command()
        if not project or not command:
            self._status.set(t("请先选择项目与命令"))
            return
        if not command["builtin"] and not messagebox.askyesno(
                t("确认运行"),
                t("即将在终端运行自定义命令：\n{cmd}\n\n请确认该命令由你自己添加。",
                  cmd=command["command"]),
                parent=self):
            return
        self._status.set(t("正在打开终端…"))

        def worker():
            try:
                result = commands.launch(self.config, project, command["id"])
            except Exception as e:  # noqa: BLE001
                result = {"ok": False, "error": f"{type(e).__name__}: {e}"}
            self._queue.put(("launch", result))

        threading.Thread(target=worker, daemon=True).start()

    def _on_open_dir(self) -> None:
        project = self._selected_project()
        if not project:
            return
        if not projects.root_exists(project):
            msg = t("项目目录不存在：{path}", path=project.root)
            self._status.set(msg)
            self.notify(msg, "warn")
            return
        try:
            if os.name == "nt":
                os.startfile(project.root)  # noqa: S606 - 只打开用户选中的项目目录
            elif sys.platform == "darwin":
                subprocess.Popen(["open", project.root])
            else:
                subprocess.Popen(["xdg-open", project.root])
        except Exception as e:  # noqa: BLE001
            self.notify(t("打开目录失败：{err}", err=e), "error")
            return
        projects.touch_recent(self.config, project)
        self._render_projects()

    def _on_add(self) -> None:
        project = self._selected_project()
        dlg = tk.Toplevel(self)
        dlg.title(t("添加命令"))
        dlg.configure(bg=theme.BG)
        dlg.transient(self.winfo_toplevel())
        dlg.resizable(False, False)

        name = tk.StringVar()
        cmd = tk.StringVar()
        only_this = tk.BooleanVar(value=False)
        body = ttk.Frame(dlg, padding=(theme.PAD_LG, theme.PAD_MD))
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=t("名称")).grid(row=0, column=0, sticky="w", pady=4)
        name_entry = ttk.Entry(body, textvariable=name, width=34)
        name_entry.grid(row=0, column=1, pady=4)
        ttk.Label(body, text=t("命令行")).grid(row=1, column=0, sticky="w", pady=4)
        ttk.Entry(body, textvariable=cmd, width=34).grid(row=1, column=1, pady=4)
        ttk.Checkbutton(body, text=t("仅当前项目可用"),
                        variable=only_this).grid(row=2, column=1, sticky="w", pady=4)
        ttk.Label(body, text=t("命令不会自动执行，需在此面板手动点击运行。"),
                  style="CardDim.TLabel").grid(row=3, column=0, columnspan=2,
                                              sticky="w", pady=(8, 0))

        def submit():
            entry, err = commands.add_custom(
                self.config, name.get(), cmd.get(),
                project.root if (only_this.get() and project) else "")
            if err:
                messagebox.showerror(t("添加失败"), err, parent=dlg)
                return
            dlg.destroy()
            self._status.set(t("已添加命令：{name}", name=entry["label"]))
            self._render_commands()

        btns = ttk.Frame(body)
        btns.grid(row=4, column=0, columnspan=2, sticky="e", pady=(12, 0))
        ttk.Button(btns, text=t("取消"), command=dlg.destroy).pack(side="right")
        ttk.Button(btns, text=t("确定"), command=submit,
                   style="Accent.TButton").pack(side="right", padx=(0, 6))

        dlg.bind("<Escape>", lambda _e: dlg.destroy())
        fit_window(dlg, self.winfo_toplevel())
        try:
            name_entry.focus_set()
        except tk.TclError:
            pass
        dlg.grab_set()

    def _on_remove(self) -> None:
        command = self._selected_command()
        if not command:
            return
        if command["builtin"]:
            self.notify(t("内置命令不可删除"), "warn")
            return
        if not messagebox.askyesno(
                t("删除命令"),
                t("确定删除自定义命令「{name}」？", name=command["label"]),
                parent=self):
            return
        if commands.remove_custom(self.config, command["id"]):
            self._status.set(t("已删除命令"))
            self._render_commands()
