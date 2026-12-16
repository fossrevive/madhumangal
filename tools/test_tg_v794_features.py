#!/usr/bin/env python3
"""Offline unit & integration tests for Bridge v7.9.4 features (<= 380 LOC)."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TOOLS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_DIR.parent
CANDIDATE_PATH = REPO_ROOT / ".shared" / "ag_drive_bridge_v794_candidate.py"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from tg_agy_relay import (  # noqa: E402
    DryRunExecutor,
    JobRegistry,
    OutboxAgyExecutor,
    RelayManager,
    compute_batch_usage_delta,
    format_batch_usage_footer,
    get_baseline_for_batch,
    load_rules,
    make_job_id,
    record_usage_snapshot,
    render_help,
    validate_push_safety,
)


def _load_candidate_module():
    if not CANDIDATE_PATH.is_file():
        return None
    spec = importlib.util.spec_from_file_location("ag_drive_bridge_v794_candidate", CANDIDATE_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ag_drive_bridge_v794_candidate"] = mod
    spec.loader.exec_module(mod)
    return mod


class JobRegistryAndLookupTests(unittest.TestCase):
    def test_deterministic_collision_safe_job_id_lifecycle_and_inbox_fallback(self) -> None:
        self.assertEqual(make_job_id("tg_20261216_013834_43847a"), "J-43847a")
        existing = {"J-43847a": {"task_id": "tg_20261216_013834_43847a"}}
        alt = make_job_id("other_run_43847a", existing)
        self.assertTrue(alt.startswith("J-"))
        self.assertNotEqual(alt, "J-43847a")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inbox = root / "inbox"
            inbox.mkdir(parents=True)
            reg = JobRegistry(root / "job_index.json", inbox_dir=inbox)

            q_rec = reg.record_queued("tg_20261216_013834_43847a", project="madhumangal", effort="high")
            self.assertEqual(q_rec["job_id"], "J-43847a")
            self.assertEqual(q_rec["status"], "QUEUED")
            for k in (
                "job_id", "task_id", "project", "branch", "commit", "effort", "status", "exit_code",
                "started_at", "finished_at", "elapsed_sec", "summary", "report_path",
                "done_items", "expect_items", "not_expect_items",
            ):
                self.assertIn(k, q_rec)

            r_rec = reg.mark_running("tg_20261216_013834_43847a", branch="feat/test")
            self.assertEqual(r_rec["status"], "RUNNING")

            f_rec = reg.record_completion(
                "tg_20261216_013834_43847a", exit_code=0, branch="feat/test", commit="abc1234 feat",
                elapsed_sec=95.0, summary="All green", report_path="inbox/r1.md",
                done_items=["Built module"], expect_items=["CI green"], not_expect_items=["No main merge"],
            )
            self.assertEqual(f_rec["status"], "PASS")
            self.assertEqual(reg.lookup_job("J-43847a")["commit"], "abc1234 feat")
            self.assertEqual(reg.lookup_job("43847a")["task_id"], "tg_20261216_013834_43847a")

            k_rec = reg.record_completion("tg_20261216_013900_99aabb", exit_code=124, kill_reason="STALL_TIMEOUT")
            self.assertEqual(k_rec["status"], "KILLED")

            # Historical Drive inbox fallback for report_*.md & master_report_*.md
            (inbox / "report_20261215_230000_hist_run_deadbe.md").write_text(
                "# Run Report\n- **Task ID:** `hist_run_deadbe` | **Project:** `madhumangal` | **Effort:** `xhigh` | **Exit:** `0`\n"
                "- **Window:** 2026-12-15 23:00 -> 2026-12-15 23:04 (4m)\n- **App Health:** PASS\n"
                "- **Branch:** `fix/old` | **Last Commit:** `cafe123 fix`\n",
                encoding="utf-8",
            )
            (inbox / "master_report_20261215_231000_foss_155_audit.md").write_text(
                "# Master Report\n**Exit Code:** `1`\n**Branch:** `main`\nAudit failed at step 2.\n",
                encoding="utf-8",
            )
            hist = reg.lookup_job("deadbe")
            self.assertIsNotNone(hist)
            self.assertEqual(hist["status"], "PASS")
            self.assertEqual(hist["branch"], "fix/old")
            self.assertEqual(hist["commit"], "cafe123 fix")
            mhist = reg.lookup_job("foss_155")
            self.assertIsNotNone(mhist)
            self.assertEqual(mhist["status"], "FAILED")


class UsageDeltaTests(unittest.TestCase):
    def test_history_dedup_normal_burn_resets_and_missing_baseline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            hist = root / "usage_history.jsonl"
            usage_json = root / "latest_agy_usage.json"
            snap1 = {"ts_ist": "2026-12-16 10:00:00 IST", "5h_left_pct": 100, "5h_reset": "5h 00m", "wk_left_pct": 68, "wk_reset": "5d 18h"}
            usage_json.write_text(json.dumps(snap1), encoding="utf-8")

            baseline = get_baseline_for_batch(hist, usage_path=usage_json)
            self.assertEqual(baseline["5h_left_pct"], 100)
            # Duplicate ts_ist must not create duplicate line
            record_usage_snapshot(snap1, hist)
            self.assertEqual(len(hist.read_text(encoding="utf-8").splitlines()), 1)

            snap2 = {"ts_ist": "2026-12-16 10:20:00 IST", "5h_left_pct": 74, "5h_reset": "4h 40m", "wk_left_pct": 62, "wk_reset": "5d 16h"}
            footer = format_batch_usage_footer(baseline, snap2)
            lines = footer.splitlines()
            self.assertEqual(lines[0], "📉 Batch used: 5h -26% • Wk -6%")
            self.assertEqual(lines[1], "📊 Quota left: 5h 74% (4h 40m) • Wk 62% (5d 16h)")

            # Reset-safe math when after > before
            reset_delta = compute_batch_usage_delta(
                {"5h_left_pct": 12, "wk_left_pct": 20},
                {"5h_left_pct": 74, "5h_reset": "4h 50m", "wk_left_pct": 100, "wk_reset": "6d 23h"},
            )
            self.assertIn("5h reset (now 74%)", reset_delta["delta_line"])
            self.assertIn("Wk reset (now 100%)", reset_delta["delta_line"])

            # Missing baseline -> N/A above remaining quota
            na_delta = compute_batch_usage_delta(None, snap2)
            self.assertEqual(na_delta["delta_line"], "📉 Batch used: N/A")
            self.assertTrue(na_delta["footer"].startswith("📉 Batch used: N/A\n📊 Quota left:"))

            # Bounded history cap
            for i in range(15):
                record_usage_snapshot({"ts_ist": f"t_{i}", "5h_left_pct": 80, "wk_left_pct": 50}, hist, max_entries=10)
            self.assertEqual(len(hist.read_text(encoding="utf-8").splitlines()), 10)


class UnifiedAgyHelpAndB1GateTests(unittest.TestCase):
    def test_unified_agy_flow_job_lookup_help_and_b1_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "transcribe"
            (repo / ".git").mkdir(parents=True)
            mgr = RelayManager(
                default_repo=repo, allowed_chat_id="55", executor=DryRunExecutor(),
                host_rules_override=None, inbox_dir=None, ram_checker=lambda: 7.5, default_mode="direct",
            )
            self.assertTrue(mgr.handle_message({"chat": {"id": "55"}, "message_id": 1, "text": "/agy ready madhumangal xhigh"}).ok)
            self.assertTrue(mgr.handle_message({"chat": {"id": "55"}, "message_id": 2, "text": "Build feature"}).ok)
            r_set = mgr.handle_message({"chat": {"id": "55"}, "message_id": 3, "text": "/agy set"})
            self.assertTrue(r_set.ok)
            r_go = mgr.handle_message({"chat": {"id": "55"}, "message_id": 4, "text": "/agy go"})
            self.assertTrue(r_go.ok)
            job_id = r_go.data["job_id"]
            self.assertTrue(job_id.startswith("J-"))
            self.assertIn(job_id, r_go.html_text)
            self.assertIn("✅ Done:", r_go.html_text)
            self.assertIn("🎯 Expect:", r_go.html_text)
            self.assertIn("🚫 Do NOT Expect:", r_go.html_text)

            prompt_txt = Path(mgr.store.get_session("55")["prompt_path"]).read_text(encoding="utf-8")
            self.assertIn("Zero local-only changes", prompt_txt)
            self.assertIn("notify.env", prompt_txt)

            r_job = mgr.handle_message({"chat": {"id": "55"}, "message_id": 5, "text": f"/agy job {job_id}"})
            self.assertTrue(r_job.ok)
            self.assertIn(job_id, r_job.html_text)

            r_jobs = mgr.handle_message({"chat": {"id": "55"}, "message_id": 6, "text": "/agy jobs 5"})
            self.assertTrue(r_jobs.ok)
            self.assertIn(job_id, r_jobs.html_text)

            # Silent legacy alias still works
            r_leg = mgr.handle_message({"chat": {"id": "55"}, "message_id": 7, "text": "/agystatus"})
            self.assertTrue(r_leg.ok)

            # All 3 help patterns
            rules = load_rules(host_override_path=None)
            for q in ("/help", "/help agy", "/help guard", "/agy help", "/agy job help", "/guard -h", "/guard --help"):
                res = mgr.handle_message({"chat": {"id": "55"}, "message_id": 8, "text": q})
                self.assertTrue(res.ok, f"Failed help query: {q}")
                self.assertLessEqual(len(res.html_text), rules.max_chars)
                self.assertEqual(res.html_text.count("<b>"), res.html_text.count("</b>"))

    def test_validate_push_safety_fail_closed_gate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            non_git = Path(tmp) / "plain"
            non_git.mkdir()
            ok, errs = validate_push_safety(non_git)
            self.assertFalse(ok)
            self.assertTrue(errs)

            repo = Path(tmp) / "repo"
            repo.mkdir()
            subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
            (repo / "ok.txt").write_text("hello\n", encoding="utf-8")
            ok_clean, errs_clean = validate_push_safety(repo)
            self.assertTrue(ok_clean, errs_clean)

            (repo / "secret.p12").write_bytes(b"cert")
            (repo / "notify.env").write_text("AG_TG_BOT_TOKEN=1\n", encoding="utf-8")
            (repo / ".shared").mkdir()
            (repo / ".shared" / "x.json").write_text("{}\n", encoding="utf-8")
            (repo / "huge.bin").write_bytes(b"0" * 1024)
            ok_bad, errs_bad = validate_push_safety(repo, max_file_bytes=512)
            self.assertFalse(ok_bad)
            joined = "\n".join(errs_bad)
            self.assertIn("secret.p12", joined)
            self.assertIn("notify.env", joined)
            self.assertIn(".shared/x.json", joined)
            self.assertIn("huge.bin", joined)


class BridgeV794CandidateTests(unittest.TestCase):
    def test_candidate_registry_unified_agy_help_jobs_and_quota_delta(self) -> None:
        cand = _load_candidate_module()
        if cand is None:
            self.skipTest("ag_drive_bridge_v794_candidate.py not staged")
        self.assertEqual(cand.BRIDGE_VERSION, "v7.9.4")
        reg_cmds = {c["command"] for c in cand.COMMAND_REGISTRY}
        self.assertIn("agy", reg_cmds)
        self.assertIn("guard", reg_cmds)
        for legacy in ("agyready", "agyset", "agygo", "agycancel", "agystatus"):
            self.assertNotIn(legacy, reg_cmds)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "transcribe"
            (repo / ".git").mkdir(parents=True)
            (repo / ".shared").mkdir(parents=True)
            (repo / ".shared" / "notify.env").write_text("AG_TG_BOT_TOKEN=tok\nAG_TG_CHAT_ID=555\n", encoding="utf-8")
            bdir = root / "bridge"
            (bdir / "outbox").mkdir(parents=True)
            (bdir / "inbox").mkdir(parents=True)
            (bdir / "inbox" / "latest_agy_usage.json").write_text(
                json.dumps({"ts_ist": "2026-12-16 11:00:00 IST", "5h_left_pct": 90, "5h_reset": "4h 50m", "wk_left_pct": 70, "wk_reset": "6d 01h"}),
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
                self.assertTrue(cand.process_telegram_update(state, env, {"message": {"chat": {"id": "555"}, "message_id": 0, "text": "/agy mode direct"}}, "555", token="tok"))
                self.assertTrue(cand.process_telegram_update(state, env, {"message": {"chat": {"id": "555"}, "message_id": 1, "text": "/agy ready madhumangal high"}}, "555", token="tok"))
                self.assertTrue(cand.process_telegram_update(state, env, {"message": {"chat": {"id": "555"}, "message_id": 2, "text": "Implement v7.9.4"}}, "555", token="tok"))
                self.assertTrue(cand.process_telegram_update(state, env, {"message": {"chat": {"id": "555"}, "message_id": 3, "text": "/agy go"}}, "555", token="tok"))
                # Legacy silent alias & per-command help routes
                self.assertTrue(cand.process_telegram_update(state, env, {"message": {"chat": {"id": "555"}, "message_id": 4, "text": "/agystatus"}}, "555", token="tok"))
                self.assertTrue(cand.process_telegram_update(state, env, {"message": {"chat": {"id": "555"}, "message_id": 5, "text": "/workers -h"}}, "555", token="tok"))
                self.assertTrue(cand.process_telegram_update(state, env, {"message": {"chat": {"id": "555"}, "message_id": 6, "text": "/help guard"}}, "555", token="tok"))
                self.assertIn("Help: /workers", sent[-2]["text"])
                self.assertIn("Help: /guard", sent[-1]["text"])

                def fake_run(**kwargs):
                    (bdir / "inbox" / "latest_agy_usage.json").write_text(
                        json.dumps({"ts_ist": "2026-12-16 11:10:00 IST", "5h_left_pct": 80, "5h_reset": "4h 40m", "wk_left_pct": 68, "wk_reset": "6d 00h"}),
                        encoding="utf-8",
                    )
                    return (0, "✅ Done: Wired feature\n🎯 Expect: Push green\n🚫 Do NOT Expect: No main merge\nPASS", 1, "OK", "high")

                with (
                    mock.patch.object(cand, "run_agy_streaming", side_effect=fake_run),
                    mock.patch.object(cand, "run_git", return_value="feat/bridge-v794"),
                    mock.patch.dict(sys.modules, {"bridge_parallel_scheduler": None}),
                ):
                    items = cand.process_batch(state, default_effort="medium", self_script=CANDIDATE_PATH)

                self.assertEqual(len(items), 1)
                jid = items[0]["job_id"]
                self.assertTrue(jid.startswith("J-"))
                outcome_msg = sent[-1]["text"]
                self.assertIn(jid, outcome_msg)
                self.assertIn("✅ Done:", outcome_msg)
                self.assertIn("🎯 Expect:", outcome_msg)
                self.assertIn("🚫 Do NOT Expect:", outcome_msg)
                idx_used = outcome_msg.find("📉 Batch used: 5h -10% • Wk -2%")
                idx_left = outcome_msg.find("📊 Quota left: 5h 80% (4h 40m) • Wk 68% (6d 00h)")
                self.assertNotEqual(idx_used, -1)
                self.assertNotEqual(idx_left, -1)
                self.assertLess(idx_used, idx_left)

                # /agy job <id> and /agy jobs work after completion
                self.assertTrue(cand.process_telegram_update(state, env, {"message": {"chat": {"id": "555"}, "message_id": 7, "text": f"/agy job {jid}"}}, "555", token="tok"))
                self.assertIn("PASS", sent[-1]["text"])
                self.assertTrue(cand.process_telegram_update(state, env, {"message": {"chat": {"id": "555"}, "message_id": 8, "text": "/agy jobs 5"}}, "555", token="tok"))
                self.assertIn(jid, sent[-1]["text"])


if __name__ == "__main__":
    unittest.main()
