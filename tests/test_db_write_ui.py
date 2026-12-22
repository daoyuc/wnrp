# -*- coding: utf-8 -*-
"""读写模式的界面门禁与行级操作（ADR 47）。

纯函数（行编辑差异）始终运行；Tk 面板用例在无显示环境时自动跳过。
对话框与后台线程全部 mock，避免阻塞与真实写库。
"""
import os
import sqlite3
import tempfile
import unittest
from unittest import mock

from core import i18n as _i18n
from core.db import facade, store
from tests import tk_support

load_tests = tk_support.load_module_in_fresh_interpreter("tests.test_db_write_ui")


class ChangedRowValuesTest(unittest.TestCase):
    """行编辑只提交真正改动的列。"""

    def _s(self, name, orig, text=None, *, null=False, readonly=False):
        orig_null = orig is None or str(orig) == "NULL"
        return {"name": name, "orig": orig, "orig_null": orig_null,
                "readonly": readonly,
                "text": ("" if orig_null else str(orig)) if text is None else text,
                "null": null}

    def test_unchanged_fields_are_not_sent(self):
        from ui.db_panel import changed_row_values
        state = [self._s("id", "1", readonly=True), self._s("name", "alice")]
        self.assertEqual(changed_row_values(state), {})

    def test_text_change_is_sent(self):
        from ui.db_panel import changed_row_values
        state = [self._s("name", "alice", "ALICE")]
        self.assertEqual(changed_row_values(state), {"name": "ALICE"})

    def test_checking_null_sends_none_once(self):
        from ui.db_panel import changed_row_values
        state = [self._s("note", "hello", null=True)]
        self.assertEqual(changed_row_values(state), {"note": None})

    def test_null_kept_checked_sends_nothing(self):
        from ui.db_panel import changed_row_values
        state = [self._s("note", None, null=True)]
        self.assertEqual(changed_row_values(state), {})

    def test_unchecking_null_writes_typed_value(self):
        from ui.db_panel import changed_row_values
        state = [self._s("note", None, "x", null=False)]
        self.assertEqual(changed_row_values(state), {"note": "x"})

    def test_readonly_columns_are_never_sent(self):
        from ui.db_panel import changed_row_values
        state = [self._s("id", "1", "9", readonly=True)]
        self.assertEqual(changed_row_values(state), {})


class RowEditDialogTest(unittest.TestCase):
    """行编辑弹窗：用替身 wait_window 模拟用户输入后点「确定 / 取消」，验证返回值。"""

    def setUp(self):
        self._lang = _i18n.current_language()
        _i18n.set_language("zh_CN")
        self.addCleanup(_i18n.set_language, self._lang)
        if not tk_support.has_display():
            self.skipTest("no display")
        try:
            self.root = tk_support.new_root()
        except Exception:  # noqa: BLE001
            self.skipTest("no display")
        self.addCleanup(tk_support.destroy_root, self.root)

    def _run(self, fields, edit, *, press="确定"):
        """edit(entries, checks) 修改控件；随后点击 press 按钮，返回 row_edit_dialog 的结果。"""
        import tkinter as tk
        from tkinter import ttk
        from ui.db_panel import row_edit_dialog

        def _walk(node):
            out = []
            for ch in node.winfo_children():
                out.append(ch)
                out.extend(_walk(ch))
            return out

        def fake_wait(win, *_a, **_k):
            all_widgets = _walk(win)
            entries = [w for w in all_widgets if isinstance(w, ttk.Entry)]
            checks = [w for w in all_widgets if isinstance(w, ttk.Checkbutton)]
            edit(win, entries, checks)
            for b in all_widgets:
                if isinstance(b, ttk.Button) and str(b.cget("text")) == press:
                    b.invoke()
                    return
            raise AssertionError(f"button {press!r} not found")

        with mock.patch.object(tk.Toplevel, "grab_set", lambda _self: None), \
                mock.patch.object(tk.Toplevel, "wait_window", autospec=True,
                                  side_effect=fake_wait):
            return row_edit_dialog(self.root, table="users", fields=fields)

    def _set_entry(self, win, entry, text):
        win.tk.setvar(str(entry.cget("textvariable")), text)

    def _set_check(self, win, check, on):
        win.tk.setvar(str(check.cget("variable")), "1" if on else "0")

    def _fields(self):
        return [
            {"name": "id", "type": "INT", "pk": True, "value": "1"},
            {"name": "name", "type": "VARCHAR", "pk": False, "value": "alice"},
            {"name": "note", "type": "TEXT", "pk": False, "value": None},
        ]

    def test_only_changed_text_is_returned(self):
        def edit(win, entries, checks):
            self._set_entry(win, entries[1], "ALICE")  # name 改动
        out = self._run(self._fields(), edit)
        self.assertEqual(out, {"name": "ALICE"})

    def test_untouched_form_returns_none(self):
        self.assertIsNone(self._run(self._fields(), lambda *_a: None))

    def test_multiline_text_is_read_only(self):
        # 多行单元格无法被 batch 文本可靠往返（见 ADR 47），只能只读展示
        fields = [
            {"name": "id", "type": "INT", "pk": True, "value": "1"},
            {"name": "memo", "type": "TEXT", "pk": False, "value": "line1\nline2"},
            {"name": "name", "type": "VARCHAR", "pk": False, "value": "alice"},
        ]
        seen = {}

        def edit(win, entries, checks):
            seen["states"] = [str(e.cget("state")) for e in entries]
        self.assertIsNone(self._run(fields, edit, press="取消"))
        self.assertEqual(seen["states"], ["readonly", "readonly", "normal"])

    def test_check_null_sends_none(self):
        def edit(win, entries, checks):
            self._set_check(win, checks[0], True)  # name 勾选 NULL（checks 与非只读字段对应）
        out = self._run(self._fields(), edit)
        self.assertEqual(out, {"name": None})

    def test_cancel_returns_none_even_with_edits(self):
        def edit(win, entries, checks):
            self._set_entry(win, entries[1], "BOB")
        self.assertIsNone(self._run(self._fields(), edit, press="取消"))


class _RwBase(unittest.TestCase):
    def setUp(self):
        self._lang = _i18n.current_language()
        _i18n.set_language("zh_CN")
        self.addCleanup(_i18n.set_language, self._lang)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.db = os.path.join(self._tmp.name, "demo.sqlite")
        c = sqlite3.connect(self.db)
        c.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT)")
        c.execute("CREATE TABLE logs (msg TEXT)")
        c.executemany("INSERT INTO users(name) VALUES (?)", [("a",), ("b",)])
        c.commit()
        c.close()
        env = mock.patch.dict(os.environ, {
            "PHPVM_DB_CONNECTIONS": os.path.join(self._tmp.name, "db_connections.json"),
            "PHPVM_DB_AUDIT_DIR": os.path.join(self._tmp.name, "db_audit"),
        })
        env.start()
        self.addCleanup(env.stop)
        from core import file_backup
        mock.patch.object(file_backup, "set_secret_permissions", return_value=True).start()
        self.addCleanup(mock.patch.stopall)
        self.ro_id = store.add({"name": "ro", "engine": "sqlite", "path": self.db})["connection"]["id"]
        self.rw_id = store.add({"name": "rw", "engine": "sqlite", "path": self.db,
                                "access_mode": "readwrite"})["connection"]["id"]


class DbPanelWriteGateTest(_RwBase):
    """面板层门禁：只读拒绝、确认框、整表二次确认、取消即中止。"""

    def setUp(self):
        super().setUp()
        if not tk_support.has_display():
            self.skipTest("no display")
        try:
            self.root = tk_support.new_root()
        except Exception:  # noqa: BLE001
            self.skipTest("no display")
        self.addCleanup(tk_support.destroy_root, self.root)
        from ui.db_panel import DbPanel
        self.notes = []
        self.panel = DbPanel(self.root, lambda msg, level="info": self.notes.append((msg, level)))
        self.addCleanup(self.panel.destroy)
        self.start = mock.patch.object(self.panel, "_start_bg").start()
        self.addCleanup(mock.patch.stopall)

    def _select(self, cid):
        iid = self.panel._conn_iid(cid)
        self.panel._otree.selection_set(iid)
        self.panel._sync_context_from_node(iid)

    def _ask(self, *answers):
        return mock.patch("ui.db_panel.messagebox.askyesno", side_effect=list(answers))

    def test_tree_marks_readwrite_connection(self):
        rw_iid = self.panel._conn_iid(self.rw_id)
        ro_iid = self.panel._conn_iid(self.ro_id)
        self.assertIn("rw", self.panel._otree.item(rw_iid, "tags"))
        self.assertNotIn("rw", self.panel._otree.item(ro_iid, "tags"))
        self.assertTrue(self.panel._otree.item(rw_iid, "text").startswith("⚠ "))

    def test_editor_badge_follows_selected_connection(self):
        self._select(self.rw_id)
        self.assertTrue(self.panel._editor._readwrite)
        self._select(self.ro_id)
        self.assertFalse(self.panel._editor._readwrite)

    def test_write_refused_on_readonly_connection(self):
        self._select(self.ro_id)
        with self._ask(True) as ask:
            self.panel._run_sql_statements(["DELETE FROM users WHERE id = 1"])
        self.start.assert_not_called()
        ask.assert_not_called()
        self.assertTrue(any(level == "error" for _m, level in self.notes))

    def test_read_on_readonly_connection_runs_without_prompt(self):
        self._select(self.ro_id)
        with self._ask() as ask:
            self.panel._run_sql_statements(["SELECT 1"])
        ask.assert_not_called()
        self.start.assert_called_once()
        self.assertEqual(self.start.call_args[0][0], "sql_batch")

    def test_write_requires_confirm_and_passes_flags(self):
        self._select(self.rw_id)
        with self._ask(True) as ask:
            self.panel._run_sql_statements(["UPDATE users SET name = 'x' WHERE id = 1"])
        ask.assert_called_once()
        self.start.assert_called_once()
        action, params = self.start.call_args[0]
        self.assertEqual(action, "sql_batch")
        self.assertFalse(params["allow_full_table"])

    def test_cancelled_write_confirm_blocks_execution(self):
        self._select(self.rw_id)
        with self._ask(False):
            self.panel._run_sql_statements(["UPDATE users SET name = 'x' WHERE id = 1"])
        self.start.assert_not_called()

    def test_full_table_needs_second_confirm(self):
        self._select(self.rw_id)
        with self._ask(True, True):
            self.panel._run_sql_statements(["DELETE FROM users"])
        self.assertTrue(self.start.call_args[0][1]["allow_full_table"])

    def test_full_table_second_confirm_declined_blocks(self):
        self._select(self.rw_id)
        with self._ask(True, False):
            self.panel._run_sql_statements(["DELETE FROM users"])
        self.start.assert_not_called()

    def _host_key_error(self):
        return {"error": "SSH 主机指纹未信任", "error_kind": "ssh_host_key"}

    def test_untrusted_host_on_write_offers_trust_and_never_reruns_write(self):
        self._select(self.rw_id)
        with mock.patch("ui.db_panel.messagebox.askyesno", return_value=True) as ask:
            self.panel._apply("row_update", {"cid": self.rw_id, "table": "users"},
                              self._host_key_error())
        ask.assert_called_once()
        # 只跑 test 去信任指纹；写入动作本身不会被重跑
        self.start.assert_called_once_with("test", {"cid": self.rw_id, "trust_ssh": True})

    def test_untrusted_host_inside_sql_batch_is_detected(self):
        self._select(self.rw_id)
        payload = {"results": [
            {"ok": True, "sql": "UPDATE users SET name='x' WHERE id=1", "write": True},
            {"ok": False, "sql": "DELETE FROM users WHERE id=2",
             "error": "SSH 主机指纹未信任", "error_kind": "ssh_host_key"},
        ]}
        with mock.patch("ui.db_panel.messagebox.askyesno", return_value=True):
            self.panel._apply("sql_batch", {"cid": self.rw_id}, payload)
        self.start.assert_called_once_with("test", {"cid": self.rw_id, "trust_ssh": True})

    def test_declining_trust_starts_nothing(self):
        self._select(self.rw_id)
        with mock.patch("ui.db_panel.messagebox.askyesno", return_value=False):
            self.panel._apply("row_delete", {"cid": self.rw_id}, self._host_key_error())
        self.start.assert_not_called()

    def test_non_ssh_error_does_not_prompt_trust(self):
        self._select(self.rw_id)
        with mock.patch("ui.db_panel.messagebox.askyesno") as ask:
            self.panel._apply("row_delete", {"cid": self.rw_id},
                              {"error": "影响行数为 0", "error_kind": "failed"})
        ask.assert_not_called()

    def test_already_trusted_retry_does_not_prompt_again(self):
        self._select(self.rw_id)
        with mock.patch("ui.db_panel.messagebox.askyesno") as ask:
            self.panel._apply("row_delete", {"cid": self.rw_id, "trust_ssh": True},
                              self._host_key_error())
        ask.assert_not_called()

    def test_add_readwrite_connection_declined_does_not_save(self):
        data = {"name": "new-rw", "engine": "sqlite", "path": self.db,
                "access_mode": "readwrite", "password": ""}
        with mock.patch("ui.db_panel.connection_dialog", return_value=data), \
                self._ask(False), \
                mock.patch.object(facade, "add_connection") as add:
            self.panel._on_add()
        add.assert_not_called()

    def test_add_readwrite_connection_confirmed_saves_with_confirm(self):
        data = {"name": "new-rw", "engine": "sqlite", "path": self.db,
                "access_mode": "readwrite", "password": ""}
        with mock.patch("ui.db_panel.connection_dialog", return_value=data), \
                self._ask(True), \
                mock.patch.object(facade, "add_connection",
                                  return_value={"connection": {"id": "x", "name": "new-rw"}}) as add:
            self.panel._on_add()
        self.assertTrue(add.call_args.kwargs.get("confirm"))


class DbPanelRowOpsTest(_RwBase):
    """行级按钮的启停条件与删除流程。"""

    def setUp(self):
        super().setUp()
        if not tk_support.has_display():
            self.skipTest("no display")
        try:
            self.root = tk_support.new_root()
        except Exception:  # noqa: BLE001
            self.skipTest("no display")
        self.addCleanup(tk_support.destroy_root, self.root)
        from ui.db_panel import DbPanel
        self.panel = DbPanel(self.root, lambda *a, **k: None)
        self.addCleanup(self.panel.destroy)
        self.start = mock.patch.object(self.panel, "_start_bg").start()
        self.addCleanup(mock.patch.stopall)
        self.panel._selected = self.panel._find_conn(self.rw_id)
        self.panel._database.set("main")
        self.panel._current_table = "users"
        self.panel._table_info_cache[(self.rw_id, "main", "users")] = {
            "columns": [
                {"name": "id", "type": "INTEGER", "primary_key": True, "nullable": False},
                {"name": "name", "type": "TEXT", "primary_key": False, "nullable": True},
            ],
            "indexes": [],
        }
        self.panel._render_grid({
            "columns": ["id", "name"],
            "rows": [["1", "a"], ["2", "b"]],
            "elapsed_ms": 1,
            "truncated": False,
        }, mode="table")

    def test_enabled_for_rw_table_with_pk(self):
        self.assertTrue(self.panel._row_ops_available())
        self.assertEqual(str(self.panel.btn_row_edit.cget("state")), "normal")

    def test_disabled_for_readonly_connection(self):
        self.panel._selected = self.panel._find_conn(self.ro_id)
        self.panel._sync_row_ops_state()
        self.assertEqual(str(self.panel.btn_row_delete.cget("state")), "disabled")

    def test_disabled_for_sql_result_grid(self):
        self.panel._render_grid({"columns": ["n"], "rows": [["1"]]}, mode="sql")
        self.assertEqual(str(self.panel.btn_row_edit.cget("state")), "disabled")
        self.assertEqual(str(self.panel._grid_menu.entrycget(0, "state")), "disabled")

    def test_disabled_for_table_without_primary_key(self):
        self.panel._table_info_cache[(self.rw_id, "main", "users")] = {
            "columns": [{"name": "name", "type": "TEXT", "primary_key": False}],
        }
        self.panel._sync_row_ops_state()
        self.assertEqual(str(self.panel.btn_row_edit.cget("state")), "disabled")

    def test_delete_selected_rows_confirms_then_starts_with_pks(self):
        self.panel._dtree.selection_set(("0", "1"))
        with mock.patch("ui.db_panel.messagebox.askyesno", return_value=True) as ask:
            self.panel._on_row_delete()
        ask.assert_called_once()
        self.start.assert_called_once()
        action, params = self.start.call_args[0]
        self.assertEqual(action, "row_delete")
        self.assertEqual(params["pks"], [{"id": "1"}, {"id": "2"}])
        self.assertEqual(params["table"], "users")

    def test_delete_declined_does_not_start(self):
        self.panel._dtree.selection_set(("0",))
        with mock.patch("ui.db_panel.messagebox.askyesno", return_value=False):
            self.panel._on_row_delete()
        self.start.assert_not_called()

    def test_delete_without_selection_warns(self):
        self.panel._dtree.selection_set(())
        with mock.patch("ui.db_panel.messagebox.askyesno") as ask:
            self.panel._on_row_delete()
        ask.assert_not_called()
        self.start.assert_not_called()


if __name__ == "__main__":
    unittest.main()
