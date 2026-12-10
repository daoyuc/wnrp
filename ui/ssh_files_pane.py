# -*- coding: utf-8 -*-
"""SSH 面板内的远端文件子页：只负责 UI；网络经父面板的 worker 调 ``core.ssh_files``。

不自动连接：切主机 / 进页签只清列表并提示，用户点「刷新」才 ``ls``。
写操作（上传 / 建目录 / 删除 / 覆盖）一律先 ``messagebox`` 确认，语义对齐 CLI
``--yes``；指纹信任由父面板统一弹窗并带 ``trust=True`` 重试。
"""
from __future__ import annotations

import os
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from core import ssh_files, ssh_store
from core.i18n import t
from . import theme
from .window_utils import fit_window


def _human_size(n: int) -> str:
    n = int(n or 0)
    if n >= 1024 * 1024:
        return f"{n / (1024 * 1024):.1f} MB"
    if n >= 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n} B"


def _fmt_mtime(ts: int) -> str:
    ts = int(ts or 0)
    if ts <= 0:
        return "—"
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))
    except (OverflowError, OSError, ValueError):
        return "—"


def _type_label(kind: str) -> str:
    return {
        "dir": t("目录"),
        "file": t("文件"),
        "link": t("链接"),
    }.get(kind or "", t("其他"))


def parent_remote_path(path: str) -> str:
    """远端路径的上一层（POSIX 风格；根与 ``.`` 停住）。"""
    p = (path or ".").strip() or "."
    if p in (".", "/"):
        return p
    p = p.rstrip("/")
    parent = os.path.dirname(p)
    if not parent:
        return "/" if path.startswith("/") else "."
    return parent


class SshFilesPane(ttk.Frame):
    """嵌入 SSH 面板 Notebook 的远端文件浏览器。"""

    def __init__(self, master, *, get_host, start_job, notify, set_status):
        super().__init__(master, padding=4)
        self._get_host = get_host
        self._start_job = start_job
        self.notify = notify
        self._set_status = set_status
        self._path = tk.StringVar(value=".")
        self._entries: list = []
        self._build()
        self.refresh_theme()
        self.reset_listing()

    def _build(self) -> None:
        bar = ttk.Frame(self)
        bar.pack(fill="x")
        ttk.Button(bar, text=t("上级"), command=self.go_up,
                   style="Toolbar.TButton").pack(side="left")
        ttk.Button(bar, text=t("刷新"), command=self.refresh_listing,
                   style="Toolbar.TButton").pack(
                       side="left", padx=(theme.PAD_XS, 0))
        ttk.Entry(bar, textvariable=self._path).pack(
            side="left", fill="x", expand=True,
            padx=(theme.PAD_SM, theme.PAD_SM))
        ttk.Button(bar, text=t("转到"), command=self.refresh_listing,
                   style="Accent.TButton").pack(side="left")

        wrap = ttk.Frame(self)
        wrap.pack(fill="both", expand=True, pady=(theme.PAD_XS, 0))
        cols = ("type", "size", "mtime", "mode")
        self._tree = ttk.Treeview(
            wrap, columns=cols, show="tree headings",
            selectmode="browse", height=10)
        self._tree.heading("#0", text=t("名称"))
        self._tree.heading("type", text=t("类型"))
        self._tree.heading("size", text=t("大小"))
        self._tree.heading("mtime", text=t("修改时间"))
        self._tree.heading("mode", text=t("权限"))
        self._tree.column("#0", width=180)
        self._tree.column("type", width=56, stretch=False)
        self._tree.column("size", width=72, stretch=False, anchor="e")
        self._tree.column("mtime", width=120, stretch=False)
        self._tree.column("mode", width=90, stretch=False)
        self._tree.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self._tree.yview)
        sb.pack(side="right", fill="y")
        self._tree.configure(yscrollcommand=sb.set)
        self._tree.bind("<Double-1>", lambda _e: self._on_activate())
        self._tree.bind("<Return>", lambda _e: self._on_activate())

        btns = ttk.Frame(self)
        btns.pack(fill="x", pady=(theme.PAD_SM, 0))
        self.btn_preview = ttk.Button(
            btns, text=t("预览"), command=self.preview_selected)
        self.btn_download = ttk.Button(
            btns, text=t("下载"), command=self.download_selected)
        self.btn_upload = ttk.Button(
            btns, text=t("上传"), command=self.upload_here)
        self.btn_mkdir = ttk.Button(
            btns, text=t("新建目录"), command=self.mkdir_here)
        self.btn_delete = ttk.Button(
            btns, text=t("删除"), command=self.delete_selected)
        for b in (self.btn_preview, self.btn_download, self.btn_upload,
                  self.btn_mkdir, self.btn_delete):
            b.pack(side="left", padx=(0, theme.PAD_SM))

        ttk.Label(self, text=t("预览"), style="Section.TLabel").pack(
            anchor="w", pady=(theme.PAD_SM, 0))
        self._preview = ScrolledText(
            self, height=6, wrap="word", state="disabled", font=theme.mono(9))
        self._preview.pack(fill="both", expand=True)

    # ------------------------------------------------------------------ #
    # 主题 / 状态
    # ------------------------------------------------------------------ #
    def refresh_theme(self) -> None:
        tree = getattr(self, "_tree", None)
        if tree is not None:
            tree.tag_configure("odd", background=theme.ROW_ALT)
        prev = getattr(self, "_preview", None)
        if prev is not None:
            try:
                prev.configure(background=theme.LOG_BG,
                               foreground=theme.LOG_FG,
                               insertbackground=theme.LOG_FG)
            except (tk.TclError, AttributeError):
                pass

    def sync_actions(self) -> None:
        """凭据未齐时禁用会连远端的按钮（与主机区一致）。"""
        host = self._get_host()
        ready = bool(host) and not ssh_store.missing_secret(host)
        state = "normal" if ready else "disabled"
        for b in (self.btn_preview, self.btn_download, self.btn_upload,
                  self.btn_mkdir, self.btn_delete):
            b.configure(state=state)

    def reset_listing(self, hint: str | None = None) -> None:
        self._entries = []
        for item in self._tree.get_children():
            self._tree.delete(item)
        self._set_preview(hint or t("选择主机后点「刷新」浏览远端目录（不会自动连接）"))

    # ------------------------------------------------------------------ #
    # 列表
    # ------------------------------------------------------------------ #
    def current_path(self) -> str:
        return (self._path.get() or ".").strip() or "."

    def refresh_listing(self) -> None:
        host = self._require_ready_host()
        if host is None:
            return
        path = self.current_path()
        self._set_status(t("正在列出 {path}…", path=path))
        self._start_job("ls", path=path)

    def go_up(self) -> None:
        cur = self.current_path()
        up = parent_remote_path(cur)
        if up == cur:
            self.notify(t("已在顶层目录"), "info")
            return
        self._path.set(up)
        self.refresh_listing()

    def apply_list_result(self, res: dict) -> None:
        if not res.get("ok"):
            self._handle_fail(res)
            return
        path = res.get("path") or self.current_path()
        self._path.set(path)
        self._entries = list(res.get("entries") or [])
        for item in self._tree.get_children():
            self._tree.delete(item)
        for i, ent in enumerate(self._entries):
            iid = str(i)
            tags = []
            if i % 2:
                tags.append("odd")
            if ent.get("type") == "dir":
                tags.append("dir")
            self._tree.insert(
                "", "end", iid=iid, text=ent.get("name") or "",
                values=(_type_label(ent.get("type")),
                        _human_size(ent.get("size") or 0)
                        if ent.get("type") != "dir" else "—",
                        _fmt_mtime(ent.get("mtime") or 0),
                        ent.get("mode") or ""),
                tags=tuple(tags))
        msg = t("已列出 {path}（{n} 项）", path=path, n=res.get("count", 0))
        if res.get("truncated"):
            msg += " · " + t("列表已截断")
        self._set_status(msg)
        self._set_preview(msg)

    def _selected_entry(self):
        sel = self._tree.selection()
        if not sel:
            return None
        try:
            idx = int(sel[0])
        except (TypeError, ValueError):
            return None
        if 0 <= idx < len(self._entries):
            return self._entries[idx]
        return None

    def _on_activate(self) -> None:
        ent = self._selected_entry()
        if ent is None:
            return
        if ent.get("type") == "dir":
            self._path.set(ent.get("path") or ent.get("name") or ".")
            self.refresh_listing()
        else:
            self.preview_selected()

    # ------------------------------------------------------------------ #
    # 读
    # ------------------------------------------------------------------ #
    def preview_selected(self) -> None:
        host = self._require_ready_host()
        if host is None:
            return
        ent = self._selected_entry()
        if ent is None:
            self.notify(t("请先选择一个文件"), "error")
            return
        if ent.get("type") == "dir":
            self.notify(t("目录请双击进入，不能预览"), "warn")
            return
        path = ent.get("path") or ent.get("name")
        self._set_status(t("正在预览 {path}…", path=path))
        self._start_job("cat", path=path)

    def apply_cat_result(self, res: dict) -> None:
        if not res.get("ok"):
            self._handle_fail(res)
            return
        text = res.get("content") or ""
        note = ""
        if res.get("truncated"):
            note = "\n\n" + t("（内容已截断：读 {n} / 远端 {size} 字节）",
                              n=res.get("read_bytes"), size=res.get("size"))
        self._set_preview(text + note)
        self._set_status(t("已预览 {path}", path=res.get("path")))

    def download_selected(self) -> None:
        host = self._require_ready_host()
        if host is None:
            return
        ent = self._selected_entry()
        if ent is None:
            self.notify(t("请先选择一个文件"), "error")
            return
        if ent.get("type") == "dir":
            self.notify(t("不能下载目录"), "warn")
            return
        remote = ent.get("path") or ent.get("name")
        local = filedialog.asksaveasfilename(
            parent=self.winfo_toplevel(),
            title=t("下载到本地"),
            initialfile=ent.get("name") or "download")
        if not local:
            return
        self._set_status(t("正在下载 {path}…", path=remote))
        self._start_job("get", remote=remote, local=local)

    def apply_get_result(self, res: dict) -> None:
        if not res.get("ok"):
            self._handle_fail(res)
            return
        msg = res.get("message") or t("已下载 {remote} → {local}",
                                      remote=res.get("path"),
                                      local=res.get("local"))
        self._set_status(msg)
        self.notify(msg, "ok")

    # ------------------------------------------------------------------ #
    # 写
    # ------------------------------------------------------------------ #
    def upload_here(self) -> None:
        host = self._require_ready_host()
        if host is None:
            return
        local = filedialog.askopenfilename(
            parent=self.winfo_toplevel(), title=t("选择要上传的文件"))
        if not local:
            return
        name = os.path.basename(local)
        base = self.current_path().rstrip("/")
        if base in (".", ""):
            remote = name
        else:
            remote = base + "/" + name
        # 同名覆盖需二次确认（对齐 CLI --yes）
        exists = any(
            e.get("name") == name and e.get("type") != "dir"
            for e in self._entries)
        if exists:
            if not messagebox.askyesno(
                    t("覆盖远端文件"),
                    t("远端已存在 {path}，确定覆盖吗？", path=remote),
                    parent=self.winfo_toplevel()):
                return
            yes = True
        else:
            if not messagebox.askyesno(
                    t("上传文件"),
                    t("将上传\n{local}\n→ {remote}\n\n确认吗？",
                      local=local, remote=remote),
                    parent=self.winfo_toplevel()):
                return
            yes = False
        self._set_status(t("正在上传…"))
        self._start_job("put", local=local, remote=remote, yes=yes)

    def apply_put_result(self, res: dict) -> None:
        if not res.get("ok"):
            if res.get("error_kind") == "exists":
                # 列表可能过期：再问一次覆盖
                remote = res.get("path") or ""
                if messagebox.askyesno(
                        t("覆盖远端文件"),
                        t("远端已存在 {path}，确定覆盖吗？", path=remote),
                        parent=self.winfo_toplevel()):
                    job_local = res.get("local")
                    if job_local:
                        self._start_job("put", local=job_local, remote=remote,
                                        yes=True)
                        return
            self._handle_fail(res)
            return
        msg = res.get("message") or t("上传完成")
        self._set_status(msg)
        self.notify(msg, "ok")
        self.refresh_listing()

    def mkdir_here(self) -> None:
        host = self._require_ready_host()
        if host is None:
            return
        name = _ask_string(self, t("新建目录"), t("目录名"))
        if not name:
            return
        name = name.strip().strip("/")
        if not name or "/" in name or "\\" in name:
            self.notify(t("目录名不能含路径分隔符"), "error")
            return
        base = self.current_path().rstrip("/")
        remote = name if base in (".", "") else f"{base}/{name}"
        if not messagebox.askyesno(
                t("新建目录"),
                t("将在远端创建目录：{path}\n确认吗？", path=remote),
                parent=self.winfo_toplevel()):
            return
        self._set_status(t("正在创建目录…"))
        self._start_job("mkdir", path=remote)

    def apply_mkdir_result(self, res: dict) -> None:
        if not res.get("ok"):
            self._handle_fail(res)
            return
        self._set_status(res.get("message") or t("已创建目录"))
        self.refresh_listing()

    def delete_selected(self) -> None:
        host = self._require_ready_host()
        if host is None:
            return
        ent = self._selected_entry()
        if ent is None:
            self.notify(t("请先选择要删除的项"), "error")
            return
        path = ent.get("path") or ent.get("name")
        kind = t("目录") if ent.get("type") == "dir" else t("文件")
        if not messagebox.askyesno(
                t("删除远端路径"),
                t("确定删除远端{kind}：\n{path}\n\n"
                  "仅支持文件或空目录，不可恢复。",
                  kind=kind, path=path),
                parent=self.winfo_toplevel()):
            return
        self._set_status(t("正在删除…"))
        self._start_job("rm", path=path, yes=True)

    def apply_rm_result(self, res: dict) -> None:
        if not res.get("ok"):
            self._handle_fail(res)
            return
        self._set_status(res.get("message") or t("已删除"))
        self.refresh_listing()

    def apply_result(self, op: str, res: dict) -> None:
        handlers = {
            "ls": self.apply_list_result,
            "cat": self.apply_cat_result,
            "get": self.apply_get_result,
            "put": self.apply_put_result,
            "mkdir": self.apply_mkdir_result,
            "rm": self.apply_rm_result,
        }
        fn = handlers.get(op)
        if fn:
            fn(res)

    # ------------------------------------------------------------------ #
    # 内部
    # ------------------------------------------------------------------ #
    def _require_ready_host(self):
        host = self._get_host()
        if host is None:
            self.notify(t("请先选择一台主机"), "error")
            return None
        if ssh_store.missing_secret(host):
            self.notify(t("先补密码或私钥后再浏览远端文件"), "warn")
            return None
        return host

    def _handle_fail(self, res: dict) -> None:
        kind = res.get("error_kind") or ""
        err = res.get("error") or t("未知错误")
        if kind == "credential":
            self.notify(t("凭据未配置，请先编辑主机补齐"), "warn")
            self._set_status(t("凭据未配置"))
            return
        if kind == "host_key":
            # 父面板统一弹信任框；这里只更新状态
            self._set_status(t("主机指纹尚未信任"))
            return
        self._set_status(t("失败：{err}", err=err))
        self.notify(err, "error")
        self._set_preview(t("失败：{err}", err=err))

    def _set_preview(self, text: str) -> None:
        self._preview.configure(state="normal")
        self._preview.delete("1.0", "end")
        if text:
            self._preview.insert("1.0", text)
        self._preview.configure(state="disabled")


def _ask_string(parent, title: str, prompt: str) -> str | None:
    """简单输入框；取消返回 None。"""
    top = parent.winfo_toplevel()
    win = tk.Toplevel(top)
    win.title(title)
    win.configure(bg=theme.BG)
    win.transient(top)
    win.resizable(False, False)
    result = {"value": None}

    body = ttk.Frame(win, padding=(theme.PAD_LG, theme.PAD_MD))
    body.pack(fill="both", expand=True)
    ttk.Label(body, text=prompt).pack(anchor="w", pady=(0, theme.PAD_XS))
    var = tk.StringVar()
    entry = ttk.Entry(body, textvariable=var, width=36)
    entry.pack(fill="x")

    def ok() -> None:
        result["value"] = var.get()
        win.destroy()

    def cancel() -> None:
        win.destroy()

    row = ttk.Frame(body)
    row.pack(fill="x", pady=(theme.PAD_MD, 0))
    ttk.Button(row, text=t("取消"), command=cancel).pack(side="right")
    ttk.Button(row, text=t("确定"), command=ok,
               style="Accent.TButton").pack(side="right", padx=(0, theme.PAD_SM))
    win.bind("<Return>", lambda _e: ok())
    win.bind("<Escape>", lambda _e: cancel())
    fit_window(win, top)
    try:
        entry.focus_set()
    except tk.TclError:
        pass
    win.grab_set()
    win.wait_window()
    return result["value"]


def run_file_job(host: dict, job: dict, trust: bool = False) -> dict:
    """在 worker 线程调用：按 ``job['op']`` 分发到 ``ssh_files``。"""
    op = job.get("op") or ""
    if op == "ls":
        return ssh_files.list_dir(host, job.get("path") or ".", trust=trust)
    if op == "cat":
        return ssh_files.read_text(host, job.get("path") or "", trust=trust)
    if op == "get":
        return ssh_files.download(
            host, job.get("remote") or "", job.get("local") or "",
            trust=trust)
    if op == "put":
        return ssh_files.upload(
            host, job.get("local") or "", job.get("remote") or "",
            trust=trust, yes=bool(job.get("yes")))
    if op == "mkdir":
        return ssh_files.mkdir(host, job.get("path") or "", trust=trust)
    if op == "rm":
        return ssh_files.remove(
            host, job.get("path") or "", trust=trust, yes=bool(job.get("yes")))
    return {"ok": False, "error_kind": "error",
            "error": t("未知文件操作：{op}", op=op)}
