#!/usr/bin/env python3
"""Unit tests for tools/ci_autofix_daemon.py."""

from __future__ import annotations

import io
import os
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ci_autofix_daemon as daemon  # noqa: E402


class CiAutofixDaemonTests(unittest.TestCase):
    def test_lock_skip_when_master_ops_lock_present(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            shared = tmp_path / ".shared"
            shared.mkdir(parents=True)
            (shared / "master_ops.lock").write_text(f"{os.getpid()}\n", encoding="utf-8")

            args = daemon.parse_args(["--repo-root", str(tmp_path), "--once"])
            with mock.patch.object(daemon, "is_pid_alive", return_value=True):
                res = daemon.run_cycle(args)
            self.assertEqual(res, {"status": "skipped_locked"})

    def test_retry_cap_halts_and_notifies(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            state = {"attempts": {"fossrevive/madhumangal@abc1234def": 2}, "notified_green": []}
            run_payload = {"id": 99, "status": "completed", "conclusion": "failure", "head_sha": "abc1234def"}

            with (
                mock.patch.object(daemon, "fetch_latest_run", return_value=run_payload),
                mock.patch.object(daemon, "notify") as mock_notify,
                mock.patch.object(daemon, "invoke_agy") as mock_agy,
            ):
                res = daemon.process_repo(
                    "fossrevive/madhumangal",
                    tmp_path,
                    "ghp_secret",
                    "tg_secret",
                    "12345",
                    state,
                    max_attempts=2,
                    py_exe="python",
                    agy_bin="agy",
                )

            self.assertEqual(res, "retry_cap:abc1234")
            mock_agy.assert_not_called()
            mock_notify.assert_called_once()
            self.assertIn("retry cap", mock_notify.call_args[0][2].lower())

    def test_failure_downloads_logs_invokes_agy_gates_and_pushes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            state = {"attempts": {}, "notified_green": []}
            run_payload = {"id": 42, "status": "completed", "conclusion": "failure", "head_sha": "deadbeef123"}

            with (
                mock.patch.object(daemon, "fetch_latest_run", return_value=run_payload),
                mock.patch.object(daemon, "fetch_failed_job_logs", return_value=("build-apk", "ERROR: lint failed")),
                mock.patch.object(daemon, "invoke_agy", return_value=0) as mock_agy,
                mock.patch.object(daemon, "run_local_gates", return_value=(True, "ok")),
                mock.patch.object(daemon, "git_commit_and_push", return_value=True),
            ):
                res = daemon.process_repo(
                    "fossrevive/madhumangal",
                    tmp_path,
                    "gh_tok",
                    "tg_tok",
                    "999",
                    state,
                    max_attempts=2,
                    py_exe="python",
                    agy_bin="agy",
                )

            self.assertEqual(res, "pushed:deadbee")
            self.assertEqual(state["attempts"]["fossrevive/madhumangal@deadbeef123"], 1)
            mock_agy.assert_called_once()
            self.assertIn("ERROR: lint failed", mock_agy.call_args[0][1])

    def test_green_notifies_once_per_sha(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            state = {"attempts": {}, "notified_green": []}
            run_payload = {"id": 7, "status": "completed", "conclusion": "success", "head_sha": "cafe123456"}

            with (
                mock.patch.object(daemon, "fetch_latest_run", return_value=run_payload),
                mock.patch.object(daemon, "notify") as mock_notify,
            ):
                first = daemon.process_repo(
                    "Saurabhkumargoel/tg-group-manager",
                    tmp_path,
                    "gh_tok",
                    "tg_tok",
                    "999",
                    state,
                    max_attempts=2,
                    py_exe="python",
                    agy_bin="agy",
                )
                second = daemon.process_repo(
                    "Saurabhkumargoel/tg-group-manager",
                    tmp_path,
                    "gh_tok",
                    "tg_tok",
                    "999",
                    state,
                    max_attempts=2,
                    py_exe="python",
                    agy_bin="agy",
                )

            self.assertEqual(first, "green:cafe123")
            self.assertEqual(second, "green:cafe123")
            mock_notify.assert_called_once()

    def test_resolve_tg_repo_root_finds_madhu_subdir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            transcribe_dir = tmp_path / "transcribe"
            transcribe_dir.mkdir()
            tg_dir = tmp_path / "madhu" / "tg-group-manager"
            tg_dir.mkdir(parents=True)

            resolved = daemon.resolve_tg_repo_root(transcribe_dir)
            self.assertEqual(resolved, tg_dir.resolve())

    def test_invoke_agy_uses_canonical_argv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            completed = mock.Mock(returncode=0)
            with mock.patch("agy_runner.subprocess.run", return_value=completed) as mock_run:
                rc = daemon.invoke_agy(tmp_path, "fix build", agy_bin="agy")
            self.assertEqual(rc, 0)
            cmd = mock_run.call_args[0][0]
            self.assertEqual(
                cmd,
                [
                    "agy",
                    "-p",
                    "fix build",
                    "--effort",
                    "low",
                    "--output-format",
                    "text",
                    "--dangerously-skip-permissions",
                ],
            )
            self.assertNotIn("--yes", cmd)

    def test_run_cycle_reports_http_error_code_and_host(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            args = daemon.parse_args(
                ["--repo-root", str(tmp_path), "--repos", "fossrevive/madhumangal", "--once"]
            )
            http_err = urllib.error.HTTPError(
                "https://pipelinesghubeus23.actions.githubusercontent.com/logs?sig=1",
                403,
                "Forbidden",
                {},
                io.BytesIO(b""),
            )
            with (
                mock.patch.object(daemon, "is_master_ops_active", return_value=False),
                mock.patch.object(daemon, "get_github_token", return_value="ghp_test"),
                mock.patch.object(daemon, "get_tg_creds", return_value=("", "")),
                mock.patch.object(daemon, "process_repo", side_effect=http_err),
            ):
                res = daemon.run_cycle(args)
            self.assertEqual(
                res,
                {"fossrevive/madhumangal": "error:HTTPError:403:pipelinesghubeus23.actions.githubusercontent.com"},
            )

    def test_is_master_ops_active_handles_subprocess_timeout_without_wmic(self) -> None:
        import subprocess
        fake_os = mock.Mock(wraps=os)
        fake_os.name = "nt"
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            with (
                mock.patch.object(daemon, "is_lock_active", return_value=False),
                mock.patch.object(daemon.Path, "home", return_value=tmp_path),
                mock.patch.object(daemon, "os", fake_os),
                mock.patch.dict(sys.modules, {"psutil": None}),
                mock.patch.object(
                    daemon.subprocess,
                    "run",
                    side_effect=subprocess.TimeoutExpired(cmd=["tasklist"], timeout=8),
                ) as mock_run,
            ):
                self.assertFalse(daemon.is_master_ops_active(tmp_path))
                called_argv = mock_run.call_args[0][0]
                self.assertEqual(called_argv[0], "tasklist")
                self.assertNotIn("wmic", [str(x).lower() for x in called_argv])

    def test_is_master_ops_active_detects_master_ops_via_tasklist(self) -> None:
        fake_os = mock.Mock(wraps=os)
        fake_os.name = "nt"
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_proc = mock.Mock(stdout='"python.exe","1234","Console","1","20,000 K","Running","user","0:00:01","master_ops"\n')
            with (
                mock.patch.object(daemon, "is_lock_active", return_value=False),
                mock.patch.object(daemon.Path, "home", return_value=tmp_path),
                mock.patch.object(daemon, "os", fake_os),
                mock.patch.dict(sys.modules, {"psutil": None}),
                mock.patch.object(daemon.subprocess, "run", return_value=fake_proc),
            ):
                self.assertTrue(daemon.is_master_ops_active(tmp_path))


if __name__ == "__main__":
    unittest.main()
