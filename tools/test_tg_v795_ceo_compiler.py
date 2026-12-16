#!/usr/bin/env python3
"""Offline unit & integration tests for Bridge v7.9.5 CEO Ask-Compiler & App Changelog (<= 380 LOC)."""

from __future__ import annotations

import importlib.util
import json
import py_compile
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TOOLS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_DIR.parent
CANDIDATE_V795 = REPO_ROOT / ".shared" / "ag_drive_bridge_v795_candidate.py"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from tg_agy_relay import (  # noqa: E402
    DryRunExecutor,
    OutboxAgyExecutor,
    RelayManager,
    STATE_AWAITING_CONFIRM,
    STATE_IDLE,
    STATE_RUNNING,
    STATE_SUBMITTED,
    extract_app_changes_from_text,
    format_app_changelog_html,
    load_rules,
)


def _load_v795_candidate():
    if not CANDIDATE_V795.is_file():
        return None
    spec = importlib.util.spec_from_file_location("ag_drive_bridge_v795_candidate", CANDIDATE_V795)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ag_drive_bridge_v795_candidate"] = mod
    spec.loader.exec_module(mod)
    return mod


class CeoAskCompilerTests(unittest.TestCase):
    def _make_mgr(self, repo: Path, **kwargs) -> RelayManager:
        (repo / ".git").mkdir(parents=True, exist_ok=True)
        return RelayManager(
            default_repo=repo,
            allowed_chat_id="101",
            host_rules_override=None,
            inbox_dir=None,
            ram_checker=lambda: 8.0,
            **kwargs,
        )

    def test_repo_mismatch_logcat_and_attachment_blocked_in_awaiting_confirm(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "transcribe"
            logcat_bytes = b"FATAL EXCEPTION: io.github.fossrevive.qr.CaptureActivity crash on Android 15\n"
            mgr = self._make_mgr(
                repo,
                executor=OutboxAgyExecutor(repo / "outbox"),
                file_downloader=lambda fid, _mb: ("qr_logcat.txt", [logcat_bytes]),
            )
            self.assertEqual(mgr.store.get_mode(mgr.default_mode), "ceo")
            self.assertTrue(mgr.handle_message({"chat": {"id": "101"}, "message_id": 1, "text": "/agy ready madhumangal high"}).ok)
            self.assertTrue(
                mgr.handle_message({
                    "chat": {"id": "101"}, "message_id": 2,
                    "caption": "Fix crash in companion apps",
                    "document": {"file_id": "log-1", "file_name": "qr_logcat.txt", "file_size": len(logcat_bytes)},
                }).ok
            )
            r_go = mgr.handle_message({"chat": {"id": "101"}, "message_id": 3, "text": "/agy go"})
            self.assertTrue(r_go.ok)
            self.assertEqual(r_go.action, "awaiting_confirm")
            self.assertEqual(mgr.store.get_session("101")["state"], STATE_AWAITING_CONFIRM)
            self.assertTrue(r_go.data["repo_mismatch"])
            self.assertTrue(r_go.data["open_doubts"])
            self.assertEqual(list((repo / "outbox").glob("*.json")), [])

            for label in ("ASK_ID", "TARGET_REPOS", "OBJECTIVE", "GUARD_MODE", "OPEN_DOUBTS"):
                self.assertIn(label, r_go.html_text)
            self.assertIn("madhu-qr", r_go.html_text)
            self.assertIn("BLOCKED_EXTERNAL_REPO", r_go.html_text)

            # Plain message or duplicate /agy go without --fast must NOT bypass confirm
            r_dup_go = mgr.handle_message({"chat": {"id": "101"}, "message_id": 4, "text": "/agy go"})
            self.assertFalse(r_dup_go.ok)
            self.assertEqual(list((repo / "outbox").glob("*.json")), [])

    def test_answer_confirm_mode_toggle_and_go_fast(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "transcribe"
            outbox = repo / "outbox"
            mgr = self._make_mgr(repo, executor=OutboxAgyExecutor(outbox))

            # Full CEO lifecycle: IDLE -> BUFFERING -> STAGED -> COMPILING -> AWAITING_CONFIRM -> RUNNING
            mgr.handle_message({"chat": {"id": "101"}, "message_id": 10, "text": "/agy ready madhumangal xhigh"})
            mgr.handle_message({"chat": {"id": "101"}, "message_id": 11, "text": "Fix assistant manager toggle sync"})
            r_go = mgr.handle_message({"chat": {"id": "101"}, "message_id": 12, "text": "/agy go"})
            self.assertEqual(r_go.action, "awaiting_confirm")
            ask_id = r_go.data["ask_id"]

            # Empty /agy answer rejected; valid answer re-compiles cleanly in AWAITING_CONFIRM
            self.assertFalse(mgr.handle_message({"chat": {"id": "101"}, "message_id": 13, "text": "/agy answer"}).ok)
            r_ans = mgr.handle_message({"chat": {"id": "101"}, "message_id": 14, "text": "/agy answer Only update contract in madhumangal; halt if bug is in madhu-assistant"}).ok
            self.assertTrue(r_ans)
            self.assertEqual(mgr.store.get_session("101")["state"], STATE_AWAITING_CONFIRM)

            # Wrong job_id rejected on /agy confirm
            self.assertFalse(mgr.handle_message({"chat": {"id": "101"}, "message_id": 15, "text": "/agy confirm J-000000"}).ok)

            # Valid /agy confirm [job_id] submits to OutboxAgyExecutor and transitions -> RUNNING
            r_conf = mgr.handle_message({"chat": {"id": "101"}, "message_id": 16, "text": f"/agy confirm {ask_id}"})
            self.assertTrue(r_conf.ok)
            self.assertEqual(r_conf.action, "submitted")
            self.assertEqual(mgr.store.get_session("101")["state"], STATE_RUNNING)
            queued = list(outbox.glob("*.json"))
            self.assertEqual(len(queued), 1)
            payload = json.loads(queued[0].read_text(encoding="utf-8"))
            self.assertIn("Only update contract in madhumangal", payload["prompt"])

            # /agy go --fast bypasses AWAITING_CONFIRM even in ceo mode
            mgr.executor = DryRunExecutor()
            mgr.handle_message({"chat": {"id": "101"}, "message_id": 17, "text": "/agy ready madhumangal low"})
            mgr.handle_message({"chat": {"id": "101"}, "message_id": 18, "text": "Quick typo fix"})
            r_fast = mgr.handle_message({"chat": {"id": "101"}, "message_id": 19, "text": "/agy go --fast medium"})
            self.assertTrue(r_fast.ok)
            self.assertEqual(r_fast.action, "submitted")
            self.assertEqual(mgr.store.get_session("101")["state"], STATE_SUBMITTED)

            # /agy mode ceo|direct toggle & help checks
            self.assertEqual(mgr.handle_message({"chat": {"id": "101"}, "message_id": 20, "text": "/agy mode"}).data["mode"], "ceo")
            self.assertEqual(mgr.handle_message({"chat": {"id": "101"}, "message_id": 21, "text": "/agy mode direct"}).data["mode"], "direct")
            mgr.handle_message({"chat": {"id": "101"}, "message_id": 22, "text": "/agy ready madhumangal"})
            mgr.handle_message({"chat": {"id": "101"}, "message_id": 23, "text": "Direct run test"})
            r_dir = mgr.handle_message({"chat": {"id": "101"}, "message_id": 24, "text": "/agy go"})
            self.assertEqual(r_dir.action, "submitted")
            self.assertEqual(mgr.handle_message({"chat": {"id": "101"}, "message_id": 25, "text": "/agy mode ceo"}).data["mode"], "ceo")

            for hq in ("/agy confirm help", "/agy answer help", "/agy mode help", "/help agy"):
                hr = mgr.handle_message({"chat": {"id": "101"}, "message_id": 26, "text": hq})
                self.assertTrue(hr.ok, hq)
                self.assertIn("Help:", hr.html_text)


class AppChangelogFormatterTests(unittest.TestCase):
    def test_crisp_app_changelog_only_changed_apps_valid_html(self) -> None:
        rules = load_rules(host_override_path=None)
        html_out = format_app_changelog_html([
            {"repo": "madhu-qr", "version": "v0.1.0-dev.4", "summary": "Fixed Android 15 capture crash + back-nav"},
            {"repo": "madhu-assistant", "version": "v0.1.0-dev.4", "summary": "Renamed visible app + back-nav"},
            {"repo": "madhu-stt", "version": "v0.1.0-dev.4", "summary": "Untouched", "changed": False},
            {"repo": "madhu-toggles", "summary": ""},
            {"repo": "madhu-db-viewer", "summary": "no changes"},
        ])
        self.assertIn("<b>📦 App Changes</b>", html_out)
        self.assertIn("• <b>Madhu QR</b> (v0.1.0-dev.4): Fixed Android 15 capture crash + back-nav • <b>/dev/repo</b>", html_out)
        self.assertIn("• <b>Madhu Assistant Manager</b> (v0.1.0-dev.4): Renamed visible app + back-nav • <b>/dev/repo</b>", html_out)
        self.assertNotIn("Madhu STT", html_out)
        self.assertNotIn("Madhu Toggles", html_out)
        self.assertNotIn("Madhu DB Viewer", html_out)
        self.assertEqual(html_out.count("<b>"), html_out.count("</b>"))
        self.assertLessEqual(len(html_out), rules.max_chars)

        # Untouched-only list produces empty string
        self.assertEqual(format_app_changelog_html([{"repo": "madhu-qr", "summary": "ok", "changed": False}]), "")

        # Extract APP_CHANGE lines from output text
        parsed = extract_app_changes_from_text("APP_CHANGE: madhu-db-viewer | v0.1.2 | Fixed SQLite row <tag> escape")
        self.assertEqual(len(parsed), 1)
        rendered_esc = format_app_changelog_html(parsed)
        self.assertIn("&lt;tag&gt;", rendered_esc)


class BridgeV795CandidateTests(unittest.TestCase):
    def test_v795_py_compile_ceo_flow_and_app_changelog_outcome(self) -> None:
        if not CANDIDATE_V795.is_file():
            self.skipTest("Missing .shared/ag_drive_bridge_v795_candidate.py (gitignored on CI)")
        py_compile.compile(str(CANDIDATE_V795), doraise=True)
        cand = _load_v795_candidate()
        self.assertEqual(cand.BRIDGE_VERSION, "v7.9.5")
        agy_spec = next(c for c in cand.COMMAND_REGISTRY if c["command"] == "agy")
        sub_names = {s["name"] for s in agy_spec["subcommands"]}
        self.assertTrue({"confirm", "answer", "mode"}.issubset(sub_names))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "transcribe"
            (repo / ".git").mkdir(parents=True)
            (repo / ".shared").mkdir(parents=True)
            (repo / ".shared" / "notify.env").write_text("AG_TG_BOT_TOKEN=tok\nAG_TG_CHAT_ID=555\n", encoding="utf-8")
            (repo / "version.properties").write_text("VERSION_NAME=0.2.0\nVERSION_CODE=200\n", encoding="utf-8")
            bdir = root / "bridge"
            (bdir / "outbox").mkdir(parents=True)
            (bdir / "inbox").mkdir(parents=True)
            (bdir / "inbox" / "latest_agy_usage.json").write_text(
                json.dumps({"ts_ist": "2026-12-16 12:00:00 IST", "5h_left_pct": 85, "5h_reset": "4h 10m", "wk_left_pct": 70, "wk_reset": "5d 20h"}),
                encoding="utf-8",
            )
            state = cand.BridgeState(repo=repo, bridge_dir=bdir, notify_mode="summary", heartbeat_min=0, effort_mode="strict", max_workers=1)
            env = {"AG_TG_BOT_TOKEN": "tok", "AG_TG_CHAT_ID": "555"}
            sent: list[dict] = []

            def fake_tg(st, env_arg, token, method, payload=None, timeout=15):
                if method == "sendMessage" and payload:
                    sent.append(payload)
                return {"ok": True, "result": {"message_id": len(sent)}}

            with mock.patch.object(cand, "tg_api_call", side_effect=fake_tg):
                self.assertTrue(cand.process_telegram_update(state, env, {"message": {"chat": {"id": "555"}, "message_id": 1, "text": "/agy ready madhumangal high"}}, "555", token="tok"))
                self.assertTrue(cand.process_telegram_update(state, env, {"message": {"chat": {"id": "555"}, "message_id": 2, "text": "Fix Madhu QR bridge route"}}, "555", token="tok"))
                self.assertTrue(cand.process_telegram_update(state, env, {"message": {"chat": {"id": "555"}, "message_id": 3, "text": "/agy go"}}, "555", token="tok"))
                self.assertIn("Awaiting Confirm", sent[-1]["text"])
                self.assertEqual(list((bdir / "outbox").glob("*.json")), [])

                self.assertTrue(cand.process_telegram_update(state, env, {"message": {"chat": {"id": "555"}, "message_id": 4, "text": "/agy answer Proceed in madhumangal only"}}, "555", token="tok"))
                self.assertTrue(cand.process_telegram_update(state, env, {"message": {"chat": {"id": "555"}, "message_id": 5, "text": "/agy confirm"}}, "555", token="tok"))
                self.assertEqual(len(list((bdir / "outbox").glob("*.json"))), 1)

                def fake_run(**kwargs):
                    (bdir / "inbox" / "latest_agy_usage.json").write_text(
                        json.dumps({"ts_ist": "2026-12-16 12:15:00 IST", "5h_left_pct": 80, "5h_reset": "3h 55m", "wk_left_pct": 69, "wk_reset": "5d 19h"}),
                        encoding="utf-8",
                    )
                    out = (
                        "APP_CHANGE: madhumangal | v0.2.0 | Added CEO ask compiler\n"
                        "✅ Done: Wired v7.9.5 CEO compiler\n"
                        "🎯 Expect: Feature branch pushed\n"
                        "🚫 Do NOT Expect: No main merge\nPASS"
                    )
                    return (0, out, 1, "OK", "high")

                with (
                    mock.patch.object(cand, "run_agy_streaming", side_effect=fake_run),
                    mock.patch.object(cand, "run_git", return_value="feat/bridge-v795"),
                    mock.patch.dict(sys.modules, {"bridge_parallel_scheduler": None}),
                ):
                    items = cand.process_batch(state, default_effort="medium", self_script=CANDIDATE_V795)

                self.assertEqual(len(items), 1)
                msg_html = sent[-1]["text"]
                self.assertLessEqual(len(msg_html), 3600)
                self.assertIn("<b>📦 App Changes</b>", msg_html)
                self.assertIn("<b>Madhumangal</b> (v0.2.0): Added CEO ask compiler • <b>/dev/repo</b>", msg_html)
                self.assertNotIn("Madhu QR", msg_html)
                self.assertIn("📉 Batch used: 5h -5% • Wk -1%", msg_html)


if __name__ == "__main__":
    unittest.main()
