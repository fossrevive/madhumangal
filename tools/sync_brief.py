#!/usr/bin/env python3
"""Generate a compact, redacted new-branch sync brief and manage .shared/responses/."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Callable

ROOT_DIR = Path(__file__).resolve().parent.parent
RESPONSES_DIR = ROOT_DIR / ".shared" / "responses"
DEFAULT_BRIDGE_DIR = Path(r"I:\My Drive\Madhumangal_Agent_Bridge")
DEFAULT_KEEP_RESPONSES = 30

_SECRET_PATTERNS = (
    re.compile(r"\b(?:ghp|gho|ghu|ghs|github_pat)_[A-Za-z0-9_]{12,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z\-_]{20,}\b"),
    re.compile(r"\b\d{8,12}:[A-Za-z0-9_-]{24,}\b"),
    re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
)


def redact_text(text: str) -> str:
    """Strip tokens, API keys, and email addresses from generated sync artifacts."""
    out = text
    for idx, pat in enumerate(_SECRET_PATTERNS):
        tag = "[REDACTED_EMAIL]" if idx == 3 else "[REDACTED_SECRET]"
        out = pat.sub(tag, out)
    return out


def _git_info(repo: Path) -> str:
    if not (repo / ".git").exists() and not (repo / ".git").is_file():
        return "missing"
    try:
        br = subprocess.check_output(
            ["git", "-C", str(repo), "rev-parse", "--abbrev-ref", "HEAD"],
            stderr=subprocess.DEVNULL, text=True, timeout=5,
        ).strip()
        sha = subprocess.check_output(
            ["git", "-C", str(repo), "rev-parse", "--short", "HEAD"],
            stderr=subprocess.DEVNULL, text=True, timeout=5,
        ).strip()
        dirty = len([
            l for l in subprocess.check_output(
                ["git", "-C", str(repo), "status", "--porcelain"],
                stderr=subprocess.DEVNULL, text=True, timeout=5,
            ).splitlines() if l.strip()
        ])
        return f"{br}@{sha}" + (f" ({dirty} dirty)" if dirty else " (clean)")
    except Exception:
        return "git-err"


def _read_version_props(repo_root: Path) -> str:
    vp = repo_root / "version.properties"
    if not vp.is_file():
        return "unknown"
    vals: dict[str, str] = {}
    for line in vp.read_text(encoding="utf-8", errors="replace").splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            vals[k.strip()] = v.strip()
    return f"{vals.get('VERSION_NAME', '?')} (code={vals.get('VERSION_CODE', '?')})"


def _list_bridge_queues(bridge_dir: Path) -> tuple[list[str], list[str]]:
    if not bridge_dir.exists():
        return [], []
    ops = sorted(p.name for p in (bridge_dir / "master_ops").glob("*.op.json")) if (bridge_dir / "master_ops").is_dir() else []
    outbox = sorted(p.name for p in (bridge_dir / "outbox").iterdir() if p.is_file()) if (bridge_dir / "outbox").is_dir() else []
    return ops[:8], outbox[:8]


def _scan_madhu_siblings(madhu_root: Path) -> list[str]:
    if not madhu_root.is_dir():
        return []
    lines = []
    for sub in sorted(madhu_root.iterdir()):
        if sub.is_dir() and ((sub / ".git").exists()):
            lines.append(f"- `{sub.name}`: {_git_info(sub)}")
    return lines


def build_sync_brief(
    repo_root: Path = ROOT_DIR,
    madhu_root: Path | None = None,
    bridge_dir: Path = DEFAULT_BRIDGE_DIR,
    responses_dir: Path = RESPONSES_DIR,
) -> str:
    """Build a compact <=50-line Markdown snapshot for instant branch/thread onboarding."""
    if madhu_root is None:
        madhu_root = repo_root.parent / "madhu"
    now_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    submodule_ok = (repo_root / "libs" / "madhu-contract" / "settings.gradle.kts").is_file()
    hb_path = repo_root / ".shared" / "live_heartbeat.json"
    hb_summary = "not found"
    if hb_path.is_file():
        try:
            hb = json.loads(hb_path.read_text(encoding="utf-8", errors="replace"))
            alive = [k for k, v in (hb.get("services_alive") or {}).items() if v]
            hb_summary = f"{hb.get('ts', '?')} | alive={','.join(alive) or 'none'}"
        except Exception:
            hb_summary = "unreadable"

    ops_q, outbox_q = _list_bridge_queues(bridge_dir)
    siblings = _scan_madhu_siblings(madhu_root)
    recent_resp = sorted(
        (p.name for p in responses_dir.glob("2*.md") if p.is_file()),
        reverse=True,
    )[:3] if responses_dir.is_dir() else []

    lines = [
        f"# Madhumangal Sync Snapshot ({now_str})",
        "",
        f"- **Repo (`madhumangal`):** `{_git_info(repo_root)}` | Version: `{_read_version_props(repo_root)}`",
        f"- **Contract Submodule (`libs/madhu-contract`):** `{'initialized' if submodule_ok else 'UNINITIALIZED (blocks Gradle)'}`",
        f"- **Daemon Heartbeat:** `{hb_summary}`",
        f"- **Bridge Queues:** `master_ops={ops_q or ['empty']}` | `outbox={outbox_q or ['empty']}`",
        f"- **Rules & Skills:** Use `.agents/skills/fast-lane/SKILL.md` (0 subagents) for `<=3` files; `dev-loop` only for Tier-2.",
        f"- **Response Offload:** Deep tables/audits live in `.shared/responses/<YYYYMMDD_HHMMSS>_<slug>.md` (recent: {recent_resp or ['none']}).",
    ]
    if siblings:
        lines.append("- **Sibling `fossrevive` Repos:**")
        lines.extend(f"  {s}" for s in siblings[:8])
    return redact_text("\n".join(lines) + "\n")


def move_to_archive(path: Path, archive_dir: Path | None = None) -> bool:
    """Move an obsolete file into an archive folder inside the project — never delete."""
    if not path.exists():
        return False
    stamp = dt.datetime.now().strftime("%Y%m%d")
    dest_dir = archive_dir or (path.parent.parent / "_archive" / stamp if path.parent.name == "responses" else path.parent / "_archive" / stamp)
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / path.name
    idx = 1
    while target.exists():
        target = dest_dir / f"{path.stem}_{idx}{path.suffix}"
        idx += 1
    os.replace(path, target)
    return True


def prune_responses(
    responses_dir: Path,
    keep: int = DEFAULT_KEEP_RESPONSES,
    archive_fn: Callable[[Path], bool] = move_to_archive,
) -> int:
    """Keep only newest `keep` timestamped response files; move older ones to _archive (never delete)."""
    if not responses_dir.is_dir() or keep < 1:
        return 0
    files = sorted(
        (p for p in responses_dir.glob("*.md") if p.is_file() and p.name != "LATEST_SYNC.md"),
        key=lambda p: p.name,
        reverse=True,
    )
    moved = 0
    for old in files[keep:]:
        if archive_fn(old):
            moved += 1
    return moved


def write_response_artifact(
    slug: str,
    body: str,
    responses_dir: Path = RESPONSES_DIR,
    keep: int = DEFAULT_KEEP_RESPONSES,
    archive_fn: Callable[[Path], bool] = move_to_archive,
) -> Path:
    """Write a redacted timestamped response file into .shared/responses/ and archive older entries."""
    responses_dir.mkdir(parents=True, exist_ok=True)
    clean_slug = re.sub(r"[^a-z0-9_-]+", "_", slug.strip().lower()).strip("_") or "response"
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    target = responses_dir / f"{stamp}_{clean_slug}.md"
    counter = 1
    while target.exists():
        target = responses_dir / f"{stamp}_{counter}_{clean_slug}.md"
        counter += 1
    tmp = target.with_suffix(".tmp")
    tmp.write_text(redact_text(body.rstrip() + "\n"), encoding="utf-8")
    os.replace(tmp, target)
    prune_responses(responses_dir, keep=keep, archive_fn=archive_fn)
    return target


def write_latest_sync(
    repo_root: Path = ROOT_DIR,
    responses_dir: Path = RESPONSES_DIR,
    madhu_root: Path | None = None,
    bridge_dir: Path = DEFAULT_BRIDGE_DIR,
) -> Path:
    responses_dir.mkdir(parents=True, exist_ok=True)
    target = responses_dir / "LATEST_SYNC.md"
    content = build_sync_brief(
        repo_root=repo_root,
        madhu_root=madhu_root,
        bridge_dir=bridge_dir,
        responses_dir=responses_dir,
    )
    tmp = target.with_suffix(".tmp")
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, target)
    return target


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Generate live branch sync brief & response archive")
    ap.add_argument("--quiet", action="store_true", help="Suppress stdout preview")
    ap.add_argument("--response-slug", default="", help="Archive stdin as timestamped response file")
    ap.add_argument("--keep", type=int, default=DEFAULT_KEEP_RESPONSES, help="Max archived responses")
    args = ap.parse_args(argv)

    if args.response_slug:
        text = sys.stdin.read()
        out_file = write_response_artifact(args.response_slug, text, keep=args.keep)
        if not args.quiet:
            print(out_file)

    latest = write_latest_sync()
    if not args.quiet:
        print(latest.read_text(encoding="utf-8"), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
