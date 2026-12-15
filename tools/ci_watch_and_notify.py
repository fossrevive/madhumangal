#!/usr/bin/env python3
"""Lightweight standalone CI watcher and Telegram notifier for Madhumangal."""

from __future__ import annotations

import argparse
import json
import os
import re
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

from http_client import request_json, request_text  # noqa: E402
from telegram_format import (  # noqa: E402
    extract_key_error_lines,
    format_status_card,
    strip_html_tags,
    truncate_html,
)

DEFAULT_REPO = "fossrevive/madhumangal"
TARGET_APKS = ("madhumangal-dev-arm64-v8a.apk", "madhumangal-dev-universal.apk")


def load_env_file(env_path: Path) -> dict[str, str]:
    data: dict[str, str] = {}
    if not env_path.exists():
        return data
    raw_bytes = env_path.read_bytes()
    if raw_bytes.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = raw_bytes.decode("utf-16", errors="replace")
    else:
        text = raw_bytes.decode("utf-8-sig", errors="replace")
    for raw in text.splitlines():
        line = raw.strip().lstrip("\ufeff")
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        data[k.strip().lstrip("\ufeff")] = v.strip().strip('"').strip("'")
    return data


def get_tg_creds(env: dict[str, str]) -> tuple[str, str]:
    token = (
        env.get("AG_TG_BOT_TOKEN")
        or env.get("TELEGRAM_BOT_TOKEN")
        or os.environ.get("AG_TG_BOT_TOKEN")
        or os.environ.get("TELEGRAM_BOT_TOKEN")
        or ""
    ).strip()
    chat_id = str(
        env.get("AG_TG_CHAT_ID")
        or env.get("TELEGRAM_CHAT_ID")
        or os.environ.get("AG_TG_CHAT_ID")
        or os.environ.get("TELEGRAM_CHAT_ID")
        or ""
    ).strip()
    return token, chat_id


def get_github_token(env: dict[str, str] | None = None) -> str:
    if env is None:
        repo_root = Path(__file__).resolve().parent.parent
        env = load_env_file(repo_root / ".shared" / "notify.env")
    token = (
        env.get("GITHUB_TOKEN")
        or env.get("GH_TOKEN")
        or os.environ.get("GITHUB_TOKEN")
        or os.environ.get("GH_TOKEN")
        or ""
    ).strip()
    if token:
        return token
    try:
        proc = subprocess.run(
            ["git", "credential", "fill"],
            input="protocol=https\nhost=github.com\n\n",
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if proc.returncode == 0:
            for line in proc.stdout.splitlines():
                if line.startswith("password="):
                    return line.split("=", 1)[1].strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


def get_head_sha(repo_root: Path) -> str:
    proc = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    )
    return proc.stdout.strip()


def redact_secrets(text: str, secrets: list[str] | None = None) -> str:
    cleaned = text
    for secret in secrets or []:
        if secret:
            cleaned = cleaned.replace(secret, "[REDACTED]")
    cleaned = re.sub(r"gh[pousr]_[A-Za-z0-9_]{10,}", "[REDACTED]", cleaned)
    cleaned = re.sub(r"github_pat_[A-Za-z0-9_]{10,}", "[REDACTED]", cleaned)
    cleaned = re.sub(r"bot\d+:[A-Za-z0-9_-]{10,}", "bot[REDACTED]", cleaned)
    return cleaned


def github_get_json(url: str, token: str = "") -> dict[str, Any]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "madhumangal-ci-watch",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return request_json(url, headers=headers, timeout=30)


def github_get_text(url: str, token: str = "") -> str:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "madhumangal-ci-watch",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return request_text(url, headers=headers, timeout=30)


def send_telegram_message(token: str, chat_id: str, text: str) -> dict[str, Any]:
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    safe_html = truncate_html(text)
    try:
        res = request_json(
            url,
            method="POST",
            payload={
                "chat_id": chat_id,
                "text": safe_html,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
            timeout=20,
        )
        if res.get("ok", True):
            return res
    except urllib.error.HTTPError as exc:
        if exc.code != 400:
            raise
    return request_json(
        url,
        method="POST",
        payload={
            "chat_id": chat_id,
            "text": strip_html_tags(safe_html)[:3900],
            "disable_web_page_preview": True,
        },
        timeout=20,
    )


def format_success_message(repo: str, sha: str, run: dict[str, Any], release: dict[str, Any]) -> str:
    short_sha = sha[:7]
    conclusion = str(run.get("conclusion") or "success").upper()
    branch = str(run.get("head_branch") or "").strip()
    job_name = str(run.get("name") or "").strip()
    assets = release.get("assets") or []
    asset_urls = {
        a.get("name"): a.get("browser_download_url")
        for a in assets
        if a.get("name") in TARGET_APKS and a.get("browser_download_url")
    }
    fields: list[tuple[str, str]] = [("Repo", repo), ("Commit", short_sha)]
    if branch:
        fields.append(("Branch", branch))
    if job_name:
        fields.append(("Job", job_name))

    links: list[tuple[str, str]] = []
    run_url = str(run.get("html_url") or "").strip()
    if run_url:
        links.append(("View Run", run_url))
    missing_apks: list[str] = []
    for name in TARGET_APKS:
        if name in asset_urls:
            links.append((name, str(asset_urls[name])))
        else:
            missing_apks.append(name)

    sections = []
    if missing_apks and (repo.endswith("/madhumangal") or bool(assets)):
        sections.append("<b>Missing APKs:</b> " + ", ".join(missing_apks))

    return format_status_card(
        "PASS",
        f"CI {conclusion}",
        fields=fields,
        sections=sections,
        links=links,
    )


def format_failure_message(
    repo: str,
    sha: str,
    run: dict[str, Any],
    jobs: list[dict[str, Any]],
    log_excerpt: str,
    secrets: list[str] | None = None,
) -> str:
    short_sha = sha[:7]
    conclusion = str(run.get("conclusion") or "failure").upper()
    branch = str(run.get("head_branch") or "").strip()
    failed_steps: list[str] = []
    for job in jobs:
        if job.get("conclusion") == "failure":
            job_name = job.get("name", "job")
            steps = [
                s.get("name", "step")
                for s in (job.get("steps") or [])
                if s.get("conclusion") == "failure"
            ]
            if steps:
                failed_steps.append(f"{job_name}: {', '.join(steps)}")
            else:
                failed_steps.append(job_name)

    fields: list[tuple[str, str]] = [("Repo", repo), ("Commit", short_sha)]
    if branch:
        fields.append(("Branch", branch))
    if failed_steps:
        fields.append(("Job", " | ".join(failed_steps)))

    redacted_log = redact_secrets(log_excerpt or "", secrets)
    error_lines = extract_key_error_lines(redacted_log, max_lines=6)
    links: list[tuple[str, str]] = []
    run_url = str(run.get("html_url") or "").strip()
    if run_url:
        links.append(("View Run", run_url))

    return format_status_card(
        "FAIL",
        f"CI {conclusion}",
        fields=fields,
        error_lines=error_lines,
        links=links,
        next_action="Inspect failed job logs and push a targeted fix.",
    )


def fetch_failure_details(
    repo: str, run_id: int, token: str
) -> tuple[list[dict[str, Any]], str]:
    jobs_url = f"https://api.github.com/repos/{repo}/actions/runs/{run_id}/jobs"
    jobs_data = github_get_json(jobs_url, token)
    jobs = jobs_data.get("jobs") or []
    log_excerpt = ""
    for job in jobs:
        if job.get("conclusion") == "failure" and job.get("id"):
            log_url = f"https://api.github.com/repos/{repo}/actions/jobs/{job['id']}/logs"
            try:
                log_excerpt = github_get_text(log_url, token)
            except urllib.error.HTTPError:
                log_excerpt = ""
            break
    return jobs, log_excerpt


def watch_and_notify(
    repo: str,
    sha: str,
    poll_sec: int,
    timeout_sec: int,
    once: bool,
    dry_run: bool,
    repo_root: Path,
) -> int:
    env = load_env_file(repo_root / ".shared" / "notify.env")
    tg_token, tg_chat_id = get_tg_creds(env)
    gh_token = get_github_token(env)
    secrets = [tg_token, gh_token]

    deadline = time.monotonic() + timeout_sec
    is_full_sha = len(sha) >= 40
    runs_url = (
        f"https://api.github.com/repos/{repo}/actions/runs"
        f"?head_sha={urllib.parse.quote(sha)}&per_page=10"
        if is_full_sha
        else f"https://api.github.com/repos/{repo}/actions/runs?per_page=30"
    )

    while True:
        data = github_get_json(runs_url, gh_token)
        raw_runs = data.get("workflow_runs") or []
        if is_full_sha:
            runs = raw_runs
        else:
            sha_prefix = sha.lower()
            runs = [
                r
                for r in raw_runs
                if not r.get("head_sha")
                or str(r.get("head_sha")).lower().startswith(sha_prefix)
            ]
        if runs:
            run = runs[0]
            status = run.get("status", "")
            conclusion = run.get("conclusion")
            if status == "completed":
                if conclusion == "success":
                    release_url = f"https://api.github.com/repos/{repo}/releases/tags/dev-latest"
                    try:
                        release = github_get_json(release_url, gh_token)
                    except urllib.error.HTTPError as exc:
                        if exc.code == 404:
                            release = {}
                        else:
                            raise
                    msg = format_success_message(repo, sha, run, release)
                else:
                    jobs, log_excerpt = fetch_failure_details(repo, int(run["id"]), gh_token)
                    msg = format_failure_message(repo, sha, run, jobs, log_excerpt, secrets)

                if dry_run:
                    print(msg)
                    return 0 if conclusion == "success" else 1
                if not tg_token or not tg_chat_id:
                    print("Telegram credentials not configured; skipping send.", file=sys.stderr)
                    print(msg)
                    return 1
                send_telegram_message(tg_token, tg_chat_id, msg)
                print(f"Sent Telegram notification for {sha[:7]} ({conclusion}).")
                return 0 if conclusion == "success" else 1

        if once:
            state_desc = runs[0].get("status", "unknown") if runs else "no runs found"
            print(f"CI status for {sha[:7]}: {state_desc}")
            return 0

        if time.monotonic() >= deadline:
            print(f"Timed out after {timeout_sec}s waiting for {sha[:7]}.", file=sys.stderr)
            return 1

        time.sleep(poll_sec)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Watch GitHub Actions CI and notify Telegram.")
    parser.add_argument("--repo", default=DEFAULT_REPO, help="GitHub owner/repo")
    parser.add_argument("--sha", default="", help="Commit SHA (default: current HEAD)")
    parser.add_argument("--poll-sec", type=int, default=20, help="Poll interval in seconds")
    parser.add_argument("--timeout-sec", type=int, default=600, help="Timeout in seconds")
    parser.add_argument("--once", action="store_true", help="Check once and exit")
    parser.add_argument("--dry-run", action="store_true", help="Print message instead of sending")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    repo_root = Path(__file__).resolve().parent.parent
    raw_sha = args.sha.strip()
    sha = get_head_sha(repo_root) if (not raw_sha or raw_sha.upper() == "HEAD") else raw_sha
    return watch_and_notify(
        repo=args.repo,
        sha=sha,
        poll_sec=args.poll_sec,
        timeout_sec=args.timeout_sec,
        once=args.once,
        dry_run=args.dry_run,
        repo_root=repo_root,
    )


if __name__ == "__main__":
    raise SystemExit(main())
