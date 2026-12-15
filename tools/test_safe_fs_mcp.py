#!/usr/bin/env python3
"""Offline unit and MCP stdio integration tests for tools/safe_fs_mcp/."""

from __future__ import annotations

import ast
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TOOLS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.safe_fs_mcp import (  # noqa: E402
    PolicyEngine,
    PolicyViolationError,
    SafeFsMcpServer,
    safe_archive,
    safe_list,
    safe_policy_status,
    safe_read,
    safe_stat,
    safe_write_new,
)


def _write_policy(path: Path, data: dict) -> Path:
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return path


class SafeFsOpsAndPolicyTests(unittest.TestCase):
    def _make_engine(self, tmp: str, *, mode: str = "safe_write", with_git: bool = False):
        root = Path(tmp) / "workspace"
        root.mkdir(parents=True)
        if with_git:
            (root / ".git").mkdir()
        pol_file = _write_policy(
            Path(tmp) / "guard_policy.json",
            {
                "version": 1,
                "mode": mode,
                "allowed_roots": [str(root)],
                "code_repo_roots": [str(root)] if with_git else [],
                "max_read_bytes": 65536,
                "max_write_bytes": 65536,
            },
        )
        override = Path(tmp) / "override_policy.json"
        audit = Path(tmp) / "audit.jsonl"
        eng = PolicyEngine(default_policy_path=pol_file, override_path=override, audit_log_path=audit)
        return root, eng, audit

    def test_zero_delete_api_or_unlink_in_safe_fs_mcp_source(self) -> None:
        pkg_dir = REPO_ROOT / "tools" / "safe_fs_mcp"
        for py_file in pkg_dir.glob("*.py"):
            src = py_file.read_text(encoding="utf-8")
            tree = ast.parse(src)
            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef):
                    self.assertFalse(
                        any(w in node.name.lower() for w in ("delete", "unlink", "rmtree", "remove")),
                        f"Forbidden delete-like function {node.name} in {py_file.name}",
                    )
                if isinstance(node, ast.Attribute) and node.attr in ("unlink", "rmtree", "remove"):
                    self.fail(f"Forbidden .{node.attr} call in {py_file.name}")

    def test_write_new_blocks_overwrite_and_archive_moves_to_old_with_collisions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, eng, audit = self._make_engine(tmp, mode="safe_write")
            note = root / "notes" / "todo.txt"
            res = safe_write_new(str(note), "line 1\nline 2\n", policy=eng)
            self.assertTrue(res["ok"])
            self.assertEqual(safe_read(str(note), policy=eng)["content"], "line 1\nline 2")

            with self.assertRaises(FileExistsError):
                safe_write_new(str(note), "overwrite attempt", policy=eng)
            self.assertEqual(note.read_text(encoding="utf-8"), "line 1\nline 2\n")

            arch1 = safe_archive(str(note), reason="cleanup", policy=eng)
            self.assertFalse(note.exists())
            self.assertTrue(Path(arch1["archived_path"]).is_file())
            self.assertEqual(Path(arch1["archived_path"]).parent.name, "_old")

            # Recreate same name and archive again -> collision suffix handled cleanly
            safe_write_new(str(note), "second version", policy=eng)
            arch2 = safe_archive(str(note), reason="cleanup2", policy=eng)
            self.assertNotEqual(arch1["archived_path"], arch2["archived_path"])
            self.assertTrue(Path(arch2["archived_path"]).is_file())

            # Recursive archive of _old blocked
            with self.assertRaises(PolicyViolationError):
                safe_archive(arch2["archived_path"], policy=eng)

            # Audit log recorded entries
            lines = [json.loads(ln) for ln in audit.read_text(encoding="utf-8").splitlines() if ln.strip()]
            self.assertGreaterEqual(len(lines), 5)

    def test_immutable_denylist_and_symlink_escape_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, eng, _ = self._make_engine(tmp, mode="safe_write")
            for bad_rel in (
                ".madhu_keystores/dev.p12",
                "notify.env",
                "certs/dev.p12",
                "certs/server.key",
                "certs/ca.pem",
                ".ssh/id_ed25519",
                "Windows/System32/drivers/etc/hosts",
                "AppData/Local/secret.txt",
            ):
                bad_path = root / bad_rel
                bad_path.parent.mkdir(parents=True, exist_ok=True)
                bad_path.write_text("SECRET", encoding="utf-8")
                with self.assertRaises(PolicyViolationError, msg=f"Expected denial for {bad_rel}"):
                    safe_read(str(bad_path), policy=eng)
                with self.assertRaises(PolicyViolationError, msg=f"Expected write denial for {bad_rel}"):
                    safe_write_new(str(root / bad_rel.replace("secret", "new")), "x", policy=eng)

            # Symlink / realpath escape outside allowed root must fail even if symlink privilege is absent
            outside = Path(tmp) / "outside_secret.txt"
            outside.write_text("OUTSIDE", encoding="utf-8")
            esc_target = root / "link.txt"
            with mock.patch(
                "tools.safe_fs_mcp.policy.os.path.realpath",
                side_effect=lambda p, strict=False: str(outside) if str(p).endswith("link.txt") else os.path.abspath(str(p)),
            ):
                with self.assertRaises(PolicyViolationError):
                    safe_read(str(esc_target), policy=eng)

            # Denylist cannot be overridden even if added to allowed_roots
            win_sys = root / "Windows" / "System32"
            win_sys.mkdir(parents=True, exist_ok=True)
            (win_sys / "hosts").write_text("127.0.0.1 localhost\n", encoding="utf-8")
            _write_policy(eng.override_path, {"mode": "safe_write", "allowed_roots": [str(root), str(win_sys)]})
            with self.assertRaises(PolicyViolationError):
                safe_read(str(win_sys / "hosts"), policy=eng)

    def test_modes_ro_safe_write_code_repo_and_dynamic_reload(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            desktop = root / "desktop_personal"
            repo = root / "my_git_repo"
            desktop.mkdir()
            (repo / ".git").mkdir(parents=True)
            pol_file = _write_policy(
                root / "guard_policy.json",
                {
                    "mode": "ro",
                    "allowed_roots": [str(desktop), str(repo)],
                    "code_repo_roots": [str(repo)],
                },
            )
            override = root / "override.json"
            eng = PolicyEngine(default_policy_path=pol_file, override_path=override, audit_log_path=root / "audit.jsonl")

            # ro mode blocks writes/archives
            self.assertEqual(safe_policy_status(policy=eng)["enabled_tools"], ["safe_list", "safe_read", "safe_stat", "safe_policy_status"])
            with self.assertRaises(PolicyViolationError):
                safe_write_new(str(desktop / "a.txt"), "hi", policy=eng)

            # Switch dynamically to safe_write
            eng.set_mode("safe_write")
            self.assertTrue(safe_write_new(str(desktop / "a.txt"), "hi", policy=eng)["ok"])
            self.assertTrue(safe_list(str(desktop), policy=eng)["ok"])
            self.assertTrue(safe_stat(str(desktop / "a.txt"), policy=eng)["type"] == "file")

            # Switch dynamically to code_repo -> blocks Desktop/Personal, allows Git repo
            eng.set_mode("code_repo")
            with self.assertRaises(PolicyViolationError):
                safe_write_new(str(desktop / "b.txt"), "blocked", policy=eng)
            self.assertTrue(safe_write_new(str(repo / "README.md"), "# ok\n", policy=eng)["ok"])


class SafeFsMcpServerTests(unittest.TestCase):
    def test_json_rpc_stdio_round_trip_and_dynamic_guard_reload(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            root.mkdir()
            pol = _write_policy(Path(tmp) / "pol.json", {"mode": "ro", "allowed_roots": [str(root)], "code_repo_roots": []})
            override = Path(tmp) / "override.json"
            audit = Path(tmp) / "audit.jsonl"
            eng = PolicyEngine(default_policy_path=pol, override_path=override, audit_log_path=audit)
            srv = SafeFsMcpServer(eng)

            reqs = [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "ping"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "safe_write_new", "arguments": {"path": str(root / "a.txt"), "content": "x"}}},
            ]
            in_buf = io.BytesIO("".join(json.dumps(r) + "\n" for r in reqs).encode("utf-8"))
            out_buf = io.BytesIO()
            srv.serve_stdio(in_buf, out_buf)
            responses = [json.loads(ln) for ln in out_buf.getvalue().decode("utf-8").splitlines() if ln.strip()]
            self.assertEqual(len(responses), 4)  # notification emits no response
            ro_tools = [t["name"] for t in responses[2]["result"]["tools"]]
            self.assertEqual(ro_tools, ["safe_list", "safe_read", "safe_stat", "safe_policy_status"])
            self.assertTrue(responses[3]["result"]["isError"])

            # Update persistent override externally (as /guard does) and verify live reload
            eng.set_mode("safe_write")
            reqs2 = [
                {"jsonrpc": "2.0", "id": 5, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "safe_write_new", "arguments": {"path": str(root / "a.txt"), "content": "hello"}}},
            ]
            in_buf2 = io.BytesIO("".join(json.dumps(r) + "\n" for r in reqs2).encode("utf-8"))
            out_buf2 = io.BytesIO()
            srv.serve_stdio(in_buf2, out_buf2)
            resp2 = [json.loads(ln) for ln in out_buf2.getvalue().decode("utf-8").splitlines() if ln.strip()]
            sw_tools = [t["name"] for t in resp2[0]["result"]["tools"]]
            self.assertIn("safe_write_new", sw_tools)
            self.assertIn("safe_archive", sw_tools)
            self.assertFalse(any("delete" in t or "unlink" in t for t in sw_tools))
            self.assertFalse(resp2[1]["result"]["isError"])

            # Real subprocess stdio round-trip
            proc = subprocess.run(
                [sys.executable, "-m", "tools.safe_fs_mcp.server", "--policy", str(pol), "--override-policy", str(override), "--audit-log", str(audit)],
                cwd=str(REPO_ROOT),
                input=json.dumps({"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "safe_read", "arguments": {"path": str(root / "a.txt")}}}) + "\n",
                capture_output=True,
                text=True,
                timeout=15,
                check=True,
            )
            sub_resp = json.loads(proc.stdout.strip())
            self.assertFalse(sub_resp["result"]["isError"])
            self.assertIn("hello", sub_resp["result"]["content"][0]["text"])

            # Content-Length framed stdio round-trip
            framed_req = json.dumps({"jsonrpc": "2.0", "id": 10, "method": "ping"}).encode("utf-8")
            in_framed = io.BytesIO(f"Content-Length: {len(framed_req)}\r\n\r\n".encode("ascii") + framed_req)
            out_framed = io.BytesIO()
            srv.serve_stdio(in_framed, out_framed)
            self.assertIn(b"Content-Length:", out_framed.getvalue())
            self.assertIn(b'"id": 10', out_framed.getvalue())


if __name__ == "__main__":
    unittest.main()
