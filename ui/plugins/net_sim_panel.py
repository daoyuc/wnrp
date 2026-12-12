# -*- coding: utf-8 -*-
"""「弱网模拟」页签：启动 / 停止站点模式或系统模式，并显示剩余时间。"""
import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from core import net_sim
from core.i18n import t
from core.plugins import settings as plugin_settings
from core.plugins.net_sim import MANIFEST
from .. import theme
from .. import widgets as w
from ..window_utils import rearm_poll

_PRESET_LABELS = {
    "cable-fault": "海底光缆故障",
    "3g": "3G",
    "high-latency": "高延迟",
    "lossy": "高丢包",
    "custom": "自定义",
}


class NetSimPanel(ttk.Frame):
    """弱网模拟面板。"""

    def __init__(self, master, config, notify):
        super().__init__(master, padding=8)
        self.config = config
        self.notify = notify
        self._queue: queue.Queue = queue.Queue()
        self._busy = False
        settings = plugin_settings.merged(config, MANIFEST)
        self._mode = tk.StringVar(value=str(settings.get("mode") or "sites"))
        self._preset = tk.StringVar(value=str(settings.get("preset") or "cable-fault"))
        self._duration = tk.StringVar(value=str(settings.get("duration") or 600))
        self._bw = tk.StringVar(value="48")
        self._latency = tk.StringVar(value="600")
        self._jitter = tk.StringVar(value="200")
        self._loss = tk.StringVar(value="25")
        self._domain = tk.StringVar(value="")
        self._status = tk.StringVar(value=t("就绪"))
        self._detail = tk.StringVar(value="")
        self._build()
        self.refresh()
        self._poll()

    def _build(self) -> None:
        self._header = w.PageHeader(self, title=t("弱网模拟"), subtitle=t("就绪"))
        self._status = self._header.subtitle_var
        w.Toolbar(self, secondary=[
            {"text": t("刷新"), "command": self.refresh},
            {"text": t("恢复网络"), "command": self._on_restore},
        ])

        form = ttk.Frame(self)
        form.pack(fill="x", pady=(0, theme.PAD_SM))
        ttk.Label(form, text=t("模式")).grid(row=0, column=0, sticky="w")
        ttk.Radiobutton(form, text=t("站点模式"), value="sites",
                        variable=self._mode).grid(row=0, column=1, sticky="w", padx=6)
        ttk.Radiobutton(form, text=t("系统模式"), value="system",
                        variable=self._mode).grid(row=0, column=2, sticky="w")

        ttk.Label(form, text=t("预设")).grid(row=1, column=0, sticky="w", pady=4)
        labels = [t(_PRESET_LABELS[k]) for k in _PRESET_LABELS]
        self._preset_box = ttk.Combobox(form, values=labels, width=16, state="readonly")
        self._preset_box.set(t(_PRESET_LABELS.get(self._preset.get(), "海底光缆故障")))
        self._preset_box.grid(row=1, column=1, sticky="w", padx=6)
        self._preset_box.bind("<<ComboboxSelected>>", self._on_preset)

        ttk.Label(form, text=t("持续秒数")).grid(row=1, column=2, sticky="e")
        ttk.Entry(form, textvariable=self._duration, width=8).grid(
            row=1, column=3, sticky="w", padx=6)

        ttk.Label(form, text=t("带宽 Kbit/s")).grid(row=2, column=0, sticky="w")
        ttk.Entry(form, textvariable=self._bw, width=8).grid(row=2, column=1, sticky="w", padx=6)
        ttk.Label(form, text=t("延迟 ms")).grid(row=2, column=2, sticky="e")
        ttk.Entry(form, textvariable=self._latency, width=8).grid(
            row=2, column=3, sticky="w", padx=6)

        ttk.Label(form, text=t("抖动 ms")).grid(row=3, column=0, sticky="w", pady=4)
        ttk.Entry(form, textvariable=self._jitter, width=8).grid(
            row=3, column=1, sticky="w", padx=6)
        ttk.Label(form, text=t("丢包 %")).grid(row=3, column=2, sticky="e")
        ttk.Entry(form, textvariable=self._loss, width=8).grid(
            row=3, column=3, sticky="w", padx=6)

        ttk.Label(form, text=t("站点域名")).grid(row=4, column=0, sticky="w")
        self._domain_box = ttk.Combobox(form, textvariable=self._domain, width=28)
        self._domain_box.grid(row=4, column=1, columnspan=2, sticky="w", padx=6)

        btns = ttk.Frame(self)
        btns.pack(fill="x", pady=(0, theme.PAD_SM))
        ttk.Button(btns, text=t("启动"), command=self._on_start).pack(side="left")
        ttk.Button(btns, text=t("停止"), command=self._on_stop).pack(side="left", padx=6)

        ttk.Label(self, textvariable=self._detail, wraplength=760,
                  justify="left").pack(anchor="w")
        ttk.Label(
            self,
            text=t("站点模式只影响通过模拟端口访问的本机站点，不改系统网络。"
                   "请用面板列出的地址访问。丢包以额外延迟近似。"
                   "系统模式会改变整机出口，需确认，并在到期后自动恢复。"),
            style="CardDim.TLabel", wraplength=760, justify="left",
        ).pack(anchor="w", pady=(theme.PAD_SM, 0))
        self.refresh_theme()

    def _preset_key(self) -> str:
        shown = self._preset_box.get()
        for key, label in _PRESET_LABELS.items():
            if shown == t(label) or shown == label:
                return key
        return "cable-fault"

    def _on_preset(self, _event=None) -> None:
        key = self._preset_key()
        self._preset.set(key)
        spec = net_sim.PRESETS.get(key)
        if not spec:
            return
        self._bw.set(str(spec["bandwidth_kbps"]))
        self._latency.set(str(spec["latency_ms"]))
        self._jitter.set(str(spec["jitter_ms"]))
        self._loss.set(str(spec["loss_percent"]))

    def auto_refresh(self) -> None:
        if not self._busy:
            self.refresh()

    def refresh(self) -> None:
        if self._busy:
            return
        self._busy = True
        threading.Thread(target=self._worker_status, daemon=True).start()

    def _worker_status(self) -> None:
        try:
            data = net_sim.status()
            domains = net_sim.site_domains(self.config)
            self._queue.put(("status", data, domains))
        except Exception as exc:  # noqa: BLE001
            self._queue.put(("error", str(exc)))

    def _poll(self) -> None:
        while True:
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                break
            self._busy = False
            if item[0] == "status":
                self._render(item[1], item[2])
            elif item[0] == "done":
                result = item[1]
                if result.get("ok"):
                    self.notify(item[2])
                else:
                    messagebox.showerror(t("弱网模拟"), str(result.get("error") or t("操作失败")),
                                         parent=self)
                self.refresh()
            else:
                self._status.set(t("操作失败"))
                messagebox.showerror(t("弱网模拟"), str(item[1]), parent=self)
        rearm_poll(self, self._poll, 200)

    def refresh_theme(self) -> None:
        return

    def _render(self, data: dict, domains: list) -> None:
        values = [""] + list(domains or [])
        self._domain_box.configure(values=values)
        if not data.get("active"):
            self._status.set(t("未在模拟"))
            self._detail.set(t("当前没有弱网模拟"))
            return
        mode = t("站点模式") if data.get("mode") == "sites" else t("系统模式")
        self._status.set(t("模拟中 · {mode} · 剩余 {sec} 秒",
                           mode=mode, sec=data.get("remaining_sec") or 0))
        lines = [mode, t("剩余 {sec} 秒", sec=data.get("remaining_sec") or 0)]
        if data.get("loss_note"):
            lines.append(t("站点模式的丢包是延迟近似，不是真实的 IP 丢包"))
        for url in data.get("urls") or []:
            lines.append(url)
        self._detail.set("\n".join(lines))

    def _params(self) -> dict:
        key = self._preset_key()
        custom = key == "custom"
        return {
            "mode": self._mode.get(),
            "preset": "cable-fault" if custom else key,
            "duration": self._duration.get(),
            "bandwidth_kbps": self._bw.get() if custom else None,
            "latency_ms": self._latency.get() if custom else None,
            "jitter_ms": self._jitter.get() if custom else None,
            "loss_percent": self._loss.get() if custom else None,
        }

    def _on_start(self) -> None:
        if self._busy:
            return
        params = self._params()
        confirm = False
        if params["mode"] == "system":
            if sys_platform_unsupported():
                messagebox.showerror(
                    t("弱网模拟"),
                    t("当前平台不支持系统级弱网模拟，请使用站点模式"),
                    parent=self)
                return
            confirm = messagebox.askyesno(
                t("系统模式"),
                t("系统模式会限制整机出口带宽并增加延迟和丢包，"
                  "可能让本机暂时无法正常上网。到期后会自动恢复。是否继续？"),
                parent=self)
            if not confirm:
                return
        domain = self._domain.get().strip()
        domains = [domain] if domain else None
        try:
            plugin_settings.set(self.config, "net_sim", "preset", params["preset"])
            plugin_settings.set(self.config, "net_sim", "mode", params["mode"])
            plugin_settings.set(self.config, "net_sim", "duration", int(params["duration"]))
        except Exception:  # noqa: BLE001
            pass
        self._busy = True
        self._status.set(t("正在启动…"))
        threading.Thread(
            target=self._worker_start, args=(params, domains, confirm),
            daemon=True).start()

    def _worker_start(self, params: dict, domains, confirm: bool) -> None:
        try:
            result = net_sim.start(
                mode=params["mode"], preset=params["preset"],
                duration=params["duration"],
                bandwidth_kbps=params["bandwidth_kbps"],
                latency_ms=params["latency_ms"],
                jitter_ms=params["jitter_ms"],
                loss_percent=params["loss_percent"],
                domains=domains, confirm=confirm, config=self.config)
            self._queue.put(("done", result, t("弱网模拟已启动")))
        except Exception as exc:  # noqa: BLE001
            self._queue.put(("error", str(exc)))

    def _on_stop(self) -> None:
        if self._busy:
            return
        self._busy = True
        threading.Thread(target=self._worker_stop, daemon=True).start()

    def _worker_stop(self) -> None:
        try:
            result = net_sim.stop()
            self._queue.put(("done", result, t("弱网模拟已停止")))
        except Exception as exc:  # noqa: BLE001
            self._queue.put(("error", str(exc)))

    def _on_restore(self) -> None:
        if self._busy:
            return
        self._busy = True
        threading.Thread(target=self._worker_restore, daemon=True).start()

    def _worker_restore(self) -> None:
        try:
            result = net_sim.restore()
            self._queue.put(("done", result, t("网络已恢复")))
        except Exception as exc:  # noqa: BLE001
            self._queue.put(("error", str(exc)))


def sys_platform_unsupported() -> bool:
    import sys
    return sys.platform.startswith("win")
