#!/usr/bin/env python3
"""Unit and bridge integration tests for the interactive 2-level /repo Telegram menu."""

from __future__ import annotations

import importlib.util
import io
import json
import py_compile
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
from pathlib import Path
from unittest import mock

TOOLS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_DIR.parent
CANDIDATE_V796 = REPO_ROOT / ".shared" / "ag_drive_bridge_v796_candidate.py"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from tg_agy_relay import (  # noqa: E402
    REPO_CHANNELS,
    REPO_COMMAND_SPEC,
    build_channel_actions_keyboard,
    build_channel_picker_keyboard,
    handle_repo_callback,
    render_repo_command,
)


def _load_v796_candidate():
    if not CANDIDATE_V796.is_file():
        return None
    spec = importlib.util.spec_from_file_location("ag_drive_bridge_v796_candidate", CANDIDATE_V796)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ag_drive_bridge_v796_candidate"] = mod
    spec.loader.exec_module(mod)
    return mod


class RepoMenuUnitTests(unittest.TestCase):
    def test_level1_channel_picker_buttons_and_limits(self) -> None:
        kb = build_channel_picker_keyboard()
        buttons = [btn for row in kb["inline_keyboard"] for btn in row]
        self.assertEqual(
            [(b["text"], b["callback_data"]) for b in buttons],
            [
                ("🧪 Dev (/dev/repo)", "repo:ch:dev"),
                ("🚀 Main (/repo)", "repo:ch:main"),
                ("🌙 Nightly (Obtainium)", "repo:ch:nightly"),
            ],
        )
        for btn in buttons:
            self.assertLessEqual(len(btn["callback_data"].encode("utf-8")), 64)

    def test_level2_action_keyboards_urls_and_telegram_button_safety(self) -> None:
        expected_urls = {
            "dev": "https://fossrevive.github.io/fdroid-repo/dev/repo",
            "main": "https://fossrevive.github.io/fdroid-repo/repo",
            "nightly": "https://github.com/fossrevive/madhumangal/releases",
        }
        for ch_key, url in expected_urls.items():
            self.assertEqual(REPO_CHANNELS[ch_key]["url"], url)
            kb = build_channel_actions_keyboard(ch_key)
            buttons = [btn for row in kb["inline_keyboard"] for btn in row]
            texts = [b["text"] for b in buttons]
            self.assertIn("📦 Obtainium", texts)
            self.assertIn("📋 Copy Link", texts)
            self.assertIn("🔗 Share Link", texts)
            self.assertIn("⬅️ Back to Channels", texts)
            if ch_key in ("dev", "main"):
                self.assertIn("📲 Add to F-Droid", texts)
            else:
                self.assertNotIn("📲 Add to F-Droid", texts)

            for b in buttons:
                if "url" in b:
                    self.assertTrue(b["url"].startswith("https://t.me/share/url?"))
                    self.assertNotIn("fdroidrepos://", b["url"])
                    parsed = urllib.parse.parse_qs(urllib.parse.urlparse(b["url"]).query)
                    self.assertEqual(parsed.get("url"), [url])
                if "callback_data" in b:
                    self.assertLessEqual(len(b["callback_data"].encode("utf-8")), 64)

    def test_callback_state_transitions(self) -> None:
        res_dev = handle_repo_callback("repo:ch:dev")
        self.assertTrue(res_dev.handled)
        self.assertIn("https://fossrevive.github.io/fdroid-repo/dev/repo", res_dev.edit_html or "")
        self.assertIsNotNone(res_dev.edit_reply_markup)

        res_fdroid = handle_repo_callback("repo:act:main:fdroid")
        self.assertTrue(res_fdroid.handled)
        self.assertIn("fdroidrepos://fossrevive.github.io/fdroid-repo/repo", res_fdroid.edit_html or "")
        self.assertIn("<code>https://fossrevive.github.io/fdroid-repo/repo</code>", res_fdroid.edit_html or "")

        res_obt = handle_repo_callback("repo:act:nightly:obtainium")
        self.assertTrue(res_obt.handled)
        self.assertIn("https://github.com/fossrevive/madhumangal/releases", res_obt.edit_html or "")
        self.assertIn("<code>nightly-*</code>", res_obt.edit_html or "")

        res_copy = handle_repo_callback("repo:act:dev:copy")
        self.assertTrue(res_copy.handled)
        self.assertIsNone(res_copy.edit_html)
        self.assertIn("<code>https://fossrevive.github.io/fdroid-repo/dev/repo</code>", res_copy.send_html or "")

        res_back = handle_repo_callback("repo:back")
        self.assertTrue(res_back.handled)
        self.assertEqual(res_back.edit_reply_markup, build_channel_picker_keyboard())

        self.assertFalse(handle_repo_callback("other:btn").handled)
        self.assertTrue(handle_repo_callback("repo:stale:xyz").handled)

    def test_plain_text_mode_for_lan_and_direct_subcommand(self) -> None:
        plain, markup = render_repo_command([], as_html=False)
        self.assertIsNone(markup)
        self.assertIn("https://fossrevive.github.io/fdroid-repo/dev/repo", plain)
        self.assertIn("https://fossrevive.github.io/fdroid-repo/repo", plain)
        self.assertIn("https://github.com/fossrevive/madhumangal/releases", plain)

        html_dev, markup_dev = render_repo_command(["dev"], as_html=True)
        self.assertIn("Dev Channel", html_dev)
        self.assertEqual(markup_dev, build_channel_actions_keyboard("dev"))


class BridgeRepoCommandIntegrationTests(unittest.TestCase):
    def _require_bridge(self):
        if not CANDIDATE_V796.is_file():
            self.skipTest("Missing .shared/ag_drive_bridge_v796_candidate.py (gitignored on CI)")
        py_compile.compile(str(CANDIDATE_V796), doraise=True)
        cand = _load_v796_candidate()
        assert cand is not None
        return cand

    def _make_state(self, bridge, root: Path):
        repo = root / "transcribe"
        (repo / ".git").mkdir(parents=True)
        (repo / ".shared").mkdir(parents=True)
        bdir = root / "bridge"
        (bdir / "outbox").mkdir(parents=True)
        return bridge.BridgeState(
            repo=repo,
            bridge_dir=bdir,
            notify_mode="summary",
            heartbeat_min=0,
            effort_mode="strict",
            max_workers=1,
        )

    def test_registry_help_and_two_level_callback_flow(self) -> None:
        bridge = self._require_bridge()
        self.assertEqual(bridge.BRIDGE_VERSION, "v7.9.6")
        reg_cmds = {c["command"] for c in bridge.COMMAND_REGISTRY}
        self.assertIn(REPO_COMMAND_SPEC["command"], reg_cmds)

        with tempfile.TemporaryDirectory() as tmp:
            state = self._make_state(bridge, Path(tmp))
            env = {"AG_TG_BOT_TOKEN": "tok", "AG_TG_CHAT_ID": "555"}

            help_index = bridge.handle_command(state, env, "/help", as_html=True)
            self.assertIn("/repo", help_index)
            self.assertLessEqual(len(help_index), 3600)
            self.assertIn("Help: /repo", bridge.handle_command(state, env, "/repo -h", as_html=True))
            self.assertIn("Dev", bridge.handle_command(state, env, "/repo", as_html=False))

            calls: list[tuple[str, dict]] = []

            def fake_tg_api(st, env_arg, token, method, payload=None, timeout=15):
                calls.append((method, payload or {}))
                return {"ok": True, "result": {"message_id": 42}}

            with mock.patch.object(bridge, "tg_api_call", side_effect=fake_tg_api):
                # 1. /repo sends Level-1 inline keyboard
                self.assertTrue(
                    bridge.process_telegram_update(
                        state, env, {"message": {"chat": {"id": "555"}, "message_id": 10, "text": "/repo"}},
                        "555", token="tok",
                    )
                )
                self.assertEqual(calls[-1][0], "sendMessage")
                self.assertEqual(calls[-1][1]["reply_markup"], build_channel_picker_keyboard())

                # 2. Tap Nightly -> editMessageText + answerCallbackQuery
                calls.clear()
                self.assertTrue(
                    bridge.process_telegram_update(
                        state, env,
                        {
                            "callback_query": {
                                "id": "cb-1",
                                "data": "repo:ch:nightly",
                                "message": {"message_id": 42, "chat": {"id": "555"}},
                            }
                        },
                        "555", token="tok",
                    )
                )
                self.assertEqual([m for m, _ in calls], ["editMessageText", "answerCallbackQuery"])
                self.assertEqual(calls[0][1]["message_id"], 42)
                self.assertEqual(calls[0][1]["reply_markup"], build_channel_actions_keyboard("nightly"))
                self.assertIn("nightly-*", calls[0][1]["text"])
                self.assertEqual(calls[1][1]["callback_query_id"], "cb-1")

                # 3. Tap Add to F-Droid on Dev -> editMessageText with fdroidrepos:// in text
                calls.clear()
                self.assertTrue(
                    bridge.process_telegram_update(
                        state, env,
                        {
                            "callback_query": {
                                "id": "cb-2",
                                "data": "repo:act:dev:fdroid",
                                "message": {"message_id": 42, "chat": {"id": "555"}},
                            }
                        },
                        "555", token="tok",
                    )
                )
                self.assertEqual([m for m, _ in calls], ["editMessageText", "answerCallbackQuery"])
                self.assertIn("fdroidrepos://fossrevive.github.io/fdroid-repo/dev/repo", calls[0][1]["text"])

                # 4. Tap Copy Link on Main -> sendMessage with clean <code>...</code> + answerCallbackQuery
                calls.clear()
                self.assertTrue(
                    bridge.process_telegram_update(
                        state, env,
                        {
                            "callback_query": {
                                "id": "cb-3",
                                "data": "repo:act:main:copy",
                                "message": {"message_id": 42, "chat": {"id": "555"}},
                            }
                        },
                        "555", token="tok",
                    )
                )
                self.assertEqual([m for m, _ in calls], ["sendMessage", "answerCallbackQuery"])
                self.assertIn("<code>https://fossrevive.github.io/fdroid-repo/repo</code>", calls[0][1]["text"])

                # 5. Tap Back to Channels -> editMessageText back to Level 1
                calls.clear()
                self.assertTrue(
                    bridge.process_telegram_update(
                        state, env,
                        {
                            "callback_query": {
                                "id": "cb-4",
                                "data": "repo:back",
                                "message": {"message_id": 42, "chat": {"id": "555"}},
                            }
                        },
                        "555", token="tok",
                    )
                )
                self.assertEqual([m for m, _ in calls], ["editMessageText", "answerCallbackQuery"])
                self.assertEqual(calls[0][1]["reply_markup"], build_channel_picker_keyboard())

                # 6. Unauthorized chat callback is rejected with zero API calls
                calls.clear()
                self.assertFalse(
                    bridge.process_telegram_update(
                        state, env,
                        {
                            "callback_query": {
                                "id": "cb-bad",
                                "data": "repo:ch:dev",
                                "message": {"message_id": 42, "chat": {"id": "999"}},
                            }
                        },
                        "555", token="tok",
                    )
                )
                self.assertEqual(calls, [])

                # 7. Existing command (/status) still works cleanly
                calls.clear()
                self.assertTrue(
                    bridge.process_telegram_update(
                        state, env, {"message": {"chat": {"id": "555"}, "message_id": 11, "text": "/status"}},
                        "555", token="tok",
                    )
                )
                self.assertEqual(calls[-1][0], "sendMessage")
                self.assertIn("Bridge", calls[-1][1]["text"])

    def test_edit_message_not_modified_and_allowed_updates_polling(self) -> None:
        bridge = self._require_bridge()
        with tempfile.TemporaryDirectory() as tmp:
            state = self._make_state(bridge, Path(tmp))
            env = {"AG_TG_BOT_TOKEN": "tok", "AG_TG_CHAT_ID": "555"}

            err = urllib.error.HTTPError(
                url="https://api.telegram.org/bot/editMessageText",
                code=400,
                msg="Bad Request",
                hdrs=None,
                fp=io.BytesIO(b'{"ok":false,"description":"Bad Request: message is not modified"}'),
            )
            with mock.patch.object(bridge, "tg_api_call", side_effect=err):
                self.assertTrue(bridge._edit_tg_message(state, env, "tok", "555", 42, "<b>same</b>"))

            seen_methods: list[str] = []

            def fake_poll_api(st, env_arg, token, method, payload=None, timeout=15):
                seen_methods.append(method)
                if method.startswith("getUpdates") and "timeout=1" in method:
                    st.stop_event.set()
                return {"ok": True, "result": []}

            with mock.patch.object(bridge, "tg_api_call", side_effect=fake_poll_api):
                t = bridge.start_telegram_listener(state, env, Path(__file__), poll_timeout=1)
                assert t is not None
                t.join(timeout=5)

            poll_calls = [m for m in seen_methods if m.startswith("getUpdates")]
            self.assertGreaterEqual(len(poll_calls), 2)
            for m in poll_calls:
                qs = urllib.parse.parse_qs(urllib.parse.urlparse(m).query)
                allowed = json.loads(qs["allowed_updates"][0])
                self.assertIn("message", allowed)
                self.assertIn("callback_query", allowed)


if __name__ == "__main__":
    unittest.main()
