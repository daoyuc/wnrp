# -*- coding: utf-8 -*-
"""``Gearbox mcp``：把只读 CLI 能力暴露为 MCP 工具（stdio），供 AI 客户端直接调用。

设计
----
- **复用而非复制**：每个工具只是一条 ``cli_app`` 的 argv（如 ``["site", "list"]``），
  执行走同一套 ``build_parser()`` + 处理器，输出与 ``--json`` 完全一致；命令演进时
  这里不会漂移。
- **只读**：注册表里只有查询 / 诊断 / 日志聚合，没有任何创建、删除、启停。
  写操作仍由人显式执行 CLI（带 ``--dry-run`` / ``--yes``），不在 MCP 暴露。
- **stdout 纯净**：MCP 的 stdout 只能有 JSON-RPC 文档；工具执行期间的任何意外
  ``print`` 都会被 ``redirect_stdout`` 吞掉，协议流不受污染。
"""
import contextlib
import io
import json
import sys

from .common import COMMON, Result, _leaf, get_root_parser

#: 工具表：name / description / inputSchema 直接用于 ``tools/list``；
#: ``argv`` 把参数翻译成 CLI 参数（只拼固定命令与用户值，不经 shell）。
TOOLS = [
    {
        "name": "phpvm_env",
        "description": "Local environment snapshot: nginx status/paths, PHP versions with "
                       "ports and running state, Redis/MySQL instances, enabled modules.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "argv": lambda a: ["env"],
    },
    {
        "name": "phpvm_sites",
        "description": "List nginx sites (vhost): domain, docroot, PHP version/port, hosts "
                       "mapping and include status.",
        "inputSchema": {
            "type": "object",
            "properties": {"domain": {"type": "string", "description": "Substring filter"}},
            "additionalProperties": False,
        },
        "argv": lambda a: ["site", "list"] + (["--domain", a["domain"]] if a.get("domain") else []),
    },
    {
        "name": "phpvm_site",
        "description": "Show one site's details and its nginx config content.",
        "inputSchema": {
            "type": "object",
            "properties": {"target": {"type": "string",
                                      "description": "Domain, vhost file name or config path"}},
            "required": ["target"],
            "additionalProperties": False,
        },
        "argv": lambda a: ["site", "show", a["target"]],
    },
    {
        "name": "phpvm_diagnose",
        "description": "Read-only 502 / health diagnosis for one site, or for all sites when "
                       "no target is given.",
        "inputSchema": {
            "type": "object",
            "properties": {"target": {"type": "string",
                                      "description": "Site domain/file/path; omit to check all"}},
            "additionalProperties": False,
        },
        "argv": lambda a: (["diag", "site", a["target"]] if a.get("target") else ["diag", "all"]),
    },
    {
        "name": "phpvm_health",
        "description": "Probe site availability over HTTP(S): status code, latency and "
                       "certificate days left. Read-only GET /, no redirect following.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "domain": {"type": "string", "description": "Substring filter"},
                "scheme": {"type": "string", "enum": ["http", "https"]},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50},
            },
            "additionalProperties": False,
        },
        "argv": lambda a: (
            ["health", "probe"]
            + (["--domain", a["domain"]] if a.get("domain") else [])
            + (["--scheme", a["scheme"]] if a.get("scheme") else [])
            + (["--limit", str(int(a["limit"]))] if a.get("limit") else [])
        ),
    },
    {
        "name": "phpvm_access_logs",
        "description": "List nginx access logs that can be analysed (file names only).",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "argv": lambda a: ["insights", "files"],
    },
    {
        "name": "phpvm_access_report",
        "description": "Aggregate an nginx access log: status codes, top paths, slow and error "
                       "requests. The file must come from phpvm_access_logs.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "file": {"type": "string", "description": "Log file name, e.g. access.log"},
                "lines": {"type": "integer", "minimum": 1, "maximum": 200000},
                "top": {"type": "integer", "minimum": 1, "maximum": 100},
                "errors": {"type": "boolean", "description": "Only 4xx/5xx requests"},
            },
            "additionalProperties": False,
        },
        "argv": lambda a: (
            ["insights", "report"]
            + (["--file", a["file"]] if a.get("file") else [])
            + (["--lines", str(int(a["lines"]))] if a.get("lines") else [])
            + (["--top", str(int(a["top"]))] if a.get("top") else [])
            + (["--errors"] if a.get("errors") else [])
        ),
    },
    {
        "name": "phpvm_config_get",
        "description": "Read one configuration value, e.g. ports.php82 or settings.lang.",
        "inputSchema": {
            "type": "object",
            "properties": {"key": {"type": "string"}},
            "required": ["key"],
            "additionalProperties": False,
        },
        "argv": lambda a: ["config", "get", a["key"]],
    },
]

_BY_NAME = {t["name"]: t for t in TOOLS}

#: ``tools/list`` 只输出协议字段，不把 argv 构建器泄给客户端
PUBLIC_TOOLS = [{k: v for k, v in t.items() if k != "argv"} for t in TOOLS]


def _invoke(argv: list) -> dict:
    """在当前进程内跑一条 CLI 命令，返回与 ``--json`` 相同的字典。

    复用 ``main()`` 已经构建好的根解析器（``set_root_parser``）——这里不能
    ``from . import build_parser``，否则 ``cli_app`` 包与本模块形成循环依赖
    （架构守卫会直接拦截）。
    """
    parser = get_root_parser()
    if parser is None:
        return {"ok": False, "command": "", "data": {"error": "CLI parser is not initialised"}}
    err_sink = io.StringIO()
    try:
        with contextlib.redirect_stderr(err_sink):
            args = parser.parse_args(list(argv))
    except SystemExit as e:
        msg = err_sink.getvalue().strip() or f"invalid arguments (exit {e.code})"
        return {"ok": False, "command": "", "data": {"error": msg}}
    res = Result()
    func = getattr(args, "func", None)
    if func is None:
        return {"ok": False, "command": "", "data": {"error": "unknown command"}}
    sink = io.StringIO()
    try:
        with contextlib.redirect_stdout(sink):
            func(args, res)
    except Exception as e:  # noqa: BLE001 - 转成可读错误，不断开 MCP 连接
        res.ok = False
        res.data["error"] = "%s: %s" % (type(e).__name__, e)
    payload = {"ok": res.ok, "command": getattr(args, "command", ""), "data": res.data}
    if res.notes:
        payload["warnings"] = res.notes
    return json.loads(json.dumps(payload, ensure_ascii=False, default=str))


def _dispatch(name: str, arguments: dict) -> dict:
    return _invoke(_BY_NAME[name]["argv"](arguments))


def cmd_mcp_serve(a, r: Result) -> Result:
    from core.config import Config
    from core.i18n import set_language

    try:
        set_language(Config().get_lang())
    except Exception:  # noqa: BLE001 - 语言探测失败不影响协议
        set_language("zh_CN")
    # MCP 要求 UTF-8；Windows 控制台默认编码会让中文 JSON 解析失败
    for stream in (sys.stdin, sys.stdout):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass

    from core import mcp as mcp_mod
    from core import version as version_mod

    server = mcp_mod.McpServer(
        PUBLIC_TOOLS, _dispatch,
        server_name="phpvm",
        server_version=version_mod.version(),
        instructions="Local PHP / Nginx development environment manager. "
                     "All tools are read-only.",
    )
    server.serve(sys.stdin, sys.stdout)
    # stdout 是协议流，收尾信息只写 stderr；直接退出，避免 main() 再渲染一次结果
    sys.stderr.write("Gearbox mcp: stdio closed\n")
    raise SystemExit(0)


def register(sub) -> None:
    g = sub.add_parser("mcp", help="MCP 服务（stdio；把只读 CLI 能力暴露给 AI 客户端）",
                       parents=[COMMON])
    gs = g.add_subparsers(dest="action", metavar="<action>")
    _leaf(gs, "serve", cmd_mcp_serve, "mcp.serve", "以 stdio 启动 MCP 服务（JSON-RPC 2.0）")
