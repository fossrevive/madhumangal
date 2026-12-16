"""Pre-quota batch burn delta tracker and reset-safe Telegram footer renderer."""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import threading
from pathlib import Path
from typing import Any

_IO_LOCK = threading.RLock()
_TEXT_5H_RE = re.compile(r"5h\s*(\d{1,3})%(?:\s*\(([^)]+)\))?", re.IGNORECASE)
_TEXT_WK_RE = re.compile(r"(?:wk|week(?:ly)?)\s*(\d{1,3})%(?:\s*\(([^)]+)\))?", re.IGNORECASE)


def _to_int_pct(val: Any) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return max(0, min(100, int(round(val))))
    m = re.search(r"(-?\d{1,3})", str(val))
    if not m:
        return None
    return max(0, min(100, int(m.group(1))))


def _extract_window(
    data: dict[str, Any],
    pct_keys: tuple[str, ...],
    reset_keys: tuple[str, ...],
    nested_keys: tuple[str, ...],
) -> tuple[int | None, str]:
    pct: int | None = None
    reset_str = ""

    for k in pct_keys:
        if k in data and data[k] is not None:
            pct = _to_int_pct(data[k])
            if pct is not None:
                break
    for k in reset_keys:
        if data.get(k):
            reset_str = str(data[k]).strip()
            break

    for nk in nested_keys:
        sub = data.get(nk)
        if not isinstance(sub, dict):
            continue
        if pct is None:
            for sk in ("left_pct", "remaining_pct", "pct", "percent", "left"):
                if sub.get(sk) is not None:
                    pct = _to_int_pct(sub[sk])
                    if pct is not None:
                        break
            if pct is None and sub.get("used_pct") is not None:
                used = _to_int_pct(sub["used_pct"])
                if used is not None:
                    pct = max(0, 100 - used)
        if not reset_str:
            for sk in ("reset", "resets_in", "reset_in", "resets"):
                if sub.get(sk):
                    reset_str = str(sub[sk]).strip()
                    break
    return pct, reset_str


def parse_usage_snapshot(raw: dict[str, Any] | str | Path | None) -> dict[str, Any] | None:
    """Normalize latest_agy_usage.json dict or file path into canonical snapshot fields."""
    if raw is None:
        return None
    data: Any = raw
    if isinstance(raw, (str, Path)):
        p = Path(raw)
        if not p.is_file():
            return None
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
    if not isinstance(data, dict):
        return None

    ts_ist = str(
        data.get("ts_ist")
        or data.get("timestamp_ist")
        or data.get("updated_ist")
        or data.get("fetched_at_ist")
        or data.get("ts")
        or data.get("timestamp")
        or ""
    ).strip()

    pct_5h, reset_5h = _extract_window(
        data,
        ("5h_left_pct", "five_hour_left_pct", "five_h_left", "pct_5h", "5h_pct", "five_hour_pct", "h5_left", "5h_remaining_pct"),
        ("5h_reset", "5h_reset_in", "five_hour_reset", "resets_5h"),
        ("5h", "five_hour", "session"),
    )
    pct_wk, reset_wk = _extract_window(
        data,
        ("wk_left_pct", "weekly_left_pct", "week_left_pct", "pct_wk", "wk_pct", "weekly_pct", "weekly_remaining_pct"),
        ("wk_reset", "wk_reset_in", "weekly_reset", "resets_wk"),
        ("wk", "weekly", "week"),
    )

    text_blob = str(data.get("summary") or data.get("raw_text") or data.get("text") or "")
    if pct_5h is None and text_blob:
        m5 = _TEXT_5H_RE.search(text_blob)
        if m5:
            pct_5h = _to_int_pct(m5.group(1))
            reset_5h = reset_5h or (m5.group(2) or "").strip()
    if pct_wk is None and text_blob:
        mw = _TEXT_WK_RE.search(text_blob)
        if mw:
            pct_wk = _to_int_pct(mw.group(1))
            reset_wk = reset_wk or (mw.group(2) or "").strip()

    if pct_5h is None and pct_wk is None:
        return None

    return {
        "ts_ist": ts_ist,
        "5h_left_pct": pct_5h,
        "5h_reset": reset_5h,
        "wk_left_pct": pct_wk,
        "wk_reset": reset_wk,
    }


def load_usage_history(history_path: Path) -> list[dict[str, Any]]:
    """Load recorded snapshots from .shared/usage_history.jsonl."""
    p = Path(history_path)
    if not p.is_file():
        return []
    entries: list[dict[str, Any]] = []
    with _IO_LOCK:
        try:
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return []
    for line in lines:
        s = line.strip()
        if not s:
            continue
        try:
            obj = json.loads(s)
            if isinstance(obj, dict):
                entries.append(obj)
        except ValueError:
            continue
    return entries


def record_usage_snapshot(
    snapshot: dict[str, Any] | str | Path | None,
    history_path: Path,
    *,
    max_entries: int = 500,
) -> dict[str, Any] | None:
    """Append a usage snapshot to .shared/usage_history.jsonl, deduplicating by ts_ist."""
    parsed = parse_usage_snapshot(snapshot)
    if parsed is None:
        return None

    target = Path(history_path)
    capped = max(10, int(max_entries))
    with _IO_LOCK:
        existing = load_usage_history(target)
        ts_ist = parsed.get("ts_ist") or ""
        if ts_ist and any(e.get("ts_ist") == ts_ist for e in existing):
            return parsed

        entry = dict(parsed)
        entry["recorded_at"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        existing.append(entry)
        trimmed = existing[-capped:]

        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        body = "\n".join(json.dumps(row, ensure_ascii=False) for row in trimmed) + "\n"
        tmp.write_text(body, encoding="utf-8")
        os.replace(tmp, target)
        return entry


def get_baseline_for_batch(
    history_path: Path,
    *,
    usage_path: Path | None = None,
) -> dict[str, Any] | None:
    """Capture current latest_agy_usage.json (if present) or fall back to latest history entry."""
    if usage_path is not None:
        snap = record_usage_snapshot(usage_path, history_path)
        if snap is not None:
            return snap
    history = load_usage_history(history_path)
    return dict(history[-1]) if history else None


def _format_window_delta(label: str, before_val: int | None, after_val: int | None) -> tuple[str, int | None, bool]:
    if after_val is None or before_val is None:
        return "", None, False
    if after_val > before_val:
        return f"{label} reset (now {after_val}%)", None, True
    used = before_val - after_val
    signed = f"-{used}%" if used > 0 else "0%"
    return f"{label} {signed}", used, False


def _format_window_left(label: str, pct: int | None, reset_str: str) -> str:
    if pct is None:
        return ""
    return f"{label} {pct}% ({reset_str})" if reset_str else f"{label} {pct}%"


def compute_batch_usage_delta(
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
) -> dict[str, Any]:
    """Compute reset-safe 5h/Wk burn deltas and render lines with delta strictly above quota left."""
    before_norm = parse_usage_snapshot(before) if before is not None else None
    after_norm = parse_usage_snapshot(after) if after is not None else None

    if after_norm is None:
        return {
            "has_data": False,
            "used_5h": None,
            "used_wk": None,
            "reset_5h": False,
            "reset_wk": False,
            "delta_line": "📉 Batch used: N/A" if before_norm is not None else "",
            "left_line": "",
            "footer": "",
        }

    b_5h = before_norm.get("5h_left_pct") if before_norm else None
    b_wk = before_norm.get("wk_left_pct") if before_norm else None
    a_5h = after_norm.get("5h_left_pct")
    a_wk = after_norm.get("wk_left_pct")

    seg_5h, used_5h, reset_5h = _format_window_delta("5h", b_5h, a_5h)
    seg_wk, used_wk, reset_wk = _format_window_delta("Wk", b_wk, a_wk)
    delta_parts = [p for p in (seg_5h, seg_wk) if p]
    delta_line = f"📉 Batch used: {' • '.join(delta_parts)}" if delta_parts else "📉 Batch used: N/A"

    left_parts = [
        p
        for p in (
            _format_window_left("5h", a_5h, str(after_norm.get("5h_reset") or "")),
            _format_window_left("Wk", a_wk, str(after_norm.get("wk_reset") or "")),
        )
        if p
    ]
    left_line = f"📊 Quota left: {' • '.join(left_parts)}" if left_parts else "📊 Quota left: N/A"

    return {
        "has_data": True,
        "used_5h": used_5h,
        "used_wk": used_wk,
        "reset_5h": reset_5h,
        "reset_wk": reset_wk,
        "delta_line": delta_line,
        "left_line": left_line,
        "footer": f"{delta_line}\n{left_line}",
    }


def format_batch_usage_footer(
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
) -> str:
    """Return 2-line footer (delta line strictly above remaining quota line), or empty if unavailable."""
    return str(compute_batch_usage_delta(before, after)["footer"])
