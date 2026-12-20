#!/usr/bin/env python3
"""Lock-guarded CI auto-fix daemon for Madhumangal and tg-group-manager."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
from pathlib import Path
from typing import Any

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from agy_runner import run_agy  # noqa: E402
from telegram_format import extract_key_error_lines, format_status_card  # noqa: E402
from ci_watch_and_notify import (  # noqa: E402
    get_github_token,
    get_tg_creds,
    github_get_json,
    github_get_text,
    load_env_file,
    redact_secrets,
    send_telegram_message,
)

DEFAULT_REPOS = (
    "fossrevive/madhumangal",
    "Saurabhkumargoel/tg-group-manager",
)
DEFAULT_MAX_ATTEMPTS = 2
DEFAULT_POLL_SECONDS = 90
LOG_TAIL_CHARS = 6000


def is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        proc = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return str(pid) in proc.stdout
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def is_lock_active(lock_path: Path) -> bool:
    if not lock_path.exists():
        return False
    try:
        raw = lock_path.read_text(encoding="utf-8", errors="replace").strip()
        pid = int(raw.splitlines()[0].strip()) if raw else 0
    except (OSError, ValueError):
        return True
    if pid > 0 and not is_pid_alive(pid):
        lock_path.unlink(missing_ok=True)
        return False
    return True


def _has_master_ops_process() -> bool:
    """Timeout-safe check for a live master_ops process (psutil if available, else tasklist/CimInstance)."""
    try:
        import psutil  # type: ignore[import-not-found]
        for proc in psutil.process_iter(["name", "cmdline"]):
            try:
                name = str(proc.info.get("name") or "").lower()
                if "python" not in name and "agy" not in name:
                    continue
                cmdline = " ".join(str(x) for x in (proc.info.get("cmdline") or [])).lower()
                if "master_ops" in cmdline:
                    return True
            except Exception:
                continue
        return False
    except ImportError:
        pass
    except Exception:
        return False

    if os.name == "nt":
        # Prefer fast tasklist check first (never hangs like deprecated wmic).
        try:
            proc = subprocess.run(
                ["tasklist", "/V", "/FI", "IMAGENAME eq python.exe", "/FO", "CSV", "/NH"],
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
                stdin=subprocess.DEVNULL,
            )
            if "master_ops" in (proc.stdout or "").lower():
                return True
        except (subprocess.TimeoutExpired, subprocess.SubprocessError, OSError):
            return False
    return False


def is_master_ops_active(repo_root: Path) -> bool:
    shared_dir = repo_root / ".shared"
    for name in ("master_ops.lock", "agy.lock", "ci_autofix.lock"):
        if is_lock_active(shared_dir / name):
            return True
    master_lock = Path.home() / ".madhu_master" / "master_ops.lock"
    if is_lock_active(master_lock):
        return True
    if os.name == "nt":
        return _has_master_ops_process()
    return False


def acquire_lock(lock_path: Path) -> bool:
    if is_lock_active(lock_path):
        return False
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path.write_text(f"{os.getpid()}\n", encoding="utf-8")
    return True


def release_lock(lock_path: Path) -> None:
    lock_path.unlink(missing_ok=True)


def load_state(state_path: Path) -> dict[str, Any]:
    if not state_path.exists():
        return {"attempts": {}, "notified_green": []}
    try:
        return json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"attempts": {}, "notified_green": []}


def save_state(state_path: Path, state: dict[str, Any]) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")


def fetch_latest_run(repo: str, token: str) -> dict[str, Any] | None:
    url = f"https://api.github.com/repos/{repo}/actions/runs?per_page=1"
    data = github_get_json(url, token)
    runs = data.get("workflow_runs") or []
    return runs[0] if runs else None


def fetch_failed_job_logs(repo: str, run_id: int, token: str) -> tuple[str, str]:
    jobs_url = f"https://api.github.com/repos/{repo}/actions/runs/{run_id}/jobs"
    jobs_data = github_get_json(jobs_url, token)
    for job in jobs_data.get("jobs") or []:
        if job.get("conclusion") == "failure":
            job_id = job["id"]
            job_name = str(job.get("name") or job_id)
            logs_url = f"https://api.github.com/repos/{repo}/actions/jobs/{job_id}/logs"
            raw_log = github_get_text(logs_url, token)
            return job_name, raw_log[-LOG_TAIL_CHARS:]
    return "unknown-job", ""


def build_agy_prompt(repo: str, sha: str, job_name: str, log_tail: str) -> str:
    return (
        f"Fix the failing GitHub Actions CI job '{job_name}' for {repo} at commit {sha[:7]}.\n"
        "Scope: fix ONLY the CI failure shown below without modifying unrelated files or running Gradle locally.\n"
        f"Failed job log tail:\n```\n{log_tail}\n```"
    )


def invoke_agy(repo_dir: Path, prompt: str, agy_bin: str = "agy") -> int:
    return run_agy(repo_dir, prompt, agy_bin=agy_bin, timeout=900).returncode


def run_local_gates(repo_dir: Path, py_exe: str) -> tuple[bool, str]:
    fdroid = repo_dir / "tools" / "check_fdroid_compliance.py"
    static = repo_dir / "tools" / "check_static_gates.py"
    commands: list[list[str]] = []
    if fdroid.exists() and static.exists():
        commands.append([py_exe, str(fdroid)])
        commands.append([py_exe, str(static)])
    else:
        commands.append([py_exe, "-m", "ruff", "check", "."])
        commands.append([py_exe, "-m", "pytest"])

    for cmd in commands:
        proc = subprocess.run(cmd, cwd=str(repo_dir), capture_output=True, text=True, timeout=300, check=False)
        if proc.returncode != 0:
            detail = (proc.stdout + "\n" + proc.stderr).strip()[-1000:]
            return False, f"Gate failed ({' '.join(cmd)}): {detail}"
    return True, "All local gates passed"


def git_commit_and_push(repo_dir: Path, repo: str, sha: str) -> bool:
    status = subprocess.run(["git", "status", "--porcelain"], cwd=str(repo_dir), capture_output=True, text=True, check=False)
    if not status.stdout.strip():
        return False
    subprocess.run(["git", "add", "-A"], cwd=str(repo_dir), check=True)
    subprocess.run(["git", "commit", "-m", f"fix(ci): auto-fix {repo} {sha[:7]}"], cwd=str(repo_dir), check=True)
    subprocess.run(["git", "push", "origin", "HEAD"], cwd=str(repo_dir), check=True)
    return True


def notify(tg_token: str, tg_chat_id: str, message: str, secrets: list[str]) -> None:
    if tg_token and tg_chat_id:
        send_telegram_message(tg_token, tg_chat_id, redact_secrets(message, secrets))


def process_repo(
    repo: str,
    repo_dir: Path,
    gh_token: str,
    tg_token: str,
    tg_chat_id: str,
    state: dict[str, Any],
    max_attempts: int,
    py_exe: str,
    agy_bin: str,
) -> str:
    run = fetch_latest_run(repo, gh_token)
    if not run:
        return "no_runs"
    status = run.get("status")
    conclusion = run.get("conclusion")
    sha = str(run.get("head_sha") or "")
    run_id = int(run["id"])
    secrets = [gh_token, tg_token]

    if status != "completed":
        return f"in_progress:{sha[:7]}"

    if conclusion == "success":
        green_key = f"{repo}@{sha}"
        if green_key not in state["notified_green"]:
            msg = format_status_card(
                "PASS",
                "CI Green",
                fields=[
                    ("Repo", repo),
                    ("Commit", sha[:7]),
                    ("Branch", str(run.get("head_branch") or "")),
                ],
                sections=["APK and checks are green."],
                links=[("View Run", str(run.get("html_url") or ""))],
            )
            notify(tg_token, tg_chat_id, msg, secrets)
            state["notified_green"].append(green_key)
        return f"green:{sha[:7]}"

    if conclusion != "failure":
        return f"ignored:{conclusion}"

    attempt_key = f"{repo}@{sha}"
    attempts = int(state["attempts"].get(attempt_key, 0))
    if attempts >= max_attempts:
        msg = format_status_card(
            "HALT",
            "CI Auto-Fix Retry Cap",
            fields=[
                ("Repo", repo),
                ("Commit", sha[:7]),
                ("Attempts", str(max_attempts)),
            ],
            links=[("View Run", str(run.get("html_url") or ""))],
            next_action="Manual intervention required (retry cap reached).",
        )
        notify(
            tg_token,
            tg_chat_id,
            msg,
            secrets,
        )
        return f"retry_cap:{sha[:7]}"

    job_name, log_tail = fetch_failed_job_logs(repo, run_id, gh_token)
    prompt = build_agy_prompt(repo, sha, job_name, log_tail)
    state["attempts"][attempt_key] = attempts + 1
    rc = invoke_agy(repo_dir, prompt, agy_bin=agy_bin)
    if rc != 0:
        return f"agy_failed:{rc}"

    ok, gate_msg = run_local_gates(repo_dir, py_exe)
    if not ok:
        msg = format_status_card(
            "FAIL",
            "CI Auto-Fix Gate Failed",
            fields=[
                ("Repo", repo),
                ("Commit", sha[:7]),
                ("Job", job_name),
            ],
            error_lines=extract_key_error_lines(gate_msg, max_lines=6),
            next_action="Fix local gate failure before pushing.",
        )
        notify(tg_token, tg_chat_id, msg, secrets)
        return f"gate_failed:{sha[:7]}"

    pushed = git_commit_and_push(repo_dir, repo, sha)
    return f"pushed:{sha[:7]}" if pushed else f"no_changes:{sha[:7]}"


def resolve_tg_repo_root(repo_root: Path, explicit_tg_root: str = "") -> Path:
    if explicit_tg_root:
        explicit_path = Path(explicit_tg_root).resolve()
        if explicit_path.exists():
            return explicit_path
    candidates = (
        repo_root.parent / "madhu" / "tg-group-manager",
        repo_root.parent / "tg-group-manager",
    )
    for candidate in candidates:
        if candidate.exists():
            return candidate.resolve()
    return candidates[0].resolve()


def format_http_error(exc: urllib.error.HTTPError) -> str:
    """Format HTTPError with status code and host for actionable diagnostics."""
    url = exc.geturl() or getattr(exc, "url", "") or ""
    host = urllib.parse.urlparse(url).hostname or "unknown-host"
    return f"error:HTTPError:{exc.code}:{host}"


def run_cycle(args: argparse.Namespace) -> dict[str, str]:
    repo_root = Path(args.repo_root).resolve()
    lock_path = repo_root / ".shared" / "ci_autofix.lock"
    if is_master_ops_active(repo_root) or not acquire_lock(lock_path):
        return {"status": "skipped_locked"}

    try:
        env = load_env_file(repo_root / ".env")
        gh_token = get_github_token(env)
        tg_token, tg_chat_id = get_tg_creds(env)
        state_path = repo_root / ".shared" / "ci_autofix_state.json"
        state = load_state(state_path)
        repo_dirs = {
            "fossrevive/madhumangal": repo_root,
            "Saurabhkumargoel/tg-group-manager": resolve_tg_repo_root(repo_root, args.tg_repo_root),
        }
        results: dict[str, str] = {}
        for repo in args.repos:
            rdir = repo_dirs.get(repo, repo_root)
            if not rdir.exists():
                results[repo] = "missing_repo_dir"
                continue
            try:
                results[repo] = process_repo(
                    repo, rdir, gh_token, tg_token, tg_chat_id, state, args.max_attempts, args.python_exe, args.agy_bin
                )
            except urllib.error.HTTPError as exc:
                results[repo] = format_http_error(exc)
            except (urllib.error.URLError, subprocess.SubprocessError, OSError) as exc:
                results[repo] = f"error:{type(exc).__name__}"
        save_state(state_path, state)
        return results
    finally:
        release_lock(lock_path)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Lock-guarded CI auto-fix daemon")
    parser.add_argument("--repo-root", default=str(TOOLS_DIR.parent))
    parser.add_argument("--tg-repo-root", default="")
    parser.add_argument("--repos", nargs="+", default=list(DEFAULT_REPOS))
    parser.add_argument("--max-attempts", type=int, default=DEFAULT_MAX_ATTEMPTS)
    parser.add_argument("--interval", type=int, default=DEFAULT_POLL_SECONDS)
    parser.add_argument("--python-exe", default=sys.executable)
    parser.add_argument("--agy-bin", default="agy")
    parser.add_argument("--once", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    while True:
        res = run_cycle(args)
        print(json.dumps(res), flush=True)
        if args.once:
            return 0
        time.sleep(args.interval)


if __name__ == "__main__":
    raise SystemExit(main())
