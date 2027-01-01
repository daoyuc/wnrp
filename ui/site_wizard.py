# -*- coding: utf-8 -*-
"""「新建站点」可视化向导：分 3 步配置一个 nginx 虚拟站点。

步骤：
  1. 基本信息 —— 域名、项目目录、PHP 版本（决定 fastcgi_pass 端口）
  2. 应用模板 —— Laravel / WordPress / ThinkPHP / Symfony / CodeIgniter / Yii /
     Drupal / Hyperf / Slim / 通用 PHP / 静态 / SPA / Typecho / Z-BlogPHP / emlog，实时预览配置
  3. 确认创建 —— hosts 勾选 + 摘要 → 落盘 vhost → include → nginx -t → hosts → 重载

创建全程后台执行，结果经 queue 回传；校验失败可回滚；成功后可「撤销本次创建」。
"""
import os
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from core import cert_manager, hosts_manager, site_service
from core import process_utils as pu
from core.config import Config, IS_WIN, WNRP_ROOT
from core.i18n import t
from core.php_manager import PhpManager
from core.site_templates import TEMPLATES, TEMPLATE_MAP, render_config
from core.vhost_manager import (
    VhostManager,
    nginx_path,
    safe_conf_base,
    valid_domain,
)
from . import theme
from .window_utils import fit_window, rearm_poll

STEP_TITLES = ["基本信息", "应用模板", "确认创建"]


class SiteWizardDialog(tk.Toplevel):
    """新建站点向导。"""

    def __init__(self, master, config: Config, on_done=None):
        super().__init__(master)
        self.config = config
        self.on_done = on_done
        self.vhost_mgr = VhostManager(config)
        self._queue: queue.Queue = queue.Queue()
        self._step = 0
        self._busy = False
        self._finished = False
        self._php_map: list[dict] = []   # {label, name, port, socket}
        self._tpl_key = TEMPLATES[0]["key"]
        # 本次创建的改动记录（由 core/site_service 填充，供一键回滚）。
        # 注意：属性名不能叫 _rollback —— 会遮蔽同名方法 self._rollback()
        self._rb = site_service.SiteRollback()
        self._https_ok = False                      # 是否具备证书生成能力
        self.conf_path: str = ""
        self._fname: str = ""

        self.title(t("新建站点 · 可视化向导"))
        self.configure(bg=theme.CARD_BG)
        self.transient(master)

        # 变量
        self.v_domain = tk.StringVar()
        self.v_root = tk.StringVar()
        self.v_php = tk.StringVar(value="")
        self.v_template = tk.StringVar(value=t(TEMPLATES[0]["name"]))
        self.v_filename = tk.StringVar()
        self.v_hosts = tk.BooleanVar(value=True)
        self.v_https = tk.BooleanVar(value=False)  # HTTPS 变体（需 openssl/mkcert）

        try:
            self._build()
            self._render_steps()
            self._show_step(0)
        except Exception:
            # 构建失败时必须销毁半成品窗口，否则会残留「只有按钮、没有输入框」的空壳
            self.destroy()
            raise
        self._load_php_versions()
        self._center(master)

    # ------------------------------------------------------------------ #
    # UI 骨架
    # ------------------------------------------------------------------ #
    def _build(self) -> None:
        header = ttk.Frame(self, padding=(18, 14, 18, 4))
        header.pack(fill="x")
        ttk.Label(header, text=t("新建 Nginx 站点"), style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            header,
            text=t("按步骤填写信息并选择应用模板，向导将自动生成 vhost 配置、"
                   "写入 hosts 映射并执行 nginx -t 校验。"),
            style="SubTitle.TLabel",
        ).pack(anchor="w", pady=(3, 0))

        # 步骤指示条
        self.step_row = ttk.Frame(self, padding=(12, 2, 12, 4))
        self.step_row.pack(fill="x")
        self.step_labels: list[tk.Label] = []
        for i, name in enumerate(STEP_TITLES):
            lab = tk.Label(
                self.step_row, text=f"  {i + 1}. {t(name)}  ", font=(theme.FONT, 9, "bold"),
                background=theme.TAB_BG, foreground=theme.TEXT, padx=8, pady=4,
            )
            lab.pack(side="left", padx=(0, 8))
            self.step_labels.append(lab)

        # 步骤内容区
        self.content = ttk.Frame(self)
        self.content.pack(fill="both", expand=True, padx=14, pady=4)

        # 底部导航：先于步骤内容分配空间，窗口被压小时按钮仍优先可见
        nav = ttk.Frame(self, padding=(14, 6, 14, 14))
        nav.pack(side="bottom", fill="x", before=self.content)
        self.btn_cancel = ttk.Button(nav, text=t("取消"), command=self._cancel)
        self.btn_cancel.pack(side="left")
        self.hint_label = ttk.Label(nav, text="", style="SubTitle.TLabel")
        self.hint_label.pack(side="left", padx=(12, 0))
        self.btn_next = ttk.Button(nav, text=t("下一步"), style="Accent.TButton", command=self._on_next)
        self.btn_next.pack(side="right")
        self.btn_prev = ttk.Button(nav, text=t("上一步"), command=self._on_prev)
        self.btn_prev.pack(side="right", padx=(0, 8))

        # 分步 frame（先建好，切换显示）
        self._frame_step1 = self._build_step1(self.content)
        self._frame_step2 = self._build_step2(self.content)
        self._frame_step3 = self._build_step3(self.content)  # 确认（含 hosts）

    # --------------------- 步骤 1：基本信息 --------------------- #
    def _build_step1(self, master) -> ttk.Frame:
        fr = ttk.Frame(master, padding=8)
        card = ttk.LabelFrame(fr, text=t("站点信息"), padding=14)
        card.pack(fill="x")
        grid = ttk.Frame(card)
        grid.pack(fill="x")
        # 输入列占满剩余宽度，并给下限：否则会被右侧说明文字把输入框挤到不可见
        grid.columnconfigure(1, weight=1, minsize=280)

        def add_label_row(row, text):
            ttk.Label(grid, text=text, font=(theme.FONT, 9, "bold"),
                      background=theme.CARD_BG).grid(row=row, column=0, sticky="ne", pady=5, padx=(0, 8))

        # 域名
        add_label_row(0, t("域名："))
        self.entry_domain = ttk.Entry(grid, textvariable=self.v_domain, font=(theme.FONT, 11))
        self.entry_domain.grid(row=0, column=1, sticky="ew", pady=4)
        ttk.Label(
            grid,
            text=t("示例 myapp.test 或 www.example.com；多个域名用空格分隔；\n"
                   "支持 *.dev 泛解析（通配项不会写入 hosts）。"),
            style="SubTitle.TLabel",
            # wraplength 必须设置：否则整行文本会按最长行撑开第 2 列，把输入框挤没
            wraplength=300, justify="left",
        ).grid(row=0, column=2, sticky="w", padx=(8, 0))
        self.entry_domain.bind("<KeyRelease>", lambda e: self._on_input_changed())

        # 项目目录
        add_label_row(1, t("项目目录："))
        row1 = ttk.Frame(grid)
        row1.grid(row=1, column=1, sticky="ew", pady=4)
        row1.columnconfigure(0, weight=1)
        self.entry_root = ttk.Entry(row1, textvariable=self.v_root, font=(theme.FONT, 10))
        self.entry_root.grid(row=0, column=0, sticky="ew")
        self.entry_root.bind("<KeyRelease>", lambda e: self._on_input_changed())
        self.entry_root.bind("<<FocusOut>>", lambda e: self._on_input_changed())
        ttk.Button(row1, text=t("浏览…"), command=self._pick_root).grid(row=0, column=1, padx=(6, 0))
        ttk.Button(row1, text=t("推荐目录"), command=self._fill_default_root).grid(row=0, column=2, padx=(6, 0))
        ttk.Label(
            grid,
            text=t("选择要绑定到该域名的项目目录（Laravel/ThinkPHP 等会自动拼 /public）。"),
            style="SubTitle.TLabel",
            wraplength=300, justify="left",
        ).grid(row=1, column=2, sticky="w", padx=(8, 0))

        # PHP 版本
        add_label_row(2, t("PHP 版本："))
        self.cmb_php = ttk.Combobox(grid, textvariable=self.v_php, state="readonly", width=44)
        self.cmb_php.grid(row=2, column=1, sticky="w", pady=4)
        ttk.Label(grid, text=t("决定 nginx 的 fastcgi_pass 端口。"), style="SubTitle.TLabel").grid(
            row=2, column=2, sticky="w", padx=(8, 0))

        info = ttk.LabelFrame(fr, text=t("将自动完成"), padding=12)
        info.pack(fill="x", pady=(12, 0))
        auto_lines = [
            t("· 生成独立站点配置文件（{dir}/<域名>.conf）", dir=self.vhost_mgr.vhost_dir),
            t("· 如生效 nginx.conf 尚未 include 站点目录，会自动补一行 include（备份 .bak）"),
            t("· 写入 hosts 把域名指向 127.0.0.1，nginx -t 校验通过后平滑重载"),
        ]
        ttk.Label(
            info,
            text="\n".join(auto_lines),
            style="SubTitle.TLabel", justify="left", background=theme.CARD_BG,
        ).pack(anchor="w")
        return fr

    # --------------------- 步骤 2：应用模板 --------------------- #
    def _build_step2(self, master) -> ttk.Frame:
        fr = ttk.Frame(master, padding=8)
        top = ttk.Frame(fr)
        top.pack(fill="x")

        left = ttk.Frame(top)
        left.pack(side="left", fill="y")
        ttk.Label(left, text=t("应用模板："), font=(theme.FONT, 9, "bold"), background=theme.CARD_BG).pack(anchor="w")
        tpl_names = [t(x["name"]) for x in TEMPLATES]
        self.cmb_tpl = ttk.Combobox(left, textvariable=self.v_template, values=tpl_names,
                                    state="readonly", width=28)
        self.cmb_tpl.pack(anchor="w", pady=(4, 0))
        self.cmb_tpl.bind("<<ComboboxSelected>>", lambda e: self._on_template_change())
        self.cmb_tpl.current(0)

        ttk.Label(left, text=t("配置文件名："), font=(theme.FONT, 9, "bold"), background=theme.CARD_BG).pack(
            anchor="w", pady=(12, 0))
        self.entry_fn = ttk.Entry(left, textvariable=self.v_filename, width=28)
        self.entry_fn.pack(anchor="w", pady=(4, 0))
        ttk.Label(left, text=t("将生成到 {dir} 目录下", dir=self.vhost_mgr.vhost_dir),
                  style="SubTitle.TLabel", wraplength=280, justify="left").pack(
            anchor="w", pady=(2, 0))

        # HTTPS（可选）：需要系统存在 openssl 或 mkcert
        cert_box = ttk.LabelFrame(left, text=t("HTTPS（可选）"), padding=8)
        cert_box.pack(anchor="w", fill="x", pady=(12, 0))
        st = cert_manager.status()
        self._https_ok = bool(st["ok"])
        ttk.Checkbutton(
            cert_box, text=t("启用 HTTPS（443，自动生成本地证书）"),
            variable=self.v_https, command=self._refresh_preview,
            state="normal" if st["ok"] else "disabled",
        ).pack(anchor="w")
        ttk.Label(cert_box, text=st["message"], style="SubTitle.TLabel",
                  wraplength=300, justify="left").pack(anchor="w", pady=(2, 0))

        right = ttk.Frame(top)
        right.pack(side="left", fill="both", expand=True, padx=(12, 0))
        self.tpl_summary = tk.Text(
            right, height=6, wrap="word", font=(theme.FONT, 9), relief="flat",
            background=theme.PANEL_ALT, foreground=theme.TEXT, padx=10, pady=8, state="disabled",
        )
        self.tpl_summary.pack(fill="x")
        self.docroot_label = ttk.Label(right, text="", style="SubTitle.TLabel")
        self.docroot_label.pack(anchor="w", pady=(4, 0))

        ttk.Label(fr, text=t("配置预览（只读，可稍后手动微调文件）"), style="Section.TLabel").pack(
            anchor="w", pady=(10, 4))
        wrap = ttk.Frame(fr)
        wrap.pack(fill="both", expand=True)
        self.preview = tk.Text(
            wrap, wrap="none", font=theme.mono(),
            background=theme.LOG_BG, foreground=theme.LOG_FG, relief="flat", padx=10, pady=8,
            state="disabled",
        )
        hs = ttk.Scrollbar(wrap, orient="horizontal", command=self.preview.xview)
        vs = ttk.Scrollbar(wrap, orient="vertical", command=self.preview.yview)
        self.preview.configure(xscrollcommand=hs.set, yscrollcommand=vs.set)
        self.preview.pack(side="left", fill="both", expand=True)
        vs.pack(side="right", fill="y")
        hs.pack(side="bottom", fill="x")
        return fr

    # --------------------- 步骤 3：确认创建（含 hosts） --------------------- #
    def _build_step3(self, master) -> ttk.Frame:
        fr = ttk.Frame(master, padding=8)

        hosts = ttk.LabelFrame(fr, text=t("hosts 映射（域名 → 本机）"), padding=10)
        hosts.pack(fill="x")
        self.chk_hosts = ttk.Checkbutton(
            hosts, text=t("自动写入 hosts，使下列域名指向本机 127.0.0.1"),
            variable=self.v_hosts,
            command=self._refresh_summary,
        )
        self.chk_hosts.pack(anchor="w")
        ttk.Label(
            hosts,
            text=t("写入需系统授权；已指向 127.0.0.1 的自动跳过，指向其它 IP 的不覆盖。"),
            style="SubTitle.TLabel", justify="left", background=theme.CARD_BG,
        ).pack(anchor="w", pady=(2, 4))
        self.hosts_status = tk.Text(
            hosts, height=4, wrap="word", font=(theme.FONT, 9), relief="flat",
            background=theme.PANEL_ALT, foreground=theme.TEXT, padx=8, pady=6,
            state="disabled",
        )
        self.hosts_status.pack(fill="x")
        hbtns = ttk.Frame(hosts)
        hbtns.pack(anchor="w", pady=(6, 0))
        ttk.Button(hbtns, text=t("打开 hosts 文件"), command=self._open_hosts).pack(side="left")
        ttk.Button(hbtns, text=t("刷新状态"), command=self._refresh_hosts_status).pack(
            side="left", padx=(8, 0))

        card = ttk.LabelFrame(fr, text=t("创建前确认"), padding=10)
        card.pack(fill="x", pady=(8, 0))
        self.summary = tk.Text(
            card, height=8, wrap="word", font=(theme.FONT, 9), relief="flat",
            background=theme.PANEL_ALT, foreground=theme.TEXT, padx=10, pady=8,
            state="disabled",
        )
        self.summary.pack(fill="x")

        ttk.Label(fr, text=t("执行日志"), style="Section.TLabel").pack(
            anchor="w", pady=(10, 4))
        wrap = ttk.Frame(fr)
        wrap.pack(fill="both", expand=True)
        self.log = tk.Text(
            wrap, wrap="word", font=theme.mono(),
            background=theme.LOG_BG, foreground=theme.LOG_FG, relief="flat",
            padx=10, pady=8, state="disabled",
        )
        vs = ttk.Scrollbar(wrap, orient="vertical", command=self.log.yview)
        self.log.configure(yscrollcommand=vs.set)
        self.log.pack(side="left", fill="both", expand=True)
        vs.pack(side="right", fill="y")
        self.log.tag_configure("ok", foreground=theme.OK)
        self.log.tag_configure("err", foreground=theme.ERR)
        self.log.tag_configure("info", foreground=theme.PRIMARY)
        return fr

    # ------------------------------------------------------------------ #
    # 步骤切换
    # ------------------------------------------------------------------ #
    def _render_steps(self) -> None:
        for i, lab in enumerate(self.step_labels):
            bg = theme.PRIMARY if i <= self._step else theme.TAB_BG
            fg = theme.BG if i <= self._step else theme.TEXT_DIM
            lab.configure(bg=bg, fg=fg)

    def _show_step(self, idx: int) -> None:
        self._step = idx
        frames = (self._frame_step1, self._frame_step2, self._frame_step3)
        for f in frames:
            f.pack_forget()
        frames[idx].pack(fill="both", expand=True)
        self.btn_prev.configure(state="disabled" if idx == 0 or self._finished else "normal")
        if not self._finished:
            self.btn_next.configure(
                text=t("创建站点") if idx == 2 else t("下一步"), state="normal")
        self.hint_label.configure(text="")
        if idx == 1:
            self._refresh_preview()
        elif idx == 2:
            self._refresh_hosts_status()
            self._refresh_summary()
        self._render_steps()

    def _on_prev(self) -> None:
        if self._busy or self._step == 0:
            return
        self._show_step(self._step - 1)

    def _on_next(self) -> None:
        if self._busy:
            return
        if self._finished:
            self.destroy()
            return
        if self._step == 0:
            if not self._validate_step1():
                return
            self._show_step(1)
        elif self._step == 1:
            self._show_step(2)
        else:
            self._do_create()

    # ------------------------------------------------------------------ #
    # 校验 & 取值
    # ------------------------------------------------------------------ #
    def _domains(self) -> list[str]:
        return [d.strip().lower() for d in self.v_domain.get().split() if d.strip()]

    def _validate_step1(self) -> bool:
        doms = self._domains()
        if not doms:
            messagebox.showwarning(t("缺少域名"), t("请先填写站点域名。"), parent=self)
            return False
        bad = [d for d in doms if not valid_domain(d)]
        if bad:
            messagebox.showwarning(
                t("域名不合法"),
                t("以下域名格式不正确：\n{names}\n\n请使用 字母/数字/中划线/点 组成的合法域名。",
                  names="\n".join(bad)),
                parent=self,
            )
            return False
        root = self.v_root.get().strip()
        if not root:
            messagebox.showwarning(t("缺少目录"), t("请选择站点项目目录。"), parent=self)
            return False
        if not os.path.isdir(root):
            if not self._ensure_project_dir(root):
                return False
        return True

    def _ensure_project_dir(self, root: str) -> bool:
        """目录不存在时自动创建；无权限或已是文件时才打断用户。"""
        if os.path.isfile(root):
            messagebox.showwarning(
                t("目录不存在"),
                t("路径已存在但是文件，无法作为项目目录：\n{root}", root=root),
                parent=self,
            )
            return False
        try:
            os.makedirs(root, exist_ok=True)
        except OSError as e:
            messagebox.showwarning(
                t("无法创建目录"),
                t("无法创建项目目录：\n{root}\n\n{err}", root=root, err=e),
                parent=self,
            )
            return False
        self.hint_label.configure(
            text=t("已创建目录 {root}", root=root), foreground=theme.OK)
        return True

    @property
    def _php_selected(self) -> dict | None:
        label = self.v_php.get()
        for m in self._php_map:
            if m["label"] == label:
                return m
        return None

    @property
    def _tpl(self) -> dict:
        name = self.v_template.get()
        for tpl in TEMPLATES:
            if t(tpl["name"]) == name:
                return tpl
        return TEMPLATES[0]

    def _docroot(self) -> str:
        root = nginx_path(self.v_root.get().strip()).rstrip("/")
        return root + self._tpl.get("root_suffix", "")

    def _selected_port(self) -> int | None:
        sel = self._php_selected
        return sel["port"] if sel else None

    def _selected_socket(self) -> str:
        sel = self._php_selected
        return (sel.get("socket") or "") if sel else ""

    # ------------------------------------------------------------------ #
    # 数据刷新
    # ------------------------------------------------------------------ #
    def _pick_root(self) -> None:
        d = filedialog.askdirectory(parent=self, title=t("选择站点项目目录"),
                                    initialdir=self.v_root.get() or None)
        if d:
            self.v_root.set(d)
            self._refresh_filename()

    def _fill_default_root(self) -> None:
        doms = self._domains()
        label = safe_conf_base(doms[0]) if doms else "site"
        d = os.path.join(WNRP_ROOT, "www", label)
        self.v_root.set(d)
        self._refresh_filename()
        if not os.path.isdir(d):
            if self._ensure_project_dir(d):
                self.hint_label.configure(
                    text=t("已创建推荐目录 {d}", d=d), foreground=theme.OK)

    def _refresh_filename(self) -> None:
        if self._finished:
            return
        doms = self._domains()
        if not doms:
            return
        base = safe_conf_base(doms[0])
        cur = self.v_filename.get().strip()
        if not cur or cur == base + ".conf":
            self.v_filename.set(base + ".conf")

    def _on_input_changed(self, *_args) -> None:
        if self._finished:
            return
        self._refresh_filename()
        if self._step == 1:  # 模板预览页
            self._refresh_preview()

    def _load_php_versions(self) -> None:
        """后台扫描本机 PHP 版本并填入下拉框。"""
        self.v_php.set(t("正在检测 PHP 版本…"))

        def worker():
            try:
                pm = PhpManager(self.config)
                versions = pm.scan_versions()
                pm.resolve(refresh_status=True, fast=True)
                self._queue.put(("phps", versions))
            except Exception as e:  # noqa: BLE001
                self._queue.put(("phps_err", str(e)))

        threading.Thread(target=worker, daemon=True).start()
        self._poll()

    def _poll(self) -> None:
        try:
            if not self.winfo_exists():  # 窗口已关闭：停止轮询
                return
        except tk.TclError:
            return
        try:
            kind, payload = self._queue.get_nowait()
        except queue.Empty:
            rearm_poll(self, self._poll, 100)
            return
        if kind == "phps":
            self._render_phps(payload)
        elif kind == "phps_err":
            # 真实原因必须让用户看到：此前直接渲染空列表，权限/路径/异常被
            # 伪装成「未发现 PHP 版本」，用户无从下手
            self._append_log(t("加载失败：{err}", err=payload), "err")
            self._render_phps([])
        elif kind == "done":
            self._on_done(payload)
        elif kind == "fatal":
            self._on_fatal(payload)
        else:
            self._render_phps([])

    def _on_fatal(self, message: str) -> None:
        """建站编排抛异常时的收尾：放开 busy 与按钮，允许重试或关闭。"""
        self._set_busy(False)
        self._append_log(t("操作失败：{err}", err=message), "err")
        self.hint_label.configure(text=t("失败"), foreground=theme.ERR)
        self.btn_next.configure(text=t("重试"), state="normal")
        self.btn_cancel.configure(state="normal")

    def _render_phps(self, versions) -> None:
        self._php_map = []
        labels: list[str] = []
        default = None
        running_default = None
        for v in versions or []:
            disp = v.display or ""
            sock = getattr(v, "socket", "") or ""
            if sock:
                label = f"{v.name} · " + t("PHP {disp}（FPM {sock}）",
                                           disp=disp, sock=sock)
            else:
                label = f"{v.name} · " + t("PHP {disp}（FastCGI 端口 {port}）",
                                           disp=disp, port=v.port)
            self._php_map.append({
                "label": label, "name": v.name, "port": v.port, "socket": sock,
            })
            labels.append(label)
            if default is None:
                default = label
            if getattr(v, "running", False) and running_default is None:
                running_default = label
        none_label = t("不使用 PHP（静态 / 纯前端）")
        self._php_map.append({"label": none_label, "name": None, "port": None,
                              "socket": ""})
        labels.append(none_label)

        if not versions:
            messagebox.showinfo(
                t("未发现 PHP 版本"),
                t("未扫描到可用 PHP 版本（可先到「PHP 版本管理」页确认）。\n"
                  "Laravel / WordPress / ThinkPHP 等模板需要 PHP，可先选「静态站点 / SPA」模板。"),
                parent=self,
            )
        self.cmb_php.configure(values=labels)
        target = running_default or default or none_label
        if self.v_php.get() in labels:
            target = self.v_php.get()
        self.v_php.set(target)
        if self._step == 1:  # 刷新预览中的 fastcgi 端口
            self._refresh_preview()

    def _on_template_change(self) -> None:
        self._refresh_preview()

    def _refresh_preview(self) -> None:
        tpl = self._tpl
        self._tpl_key = tpl["key"]
        self.tpl_summary.configure(state="normal")
        self.tpl_summary.delete("1.0", "end")
        self.tpl_summary.insert(
            "1.0",
            f"[{t(tpl['name'])}]\n{t(tpl['summary'])}\n\n{t(tpl['hint'])}"
        )
        self.tpl_summary.configure(state="disabled")

        root = self.v_root.get().strip()
        doc = self._docroot() if root else t("（未选择项目目录）")
        self.docroot_label.configure(text=t("文档根(root)：{doc}", doc=doc))

        doms = self._domains()
        real_doms = [d for d in doms if d and not d.startswith("*.")]
        ssl_cert = ssl_key = ""
        if self.v_https.get() and self._https_ok and real_doms:
            ssl_cert, ssl_key = cert_manager.cert_paths(real_doms[0])
        text = render_config(tpl["key"], server_name=" ".join(doms),
                             docroot=doc if root else "", port=self._selected_port(),
                             ssl_cert=ssl_cert, ssl_key=ssl_key,
                             socket=self._selected_socket())
        self.preview.configure(state="normal")
        self.preview.delete("1.0", "end")
        self.preview.insert("1.0", text)
        self.preview.configure(state="disabled")

    def _refresh_hosts_status(self) -> None:
        doms = self._domains()
        real = [d for d in doms if not d.startswith("*.")]
        mapping = hosts_manager.mapping_for_domains(real)
        lines: list[str] = []
        for d in doms:
            if d.startswith("*."):
                lines.append(t("· {d} → 泛解析通配，跳过 hosts（不写入）", d=d))
                continue
            ip = mapping.get(d)
            if ip is None:
                lines.append(t("· {d} → 未映射，将写入 127.0.0.1", d=d))
            elif ip == "127.0.0.1":
                lines.append(t("· {d} → 已指向 127.0.0.1（自动跳过）", d=d))
            else:
                lines.append(t("· {d} → 当前指向 {ip}（不覆盖，仅提示）", d=d, ip=ip))
        if not doms:
            lines.append(t("（请先在第 1 步填写域名）"))
        self.hosts_status.configure(state="normal")
        self.hosts_status.delete("1.0", "end")
        self.hosts_status.insert("1.0", "\n".join(lines))
        self.hosts_status.configure(state="disabled")
        self.v_hosts.set(bool(real))

    def _open_hosts(self) -> None:
        pu.open_path(hosts_manager.hosts_path())

    # ------------------------------------------------------------------ #
    # 确认摘要 & 创建
    # ------------------------------------------------------------------ #
    def _refresh_summary(self) -> None:
        doms = self._domains()
        tpl = self._tpl
        sel = self._php_selected
        base = safe_conf_base(doms[0]) if doms else "site"
        fname = self.v_filename.get().strip() or base + ".conf"
        root = self.v_root.get().strip()
        doc = self._docroot() if root else ""
        file_path = os.path.join(self.vhost_mgr.vhost_dir, fname)
        self.conf_path = file_path
        self._fname = fname
        if sel and sel["name"]:
            if sel.get("socket"):
                php_txt = t("{name}（FPM {sock}）", name=sel["name"], sock=sel["socket"])
            else:
                php_txt = t("{name}（FastCGI 端口 {port}）",
                            name=sel["name"], port=sel["port"])
        else:
            php_txt = t("不使用 PHP")
        lines = [
            t("域名：{v}", v=" ".join(doms) or t("（未填写）")),
            t("配置文件名：{v}", v=fname),
            t("配置文件：{v}", v=file_path),
            t("应用模板：{v}", v=t(tpl["name"])),
            t("项目目录：{v}", v=root or t("（未选择）")),
            t("文档根(root)：{v}", v=doc or t("（未选择）")),
            t("PHP 版本：{v}", v=php_txt),
            t("写入 hosts：{v}",
              v=t("是（指向 127.0.0.1）") if self.v_hosts.get() else t("否")),
            t("HTTPS：{v}", v=(t("启用（443，证书自动生成）")
                              if (self.v_https.get() and self._https_ok) else t("否（仅 80 端口）"))),
        ]
        if os.path.exists(file_path):
            lines.append(t("\n注意：同名配置文件已存在，创建时将覆盖（原文件自动备份为 .bak）"))
        if tpl["needs_php"] and not (sel and sel["name"]):
            lines.append(t("\n[错误] 当前模板需要 PHP，但未选择任何 PHP 版本 —— 请返回第 1 步选择。"))
        self.summary.configure(state="normal")
        self.summary.delete("1.0", "end")
        self.summary.insert("1.0", "\n".join(lines))
        self.summary.configure(state="disabled")

    def _do_create(self) -> None:
        doms = self._domains()
        if not self._validate_step1():
            self._show_step(0)
            return
        tpl = self._tpl
        sel = self._php_selected
        if tpl["needs_php"] and not (sel and sel["name"]):
            messagebox.showwarning(
                t("缺少 PHP 版本"),
                t("模板 [{tpl}] 需要 PHP 解析，但未选择任何 PHP 版本。\n"
                  "请返回第 1 步选择一个已安装的 PHP 版本。", tpl=t(tpl["name"])),
                parent=self,
            )
            self._show_step(0)
            return
        fname = self.v_filename.get().strip() or safe_conf_base(doms[0]) + ".conf"
        if not fname.endswith(".conf"):
            fname += ".conf"
        self._fname = fname
        self.conf_path = os.path.join(self.vhost_mgr.vhost_dir, fname)

        # 主线程快照全部入参（后台线程不得触碰 Tk 变量）
        plan = site_service.SitePlan(
            domains=list(doms),
            template_key=self._tpl["key"],
            docroot=self._docroot(),
            port=self._selected_port(),
            socket=self._selected_socket(),
            conf_name=fname,
            https=bool(self.v_https.get()) and self._https_ok,
            hosts=bool(self.v_hosts.get()),
            reload=True,
            # 向导的宽容口径：工具环境还没有生效主配置时不视为失败，仅提示
            allow_missing_main_conf=True,
        )

        self._set_busy(True)
        self._append_log(t("== 开始创建站点 =="), "info")

        def worker():
            # 建站编排与回滚都在 core/site_service（与 CLI 共用同一实现）
            # 必须兜住异常：否则队列永空，_poll 每 100ms 空转、_set_busy(True)
            # 永不复位 → 向导永久卡死（下一步/取消按钮一直禁用）
            try:
                result = site_service.create_site(plan, self.config)
                self._queue.put(("done", result))
            except Exception as e:  # noqa: BLE001
                self._queue.put(("fatal", f"{type(e).__name__}: {e}"))

        threading.Thread(target=worker, daemon=True).start()
        self._poll()

    # ------------------------------------------------------------------ #
    # 结果回传
    # ------------------------------------------------------------------ #
    def _on_done(self, result) -> None:
        """创建流程结束：接收 core/site_service 的 SiteResult 并呈现结果。"""
        self._set_busy(False)
        self._rb = getattr(result, "rollback", self._rb)
        if getattr(result, "path", ""):
            self.conf_path = result.path
        soft_fail = []  # hosts/reload：仅提示，不影响站点配置完成
        skipped = []    # 关键步骤中被跳过的（如未找到 nginx）
        for tag, res in result.steps:
            self._append_result_log(tag, res)
            if tag in site_service.HARD_STEPS:
                if res.get("skip"):
                    skipped.append(res)
            elif tag in ("hosts", "reload") and not res.get("ok"):
                soft_fail.append(res)

        if result.fatal:
            keep = messagebox.askyesno(
                t("配置校验失败"),
                t("nginx -t 校验未通过（或写入失败），通常是模板与项目结构不完全匹配。\n\n"
                  "是否保留已生成的文件以便手动修改？\n"
                  "（选择「否」将自动还原本次改动）"),
                parent=self,
            )
            if not keep:
                self._rollback()
            else:
                self._append_log(t("已保留生成文件，请手动修正后用「配置检查 + 平滑重载」验证。"), "err")
            self.btn_next.configure(text=t("重新创建"), state="normal")
            self.btn_cancel.configure(state="normal")
            return

        # 关键步骤均完成：保留向导，提供「撤销本次创建」，不打断到手的站点
        self._finished = True
        self._append_log(t("== 站点创建完成 =="), "ok")
        notes = []
        for s in skipped:
            m = s.get("message")
            if m and m not in notes:
                notes.append(m)
        for sf in soft_fail:
            notes.append(t("注意：{msg}", msg=sf.get("message", t("hosts 或重载未完成。"))))
        self.hint_label.configure(
            text=t("站点已就绪。若建错可点「撤销本次创建」。"),
            foreground=theme.OK)
        for n in notes:
            self._append_log(n, "info")
        self.btn_next.configure(text=t("完成"), state="normal")
        self.btn_cancel.configure(text=t("撤销本次创建"), state="normal",
                                  command=self._undo_create)
        self.btn_prev.configure(state="disabled")
        if self.on_done:
            self.on_done()

    def _append_result_log(self, tag: str, res: dict) -> None:
        titles = {"file": t("① 写入 vhost 配置"), "include": t("② nginx.conf include 检查"),
                  "test": t("③ nginx -t 配置校验"), "hosts": t("④ 写入 hosts 映射"),
                  "reload": t("⑤ 平滑重载 Nginx")}
        self._append_log(titles.get(tag, tag), "info")
        if tag == "test" and res.get("output"):
            self._append_log(res["output"].strip(), "ok" if res.get("ok") else "err")
        color = "ok" if res.get("ok") else ("info" if res.get("skip") else "err")
        self._append_log(res.get("message", ""), color)

    def _rollback(self) -> None:
        """还原本次改动：vhost 文件 + nginx.conf + hosts 映射 + 本次生成的证书。

        实际还原动作在 core/site_service.rollback_site（与 CLI 共用）。
        """
        for item in site_service.rollback_site(self._rb, self.config):
            msg = item.get("message", "")
            if msg:
                self._append_log(msg, "ok" if item.get("ok") else "err")
        self._rb = site_service.SiteRollback()
        self._append_log(
            t("已还原本次改动（新建配置已删、覆盖文件与 hosts 已恢复）。"), "err")

    # ------------------------------------------------------------------ #
    def _append_log(self, text: str, tag: str = "") -> None:
        self.log.configure(state="normal")
        start = self.log.index("end-1c")
        self.log.insert("end", text + "\n")
        if tag:
            self.log.tag_add(tag, start, "end-1c")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        state = "disabled" if busy else "normal"
        self.btn_next.configure(state=state)
        self.btn_cancel.configure(state=state)
        self.btn_prev.configure(state=state)

    def _undo_create(self) -> None:
        """建站成功后的撤销：删除新建配置 / 还原覆盖项 / 清 hosts / 证书。"""
        if self._busy or not self._finished:
            return
        if not messagebox.askyesno(
                t("撤销本次创建"),
                t("将撤销刚才创建的站点配置（含 hosts 与本次证书）。确定？"),
                parent=self):
            return
        self._rollback()
        self.hint_label.configure(text=t("已撤销本次创建"), foreground=theme.ERR)
        if self.on_done:
            self.on_done()
        self.destroy()

    def _cancel(self) -> None:
        if self._busy:
            return
        if self._finished:
            # 「完成」走 btn_next；此处仅在命令未改绑定时兜底关闭
            self.destroy()
            return
        changed = self._rb.changed()
        if not changed:
            self.destroy()
            return
        if messagebox.askyesno(
            t("关闭向导"),
            t("本次操作已写入部分文件。\n\n是否在关闭前还原（回滚）已写入的内容？\n"
              "（选择「否」将保留已写入的文件）"),
            parent=self,
        ):
            self._rollback()
        self.destroy()

    def _center(self, master) -> None:
        """按屏幕可用工作区收敛尺寸并定位，保证底部（右下角）按钮始终可见。"""
        fit_window(self, master, width=900, height=690, min_width=820, min_height=600)
