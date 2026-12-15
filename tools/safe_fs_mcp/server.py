"""Stdlib-only MCP JSON-RPC 2.0 stdio server exposing guardrailed filesystem tools."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, BinaryIO, Callable

from . import ops
from .policy import DEFAULT_POLICY_PATH, PolicyEngine, PolicyViolationError

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "safe-fs-mcp", "version": "1.0.0"}

TOOL_SCHEMAS: dict[str, dict[str, Any]] = {
    "safe_list": {
        "name": "safe_list",
        "description": "List directory entries inside allowlisted roots (read-only, omits denied paths).",
        "inputSchema": {
            "type": "object",
            "properties": {"path": {"type": "string", "default": "."}},
            "additionalProperties": False,
        },
    },
    "safe_read": {
        "name": "safe_read",
        "description": "Read a UTF-8 text file slice safely inside allowlisted roots.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "offset": {"type": "integer", "minimum": 0, "default": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": 1000, "default": 200},
            },
            "required": ["path"],
            "additionalProperties": False,
        },
    },
    "safe_stat": {
        "name": "safe_stat",
        "description": "Inspect file/directory metadata inside allowlisted roots.",
        "inputSchema": {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
            "additionalProperties": False,
        },
    },
    "safe_write_new": {
        "name": "safe_write_new",
        "description": "Create a NEW file exclusively (O_CREAT|O_EXCL). Fails if file already exists; never edits/overwrites.",
        "inputSchema": {
            "type": "object",
            "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
            "required": ["path", "content"],
            "additionalProperties": False,
        },
    },
    "safe_archive": {
        "name": "safe_archive",
        "description": "Move a file or directory into <same_dir>/_old/<YYYYMMDD_HHMMSS>_<name>. Never deletes.",
        "inputSchema": {
            "type": "object",
            "properties": {"path": {"type": "string"}, "reason": {"type": "string", "default": ""}},
            "required": ["path"],
            "additionalProperties": False,
        },
    },
    "safe_policy_status": {
        "name": "safe_policy_status",
        "description": "Inspect active safe-fs-mcp guard mode, enabled tools, and allowlisted roots.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
}


class SafeFsMcpServer:
    """Stateless-per-request JSON-RPC 2.0 MCP server backed by dynamic PolicyEngine."""

    def __init__(self, policy: PolicyEngine) -> None:
        self.policy = policy
        self._dispatch: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
            "safe_list": lambda a: ops.safe_list(str(a.get("path", ".")), policy=self.policy),
            "safe_read": lambda a: ops.safe_read(
                str(a["path"]),
                offset=int(a.get("offset", 0)),
                limit=int(a.get("limit", 200)),
                policy=self.policy,
            ),
            "safe_stat": lambda a: ops.safe_stat(str(a["path"]), policy=self.policy),
            "safe_write_new": lambda a: ops.safe_write_new(
                str(a["path"]), str(a.get("content", "")), policy=self.policy
            ),
            "safe_archive": lambda a: ops.safe_archive(
                str(a["path"]), reason=str(a.get("reason", "")), policy=self.policy
            ),
            "safe_policy_status": lambda _a: ops.safe_policy_status(policy=self.policy),
        }

    def handle_request(self, req: dict[str, Any]) -> dict[str, Any] | None:
        """Process one parsed JSON-RPC 2.0 request and return response dict (or None for notifications)."""
        req_id = req.get("id")
        method = str(req.get("method") or "")
        params = req.get("params") if isinstance(req.get("params"), dict) else {}

        if method in ("notifications/initialized", "initialized"):
            return None

        if req_id is None and method.startswith("notifications/"):
            return None

        if method == "initialize":
            return self._ok(
                req_id,
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": True}},
                    "serverInfo": SERVER_INFO,
                },
            )

        if method == "ping":
            return self._ok(req_id, {})

        if method == "tools/list":
            pol = self.policy.load()
            tools = [TOOL_SCHEMAS[name] for name in pol.enabled_tools if name in TOOL_SCHEMAS]
            return self._ok(req_id, {"tools": tools})

        if method == "tools/call":
            return self._handle_tool_call(req_id, params)

        if req_id is None:
            return None
        return self._err(req_id, -32601, f"Method not found: {method}")

    def _handle_tool_call(self, req_id: Any, params: dict[str, Any]) -> dict[str, Any]:
        name = str(params.get("name") or "").strip()
        args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        if name not in self._dispatch:
            return self._ok(
                req_id,
                {
                    "content": [{"type": "text", "text": json.dumps({"ok": False, "error": f"Unknown tool: {name}"})}],
                    "isError": True,
                },
            )
        try:
            payload = self._dispatch[name](args)
            return self._ok(
                req_id,
                {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}], "isError": False},
            )
        except (PolicyViolationError, FileExistsError, FileNotFoundError, KeyError, ValueError, OSError) as exc:
            return self._ok(
                req_id,
                {
                    "content": [{"type": "text", "text": json.dumps({"ok": False, "error": str(exc)})}],
                    "isError": True,
                },
            )

    @staticmethod
    def _ok(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    @staticmethod
    def _err(req_id: Any, code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}

    def serve_stdio(self, in_stream: BinaryIO, out_stream: BinaryIO) -> None:
        """Serve JSON-RPC 2.0 messages over stdio (supports newline-JSON and Content-Length)."""
        while True:
            line = in_stream.readline()
            if not line:
                break
            stripped = line.strip()
            if not stripped:
                continue

            use_framed = False
            if stripped.lower().startswith(b"content-length:"):
                use_framed = True
                length = int(stripped.split(b":", 1)[1].strip())
                while True:
                    hdr = in_stream.readline()
                    if not hdr or hdr in (b"\r\n", b"\n"):
                        break
                raw_msg = in_stream.read(length)
            else:
                raw_msg = stripped

            try:
                req = json.loads(raw_msg.decode("utf-8"))
                resp = self.handle_request(req) if isinstance(req, dict) else self._err(None, -32600, "Invalid Request")
            except (UnicodeDecodeError, ValueError) as exc:
                resp = self._err(None, -32700, f"Parse error: {exc}")

            if resp is not None:
                encoded = json.dumps(resp, ensure_ascii=False).encode("utf-8")
                if use_framed:
                    frame = f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii") + encoded
                    out_stream.write(frame)
                else:
                    out_stream.write(encoded + b"\n")
                out_stream.flush()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Guardrailed zero-delete safe-fs-mcp stdio server.")
    ap.add_argument("--policy", type=Path, default=DEFAULT_POLICY_PATH)
    ap.add_argument("--override-policy", type=Path, default=None)
    ap.add_argument("--audit-log", type=Path, default=None)
    ap.add_argument("--status", action="store_true", help="Print policy status JSON and exit.")
    args = ap.parse_args(argv)

    engine = PolicyEngine(
        default_policy_path=args.policy,
        override_path=args.override_policy,
        audit_log_path=args.audit_log,
    )
    if args.status:
        print(json.dumps(ops.safe_policy_status(policy=engine), indent=2))
        return 0
    server = SafeFsMcpServer(engine)
    server.serve_stdio(sys.stdin.buffer, sys.stdout.buffer)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
