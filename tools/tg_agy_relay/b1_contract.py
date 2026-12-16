"""Standing B1 always-push contract, fail-closed secret gate, and 3-part outcome helpers."""

from __future__ import annotations

import subprocess
from pathlib import Path

MAX_PUSH_FILE_BYTES = 5 * 1024 * 1024
_BLOCKED_PUSH_EXTS = frozenset({".p12", ".key", ".pem", ".jks", ".keystore"})
_BLOCKED_PUSH_NAMES = frozenset({"notify.env"})

B1_DELIVERY_CONTRACT_LINES: tuple[str, ...] = (
    "## B1 Delivery, Secret Gate & 3-Part Outcome Contract",
    "- **Zero local-only changes:** Always commit and push completed work to a feature branch (`feat/*` or `fix/*`, or `wip/<job_id>` on failure; never leave finished work local-only).",
    "- **Fail-closed secret pre-push gate:** Never stage or push `.p12`, `.key`, `.pem`, `notify.env`, `.shared/`, or any file `>5MB`.",
    "- **Cross-Repo Boundary (`BLOCKED_EXTERNAL_REPO`):** Never bypass, demote, or duplicate companion apps (`madhu-qr`, `madhu-assistant`, `madhu-stt`, `madhu-toggles`, `madhu-db-viewer`) inside `madhumangal`; halt immediately with `BLOCKED_EXTERNAL_REPO` if a bug/logcat belongs to another repo.",
    "- **3-Part Outcome Card:** End your summary with concise `✅ Done`, `🎯 Expect`, and `🚫 Do NOT Expect` bullets.",
    "- Follow `.agents/skills/telegram-ops-notify/SKILL.md`: report final PASS/FAIL cleanly to Telegram.",
)


def validate_push_safety(repo_dir: Path, max_file_bytes: int = MAX_PUSH_FILE_BYTES) -> tuple[bool, list[str]]:
    """Fail-closed pre-push gate blocking secrets, .shared/, and files >5MB."""
    root = Path(repo_dir)
    if not (root / ".git").exists():
        return False, ["Not a git repository (fail-closed)."]
    try:
        tracked = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
            cwd=str(root),
            capture_output=True,
            timeout=15,
            check=True,
        )
        staged = subprocess.run(
            ["git", "diff", "--cached", "--name-only", "-z"],
            cwd=str(root),
            capture_output=True,
            timeout=15,
            check=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, [f"Pre-push git inspection failed (fail-closed): {exc}"]

    candidates = set(tracked.stdout.split(b"\x00")) | set(staged.stdout.split(b"\x00"))
    violations: list[str] = []
    for raw in sorted(candidates):
        if not raw:
            continue
        rel = raw.decode("utf-8", errors="replace").replace("\\", "/")
        p = root / rel
        if ".shared" in rel.split("/"):
            violations.append(f"Blocked .shared/ path: {rel}")
            continue
        if p.name.lower() in _BLOCKED_PUSH_NAMES or p.suffix.lower() in _BLOCKED_PUSH_EXTS:
            violations.append(f"Blocked secret/cert file: {rel}")
            continue
        if p.is_file():
            try:
                if p.stat().st_size > max_file_bytes:
                    violations.append(f"Blocked oversized file (>{max_file_bytes // (1024 * 1024)}MB): {rel}")
            except OSError as exc:
                violations.append(f"Unreadable file (fail-closed): {rel} ({exc})")
    return (len(violations) == 0), violations


def extract_three_part_from_text(text: str) -> tuple[list[str], list[str], list[str]]:
    """Extract ✅ Done / 🎯 Expect / 🚫 Do NOT Expect bullets from agent output if present."""
    done: list[str] = []
    expect: list[str] = []
    not_expect: list[str] = []
    bucket: list[str] | None = None
    for raw in (text or "").splitlines():
        s = raw.strip()
        low = s.lower()
        if not s:
            continue
        if "✅" in s and "done" in low:
            bucket = done
        elif "🎯" in s and "expect" in low:
            bucket = expect
        elif ("🚫" in s or "do not expect" in low) and "expect" in low:
            bucket = not_expect
        elif bucket is not None and s.startswith(("-", "•", "*")):
            item = s.lstrip("-•* ").strip()
            if item and len(bucket) < 3:
                bucket.append(item[:160])
            continue
        else:
            if s.startswith("#"):
                bucket = None
            continue
        after = s.split(":", 1)[1].strip() if ":" in s else ""
        if after and len(bucket) < 3:
            bucket.append(after[:160])
    return done, expect, not_expect


def build_three_part_sections(
    *,
    ok: bool,
    branch: str = "",
    commit: str = "",
    health: str = "",
    done_items: list[str] | None = None,
    expect_items: list[str] | None = None,
    not_expect_items: list[str] | None = None,
    queued: bool = False,
) -> str:
    """Render concise ✅ Done / 🎯 Expect / 🚫 Do NOT Expect markdown sections."""
    done = [str(x).strip() for x in (done_items or []) if str(x).strip()]
    expect = [str(x).strip() for x in (expect_items or []) if str(x).strip()]
    not_expect = [str(x).strip() for x in (not_expect_items or []) if str(x).strip()]

    if not done:
        if queued:
            done = [f"Staged & queued task ({branch or 'worktree pending'})."]
        elif ok:
            done = [f"{health or 'Task passed'}" + (f" (`{commit[:40]}`)" if commit else "")]
        else:
            done = [f"{health or 'Task failed'}" + (f" on `{branch}`" if branch else "")]
    if not expect:
        if queued:
            expect = ["Worker execution + final PASS/FAIL card with batch quota delta."]
        elif ok:
            expect = [f"Changes committed & pushed on `{branch or 'feature branch'}` behind secret gate."]
        else:
            expect = [f"WIP/diagnostics captured on `{branch or 'wip branch'}`; check report before `/resume`."]
    if not not_expect:
        if queued:
            not_expect = ["No live `main` merge or Drive hot-swap before verification passes."]
        elif ok:
            not_expect = ["Do NOT expect unrequested `main` merge or `.shared/` secrets committed."]
        else:
            not_expect = ["Do NOT expect feature merge or green CI until failure is fixed."]

    return "\n".join([
        f"**✅ Done:** {'; '.join(done[:2])}",
        f"**🎯 Expect:** {'; '.join(expect[:2])}",
        f"**🚫 Do NOT Expect:** {'; '.join(not_expect[:2])}",
    ])
