#!/usr/bin/env python3
"""Offline unit and integration tests for tools/tg_agy_relay/ and ag_drive_bridge wiring."""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

try:
    import ag_drive_bridge as bridge  # noqa: E402
except ImportError:
    bridge = None  # type: ignore[assignment]
from tg_agy_relay import (  # noqa: E402
    DryRunExecutor,
    LocalScriptExecutor,
    OutboxAgyExecutor,
    RelayManager,
    STATE_BUFFERING,
    STATE_IDLE,
    STATE_STAGED,
    STATE_SUBMITTED,
    format_ist_timestamp,
    format_relay_card,
    load_rules,
    markdown_to_telegram_html,
    sanitize_filename,
    save_workspace_rules,
)


class FormatterAndRulesTests(unittest.TestCase):
    def test_persistent_rules_override_and_filename_sanitizer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            save_workspace_rules(repo, {"max_chars": 1200, "max_file_mb": 5})
            rules = load_rules(repo, host_override_path=None)
            self.assertEqual(rules.max_chars, 1200)
            self.assertEqual(rules.max_file_mb, 5)
            self.assertEqual(sanitize_filename("../../.secret\x00/my file?.txt", rules), "my_file.txt")
            self.assertEqual(sanitize_filename("../../.hidden.txt", rules), "hidden.txt")
            self.assertEqual(sanitize_filename("CON.txt", rules), "file_CON.txt")

    def test_markdown_table_timestamp_stripping_html_safety_and_cap(self) -> None:
        raw = (
            "Timestamp: 2026-12-15 22:50:12 IST\n"
            "2026-12-15T17:20:00Z ##[group]Run Build\n"
            "2026-12-15T17:20:01Z Downloading https://example.com/a.jar\n"
            "2026-12-15T17:20:02Z > Task :app:compile UP-TO-DATE\n"
            "## Summary\n"
            "**Status:** PASS & <script>alert(1)</script> a < b\n"
            "| Field | Value |\n"
            "| --- | --- |\n"
            "| Branch | main |\n"
            "| Tests | 12/12 |\n"
            "```kotlin\n"
            "2026-12-15T17:20:05Z val x = listOf<String>()\n"
            "```\n"
            "Generated: 2026-12-15 22:55:00 IST\n"
        )
        rules = load_rules(host_override_path=None)
        rendered = markdown_to_telegram_html(raw, rules=rules)
        self.assertLessEqual(len(rendered), rules.max_chars)
        self.assertNotIn("2026-12-15 22:50:12", rendered)
        self.assertNotIn("2026-12-15T17:20", rendered)
        self.assertNotIn("##[group]", rendered)
        self.assertNotIn("UP-TO-DATE", rendered)
        self.assertNotIn("<script>", rendered)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", rendered)
        self.assertIn("<b>Summary</b>", rendered)
        self.assertIn("• <b>Branch:</b> main", rendered)
        self.assertIn("<pre>val x = listOf&lt;String&gt;()</pre>", rendered)

    def test_expandable_blockquote_and_balanced_truncation(self) -> None:
        rules = load_rules(host_override_path=None)
        long_details = "\n".join(f"Line {i}: error <Tag> & trace" for i in range(60))
        card = format_relay_card(
            "❌",
            "Build Failed",
            fields=[("Task", "t1")],
            summary="Failure summary",
            details=long_details,
            rules=rules,
        )
        self.assertLessEqual(len(card), rules.max_chars)
        self.assertIn("<blockquote expandable>", card)
        self.assertEqual(card.count("<blockquote"), card.count("</blockquote>"))


class RelayFlowAndGuardrailTests(unittest.TestCase):
    def _make_repo(self, tmp: str) -> Path:
        repo = Path(tmp) / "transcribe"
        (repo / ".git").mkdir(parents=True)
        return repo

    def test_state_machine_reply_quote_attachments_and_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._make_repo(tmp)
            file_bytes = b"hello attachment payload"
            expected_sha = hashlib.sha256(file_bytes).hexdigest()

            def fake_dl(file_id: str, max_bytes: int):
                self.assertEqual(file_id, "doc-1")
                return "folder/spec.txt", [file_bytes[:10], file_bytes[10:]]

            mgr = RelayManager(
                default_repo=repo,
                allowed_chat_id="1001",
                executor=DryRunExecutor(),
                host_rules_override=None,
                file_downloader=fake_dl,
                ram_checker=lambda: 6.2,
                default_effort="medium",
                default_mode="direct",
            )
            # Unauthorized chat rejected
            unauth = mgr.handle_message({"chat": {"id": "9999"}, "message_id": 1, "text": "/agyready"})
            self.assertFalse(unauth.ok)
            self.assertEqual(unauth.action, "unauthorized_chat")

            # Empty buffer rejected
            r0 = mgr.handle_message({"chat": {"id": "1001"}, "message_id": 2, "text": "/agyready madhumangal xhigh"})
            self.assertTrue(r0.ok)
            self.assertEqual(mgr.store.get_session("1001")["state"], STATE_BUFFERING)
            empty_set = mgr.handle_message({"chat": {"id": "1001"}, "message_id": 3, "text": "/agyset"})
            self.assertFalse(empty_set.ok)

            # Buffered message with reply_to_message + attachment does NOT trigger execution early
            unix_reply = 1797355200
            r1 = mgr.handle_message({
                "chat": {"id": "1001"},
                "message_id": 4,
                "date": unix_reply + 60,
                "caption": "Check this spec",
                "document": {"file_id": "doc-1", "file_name": "../../evil.txt", "file_size": len(file_bytes)},
                "reply_to_message": {
                    "message_id": 2,
                    "date": unix_reply,
                    "from": {"first_name": "MadhuBot", "username": "madhu_bot", "is_bot": True},
                    "text": "Previous build output failed at line 42",
                },
            })
            self.assertTrue(r1.ok)
            self.assertEqual(r1.action, "buffered")
            self.assertEqual(mgr.store.get_session("1001")["state"], STATE_BUFFERING)

            # /agygo automatically stages first (/agyset) then executes DryRunExecutor
            r_go = mgr.handle_message({"chat": {"id": "1001"}, "message_id": 5, "text": "/agygo"})
            self.assertTrue(r_go.ok)
            self.assertEqual(r_go.action, "submitted")
            self.assertEqual(r_go.reply_to_message_id, 5)
            self.assertIn("DRY_RUN", r_go.html_text)
            self.assertEqual(mgr.store.get_session("1001")["state"], STATE_SUBMITTED)

            # Double submit blocked cleanly
            r_dup = mgr.handle_message({"chat": {"id": "1001"}, "message_id": 6, "text": "/agygo"})
            self.assertFalse(r_dup.ok)

            stage_dir = Path(mgr.store.get_session("1001")["staged_dir"])
            manifest = json.loads((stage_dir / "manifest.json").read_text(encoding="utf-8"))
            prompt_md = (stage_dir / "prompt.md").read_text(encoding="utf-8")
            self.assertEqual(manifest["effort"], "xhigh")
            self.assertEqual(manifest["guard_mode"], "safe_write")
            self.assertEqual(manifest["sha256_manifest"]["evil.txt"], expected_sha)
            self.assertIn(format_ist_timestamp(unix_reply), prompt_md)
            self.assertIn("Previous build output failed at line 42", prompt_md)

    def test_manual_agyset_cancel_archive_size_caps_and_ram_warn(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._make_repo(tmp)
            mgr = RelayManager(
                default_repo=repo,
                allowed_chat_id="42",
                executor=OutboxAgyExecutor(repo / "outbox"),
                host_rules_override=None,
                file_downloader=lambda fid, mb: ("big.bin", [b"x" * (21 * 1024 * 1024)]),
                ram_checker=lambda: 2.1,
            )
            mgr.handle_message({"chat": {"id": "42"}, "message_id": 10, "text": "/agyready"})
            big = mgr.handle_message({
                "chat": {"id": "42"},
                "message_id": 11,
                "document": {"file_id": "big-1", "file_name": "big.bin", "file_size": 21 * 1024 * 1024},
            })
            self.assertFalse(big.ok)
            self.assertIn("20 MB", big.html_text)

            # Sandbox rejection for project outside root
            bad_proj = mgr.handle_message({"chat": {"id": "42"}, "message_id": 12, "text": "/agycancel"})
            self.assertTrue(bad_proj.ok)
            bad_p2 = mgr.handle_message({"chat": {"id": "42"}, "message_id": 13, "text": "/agyready ../Desktop"})
            self.assertFalse(bad_p2.ok)

            mgr.handle_message({"chat": {"id": "42"}, "message_id": 14, "text": "/agyready"})
            mgr.handle_message({"chat": {"id": "42"}, "message_id": 15, "text": "Fix crash on startup"})
            r_set = mgr.handle_message({"chat": {"id": "42"}, "message_id": 16, "text": "/agyset"})
            self.assertTrue(r_set.ok)
            self.assertEqual(mgr.store.get_session("42")["state"], STATE_STAGED)
            stage_dir = Path(mgr.store.get_session("42")["staged_dir"])

            # /agycancel archives staged dir without deleting
            r_cancel = mgr.handle_message({"chat": {"id": "42"}, "message_id": 17, "text": "/agycancel"})
            self.assertTrue(r_cancel.ok)
            self.assertEqual(mgr.store.get_session("42")["state"], STATE_IDLE)
            self.assertFalse(stage_dir.exists())
            self.assertTrue((stage_dir.parent / "_cancelled" / stage_dir.name / "manifest.json").is_file())

            # /guard switches and low RAM warning appears in /agystatus and /agygo
            g_res = mgr.handle_message({"chat": {"id": "42"}, "message_id": 18, "text": "/guard code_repo"})
            self.assertTrue(g_res.ok)
            self.assertEqual(g_res.data["mode"], "code_repo")
            st_res = mgr.handle_message({"chat": {"id": "42"}, "message_id": 19, "text": "/agystatus"})
            self.assertIn("LOW RAM WARNING", st_res.html_text)

    def test_local_script_executor_and_outbox_executor(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._make_repo(tmp)
            outbox = repo / "outbox"
            ex_script = LocalScriptExecutor(
                [sys.executable, "-c", "import os; print('STAGE=' + os.environ['MADHU_TG_STAGE_DIR'])"]
            )
            mgr = RelayManager(
                default_repo=repo,
                allowed_chat_id="77",
                executor=ex_script,
                host_rules_override=None,
                ram_checker=lambda: 7.0,
                default_mode="direct",
            )
            mgr.handle_message({"chat": {"id": "77"}, "message_id": 1, "text": "/agyready"})
            mgr.handle_message({"chat": {"id": "77"}, "message_id": 2, "text": "Run offline script"})
            res_script = mgr.handle_message({"chat": {"id": "77"}, "message_id": 3, "text": "/agygo"})
            self.assertTrue(res_script.ok)
            self.assertIn("PASS", res_script.html_text)

            mgr.executor = OutboxAgyExecutor(outbox)
            mgr.handle_message({"chat": {"id": "77"}, "message_id": 4, "text": "/agyready madhumangal high"})
            mgr.handle_message({"chat": {"id": "77"}, "message_id": 5, "text": "Do task"})
            res_out = mgr.handle_message({"chat": {"id": "77"}, "message_id": 6, "text": "/agygo"})
            self.assertTrue(res_out.ok)
            queued = list(outbox.glob("*.json"))
            self.assertEqual(len(queued), 1)
            payload = json.loads(queued[0].read_text(encoding="utf-8"))
            self.assertEqual(payload["telegram_relay"]["reply_to_message_id"], 6)
            self.assertEqual(payload["guard_mode"], "safe_write")

    def test_bundle_cap_streaming_overflow_and_media_kinds(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._make_repo(tmp)
            save_workspace_rules(repo, {"max_file_mb": 2, "max_bundle_mb": 3})
            big_chunk = b"a" * (2 * 1024 * 1024 + 10)
            payloads = {
                "a1": ("clip.ogg", [b"a" * (2 * 1024 * 1024)]),
                "a2": ("dup.txt", [b"b" * (1 * 1024 * 1024 + 100)]),
                "a3": ("stream.bin", [big_chunk[:1024], big_chunk[1024:]]),
            }
            mgr = RelayManager(
                default_repo=repo,
                allowed_chat_id="88",
                executor=DryRunExecutor(),
                host_rules_override=None,
                file_downloader=lambda fid, _mb: payloads[fid],
                ram_checker=lambda: 8.0,
            )
            mgr.handle_message({"chat": {"id": "88"}, "message_id": 1, "text": "/agyready"})
            r_voice = mgr.handle_message({
                "chat": {"id": "88"},
                "message_id": 2,
                "voice": {"file_id": "a1"},
                "reply_to_message": {
                    "message_id": 1,
                    "date": 1797355200,
                    "from": {"first_name": "Owner", "is_bot": False},
                    "caption": "Voice caption fallback",
                },
                "quote": {"text": "caption fallback"},
            })
            self.assertTrue(r_voice.ok)
            r_bundle = mgr.handle_message({
                "chat": {"id": "88"},
                "message_id": 3,
                "audio": {"file_id": "a2", "file_name": "dup.txt"},
            })
            self.assertFalse(r_bundle.ok)
            self.assertIn("bundle exceeded 3 mb", r_bundle.html_text.lower())
            r_stream = mgr.handle_message({
                "chat": {"id": "88"},
                "message_id": 4,
                "video": {"file_id": "a3", "file_name": "clip.mp4"},
            })
            self.assertFalse(r_stream.ok)
            self.assertIn("exceeded 2 mb", r_stream.html_text.lower())


@unittest.skipIf(bridge is None, "ag_drive_bridge.py is local-only")
class BridgeWiringTests(unittest.TestCase):
    def test_bridge_commands_listener_dispatch_and_outcome_notify(self) -> None:
        reg_cmds = {c["command"] for c in bridge.COMMAND_REGISTRY}
        for cmd in ("agyready", "agyset", "agygo", "agycancel", "agystatus", "guard"):
            self.assertIn(cmd, reg_cmds)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "transcribe"
            (repo / ".git").mkdir(parents=True)
            (repo / ".shared").mkdir(parents=True, exist_ok=True)
            (repo / ".shared" / "notify.env").write_text("AG_TG_BOT_TOKEN=tok\nAG_TG_CHAT_ID=555\n", encoding="utf-8")
            bdir = root / "bridge"
            (bdir / "outbox").mkdir(parents=True)
            state = bridge.BridgeState(
                repo=repo,
                bridge_dir=bdir,
                notify_mode="summary",
                heartbeat_min=0,
                effort_mode="strict",
                max_workers=1,
            )
            env = {"AG_TG_BOT_TOKEN": "tok", "AG_TG_CHAT_ID": "555"}
            sent: list[dict] = []

            def fake_tg_api(st, env_arg, token, method, payload=None, timeout=15):
                if method == "sendMessage" and payload:
                    sent.append(payload)
                return {"ok": True, "result": {"message_id": len(sent)}}

            with (
                mock.patch.object(bridge, "tg_api_call", side_effect=fake_tg_api),
                mock.patch.object(bridge, "tg_download_file", return_value=("photos/pic.jpg", [b"jpegbytes"])),
            ):
                self.assertTrue(bridge.process_telegram_update(state, env, {"message": {"chat": {"id": "555"}, "message_id": 9, "text": "/agy mode direct"}}, "555", token="tok"))
                self.assertTrue(bridge.process_telegram_update(state, env, {"message": {"chat": {"id": "555"}, "message_id": 10, "text": "/agyready madhumangal xhigh"}}, "555", token="tok"))
                self.assertTrue(bridge.process_telegram_update(state, env, {"message": {"chat": {"id": "555"}, "message_id": 11, "caption": "Screenshot bug", "photo": [{"file_id": "p_sm", "file_size": 50, "width": 10, "height": 10}, {"file_id": "p_lg", "file_size": 200, "width": 100, "height": 100}]}}, "555", token="tok"))
                self.assertTrue(bridge.process_telegram_update(state, env, {"message": {"chat": {"id": "555"}, "message_id": 12, "text": "Fix UI card"}}, "555", token="tok"))
                self.assertTrue(bridge.process_telegram_update(state, env, {"message": {"chat": {"id": "555"}, "message_id": 13, "text": "/agygo"}}, "555", token="tok"))
                self.assertTrue(bridge.process_telegram_update(state, env, {"message": {"chat": {"id": "555"}, "message_id": 14, "text": "/guard ro"}}, "555", token="tok"))

                # Verify largest photo p_lg was staged
                staged_atts = list((repo / ".shared" / "tg_agy_stage").rglob("photo_*.jpg"))
                self.assertEqual(len(staged_atts), 1)
                self.assertEqual(staged_atts[0].read_bytes(), b"jpegbytes")

                # Simulate process_batch executing the queued task and ALWAYS notifying owner
                outbox_files = list((bdir / "outbox").glob("*.json"))
                self.assertEqual(len(outbox_files), 1)
                with (
                    mock.patch.object(bridge, "run_agy_streaming", return_value=(1, "ERROR: compile failed\n**bad**", 1, "OK", "xhigh")),
                    mock.patch.object(bridge, "run_git", return_value="main"),
                    mock.patch.dict(sys.modules, {"bridge_parallel_scheduler": None}),
                ):
                    items = bridge.process_batch(state, default_effort="medium", self_script=Path(__file__))

                self.assertEqual(len(items), 1)
                self.assertEqual(items[0]["code"], 1)
                self.assertTrue(any(p.get("reply_to_message_id") == 13 and "Task Failed" in p["text"] for p in sent))


            # Verified xhigh effort preservation in bridge
            self.assertEqual(bridge.resolve_adaptive_effort("xhigh", "strict", 0), "xhigh")
            self.assertEqual(bridge.resolve_adaptive_effort("extra-high", "high", 0), "xhigh")
            self.assertIn("Guard", bridge.handle_command(state, env, "/guard status"))


if __name__ == "__main__":
    unittest.main()
