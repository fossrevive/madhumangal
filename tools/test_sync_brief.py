import tempfile
import unittest
from pathlib import Path

from tools import sync_brief


class SyncBriefTest(unittest.TestCase):
    def test_redacts_tokens_and_emails(self) -> None:
        raw = "token ghp_1234567890abcdef key AIzaSyD12345678901234567890 mail dev@example.org bot 123456789:AAH_abcdefghijklmnopqrstuvwxyz123"
        clean = sync_brief.redact_text(raw)
        self.assertNotIn("ghp_1234567890abcdef", clean)
        self.assertNotIn("AIzaSyD12345678901234567890", clean)
        self.assertNotIn("dev@example.org", clean)
        self.assertNotIn("AAH_abcdefghijklmnopqrstuvwxyz123", clean)

    def test_write_response_artifact_and_archive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            resp_dir = Path(tmp) / "responses"
            for idx in range(5):
                sync_brief.write_response_artifact(
                    f"step_{idx}",
                    f"content {idx} user@example.com",
                    responses_dir=resp_dir,
                    keep=3,
                )
            kept = [p for p in resp_dir.glob("*.md") if p.name != "LATEST_SYNC.md"]
            archived = list((Path(tmp) / "_archive").rglob("*.md"))
            self.assertEqual(len(kept), 3)
            self.assertEqual(len(archived), 2)
            self.assertNotIn("user@example.com", kept[0].read_text(encoding="utf-8"))

    def test_move_to_archive_missing_returns_false(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(sync_brief.move_to_archive(Path(tmp) / "nonexistent.txt"))

    def test_write_latest_sync_handles_missing_bridge(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            (root / "version.properties").write_text("VERSION_NAME=0.2.0\nVERSION_CODE=200\n", encoding="utf-8")
            resp_dir = root / ".shared" / "responses"
            out = sync_brief.write_latest_sync(
                repo_root=root,
                responses_dir=resp_dir,
                madhu_root=Path(tmp) / "missing_madhu",
                bridge_dir=Path(tmp) / "missing_bridge",
            )
            txt = out.read_text(encoding="utf-8")
            self.assertIn("0.2.0 (code=200)", txt)
            self.assertIn("UNINITIALIZED", txt)
            self.assertLessEqual(len(txt.splitlines()), 30)


if __name__ == "__main__":
    unittest.main()
