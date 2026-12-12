# -*- coding: utf-8 -*-
"""「入侵检测」页签：扫描可疑文件、检查日志，并在确认后隔离或封禁。"""
import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from core import site_guard
from core.i18n import t
from .. import theme
from .. import widgets as w
from ..window_utils import rearm_poll


class SiteGuardPanel(ttk.Frame):
    """入侵检测面板。自动刷新只读取隔离列表和封禁列表。"""

    def __init__(self, master, config, notify):
        super().__init__(master, padding=8)
        self.config = config
        self.notify = notify
        self._queue: queue.Queue = queue.Queue()
        self._busy = False
        self._findings: list[dict] = []
        self._hits: list[dict] = []
        self._status = tk.StringVar(value=t("就绪"))
        self._build()
        self.refresh()
        self._poll()

    def _build(self) -> None:
        self._header = w.PageHeader(self, title=t("入侵检测"), subtitle=t("就绪"))
        self._status = self._header.subtitle_var
        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(0, theme.PAD_SM))
        for text, cmd in (
            (t("扫描文件"), self._on_scan),
            (t("隔离所选"), self._on_quarantine),
            (t("恢复所选"), self._on_restore),
            (t("删除隔离"), self._on_purge),
            (t("检查日志"), self._on_logs),
            (t("封禁所选"), self._on_block),
            (t("解除封禁"), self._on_unblock),
            (t("刷新"), self.refresh),
        ):
            ttk.Button(bar, text=text, command=cmd).pack(side="left", padx=(0, 4))

        cols = (t("站点"), t("路径"), t("规则"), t("级别"), t("说明"))
        self._tree = ttk.Treeview(self, columns=cols, show="headings", height=8, selectmode="browse")
        for col, width in zip(cols, (120, 260, 110, 60, 280)):
            self._tree.heading(col, text=col)
            self._tree.column(col, width=width, anchor="w")
        self._tree.pack(fill="both", expand=True)

        ttk.Label(self, text=t("隔离区")).pack(anchor="w", pady=(theme.PAD_SM, 0))
        qcols = (t("编号"), t("原路径"), t("哈希"))
        self._qtree = ttk.Treeview(self, columns=qcols, show="headings", height=4, selectmode="browse")
        for col, width in zip(qcols, (110, 420, 220)):
            self._qtree.heading(col, text=col)
            self._qtree.column(col, width=width, anchor="w")
        self._qtree.pack(fill="x")

        ttk.Label(self, text=t("日志命中")).pack(anchor="w", pady=(theme.PAD_SM, 0))
        hcols = (t("来源"), t("次数"), t("类型"), t("样例"))
        self._htree = ttk.Treeview(self, columns=hcols, show="headings", height=5, selectmode="browse")
        for col, width in zip(hcols, (140, 60, 180, 360)):
            self._htree.heading(col, text=col)
            self._htree.column(col, width=width, anchor="w")
        self._htree.pack(fill="x")

        self._blocks = tk.StringVar(value="")
        ttk.Label(self, textvariable=self._blocks, wraplength=760, justify="left").pack(
            anchor="w", pady=(theme.PAD_SM, 0))
        ttk.Label(
            self,
            text=t("扫描和日志检查只读。隔离、恢复、删除和封禁都需要确认。"),
            style="CardDim.TLabel",
        ).pack(anchor="w", pady=(theme.PAD_SM, 0))
        self.refresh_theme()

    def auto_refresh(self) -> None:
        if not self._busy:
            self.refresh()

    def refresh(self) -> None:
        if self._busy:
            return
        self._busy = True
        threading.Thread(target=self._worker_state, daemon=True).start()

    def _worker_state(self) -> None:
        try:
            self._queue.put(("state", site_guard.list_quarantine(), site_guard.list_blocks()))
        except Exception as exc:  # noqa: BLE001
            self._queue.put(("error", str(exc)))

    def _run(self, fn, ok_text: str) -> None:
        if self._busy:
            return
        self._busy = True
        self._status.set(t("处理中…"))

        def work():
            try:
                self._queue.put(("done", fn(), ok_text))
            except Exception as exc:  # noqa: BLE001
                self._queue.put(("error", str(exc)))

        threading.Thread(target=work, daemon=True).start()

    def _poll(self) -> None:
        while True:
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                break
            self._busy = False
            if item[0] == "state":
                self._render_state(item[1], item[2])
            elif item[0] == "scan":
                self._findings = item[1].get("findings") or []
                self._render_findings()
                note = t("扫描完成 · {n} 个可疑文件", n=len(self._findings))
                if item[1].get("truncated"):
                    note += " · " + t("未扫完")
                self._status.set(note)
            elif item[0] == "logs":
                data = item[1]
                if not data.get("ok"):
                    messagebox.showerror(t("入侵检测"), str(data.get("error") or ""), parent=self)
                else:
                    self._hits = data.get("hits") or []
                    self._render_hits()
                    self._status.set(t("日志检查完成 · {n} 个来源", n=len(self._hits)))
            elif item[0] == "done":
                result = item[1]
                if result.get("ok"):
                    self.notify(item[2])
                    self.refresh()
                else:
                    messagebox.showerror(t("入侵检测"), str(result.get("error") or t("操作失败")),
                                         parent=self)
                    self._status.set(t("操作失败"))
            else:
                self._status.set(t("操作失败"))
                messagebox.showerror(t("入侵检测"), str(item[1]), parent=self)
        rearm_poll(self, self._poll, 200)

    def refresh_theme(self) -> None:
        tree = getattr(self, "_tree", None)
        if tree is None:
            return
        for widget in (self._tree, self._qtree, self._htree):
            widget.tag_configure("odd", background=theme.ROW_ALT)
            widget.tag_configure("even", background=theme.CARD_BG)

    def _render_state(self, items: list, blocks: list) -> None:
        self._qtree.delete(*self._qtree.get_children())
        for i, row in enumerate(items or []):
            self._qtree.insert("", "end", iid=str(row.get("id")),
                               values=(row.get("id"), row.get("original"),
                                       (row.get("sha256") or "")[:16]),
                               tags=("odd" if i % 2 else "even",))
        shown = ", ".join(blocks or []) or t("无")
        self._blocks.set(t("当前封禁：{items}", items=shown))
        self._status.set(t("就绪"))

    def _render_findings(self) -> None:
        self._tree.delete(*self._tree.get_children())
        for i, row in enumerate(self._findings):
            self._tree.insert("", "end", iid=str(i),
                              values=(row.get("site"), row.get("rel"), row.get("rule"),
                                      row.get("level"), row.get("snippet")),
                              tags=("odd" if i % 2 else "even",))

    def _render_hits(self) -> None:
        self._htree.delete(*self._htree.get_children())
        for i, row in enumerate(self._hits):
            self._htree.insert("", "end", iid=str(i),
                               values=(row.get("ip"), row.get("count"),
                                       ",".join(row.get("kinds") or []),
                                       " | ".join(row.get("samples") or [])),
                               tags=("odd" if i % 2 else "even",))

    def _on_scan(self) -> None:
        if self._busy:
            return
        self._busy = True
        self._status.set(t("正在扫描…"))

        def work():
            try:
                self._queue.put(("scan", site_guard.scan(self.config)))
            except Exception as exc:  # noqa: BLE001
                self._queue.put(("error", str(exc)))

        threading.Thread(target=work, daemon=True).start()

    def _selected_finding(self) -> dict | None:
        sel = self._tree.selection()
        if not sel:
            return None
        try:
            return self._findings[int(sel[0])]
        except (ValueError, IndexError):
            return None

    def _on_quarantine(self) -> None:
        row = self._selected_finding()
        if not row:
            messagebox.showinfo(t("入侵检测"), t("请先选择一个扫描结果"), parent=self)
            return
        if not messagebox.askyesno(t("隔离文件"), t("将把该文件移入隔离区，是否继续？"),
                                   parent=self):
            return
        self._run(lambda: site_guard.quarantine(
            row["path"], row["sha256"], confirm=True, config=self.config),
            t("文件已隔离"))

    def _selected_qid(self) -> str:
        sel = self._qtree.selection()
        return sel[0] if sel else ""

    def _on_restore(self) -> None:
        item_id = self._selected_qid()
        if not item_id:
            messagebox.showinfo(t("入侵检测"), t("请先选择一条隔离记录"), parent=self)
            return
        if not messagebox.askyesno(t("恢复文件"), t("将把隔离文件放回原路径，是否继续？"),
                                   parent=self):
            return
        self._run(lambda: site_guard.restore(item_id, confirm=True), t("文件已恢复"))

    def _on_purge(self) -> None:
        item_id = self._selected_qid()
        if not item_id:
            messagebox.showinfo(t("入侵检测"), t("请先选择一条隔离记录"), parent=self)
            return
        if not messagebox.askyesno(t("删除隔离"), t("将彻底删除该隔离文件，是否继续？"),
                                   parent=self):
            return
        self._run(lambda: site_guard.purge(item_id, confirm=True), t("隔离文件已删除"))

    def _on_logs(self) -> None:
        if self._busy:
            return
        self._busy = True
        self._status.set(t("正在检查日志…"))

        def work():
            try:
                self._queue.put(("logs", site_guard.inspect_logs()))
            except Exception as exc:  # noqa: BLE001
                self._queue.put(("error", str(exc)))

        threading.Thread(target=work, daemon=True).start()

    def _selected_hit_ip(self) -> str:
        sel = self._htree.selection()
        if not sel:
            return ""
        try:
            return str(self._hits[int(sel[0])].get("ip") or "")
        except (ValueError, IndexError):
            return ""

    def _on_block(self) -> None:
        ip = self._selected_hit_ip()
        if not ip:
            messagebox.showinfo(t("入侵检测"), t("请先选择一个日志来源"), parent=self)
            return
        if not messagebox.askyesno(
                t("封禁地址"),
                t("将通过 nginx 拒绝该来源地址访问站点，是否继续？"),
                parent=self):
            return
        self._run(lambda: site_guard.block_ip(ip, confirm=True, config=self.config),
                  t("地址已封禁"))

    def _on_unblock(self) -> None:
        blocks = site_guard.list_blocks()
        if not blocks:
            messagebox.showinfo(t("入侵检测"), t("当前没有封禁地址"), parent=self)
            return
        ip = self._selected_hit_ip()
        if ip not in blocks:
            ip = blocks[0] if len(blocks) == 1 else ""
        if not ip:
            messagebox.showinfo(t("入侵检测"), t("请选择要解除封禁的来源，或先只保留一个封禁地址"),
                                 parent=self)
            return
        if not messagebox.askyesno(t("解除封禁"), t("将解除对该地址的封禁，是否继续？"),
                                   parent=self):
            return
        self._run(lambda: site_guard.unblock_ip(ip, confirm=True, config=self.config),
                  t("已解除封禁"))
