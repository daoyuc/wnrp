# -*- coding: utf-8 -*-
"""主窗口导航：快捷键、页面切换与记忆、面板可见性与导航状态。"""
import importlib
import sys
import threading
import tkinter as tk
from core import plugins, run_log
from core.i18n import t


class NavMixin:
    """主窗口导航：快捷键、页面切换与记忆、面板可见性与导航状态。由 MainWindow 组合使用（见 main_window.py）。"""

    def _bind_global_shortcuts(self) -> None:
        """全局快捷键：刷新当前页 / 搜索聚焦 / 跳到常用页面（输入框或模态弹窗时让位）。"""
        mod = "Command" if sys.platform == "darwin" else "Control"
        self.bind_all(f"<{mod}-r>", self._shortcut_refresh)
        self.bind_all(f"<{mod}-R>", self._shortcut_refresh)
        self.bind_all(f"<{mod}-f>", self._shortcut_search)
        self.bind_all(f"<{mod}-F>", self._shortcut_search)
        self.bind_all(f"<{mod}-Key-1>", lambda e: self._shortcut_goto("overview"))
        self.bind_all(f"<{mod}-Key-2>", lambda e: self._shortcut_goto("php"))
        self.bind_all(f"<{mod}-Key-3>", lambda e: self._shortcut_goto("vhost"))
        self.bind_all(f"<{mod}-Key-4>", lambda e: self._shortcut_goto("nginx"))
        self.bind_all(f"<{mod}-Key-5>", lambda e: self._shortcut_goto("db"))
        self.bind_all(f"<{mod}-Key-6>", lambda e: self._shortcut_goto("ssh"))
        self.bind_all(f"<{mod}-comma>", lambda e: self._shortcut_goto("settings"))

    def _modal_or_other_window(self) -> bool:
        """有模态弹窗或焦点在其它顶层窗口时，屏蔽主窗口全局快捷键。"""
        try:
            if self.grab_current() is not None:
                return True
            focused = self.focus_get()
            if focused is not None and focused.winfo_toplevel() is not self:
                return True
        except tk.TclError:
            return True
        return False

    def _focus_is_editable(self) -> bool:
        try:
            focused = self.focus_get()
        except tk.TclError:
            return False
        if focused is None:
            return False
        try:
            cls = focused.winfo_class()
        except tk.TclError:
            return False
        if cls in ("Entry", "TEntry", "Text", "TCombobox", "TSpinbox", "Listbox"):
            return True
        return isinstance(focused, (tk.Entry, tk.Text))

    def _active_panel(self):
        """返回当前导航页对应的真实面板（若为未构造的 LazyPage 返回其自身）。"""
        page = self.nav.current_page() if getattr(self, "nav", None) else None
        if page is None:
            return None
        if getattr(page, "built", True) and getattr(page, "_page", None) is not None:
            return page._page
        return page

    def _shortcut_refresh(self, _event=None):
        if self._modal_or_other_window() or self._focus_is_editable():
            return
        page = self._active_panel()
        if page is None:
            return "break"
        for name in ("auto_refresh", "refresh", "refresh_versions",
                     "refresh_status", "refresh_logs"):
            fn = getattr(page, name, None)
            if callable(fn):
                self.set_log(t("进行中…"))
                try:
                    fn()
                except Exception as e:  # noqa: BLE001
                    self.set_log(t("刷新失败：{err}", err=e), "error")
                break
        return "break"

    def _shortcut_search(self, _event=None):
        """Cmd/Ctrl+F：聚焦当前面板的搜索 / 过滤输入框。"""
        if self._modal_or_other_window():
            return
        page = self._active_panel()
        if page is None:
            return
        focus_fn = getattr(page, "focus_search", None)
        if callable(focus_fn):
            try:
                focus_fn()
            except tk.TclError:
                pass
            return "break"
        for attr in ("_search_entry", "search_entry", "_filter_entry",
                     "filter_entry", "_tree_filter_entry"):
            entry = getattr(page, attr, None)
            if entry is not None:
                try:
                    if entry.winfo_exists():
                        entry.focus_set()
                        if hasattr(entry, "selection_range"):
                            entry.selection_range(0, "end")
                        return "break"
                except tk.TclError:
                    pass
        return

    def _shortcut_goto(self, key: str, _event=None):
        if self._modal_or_other_window() or self._focus_is_editable():
            return
        if getattr(self, "nav", None):
            self.nav.select_key(key)
        return "break"

    def _create_plugin_panel(self, host, spec):
        """按插件声明延迟导入面板；单个插件加载失败只记日志、不阻断启动。"""
        if not spec.panel:
            return None
        try:
            module = importlib.import_module(spec.panel_module)
            cls = getattr(module, spec.panel_class)
            return cls(host, self.config, self.set_log)
        except Exception as e:  # noqa: BLE001
            run_log.warn("plugin", t("插件 {name} 面板加载失败：{err}",
                                     name=t(spec.name),
                                     err=f"{type(e).__name__}: {e}"))
            return None

    def _start_plugin_backgrounds(self) -> None:
        """拉起已启用插件的后台进程（幂等；失败只记日志，不影响主界面）。"""
        try:
            plugins.ensure_backgrounds(self.config)
        except Exception as e:  # noqa: BLE001
            run_log.warn("plugin", t("插件后台启动失败：{err}", err=e))

    # ------------------------------------------------------------------ #
    # 导航：切页 / 记忆页面
    # ------------------------------------------------------------------ #
    def _on_nav_changed(self) -> None:
        """导航切页：先构造目标页（惰性页面），再补一次刷新 + 记住当前页。"""
        page = self.nav.current_page() if getattr(self, "nav", None) else None
        # 惰性页面：切到它时才真正构造面板（构造期间窗口可能还没映射，
        # _refresh_panels 的可见性判断会跳过，所以这里必须显式 ensure）。
        if page is not None and not getattr(page, "built", True):
            try:
                page.ensure()
            except Exception as e:  # noqa: BLE001 - 单页构造失败不拖垮切页
                run_log.error("ui", t("刷新失败：{err}", err=e))
        self._refresh_panels()
        if (getattr(self, "nav", None) and self.nav.current_key() == "mysql"
                and self.mysql_panel is not None
                and getattr(self.mysql_panel, "built", True)):
            try:
                self.mysql_panel.auto_refresh()
            except Exception as e:  # noqa: BLE001
                run_log.error("mysql", t("界面回调异常：{name}：{msg}",
                                         name=type(e).__name__, msg=e))
        self._remember_page()

    def _remember_page(self) -> None:
        """记录当前页面（``settings.last_page``）。

        写盘合并：连续切页只在 800ms 后落一次盘，避免 ``config.save()``
        在快速翻页时反复重写整个 config.json。值变化过才写。
        """
        key = self.nav.current_key()
        if not key or key == self._last_page_saved:
            return
        self._last_page_saved = key
        # 直接写内存里的 settings 再延迟落盘（set_setting 会立刻 save，
        # 连续切页时会反复重写整个 config.json）
        self.config.settings["last_page"] = key
        if self._page_save_job is not None:
            try:
                self.after_cancel(self._page_save_job)
            except Exception:  # noqa: BLE001 - 定时器已触发/窗口销毁
                pass
        self._page_save_job = self.after(800, self._flush_page_setting)

    def _flush_page_setting(self) -> None:
        """把延迟合并的「上次页面」真正落盘（失败只记日志）。"""
        self._page_save_job = None
        try:
            self.config.save()
        except Exception as e:  # noqa: BLE001 - 记忆失败不应打断界面
            run_log.warn("ui", t("保存上次页面失败：{err}", err=e))

    # ------------------------------------------------------------------ #
    # 导航状态圆点
    # ------------------------------------------------------------------ #
    def _refresh_nav_states(self) -> None:
        """采集 PHP / Nginx / Redis / MySQL 运行状态 → 导航圆点。

        为什么下沉线程：四个状态各自要枚举进程 / 查服务，主线程做会卡界面
        （与 ``_refresh_memory`` 同一套 worker → ``_post`` 机制）。
        复用 ``_tick`` 的 4 轮降频分支（≈32s），不新增计时器。
        """
        nav = getattr(self, "nav", None)
        if nav is None or getattr(self, "_nav_states_busy", False):
            return  # 上一轮还没回来就跳过，避免状态探测堆积
        self._nav_states_busy = True

        def worker():
            states: dict[str, str] = {}
            try:
                states.update(self._nav_state_snapshot())
            except Exception as e:  # noqa: BLE001 - 状态探测失败只降级不弹窗
                run_log.warn("ui", t("导航状态探测失败：{err}", err=e))
            self._post(lambda: self._apply_nav_states(states))

        threading.Thread(target=worker, daemon=True, name="nav-states").start()

    def _nav_state_snapshot(self) -> dict[str, str]:
        """（worker 线程）逐个探测服务状态，返回 ``{模块 key: on/off/warn}``。

        判定口径与总览页一致：该服务**任一实例在运行**即为 on；
        探测抛异常记为 warn（橙），"没装/没实例" 记为 off（灰）。
        """
        states: dict[str, str] = {}
        # PHP：任一版本在跑 → on
        try:
            versions = list(self.php_mgr.versions or [])
            if not versions:
                versions = list(self.php_mgr.scan_versions() or [])
                self.php_mgr.versions = versions
            self.php_mgr.refresh_all_status(versions, fast=True)
            if not versions:
                states["php"] = "off"
            else:
                states["php"] = "on" if any(getattr(v, "running", False)
                                             for v in versions) else "off"
        except Exception:  # noqa: BLE001
            states["php"] = "warn"
        # Nginx
        try:
            ok, _pids = self.nginx_mgr.get_status()
            states["nginx"] = "on" if ok else "off"
        except Exception:  # noqa: BLE001
            states["nginx"] = "warn"
        # Redis（模块停用时不建面板，也就不画点）
        if self.redis_panel is not None and self.redis_mgr is not None:
            try:
                insts = self.redis_mgr.get_status_all()
                states["redis"] = "on" if any(i.running for i in insts) else "off"
            except Exception:  # noqa: BLE001
                states["redis"] = "warn"
        # MySQL：枚举服务较慢，只在有实例时逐个查
        if self.mysql_panel is not None and self.mysql_mgr is not None:
            try:
                insts = list(self.mysql_mgr.instances or [])
                if not insts:
                    insts = list(self.mysql_mgr.refresh_instances() or [])
                running = False
                for inst in insts:
                    try:
                        ok, _pids = self.mysql_mgr.get_status(inst)
                    except Exception:  # noqa: BLE001 - 单个实例失败不影响其它
                        continue
                    running = running or ok
                states["mysql"] = "on" if running else "off"
            except Exception:  # noqa: BLE001
                states["mysql"] = "warn"
        return states

    def _apply_nav_states(self, states: dict) -> None:
        """（主线程）把探测结果写进导航圆点；状态未变时 set_state 内部直接返回。"""
        self._nav_states_busy = False
        nav = getattr(self, "nav", None)
        if nav is None or not self.winfo_exists():
            return
        # 这一轮探测已经扫过 PHP 版本：此后「开机将启动」预览可以安全计算
        # （未扫描时 format_php_boot_preview 会同步再扫一遍，拖慢首屏）。
        self._php_versions_scanned = True
        self._refresh_php_boot_preview()
        for key, state in (states or {}).items():
            nav.set_state(key, state)
