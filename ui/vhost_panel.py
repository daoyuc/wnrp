# -*- coding: utf-8 -*-
"""站点映射页：nginx server 块 ↔ FastCGI 端口 ↔ PHP 版本矩阵。

- 展示域名 / 配置文件 / fastcgi_pass 端口 / 反查 PHP 版本 / 项目 root；
- 异常项红色高亮：端口未映射到任何已配置 PHP 版本；
- 双击行打开对应 nginx 配置文件；工具栏支持刷新与打开 vhost 目录。
"""
import os
import queue
import threading
import tkinter as tk
import webbrowser
from tkinter import messagebox, ttk

from core import hosts_manager, process_utils as pu, project_config, site_service
from core.i18n import t
from core.vhost_manager import VhostEntry, VhostManager
from .site_wizard import SiteWizardDialog
from .diag_dialog import DiagDialog
from . import theme
from . import widgets as w
from .window_utils import QueueDrainer

COLUMNS = [
    ("server_name", t("域名"), 230, "w"),
    ("hosts", t("hosts 映射"), 150, "w"),
    ("file", t("配置文件"), 130, "w"),
    ("port", t("端口"), 70, "center"),
    ("php", t("PHP 版本"), 90, "center"),
    ("root", t("项目根目录"), 300, "w"),
    ("note", t("说明"), 150, "w"),
]
_OK_MARK = "✔"
_WARN_MARK = "⚠"


class VhostPanel(ttk.Frame):
    """站点映射页签。"""

    def __init__(self, master, vhost_mgr: VhostManager, notify, php_mgr=None):
        super().__init__(master, padding=8)
        self.vhost_mgr = vhost_mgr
        self.notify = notify
        self.php_mgr = php_mgr  # 供「套用项目配置」切换 PHP 端口（可为 None）
        self._queue: queue.Queue = queue.Queue()
        self._busy = False
        self._entries: list[VhostEntry] = []
        self._view: list[VhostEntry] = []  # 过滤后实际展示的行（选中索引以它为准）
        self._drainer = QueueDrainer(self, self._queue, lambda item: self._dispatch(*item))
        self._fixing = False    # include 一键修复进行中

        self._build()
        self.refresh()
        self._start_drain()

    # ------------------------------------------------------------------ #
    def _build(self) -> None:
        w.PageHeader(
            self, title=t("站点映射"),
            subtitle=t("「新建站点」按向导生成 Laravel/WordPress/ThinkPHP 等配置，并自动写 hosts；"
                       "双击行打开配置文件"),
        )
        tb = w.Toolbar(
            self,
            primary=[
                {"text": t("＋ 新建站点…"), "kind": "accent",
                 "command": self._open_wizard},
            ],
            secondary=[
                {"text": t("刷新"), "command": self.refresh},
                {"text": t("一键体检"), "command": self._run_diag},
                {"text": t("打开 vhost 目录"), "command": self._open_dir},
            ],
            overflow=[
                {"text": t("还原 hosts 备份"), "command": self._restore_hosts},
            ],
        )
        (self.btn_new, self.btn_refresh, self.btn_diag,
         self.btn_open_dir) = tb.buttons
        self._hosts_restore_menu = tb.overflow_menu
        self._hosts_restore_idx = 0
        # 兼容：还原 hosts 仍通过菜单入口；保留按钮属性供 _sync_hosts_restore_btn
        self.btn_hosts_restore = None

        # 搜索过滤：域名 / root / 配置文件 / PHP 版本 / 端口 / 说明 实时过滤
        frow = ttk.Frame(self)
        frow.pack(fill="x", pady=(0, theme.PAD_SM))
        ttk.Label(frow, text=t("搜索"), style="PageSub.TLabel").pack(side="left")
        self._filter_var = tk.StringVar()
        ent = ttk.Entry(frow, textvariable=self._filter_var)
        ent.pack(side="left", fill="x", expand=True, padx=(theme.PAD_SM, theme.PAD_SM))
        ent.bind("<Escape>", lambda e: self._filter_var.set(""))
        self._filter_var.trace_add("write", lambda *_: self._apply_filter())
        self._only_issues = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            frow, text=t("仅异常"), variable=self._only_issues,
            command=self._apply_filter,
        ).pack(side="left", padx=(0, theme.PAD_SM))
        self._filter_count = ttk.Label(frow, text="", style="PageSub.TLabel")
        self._filter_count.pack(side="right")

        # 生效 nginx.conf 是否 include 站点目录：自动检测状态行
        self._inc_wrap = tk.Frame(self, bg=theme.CARD_BG)
        self._inc_wrap.pack(fill="x", pady=(0, 6))
        self._inc_label = tk.Label(
            self._inc_wrap, anchor="w", justify="left", wraplength=760,
            font=("", 10), bg=theme.CARD_BG, fg=theme.TEXT,
        )
        self._inc_label.pack(side="left", fill="x", expand=True, padx=6, pady=4)
        self._btn_fix_inc = ttk.Button(
            self._inc_wrap, text=t("自动补 include 并校验"), command=self._fix_include
        )
        self._btn_fix_inc.pack_forget()  # 默认隐藏，仅在「未 include」时显示
        self._inc_status: dict | None = None

        self._list_host = ttk.Frame(self)
        self._list_host.pack(fill="both", expand=True)
        wrap = ttk.Frame(self._list_host)
        wrap.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(
            wrap, columns=[c[0] for c in COLUMNS], show="headings", selectmode="browse"
        )
        for col, text, width, anchor in COLUMNS:
            self.tree.heading(col, text=text)
            self.tree.column(col, width=width, anchor=anchor, stretch=(col == "root"), minwidth=50)
        vsb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self._empty = w.EmptyState(
            self._list_host,
            title=t("还没有站点"),
            hint=t("用向导创建第一个站点，或把已有 conf 放进 nginx 站点目录后刷新"),
            action_text=t("＋ 新建站点…"),
            command=self._open_wizard,
        )

        self.tree.tag_configure("ok", foreground=theme.TEXT)
        self.tree.tag_configure("warn", foreground=theme.ERR)
        self.tree.tag_configure("disabled", foreground=theme.GRAY)
        self.tree.tag_configure("odd", background=theme.ROW_ALT)
        self.tree.tag_configure("even", background=theme.CARD_BG)
        self.tree.bind("<Double-1>", lambda e: self._open_config())
        # 右键菜单（Windows/Linux 为 Button-3，macOS 触控板为 Button-2）
        self.tree.bind("<Button-3>", self._show_menu)
        self.tree.bind("<Button-2>", self._show_menu)
        self._menu = tk.Menu(self, tearoff=0)
        self._php_menu = tk.Menu(self._menu, tearoff=0)

    # ------------------------------------------------------------------ #
    def refresh_theme(self) -> None:
        """主题切换钩子：重设 Treeview 标记色（ttk 不会自动刷新 tag 配色）。"""
        self.tree.tag_configure("ok", foreground=theme.TEXT)
        self.tree.tag_configure("warn", foreground=theme.ERR)
        self.tree.tag_configure("disabled", foreground=theme.GRAY)
        self.tree.tag_configure("odd", background=theme.ROW_ALT)
        self.tree.tag_configure("even", background=theme.CARD_BG)

    def auto_refresh(self) -> None:
        """定时刷新钩子（与其它页签同名，供主窗口 _refresh_panels 统一调用）。

        站点映射此前没有该钩子，主窗口的定时/切页签刷新会跳过它，
        于是新建的站点（含 Adminer）必须手点「刷新」才会出现。
        """
        self.refresh()

    def refresh(self) -> None:
        if self._busy:
            return
        self._set_busy(True)
        self.notify(t("正在扫描 nginx 配置…"))

        def worker():
            try:
                # 含已禁用站点（.conf.disabled），便于重新启用
                entries = self.vhost_mgr.scan(include_disabled=True)
                inc = self.vhost_mgr.include_status()
                self._queue.put(("data", (entries, inc)))
            except Exception as e:  # noqa: BLE001
                self._queue.put(("error", str(e)))

        threading.Thread(target=worker, daemon=True).start()
        self._start_drain()

    # ------------------------------------------------------------------ #
    # 队列分发：drain 是唯一消费者，按 kind 精确处理；此前单一 _poll
    # 既等扫描结果又等操作结果，并发时会把消息串味（op 当 data、data 过期）。
    # ------------------------------------------------------------------ #
    def _start_drain(self) -> None:
        self._drainer.start()

    def _dispatch(self, kind: str, payload) -> None:
        if kind == "data":
            self._set_busy(False)
            entries, inc = payload
            self._render(entries)
            self._render_include_status(inc)
            self.notify(t("已扫描 {count} 个 server 块", count=len(entries)))
        elif kind == "op":
            self._set_busy(False)
            res = payload or {}
            if res.get("ok"):
                self.notify(res.get("message") or t("操作完成"))
            else:
                messagebox.showerror(t("操作失败"), res.get("message") or "", parent=self)
            self.refresh()
        elif kind == "fix":
            self._on_fix_done(payload)
        else:  # error
            self._set_busy(False)
            self._render_include_status(None)
            messagebox.showerror(t("扫描失败"), payload, parent=self)
            self.notify(t("扫描失败"))

    def _render(self, entries: list[VhostEntry]) -> None:
        self._entries = entries
        self._sync_hosts_restore_btn()
        self._apply_filter()

    def _apply_filter(self) -> None:
        """按搜索框 /「仅异常」过滤后重绘；过滤条件在刷新后保留。"""
        q = self._filter_var.get().strip().lower()
        rows = list(self._entries)
        if q:
            rows = [e for e in rows if self._match(e, q)]
        if self._only_issues.get():
            rows = [e for e in rows if self._is_issue(e)]
        self._view = rows
        self._populate()
        filtered = bool(q) or self._only_issues.get()
        self._filter_count.configure(
            text=t("显示 {n} / {total}", n=len(self._view), total=len(self._entries))
            if filtered else "")

    @staticmethod
    def _is_issue(e: VhostEntry) -> bool:
        return bool(e.note) or (e.port is not None and not e.php_version) or e.disabled

    @staticmethod
    def _match(e: VhostEntry, q: str) -> bool:
        hay = " ".join(str(x) for x in (
            e.server_name, e.file_rel, e.php_version or "", e.port if e.port is not None else "",
            e.root or "", e.note or ""))
        return q in hay.lower()

    def _populate(self) -> None:
        self.tree.delete(*self.tree.get_children())
        if not self._view:
            self.tree.master.pack_forget()
            if self._entries:
                self._empty.set_text(
                    t("无匹配站点"),
                    t("试试清空搜索或关闭「仅异常」"),
                )
            else:
                self._empty.set_text(
                    t("还没有站点"),
                    t("用向导创建第一个站点，或把已有 conf 放进 nginx 站点目录后刷新"),
                )
            self._empty.show()
            return
        self._empty.hide()
        if not self.tree.master.winfo_ismapped():
            self.tree.master.pack(fill="both", expand=True)
        # 一次性读取 hosts，避免逐行重读
        all_doms = [d for e in self._view for d in e.server_name.split()
                    if not d.startswith("*.")]
        mapping = hosts_manager.mapping_for_domains(all_doms)
        for i, e in enumerate(self._view):
            is_warn = bool(e.note) or (e.port is not None and not e.php_version)
            state_tag = "disabled" if e.disabled else ("warn" if is_warn else "ok")
            tags = [state_tag, "odd" if i % 2 else "even"]
            self.tree.insert(
                "", "end",
                values=(
                    e.server_name,
                    self._hosts_cell(e.server_name, mapping),
                    e.file_rel + (t(" （已禁用）") if e.disabled else ""),
                    e.port if e.port is not None else "—",
                    e.php_version or "—",
                    e.root or "—",
                    e.note or "—",
                ),
                tags=tags,
            )

    @staticmethod
    def _hosts_cell(server_name: str, mapping: dict) -> str:
        """域名 → hosts 状态摘要（✓本机 / ✗缺失 / 指向其它 IP）。"""
        parts = []
        for d in server_name.split():
            if d.startswith("*."):
                parts.append(d.replace("*.", "*") + t(" 泛解析"))
                continue
            ip = mapping.get(d)
            if ip == "127.0.0.1":
                parts.append(t("✓ 本机"))
            elif ip is None:
                parts.append(t("✗ 未映射"))
            else:
                parts.append(f"⚠ {ip}")
        return ", ".join(parts) or "—"

    # ------------------------------------------------------------------ #
    # hosts 备份还原（写入前自动备份，这里提供一键还原入口）
    # ------------------------------------------------------------------ #
    def _sync_hosts_restore_btn(self) -> None:
        """有备份时「还原 hosts」菜单可用；无备份置灰。"""
        has = hosts_manager.has_backup()
        if self._hosts_restore_menu is not None:
            try:
                self._hosts_restore_menu.entryconfigure(
                    self._hosts_restore_idx,
                    state="normal" if has else "disabled")
            except tk.TclError:
                pass
        if self.btn_hosts_restore is not None:
            self.btn_hosts_restore.configure(
                state="normal" if has else "disabled")

    def _restore_hosts(self) -> None:
        """用 phpvm 写入前的备份一键还原 hosts（整文件还原，失败会提示提权）。"""
        summary = hosts_manager.backup_summary()
        if not summary.get("ok"):
            messagebox.showinfo(
                t("还原 hosts 备份"),
                summary.get("message") or t("未找到 hosts 备份：{path}",
                                            path=summary.get("path", "")),
                parent=self)
            return
        if not messagebox.askyesno(
                t("还原 hosts 备份"),
                t("将用以下备份覆盖当前 hosts：\n{path}\n\n"
                  "备份时间：{mtime}\n将恢复约 {lines} 行。\n\n"
                  "备份内容是 phpvm 最近一次写入 / 删除 hosts 之前的完整文件，"
                  "因此这期间手动添加的映射也会一并被覆盖。\n\n确定继续？",
                  path=summary["path"], mtime=summary["mtime"],
                  lines=summary["lines"]),
                parent=self):
            return
        self._set_busy(True)

        def worker():
            try:
                ok, msg = hosts_manager.restore_backup()
                self._queue.put(("op", {"ok": ok, "message": msg}))
            except Exception as e:  # noqa: BLE001
                self._queue.put(("op", {"ok": False, "message": str(e)}))

        threading.Thread(target=worker, daemon=True).start()
        self._start_drain()

    # ------------------------------------------------------------------ #
    def _open_wizard(self) -> None:
        """打开「新建站点」可视化向导，完成后刷新列表。"""
        SiteWizardDialog(self.winfo_toplevel(), self.vhost_mgr.config,
                         on_done=self.refresh)

    # ------------------------------------------------------------------ #
    def _open_config(self) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        idx = self.tree.index(sel[0])
        if idx >= len(self._view):
            return
        path = self._view[idx].file
        if os.path.exists(path):
            pu.open_path(path)
        else:
            messagebox.showwarning(t("文件不存在"), t("配置文件不存在：\n{path}", path=path),
                                   parent=self)

    def _open_dir(self) -> None:
        """打开站点配置所在目录（已建则 vhost，否则主配置所在目录）。"""
        target = self.vhost_mgr.vhost_dir if os.path.isdir(self.vhost_mgr.vhost_dir) \
            else self.vhost_mgr.conf_dir
        if not os.path.isdir(target):
            target = self.vhost_mgr.nginx.prefix
        pu.open_path(target)

    def _run_diag(self) -> None:
        """一键体检：选中行 = 单站点诊断；未选中 = 全部站点批量体检。"""
        entry = self._selected()
        DiagDialog(self, entry, self.vhost_mgr, self.notify)

    # ------------------------------------------------------------------ #
    # 右键菜单：站点级操作（打开 / 启用禁用 / 切换 PHP / hosts 清理）
    # ------------------------------------------------------------------ #
    def _selected(self) -> VhostEntry | None:
        """返回当前选中行对应的条目。"""
        sel = self.tree.selection()
        if not sel:
            return None
        idx = self.tree.index(sel[0])
        return self._view[idx] if idx < len(self._view) else None

    def _show_menu(self, event) -> None:
        """右键：先选中所在行，再按该站点状态重建菜单。"""
        iid = self.tree.identify_row(event.y)
        if iid:
            self.tree.selection_set(iid)
        entry = self._selected()
        if entry is None:
            return
        self._menu.delete(0, "end")
        self._menu.add_command(label=t("打开站点（浏览器）"), command=self._open_site)
        self._menu.add_command(label=t("打开项目根目录"), command=self._open_root)
        self._menu.add_command(label=t("在终端打开"), command=self._open_terminal)
        self._menu.add_command(label=t("打开配置文件"), command=self._open_config)
        self._menu.add_separator()
        self._menu.add_command(label=t("复制域名"), command=self._copy_domain)
        self._menu.add_command(label=t("复制 URL"), command=self._copy_url)
        self._menu.add_command(label=t("体检此站点"), command=self._run_diag)
        self._menu.add_separator()

        self._php_menu.delete(0, "end")
        has_fcgi = entry.port is not None
        if not has_fcgi:
            try:
                with open(entry.file, "r", encoding="utf-8", errors="replace") as fh:
                    has_fcgi = "fastcgi_pass" in fh.read()
            except OSError:
                has_fcgi = False
        versions = list(getattr(self.php_mgr, "versions", None) or [])
        if not has_fcgi:
            self._php_menu.add_command(label=t("（该站点无 fastcgi_pass）"),
                                       state="disabled")
        elif versions:
            for v in versions:
                sock = getattr(v, "socket", "") or ""
                mark = "✔ " if (entry.port is not None and not sock
                                 and v.port == entry.port) else ""
                self._php_menu.add_command(
                    label=f"{mark}{v.name} · {sock or v.port}",
                    command=lambda vv=v: self._set_php_version(vv))
        else:
            for name, port in sorted(self.vhost_mgr.config.ports.items()):
                mark = "✔ " if port == entry.port else ""
                self._php_menu.add_command(
                    label=f"{mark}{name} · {port}",
                    command=lambda p=port: self._set_php(p))
        self._menu.add_cascade(label=t("切换 PHP 版本"), menu=self._php_menu)
        self._menu.add_command(
            label=t("启用站点") if entry.disabled else t("禁用站点"),
            command=self._toggle_enabled)
        has_https = self._has_https(entry)
        self._menu.add_command(
            label=t("关闭 HTTPS") if has_https else t("启用 HTTPS"),
            command=lambda en=not has_https: self._secure(en))
        self._menu.add_command(label=t("套用项目配置（.phpvm.json）"), command=self._apply_project)
        self._menu.add_separator()
        self._menu.add_command(label=t("从 hosts 移除映射"), command=self._remove_hosts)
        self._menu.add_separator()
        self._menu.add_command(label=t("删除站点…"), command=self._delete_site)
        self._menu.add_separator()
        self._menu.add_command(label=t("刷新"), command=self.refresh)
        try:
            self._menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._menu.grab_release()

    def _open_site(self) -> None:
        entry = self._selected()
        if not entry:
            return
        url = VhostManager.site_url(entry)
        if not url:
            messagebox.showinfo(t("无法打开"), t("该站点没有可直接访问的域名（仅泛解析）"),
                                parent=self)
            return
        webbrowser.open(url)
        self.notify(t("已在浏览器打开 {url}", url=url))

    def _open_root(self) -> None:
        entry = self._selected()
        if not entry:
            return
        root = entry.root
        if root and os.path.isdir(root):
            pu.open_path(root)
            self.notify(t("已打开目录 {path}", path=root))
        else:
            messagebox.showinfo(t("目录不存在"),
                                t("项目根目录不存在或未配置：{path}", path=root or "—"),
                                parent=self)

    def _open_terminal(self) -> None:
        """在站点 root 目录新开终端（root 不存在时用终端默认目录）。"""
        entry = self._selected()
        if not entry:
            return
        root = entry.root if entry.root and os.path.isdir(entry.root) else ""
        if pu.open_terminal(cwd=root, command="php -v"):
            self.notify(t("已在终端打开 {path}", path=root or "—"))
        else:
            messagebox.showinfo(t("无法打开终端"), t("未能启动终端程序"), parent=self)

    def _copy_domain(self) -> None:
        entry = self._selected()
        if not entry:
            return
        doms = [d for d in entry.server_name.split() if d and not d.startswith("*.")]
        if not doms:
            messagebox.showinfo(t("无法复制"),
                                t("该站点没有可直接访问的域名（仅泛解析）"), parent=self)
            return
        self._copy_text(doms[0])
        self.notify(t("已复制：{text}", text=doms[0]))

    def _copy_url(self) -> None:
        entry = self._selected()
        if not entry:
            return
        url = VhostManager.site_url(entry)
        if not url:
            messagebox.showinfo(t("无法复制"),
                                t("该站点没有可直接访问的域名（仅泛解析）"), parent=self)
            return
        self._copy_text(url)
        self.notify(t("已复制：{text}", text=url))

    def _copy_text(self, text: str) -> None:
        self.clipboard_clear()
        self.clipboard_append(text)

    @staticmethod
    def _has_https(entry: VhostEntry) -> bool:
        try:
            with open(entry.file, "r", encoding="utf-8", errors="replace") as f:
                return "listen 443" in f.read()
        except OSError:
            return False

    def _secure(self, enable: bool) -> None:
        """启用 / 关闭站点 HTTPS（core.site_service 落地：改前备份、校验失败回滚）。"""
        entry = self._selected()
        if not entry:
            return
        if enable:
            if not messagebox.askyesno(
                    t("启用 HTTPS"),
                    t("将为 {name} 生成证书并追加 443 server 块；"
                      "改前自动备份，校验失败会回滚。\n确定继续？", name=entry.server_name),
                    parent=self):
                return
        elif not messagebox.askyesno(
                t("关闭 HTTPS"),
                t("将移除 {name} 的 443 server 块；改前自动备份，校验失败会回滚。\n"
                  "确定继续？", name=entry.server_name),
                parent=self):
            return
        cfg = self.vhost_mgr.config
        self._run_op(
            lambda: (site_service.secure_site(entry, cfg) if enable
                     else site_service.unsecure_site(entry, cfg)),
            t("正在启用 HTTPS…") if enable else t("正在关闭 HTTPS…"))

    def _apply_project(self) -> None:
        """套用站点根目录（向上查找）的 .phpvm.json：切 fastcgi_pass 到目标 PHP。"""
        entry = self._selected()
        if not entry:
            return
        root = entry.root if entry.root and os.path.isdir(entry.root) else ""
        if not root:
            messagebox.showinfo(t("套用项目配置"),
                                t("该站点没有可用的项目根目录：{path}", path=entry.root or "—"),
                                parent=self)
            return
        path = project_config.find_project_config(root)
        if not path:
            messagebox.showinfo(
                t("套用项目配置"),
                t("未在 {root} 及上层找到 {name}。\n请在项目根放置该文件后重试。",
                  root=root, name=project_config.PROJECT_FILE),
                parent=self)
            return
        try:
            project = project_config.load_project(path)
        except project_config.ProjectConfigError as e:
            messagebox.showerror(t("套用项目配置"), str(e), parent=self)
            return
        if not messagebox.askyesno(
                t("套用项目配置"),
                t("将按 {path} 对齐：\n  PHP 版本：{php}\n  域名：{doms}\n\n"
                  "会把匹配站点的 fastcgi_pass 切到该 PHP 端口（改前自动备份）。\n确定继续？",
                  path=path, php=project["php"],
                  doms="、".join(project["domains"]) or "—"),
                parent=self):
            return
        cfg = self.vhost_mgr.config
        self._run_op(
            lambda: project_config.apply_project(project, cfg, self.vhost_mgr, self.php_mgr),
            t("正在套用项目配置…"))

    def _toggle_enabled(self) -> None:
        entry = self._selected()
        if not entry:
            return
        enable = entry.disabled
        if not enable and not messagebox.askyesno(
                t("禁用站点"),
                t("禁用后该站点配置不再被 nginx 加载，访问将失败。\n确定禁用 {name}？",
                  name=entry.server_name),
                parent=self):
            return
        self._run_op(lambda: self.vhost_mgr.set_site_enabled(entry.file, enable),
                     t("正在启用站点…") if enable else t("正在禁用站点…"))

    def _set_php(self, port: int) -> None:
        entry = self._selected()
        if not entry:
            return
        self._run_op(
            lambda: self.vhost_mgr.set_site_php(entry.file, entry.server_name, port),
            t("正在切换 {name} 的 PHP 版本…", name=entry.server_name))

    def _set_php_version(self, version) -> None:
        entry = self._selected()
        if not entry:
            return
        sock = getattr(version, "socket", "") or ""
        self._run_op(
            lambda: self.vhost_mgr.set_site_php(
                entry.file, entry.server_name,
                None if sock else version.port, socket=sock),
            t("正在切换 {name} 的 PHP 版本…", name=entry.server_name))

    def _remove_hosts(self) -> None:
        entry = self._selected()
        if not entry:
            return
        doms = [d for d in entry.server_name.split() if d and not d.startswith("*.")]
        if not doms:
            messagebox.showinfo(t("无需处理"), t("该站点没有可直接映射的域名（仅泛解析）"),
                                parent=self)
            return
        if not messagebox.askyesno(
                t("移除 hosts 映射"),
                t("将从 hosts 的 phpvm 托管块中移除：{doms}\n"
                  "（不会改动用户手写的其它映射）确定继续？", doms="、".join(doms)),
                parent=self):
            return
        self._run_op(lambda: hosts_manager.remove_entries(doms), t("正在移除 hosts 映射…"))

    def _delete_site(self) -> None:
        """删除站点配置（强确认；改前 .bak；nginx -t 失败自动还原）。"""
        entry = self._selected()
        if not entry:
            return
        doms = [d for d in entry.server_name.split() if d and not d.startswith("*.")]
        hosts_note = (
            t("\n同时移除 hosts 映射：{doms}", doms="、".join(doms)) if doms else "")
        if not messagebox.askyesno(
                t("删除站点"),
                t("将删除配置文件：\n{path}\n（自动备份为 .bak）{hosts}\n\n"
                  "确定删除？此操作比「禁用站点」更彻底。",
                  path=entry.file, hosts=hosts_note),
                parent=self):
            return
        path = entry.file
        cfg = self.vhost_mgr.config

        def work():
            res = site_service.remove_site(path, config=cfg, reload=True)
            if res.get("ok") and doms:
                hosts_manager.remove_entries(doms)
            return res

        self._run_op(work, t("正在删除站点…"))

    def _run_op(self, fn, tip: str) -> None:
        """后台执行站点操作（可能触发 nginx -t 或 hosts 提权），结果回主线程提示。"""
        self._set_busy(True)
        self.notify(tip)

        def worker():
            try:
                res = fn()
            except Exception as e:  # noqa: BLE001
                res = {"ok": False, "message": f"{type(e).__name__}：{e}"}
            self._queue.put(("op", res))

        threading.Thread(target=worker, daemon=True).start()
        self._start_drain()

    # ------------------------------------------------------------------ #
    # include 状态检测 / 一键修复
    # ------------------------------------------------------------------ #
    def _render_include_status(self, st: dict | None) -> None:
        """根据检测结果刷新状态行：✔已加载 / ⚠未 include(可修复) / ⚠配置缺失。"""
        self._inc_status = st
        self._btn_fix_inc.pack_forget()
        if st is None:
            self._inc_label.configure(fg=theme.GRAY, text=t("正在检测站点目录加载状态…"))
            return
        main = st.get("main_conf") or ""
        lines = "、".join(st.get("lines") or []) or t("（无）")
        if st.get("covered"):
            self._inc_label.configure(
                fg=theme.OK,
                text=t("{mark} 生效主配置已 include 站点目录 {dir}\n{main}  → include：{lines}",
                       mark=_OK_MARK, dir=st["vhost_dir"], main=main, lines=lines),
            )
        elif not os.path.exists(main):
            self._inc_label.configure(fg=theme.WARN, text=f"{_WARN_MARK} {st['reason']}")
        else:
            self._inc_label.configure(
                fg=theme.ERR,
                text=t("{mark} 站点目录未被 nginx 加载，新建/修改站点不会生效！\n{reason}",
                       mark=_WARN_MARK, reason=st["reason"]),
            )
            self._btn_fix_inc.pack(side="right", padx=6, pady=4)

    def _fix_include(self) -> None:
        """自动补 include → nginx -t 校验 → 询问是否平滑重载。

        校验与状态检测都可能在慢盘/大配置下耗时数秒，故放到后台线程，
        避免整窗卡住（UI 提示与弹窗回到主线程处理）。
        """
        if self._inc_status is None or self._fixing:
            return
        self._fixing = True
        self._btn_fix_inc.state(["disabled"])
        self.notify(t("正在自动补 include 并校验…"))

        def worker():
            try:
                if self.vhost_mgr.include_status().get("covered"):
                    self._queue.put(("fix", {"ok": True, "cfg_ok": True, "covered": True,
                                             "message": t("站点目录已被主配置 include，无需修复"),
                                             "inc": None, "running": False}))
                    return
                res = self.vhost_mgr.ensure_include()
                final = res["message"]
                cfg_ok = False
                if res["ok"]:
                    out = (self.vhost_mgr.nginx.test_config() or "").strip()
                    if out:
                        final = f"{final}\n{out}"
                    cfg_ok = "successful" in out or out == t("配置检查通过")
                inc = self.vhost_mgr.include_status()
                running, _ = self.vhost_mgr.nginx.get_status()
                self._queue.put(("fix", {"ok": res["ok"], "cfg_ok": cfg_ok, "covered": False,
                                         "message": final, "inc": inc, "running": running}))
            except Exception as e:  # noqa: BLE001
                self._queue.put(("fix", {"ok": False, "cfg_ok": False, "covered": False,
                                         "message": str(e), "inc": None, "running": False}))

        threading.Thread(target=worker, daemon=True).start()
        self._start_drain()

    def _on_fix_done(self, res: dict) -> None:
        self._fixing = False
        self._btn_fix_inc.state(["!disabled"])
        if res.get("inc") is not None:
            self._render_include_status(res["inc"])
        msg = res.get("message") or ""
        if not res.get("ok"):
            messagebox.showerror(t("修复失败"), msg, parent=self)
        elif not res.get("cfg_ok"):
            messagebox.showwarning(t("配置校验未通过"), msg, parent=self)
        else:
            if res.get("covered"):
                self.notify(msg)
            else:
                messagebox.showinfo(t("已修复"), msg, parent=self)
                if res.get("running") and messagebox.askyesno(
                    t("include 已补上"),
                    t("需要平滑重载 nginx 才会加载站点目录。\n是否立即重载？"),
                    parent=self,
                ):
                    self.notify(self.vhost_mgr.nginx.reload())
        self.refresh()

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.btn_refresh.configure(state="disabled" if busy else "normal")
        if busy:
            self.notify(t("进行中…"))
