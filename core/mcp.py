# -*- coding: utf-8 -*-
"""最小 MCP（Model Context Protocol）服务端：JSON-RPC 2.0 + stdio，仅标准库。

边界
----
- 本模块只做协议与工具注册，**不 import `cli_app/*`、不碰 tkinter**；工具实际执行由
  调用方注入 ``dispatch(name, arguments) -> dict``，从而既能给 CLI 用，也能单测。
- 传输层按 MCP stdio 约定使用「一行一个 JSON-RPC 文档」；stdout 只允许出现协议消息，
  任何日志都必须走 stderr（否则客户端解析失败）。
- 工具默认**只读**：注册表在 `cli_app/cmd_ai.py`，本模块不提供任何写操作语义。

协议版本：实现 2024-11-05 / 2025-03-26 / 2025-06-18 的 ``initialize`` 协商，
其余方法按 MCP 基础集合（``ping`` / ``tools/list`` / ``tools/call``）响应。
"""
import json

#: 支持的协议版本（首个为回落值）
PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL = "2024-11-05"

_JSONRPC = "2.0"


def _error(msg_id, code: int, message: str) -> dict:
    return {"jsonrpc": _JSONRPC, "id": msg_id, "error": {"code": code, "message": message}}


def _result(msg_id, result: dict) -> dict:
    return {"jsonrpc": _JSONRPC, "id": msg_id, "result": result}


class McpServer:
    """把工具表与执行函数包装成 JSON-RPC 处理器。

    ``tools`` 每项：``{"name", "description", "inputSchema"}``（可直接给 ``tools/list``）。
    ``dispatch(name, arguments)`` 返回 CLI 同款的 ``{"ok", "command", "data", ...}`` 字典。
    """

    def __init__(self, tools, dispatch, server_name: str = "phpvm",
                 server_version: str = "0.0.0", instructions: str = ""):
        self.tools = list(tools)
        self.dispatch = dispatch
        self.server_name = server_name
        self.server_version = server_version
        self.instructions = instructions
        self._by_name = {t["name"]: t for t in self.tools}

    # ------------------------------------------------------------------ #
    # 协议
    # ------------------------------------------------------------------ #
    def handle(self, msg):
        """处理一条 JSON-RPC 消息；通知（无 id）返回 None（不回包）。"""
        if not isinstance(msg, dict):
            return _error(None, -32600, "Invalid Request")
        if "id" not in msg:
            return None  # notifications/initialized 等通知：按规范不回包
        msg_id = msg.get("id")
        method = msg.get("method")
        params = msg.get("params") or {}
        if not isinstance(params, dict):
            return _error(msg_id, -32602, "Invalid params")

        if method == "initialize":
            return _result(msg_id, self._initialize(params))
        if method == "ping":
            return _result(msg_id, {})
        if method == "tools/list":
            return _result(msg_id, {"tools": self.tools})
        if method == "tools/call":
            return self._call(msg_id, params)
        return _error(msg_id, -32601, "Method not found: %s" % (method,))

    def _initialize(self, params: dict) -> dict:
        requested = params.get("protocolVersion")
        version = requested if requested in PROTOCOL_VERSIONS else DEFAULT_PROTOCOL
        result = {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": self.server_name, "version": self.server_version},
        }
        if self.instructions:
            result["instructions"] = self.instructions
        return result

    def _call(self, msg_id, params: dict):
        name = params.get("name")
        args = params.get("arguments") or {}
        if not isinstance(name, str) or name not in self._by_name:
            return _error(msg_id, -32602, "Unknown tool: %s" % (name,))
        if not isinstance(args, dict):
            return _error(msg_id, -32602, "arguments must be an object")
        spec = self._by_name[name]
        missing = [k for k in spec.get("inputSchema", {}).get("required", []) if k not in args]
        if missing:
            return _result(msg_id, _tool_text(
                {"ok": False, "data": {"error": "缺少必填参数：" + ", ".join(missing)}},
                is_error=True,
            ))
        try:
            payload = self.dispatch(name, args)
        except Exception as e:  # noqa: BLE001 - 工具异常转成可读错误，不断连接
            payload = {"ok": False, "data": {"error": "%s: %s" % (type(e).__name__, e)}}
        return _result(msg_id, _tool_text(payload, is_error=not payload.get("ok", False)))

    # ------------------------------------------------------------------ #
    # 传输
    # ------------------------------------------------------------------ #
    def serve(self, stdin, stdout) -> int:
        """逐行读 JSON-RPC 并写回；返回 0。"""
        for raw in stdin:
            line = (raw or "").strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError as e:
                self._write(stdout, _error(None, -32700, "Parse error: %s" % e))
                continue
            resp = self.handle(msg)
            if resp is not None:
                self._write(stdout, resp)
        return 0

    @staticmethod
    def _write(stdout, payload: dict) -> None:
        stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
        stdout.flush()


def _tool_text(payload: dict, is_error: bool) -> dict:
    """把 CLI 结果包成 MCP 的 content 数组（工具输出一律是文本里的 JSON）。"""
    text = json.dumps(payload, ensure_ascii=False, default=str)
    return {"content": [{"type": "text", "text": text}], "isError": bool(is_error)}
