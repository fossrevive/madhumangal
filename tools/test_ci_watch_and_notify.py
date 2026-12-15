from __future__ import annotations

import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ci_watch_and_notify as mod  # noqa: E402


class CiWatchAndNotifyTests(unittest.TestCase):
    def test_get_tg_creds_prefers_env_dict_then_os_environ(self) -> None:
        with patch.dict(os.environ, {"AG_TG_BOT_TOKEN": "os-token", "AG_TG_CHAT_ID": "os-chat"}):
            self.assertEqual(
                mod.get_tg_creds({"AG_TG_BOT_TOKEN": "file-token", "AG_TG_CHAT_ID": "file-chat"}),
                ("file-token", "file-chat"),
            )
            self.assertEqual(mod.get_tg_creds({}), ("os-token", "os-chat"))

    def test_watch_and_notify_success_sends_dev_latest_apks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            shared = tmp_path / ".shared"
            shared.mkdir()
            (shared / "notify.env").write_text(
                "AG_TG_BOT_TOKEN=12345:secret_tg_token\nAG_TG_CHAT_ID=99999\n",
                encoding="utf-8",
            )
            sent_messages: list[tuple[str, str, str]] = []

            def fake_get_json(url: str, token: str = "") -> dict:
                if "/actions/runs?" in url:
                    return {
                        "workflow_runs": [
                            {
                                "id": 101,
                                "status": "completed",
                                "conclusion": "success",
                                "html_url": "https://github.com/Saurabhkumargoel/madhumangal/actions/runs/101",
                            }
                        ]
                    }
                if "/releases/tags/dev-latest" in url:
                    return {
                        "assets": [
                            {
                                "name": "madhumangal-dev-arm64-v8a.apk",
                                "browser_download_url": "https://github.com/Saurabhkumargoel/madhumangal/releases/download/dev-latest/madhumangal-dev-arm64-v8a.apk",
                            },
                            {
                                "name": "madhumangal-dev-universal.apk",
                                "browser_download_url": "https://github.com/Saurabhkumargoel/madhumangal/releases/download/dev-latest/madhumangal-dev-universal.apk",
                            },
                        ]
                    }
                raise AssertionError(f"Unexpected URL: {url}")

            def fake_send_tg(token: str, chat_id: str, text: str) -> dict:
                sent_messages.append((token, chat_id, text))
                return {"ok": True}

            with (
                patch.dict(os.environ, {"GITHUB_TOKEN": "ghp_secret1234567890"}),
                patch.object(mod, "github_get_json", side_effect=fake_get_json),
                patch.object(mod, "send_telegram_message", side_effect=fake_send_tg),
            ):
                rc = mod.watch_and_notify(
                    repo="Saurabhkumargoel/madhumangal",
                    sha="abcdef1234567890",
                    poll_sec=1,
                    timeout_sec=10,
                    once=False,
                    dry_run=False,
                    repo_root=tmp_path,
                )

            self.assertEqual(rc, 0)
            self.assertEqual(len(sent_messages), 1)
            token, chat_id, text = sent_messages[0]
            self.assertEqual(token, "12345:secret_tg_token")
            self.assertEqual(chat_id, "99999")
            self.assertIn("abcdef1", text)
            self.assertIn("SUCCESS", text)
            self.assertIn("madhumangal-dev-arm64-v8a.apk", text)
            self.assertIn("madhumangal-dev-universal.apk", text)

    def test_watch_and_notify_failure_redacts_tokens(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            shared = tmp_path / ".shared"
            shared.mkdir()
            (shared / "notify.env").write_text(
                "TELEGRAM_BOT_TOKEN=11111:tg_secret_tok\nTELEGRAM_CHAT_ID=22222\n",
                encoding="utf-8",
            )
            sent_messages: list[str] = []

            def fake_get_json(url: str, token: str = "") -> dict:
                if "/actions/runs?" in url:
                    return {
                        "workflow_runs": [
                            {
                                "id": 202,
                                "status": "completed",
                                "conclusion": "failure",
                                "html_url": "https://github.com/Saurabhkumargoel/madhumangal/actions/runs/202",
                            }
                        ]
                    }
                if "/actions/runs/202/jobs" in url:
                    return {
                        "jobs": [
                            {
                                "id": 303,
                                "name": "build-apk",
                                "conclusion": "failure",
                                "steps": [{"name": "Run Gradle", "conclusion": "failure"}],
                            }
                        ]
                    }
                raise AssertionError(f"Unexpected URL: {url}")

            def fake_get_text(url: str, token: str = "") -> str:
                self.assertTrue(url.endswith("/actions/jobs/303/logs"))
                return "Error: auth failed with ghp_supersecret987654321\nTask :app:assembleDebug FAILED\n"

            def fake_send_tg(token: str, chat_id: str, text: str) -> dict:
                sent_messages.append(text)
                return {"ok": True}

            with (
                patch.dict(os.environ, {"GITHUB_TOKEN": "ghp_supersecret987654321"}),
                patch.object(mod, "github_get_json", side_effect=fake_get_json),
                patch.object(mod, "github_get_text", side_effect=fake_get_text),
                patch.object(mod, "send_telegram_message", side_effect=fake_send_tg),
            ):
                rc = mod.watch_and_notify(
                    repo="Saurabhkumargoel/madhumangal",
                    sha="deadbeef1234",
                    poll_sec=1,
                    timeout_sec=10,
                    once=False,
                    dry_run=False,
                    repo_root=tmp_path,
                )

            self.assertEqual(rc, 1)
            self.assertEqual(len(sent_messages), 1)
            msg = sent_messages[0]
            self.assertIn("FAILURE", msg)
            self.assertIn("build-apk: Run Gradle", msg)
            self.assertNotIn("ghp_supersecret987654321", msg)
            self.assertIn("[REDACTED]", msg)

    def test_once_in_progress_exits_without_sending(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)

            def fake_get_json(url: str, token: str = "") -> dict:
                return {"workflow_runs": [{"id": 404, "status": "in_progress", "conclusion": None}]}

            stdout = io.StringIO()
            with (
                patch.object(mod, "github_get_json", side_effect=fake_get_json),
                patch.object(mod, "send_telegram_message") as mock_tg,
                contextlib.redirect_stdout(stdout),
            ):
                rc = mod.watch_and_notify(
                    repo="Saurabhkumargoel/madhumangal",
                    sha="1234567890",
                    poll_sec=1,
                    timeout_sec=10,
                    once=True,
                    dry_run=True,
                    repo_root=tmp_path,
                )

            self.assertEqual(rc, 0)
            mock_tg.assert_not_called()
            self.assertIn("in_progress", stdout.getvalue())

    def test_main_resolves_head_sha_when_passed_head(self) -> None:
        with (
            patch.object(mod, "get_head_sha", return_value="deadbeef12345678") as mock_head,
            patch.object(mod, "watch_and_notify", return_value=0) as mock_watch,
        ):
            rc = mod.main(["--sha", "HEAD", "--once"])

        self.assertEqual(rc, 0)
        mock_head.assert_called_once()
        self.assertEqual(mock_watch.call_args.kwargs["sha"], "deadbeef12345678")

    def test_watch_and_notify_short_sha_prefix_matches_completed_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            shared = tmp_path / ".shared"
            shared.mkdir()
            (shared / "notify.env").write_text(
                "AG_TG_BOT_TOKEN=12345:secret_tg_token\nAG_TG_CHAT_ID=99999\n",
                encoding="utf-8",
            )
            sent_messages: list[tuple[str, str, str]] = []

            def fake_get_json(url: str, token: str = "") -> dict:
                if "/actions/runs?per_page=30" in url:
                    return {
                        "workflow_runs": [
                            {
                                "id": 500,
                                "head_sha": "0000000000000000000000000000000000000000",
                                "status": "completed",
                                "conclusion": "failure",
                                "html_url": "https://github.com/Saurabhkumargoel/madhumangal/actions/runs/500",
                            },
                            {
                                "id": 501,
                                "head_sha": "167ea3a13d8670b4e1e0ba322090e1ac24029d04",
                                "status": "completed",
                                "conclusion": "success",
                                "html_url": "https://github.com/Saurabhkumargoel/madhumangal/actions/runs/501",
                            },
                        ]
                    }
                if "/releases/tags/dev-latest" in url:
                    return {"assets": []}
                raise AssertionError(f"Unexpected URL: {url}")

            def fake_send_tg(token: str, chat_id: str, text: str) -> dict:
                sent_messages.append((token, chat_id, text))
                return {"ok": True}

            with (
                patch.dict(os.environ, {"GITHUB_TOKEN": "ghp_secret1234567890"}),
                patch.object(mod, "github_get_json", side_effect=fake_get_json),
                patch.object(mod, "send_telegram_message", side_effect=fake_send_tg),
            ):
                rc = mod.watch_and_notify(
                    repo="Saurabhkumargoel/madhumangal",
                    sha="167ea3a",
                    poll_sec=1,
                    timeout_sec=10,
                    once=False,
                    dry_run=False,
                    repo_root=tmp_path,
                )

            self.assertEqual(rc, 0)
            self.assertEqual(len(sent_messages), 1)
            self.assertIn("167ea3a", sent_messages[0][2])
            self.assertIn("SUCCESS", sent_messages[0][2])

    def test_get_github_token_zero_args_defaults_to_notify_env_and_git_credential(self) -> None:
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(mod, "load_env_file", return_value={"GITHUB_TOKEN": "ghp_from_notify_env"}) as mock_load,
        ):
            self.assertEqual(mod.get_github_token(), "ghp_from_notify_env")
            mock_load.assert_called_once()

        class _FakeProc:
            returncode = 0
            stdout = "protocol=https\nhost=github.com\nusername=x\npassword=ghp_from_git_cred\n"

        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(mod, "load_env_file", return_value={}),
            patch.object(mod.subprocess, "run", return_value=_FakeProc()),
        ):
            self.assertEqual(mod.get_github_token(), "ghp_from_git_cred")

    def test_watch_and_notify_non_success_conclusions_exit_nonzero(self) -> None:
        for conclusion in ("cancelled", "timed_out"):
            with self.subTest(conclusion=conclusion):
                with tempfile.TemporaryDirectory() as tmp:
                    tmp_path = Path(tmp)
                    shared = tmp_path / ".shared"
                    shared.mkdir()
                    (shared / "notify.env").write_text(
                        "AG_TG_BOT_TOKEN=12345:tg_tok\nAG_TG_CHAT_ID=99999\n",
                        encoding="utf-8",
                    )
                    sent_messages: list[str] = []

                    def fake_get_json(url: str, token: str = "") -> dict:
                        if "/actions/runs?" in url:
                            return {
                                "workflow_runs": [
                                    {
                                        "id": 777,
                                        "status": "completed",
                                        "conclusion": conclusion,
                                        "html_url": "https://github.com/Saurabhkumargoel/madhumangal/actions/runs/777",
                                    }
                                ]
                            }
                        if "/actions/runs/777/jobs" in url:
                            return {"jobs": []}
                        raise AssertionError(f"Unexpected URL: {url}")

                    with (
                        patch.object(mod, "github_get_json", side_effect=fake_get_json),
                        patch.object(mod, "send_telegram_message", side_effect=lambda _t, _c, text: sent_messages.append(text) or {"ok": True}),
                    ):
                        rc = mod.watch_and_notify(
                            repo="Saurabhkumargoel/madhumangal",
                            sha="abcdef123456",
                            poll_sec=1,
                            timeout_sec=10,
                            once=False,
                            dry_run=False,
                            repo_root=tmp_path,
                        )

                    self.assertEqual(rc, 1)
                    self.assertEqual(len(sent_messages), 1)
                    self.assertIn(conclusion.upper(), sent_messages[0])

    def test_watch_and_notify_handles_404_release_on_companion_repo(self) -> None:
        import urllib.error

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            shared = tmp_path / ".shared"
            shared.mkdir()
            (shared / "notify.env").write_text(
                "AG_TG_BOT_TOKEN=12345:secret_tg_token\nAG_TG_CHAT_ID=99999\n",
                encoding="utf-8",
            )
            sent_messages: list[str] = []

            def fake_get_json(url: str, token: str = "") -> dict:
                if "/actions/runs?" in url:
                    return {
                        "workflow_runs": [
                            {
                                "id": 888,
                                "status": "completed",
                                "conclusion": "success",
                                "html_url": "https://github.com/fossrevive/madhu-qr/actions/runs/888",
                            }
                        ]
                    }
                if "/releases/tags/dev-latest" in url:
                    raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
                raise AssertionError(f"Unexpected URL: {url}")

            with (
                patch.object(mod, "github_get_json", side_effect=fake_get_json),
                patch.object(mod, "send_telegram_message", side_effect=lambda _t, _c, text: sent_messages.append(text) or {"ok": True}),
            ):
                rc = mod.watch_and_notify(
                    repo="fossrevive/madhu-qr",
                    sha="72dda39da9ec67",
                    poll_sec=1,
                    timeout_sec=10,
                    once=False,
                    dry_run=False,
                    repo_root=tmp_path,
                )

            self.assertEqual(rc, 0)
            self.assertEqual(len(sent_messages), 1)
            self.assertIn("SUCCESS", sent_messages[0])
            self.assertNotIn("Missing APKs", sent_messages[0])


if __name__ == "__main__":
    unittest.main()
