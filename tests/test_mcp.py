# -*- coding: utf-8 -*-
"""MCP 服务端（stdio JSON-RPC）：协议协商、工具注册与只读边界。"""
import io
import json
import unittest

from cli_app import build_parser, cmd_ai
from cli_app.common import set_root_parser
from core import mcp


def _echo_tools():
    return [{
        "name": "echo",
        "description": "echo arguments",
        "inputSchema": {
            "type": "object",
            "properties": {"v": {"type": "string"}},
            "required": ["v"],
        },
    }]


class ProtocolTest(unittest.TestCase):
    def setUp(self):
        self.calls = []

        def dispatch(name, args):
            self.calls.append((name, args))
            return {"ok": True, "command": "echo", "data": {"args": args}}

        self.server = mcp.McpServer(_echo_tools(), dispatch,
                                    server_name="phpvm", server_version="9.9.9")

    def _call(self, method, params=None, msg_id=1):
        msg = {"jsonrpc": "2.0", "id": msg_id, "method": method}
        if params is not None:
            msg["params"] = params
        return self.server.handle(msg)

    def test_initialize_negotiates_requested_version(self):
        resp = self._call("initialize", {"protocolVersion": "2025-06-18"})
        self.assertEqual(resp["jsonrpc"], "2.0")
        self.assertEqual(resp["id"], 1)
        self.assertEqual(resp["result"]["protocolVersion"], "2025-06-18")
        self.assertIn("tools", resp["result"]["capabilities"])
        self.assertEqual(resp["result"]["serverInfo"]["version"], "9.9.9")

    def test_initialize_falls_back_for_unknown_version(self):
        resp = self._call("initialize", {"protocolVersion": "1999-01-01"})
        self.assertEqual(resp["result"]["protocolVersion"], mcp.DEFAULT_PROTOCOL)

    def test_notification_gets_no_response(self):
        self.assertIsNone(self.server.handle(
            {"jsonrpc": "2.0", "method": "notifications/initialized"}))

    def test_unknown_method_is_method_not_found(self):
        resp = self._call("nope")
        self.assertEqual(resp["error"]["code"], -32601)

    def test_ping(self):
        self.assertEqual(self._call("ping")["result"], {})

    def test_invalid_request_shape(self):
        resp = self.server.handle([])
        self.assertEqual(resp["error"]["code"], -32600)

    def test_tools_list_returns_schema_without_internals(self):
        resp = self._call("tools/list")
        tool = resp["result"]["tools"][0]
        self.assertEqual(tool["name"], "echo")
        self.assertNotIn("argv", tool)
        self.assertEqual(tool["inputSchema"]["required"], ["v"])

    def test_tools_call_returns_json_text(self):
        resp = self._call("tools/call", {"name": "echo", "arguments": {"v": "hi"}})
        result = resp["result"]
        self.assertFalse(result["isError"])
        self.assertEqual(result["content"][0]["type"], "text")
        payload = json.loads(result["content"][0]["text"])
        self.assertEqual(payload["data"]["args"], {"v": "hi"})
        self.assertEqual(self.calls, [("echo", {"v": "hi"})])

    def test_tools_call_missing_required_argument_is_tool_error(self):
        resp = self._call("tools/call", {"name": "echo", "arguments": {}})
        self.assertTrue(resp["result"]["isError"])
        self.assertIn("v", json.loads(resp["result"]["content"][0]["text"])["data"]["error"])

    def test_tools_call_unknown_tool_is_invalid_params(self):
        resp = self._call("tools/call", {"name": "nope", "arguments": {}})
        self.assertEqual(resp["error"]["code"], -32602)

    def test_dispatch_exception_becomes_tool_error(self):
        def boom(name, args):
            raise RuntimeError("boom")

        server = mcp.McpServer(_echo_tools(), boom)
        resp = server.handle({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                              "params": {"name": "echo", "arguments": {"v": "x"}}})
        self.assertTrue(resp["result"]["isError"])
        self.assertIn("boom", resp["result"]["content"][0]["text"])

    def test_serve_skips_blank_lines_and_reports_parse_errors(self):
        stdin = io.StringIO('\nnot json\n{"jsonrpc":"2.0","id":9,"method":"ping"}\n')
        stdout = io.StringIO()
        self.server.serve(stdin, stdout)
        docs = [json.loads(line) for line in stdout.getvalue().splitlines()]
        self.assertEqual(len(docs), 2)
        self.assertEqual(docs[0]["error"]["code"], -32700)
        self.assertEqual(docs[1]["id"], 9)


class ToolRegistryTest(unittest.TestCase):
    """注册表必须只读、命名唯一、argv 不含写动词。"""

    @classmethod
    def setUpClass(cls):
        # 工具执行复用 main() 构建的根解析器；测试直接调 _dispatch，需自行注入一次。
        set_root_parser(build_parser())

    WRITE_TOKENS = {
        "create", "remove", "set", "clear", "apply", "restore", "add", "update",
        "start", "stop", "restart", "enable", "disable", "reload", "export",
    }

    @staticmethod
    def _sample_arguments(schema: dict) -> dict:
        out = {}
        for key, spec in (schema.get("properties") or {}).items():
            kind = spec.get("type")
            if spec.get("enum"):
                out[key] = spec["enum"][0]
            elif kind == "integer":
                out[key] = 1
            elif kind == "boolean":
                out[key] = True
            else:
                out[key] = "x"
        return out

    def test_tool_names_are_unique_and_phpvm_prefixed(self):
        names = [t["name"] for t in cmd_ai.TOOLS]
        self.assertEqual(len(names), len(set(names)))
        for name in names:
            self.assertTrue(name.startswith("phpvm_"), name)

    def test_every_tool_expands_to_read_only_argv(self):
        for tool in cmd_ai.TOOLS:
            argv = tool["argv"](self._sample_arguments(tool["inputSchema"]))
            self.assertIsInstance(argv, list, tool["name"])
            self.assertTrue(argv, tool["name"])
            for token in argv:
                self.assertNotIn(str(token).lstrip("-").split("=")[0],
                                 self.WRITE_TOKENS, tool["name"])

    def test_public_tools_hide_argv_builders(self):
        for tool in cmd_ai.PUBLIC_TOOLS:
            self.assertNotIn("argv", tool)
            self.assertEqual(tool["inputSchema"]["type"], "object")

    def test_config_get_round_trip(self):
        """真实跑一条只读命令：输出结构与 --json 一致。"""
        payload = cmd_ai._dispatch("phpvm_config_get", {"key": "settings.theme"})
        self.assertTrue(payload["ok"], payload)
        self.assertEqual(payload["command"], "config.get")
        self.assertEqual(payload["data"]["key"], "settings.theme")


if __name__ == "__main__":
    unittest.main()
