"""Persistent compact Job ID registry, lifecycle tracker, and Drive inbox fallback lookup."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import threading
from pathlib import Path
from typing import Any

DEFAULT_BRIDGE_INBOX = Path(r"I:\My Drive\Madhumangal_Agent_Bridge\inbox")
_HEX6_SUFFIX_RE = re.compile(r"_([0-9a-fA-F]{6})$")
_JOB_ID_PREFIX_RE = re.compile(r"^j-([0-9a-fA-F]{6})$", re.IGNORECASE)

_STATUS_ICONS = {
    "QUEUED": "🚀",
    "RUNNING": "⚙️",
    "PASS": "✅",
    "DRY_RUN": "🧪",
    "FAILED": "❌",
    "KILLED": "💀",
}


def now_utc_iso() -> str:
    """Return current UTC timestamp in ISO-8601 seconds precision."""
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def normalize_job_status(status: str, exit_code: int | None = None, kill_reason: str = "") -> str:
    """Normalize arbitrary status/exit_code into QUEUED|RUNNING|PASS|FAILED|KILLED|DRY_RUN."""
    if kill_reason:
        return "KILLED"
    raw = (status or "").strip().upper()
    if raw in ("KILLED", "KILL", "TERMINATED", "CANCELLED", "TIMEOUT"):
        return "KILLED"
    if raw in ("QUEUED", "PENDING"):
        return "QUEUED"
    if raw in ("RUNNING", "IN_PROGRESS", "ACTIVE"):
        return "RUNNING"
    if raw == "DRY_RUN":
        return "DRY_RUN"
    if raw in ("PASS", "PASSED", "OK", "SUCCESS", "GREEN"):
        return "PASS"
    if raw in ("FAIL", "FAILED", "ERROR", "RED"):
        return "FAILED"
    if exit_code is not None:
        return "PASS" if int(exit_code) == 0 else "FAILED"
    return "QUEUED"


def status_icon(status: str) -> str:
    """Return compact emoji icon for a normalized job status."""
    return _STATUS_ICONS.get(normalize_job_status(status), "•")


def format_elapsed(elapsed_sec: float | int | None) -> str:
    """Render elapsed seconds concisely (e.g. 42s, 3m 12s, 1h 05m)."""
    if elapsed_sec is None:
        return "-"
    try:
        secs = max(0, int(round(float(elapsed_sec))))
    except (TypeError, ValueError):
        return "-"
    if secs < 60:
        return f"{secs}s"
    mins, rem_s = divmod(secs, 60)
    if mins < 60:
        return f"{mins}m {rem_s:02d}s" if rem_s else f"{mins}m"
    hours, rem_m = divmod(mins, 60)
    return f"{hours}h {rem_m:02d}m"


def make_job_id(task_id: str, existing_jobs: dict[str, dict[str, Any]] | None = None) -> str:
    """Derive a deterministic, collision-safe compact Job ID like J-43847a."""
    clean = str(task_id or "").strip() or "unknown"
    existing = existing_jobs or {}
    for job_id, rec in existing.items():
        if isinstance(rec, dict) and rec.get("task_id") == clean:
            return str(job_id)

    m = _HEX6_SUFFIX_RE.search(clean)
    base_hex = m.group(1).lower() if m else hashlib.sha256(clean.encode("utf-8")).hexdigest()[:6]
    candidate = f"J-{base_hex}"
    salt = 1
    while candidate in existing and existing[candidate].get("task_id") != clean:
        alt_hex = hashlib.sha256(f"{clean}#{salt}".encode("utf-8")).hexdigest()[:6]
        candidate = f"J-{alt_hex}"
        salt += 1
    return candidate


def _empty_job_record(job_id: str, task_id: str) -> dict[str, Any]:
    return {
        "job_id": job_id, "task_id": task_id, "project": "madhumangal", "branch": "", "commit": "",
        "effort": "medium", "status": "QUEUED", "exit_code": None, "started_at": "", "finished_at": "",
        "elapsed_sec": None, "summary": "", "report_path": "",
        "done_items": [], "expect_items": [], "not_expect_items": [],
    }


def _clean_items(items: list[str] | tuple[str, ...] | None) -> list[str]:
    return [str(x).strip() for x in (items or []) if str(x).strip()][:5]


def _parse_report_markdown(path: Path) -> dict[str, Any]:
    """Extract job metadata and concise summary from report_*.md or master_report_*.md."""
    text = path.read_text(encoding="utf-8", errors="replace")
    fname = path.name
    m_tid = re.search(r"\*\*Task ID:\*\*\s*`([^`]+)`", text)
    if m_tid:
        task_id = m_tid.group(1).strip()
    else:
        m_fn = re.match(r"^(?:master_)?report_\d{8}_\d{6}_(.+)\.md$", fname)
        task_id = m_fn.group(1) if m_fn else path.stem

    def _grab(label: str) -> str:
        m = re.search(rf"\*\*{re.escape(label)}:\*\*\s*`?([^`\n|]+)`?", text)
        return m.group(1).strip() if m else ""

    exit_code: int | None = None
    m_exit = re.search(r"\*\*Exit(?: Code)?:\*\*\s*`?(-?\d+)`?", text) or re.search(r"\brc=(-?\d+)\b", text)
    if m_exit:
        exit_code = int(m_exit.group(1))
    elif "PASS" in text[:800].upper() or "GREEN" in text[:800].upper():
        exit_code = 0
    elif "FAIL" in text[:800].upper():
        exit_code = 1

    m_dur = re.search(r"\((\d+)m\)", text[:1200])
    elapsed_sec = int(m_dur.group(1)) * 60 if m_dur else None
    summary = _grab("App Health")
    if not summary:
        for ln in text.splitlines():
            s = ln.strip()
            if s and not s.startswith(("#", "- **", "```")) and len(s) > 4:
                summary = s[:240]
                break
    rec = _empty_job_record(make_job_id(task_id), task_id)
    rec.update({
        "project": _grab("Project") or "madhumangal",
        "branch": _grab("Branch"),
        "commit": _grab("Last Commit") or _grab("Commit"),
        "effort": _grab("Effort") or "-",
        "status": normalize_job_status("", exit_code=exit_code),
        "exit_code": exit_code,
        "elapsed_sec": elapsed_sec,
        "summary": summary or f"Historical report: {fname}",
        "report_path": f"inbox/{fname}",
    })
    return rec


class JobRegistry:
    """Thread-safe atomic Job ID index backed by .shared/job_index.json."""

    def __init__(self, index_path: Path, *, inbox_dir: Path | None = DEFAULT_BRIDGE_INBOX, max_entries: int = 500) -> None:
        self.index_path = Path(index_path)
        self.inbox_dir = Path(inbox_dir) if inbox_dir is not None else None
        self.max_entries = max(20, int(max_entries))
        self._lock = threading.RLock()

    def _load(self) -> dict[str, Any]:
        if not self.index_path.is_file():
            return {"version": 1, "jobs": {}}
        try:
            data = json.loads(self.index_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("jobs"), dict):
                return data
        except (OSError, ValueError):
            pass
        return {"version": 1, "jobs": {}}

    def _save(self, payload: dict[str, Any]) -> None:
        jobs = payload.get("jobs") or {}
        if len(jobs) > self.max_entries:
            ordered = sorted(jobs.items(), key=lambda kv: (kv[1].get("finished_at") or kv[1].get("started_at") or "", kv[0]))
            payload["jobs"] = dict(ordered[-self.max_entries :])
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.index_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, self.index_path)

    def _ensure_job(self, jobs: dict[str, dict[str, Any]], task_id: str) -> tuple[str, dict[str, Any]]:
        job_id = make_job_id(task_id, jobs)
        rec = dict(jobs.get(job_id) or _empty_job_record(job_id, task_id))
        rec["job_id"] = job_id
        rec["task_id"] = task_id
        return job_id, rec

    def record_queued(
        self, task_id: str, *, project: str = "madhumangal", effort: str = "medium",
        branch: str = "", summary: str = "", status: str = "QUEUED", exit_code: int | None = None,
    ) -> dict[str, Any]:
        """Register or update a newly queued/submitted job and return its record."""
        with self._lock:
            data = self._load()
            jobs = data["jobs"]
            job_id, rec = self._ensure_job(jobs, task_id)
            rec["project"] = project or rec["project"]
            rec["effort"] = effort or rec["effort"]
            if branch:
                rec["branch"] = branch
            if summary:
                rec["summary"] = summary
            rec["status"] = normalize_job_status(status, exit_code=exit_code)
            if exit_code is not None:
                rec["exit_code"] = int(exit_code)
            if not rec["started_at"]:
                rec["started_at"] = now_utc_iso()
            jobs[job_id] = rec
            self._save(data)
            return dict(rec)

    def mark_running(self, task_id: str, *, project: str = "", effort: str = "", branch: str = "", started_at: str = "") -> dict[str, Any]:
        """Transition a job to RUNNING when worker execution starts."""
        with self._lock:
            data = self._load()
            jobs = data["jobs"]
            job_id, rec = self._ensure_job(jobs, task_id)
            for k, v in (("project", project), ("effort", effort), ("branch", branch)):
                if v:
                    rec[k] = v
            rec["status"] = "RUNNING"
            rec["started_at"] = started_at or rec.get("started_at") or now_utc_iso()
            jobs[job_id] = rec
            self._save(data)
            return dict(rec)

    def record_completion(
        self, task_id: str, *, status: str = "", exit_code: int | None = None, kill_reason: str = "",
        project: str = "", branch: str = "", commit: str = "", effort: str = "",
        started_at: str = "", finished_at: str = "", elapsed_sec: float | int | None = None,
        summary: str = "", report_path: str = "",
        done_items: list[str] | None = None, expect_items: list[str] | None = None, not_expect_items: list[str] | None = None,
    ) -> dict[str, Any]:
        """Persist final PASS/FAILED/KILLED/DRY_RUN state and 3-part outcome details."""
        with self._lock:
            data = self._load()
            jobs = data["jobs"]
            job_id, rec = self._ensure_job(jobs, task_id)
            for k, v in (("project", project), ("branch", branch), ("commit", commit), ("effort", effort),
                         ("started_at", started_at), ("summary", summary), ("report_path", report_path)):
                if v:
                    rec[k] = v
            rec["finished_at"] = finished_at or now_utc_iso()
            if elapsed_sec is not None:
                rec["elapsed_sec"] = round(float(elapsed_sec), 1)
            if exit_code is not None:
                rec["exit_code"] = int(exit_code)
            rec["status"] = normalize_job_status(status, exit_code=exit_code, kill_reason=kill_reason)
            if done_items is not None:
                rec["done_items"] = _clean_items(done_items)
            if expect_items is not None:
                rec["expect_items"] = _clean_items(expect_items)
            if not_expect_items is not None:
                rec["not_expect_items"] = _clean_items(not_expect_items)
            jobs[job_id] = rec
            self._save(data)
            return dict(rec)

    def lookup_job(self, query: str) -> dict[str, Any] | None:
        """Find a job by J-xxxxxx, full task_id, suffix/substring, or Drive inbox fallback."""
        q = (query or "").strip()
        if not q:
            return None
        q_low = q.lower()
        m_j = _JOB_ID_PREFIX_RE.match(q_low)
        hex_q = m_j.group(1) if m_j else q_low

        with self._lock:
            jobs = list((self._load().get("jobs") or {}).values())

        for rec in jobs:
            if str(rec.get("job_id") or "").lower() == q_low or str(rec.get("task_id") or "").lower() == q_low:
                return dict(rec)

        matches = [
            rec for rec in jobs
            if str(rec.get("task_id") or "").lower().endswith(hex_q)
            or hex_q in str(rec.get("task_id") or "").lower()
            or hex_q in str(rec.get("job_id") or "").lower()
        ]
        if matches:
            matches.sort(key=lambda r: (r.get("finished_at") or r.get("started_at") or "", r.get("task_id") or ""), reverse=True)
            return dict(matches[0])

        return self._fallback_scan_inbox(q_low, hex_q)

    def _fallback_scan_inbox(self, q_low: str, hex_q: str) -> dict[str, Any] | None:
        if self.inbox_dir is None or not self.inbox_dir.is_dir():
            return None
        candidates: list[Path] = []
        for pattern in ("report_*.md", "master_report_*.md"):
            candidates.extend(self.inbox_dir.glob(pattern))
        candidates.sort(key=lambda p: p.name, reverse=True)
        for path in candidates:
            name_low = path.name.lower()
            if q_low in name_low or hex_q in name_low:
                try:
                    return _parse_report_markdown(path)
                except OSError:
                    continue
        return None

    def list_jobs(self, limit: int = 8) -> list[dict[str, Any]]:
        """Return up to `limit` (clamped 1..20) newest jobs sorted newest-first."""
        capped = max(1, min(20, int(limit)))
        with self._lock:
            jobs = [dict(v) for v in (self._load().get("jobs") or {}).values() if isinstance(v, dict)]
        jobs.sort(key=lambda r: (r.get("finished_at") or r.get("started_at") or "", r.get("task_id") or ""), reverse=True)
        return jobs[:capped]
