"""Pure reusable guardrailed filesystem primitives (create-only write, archive-only move, zero delete)."""

from __future__ import annotations

import datetime as dt
import os
import shutil
import stat
from pathlib import Path
from typing import Any

from .policy import PolicyEngine, PolicyViolationError

ARCHIVE_DIR_NAME = "_old"


def _ensure_policy(policy: PolicyEngine | None) -> PolicyEngine:
    return policy if policy is not None else PolicyEngine()


def safe_policy_status(*, policy: PolicyEngine | None = None) -> dict[str, Any]:
    """Return active guard policy status and enabled MCP tool names."""
    eng = _ensure_policy(policy)
    pol = eng.load()
    eng.audit("safe_policy_status", ".", str(pol.policy_path), True, f"mode={pol.mode}")
    return {
        "ok": True,
        "mode": pol.mode,
        "profile": pol.profile,
        "enabled_tools": list(pol.enabled_tools),
        "allowed_roots": [str(r) for r in pol.allowed_roots],
        "code_repo_roots": [str(r) for r in pol.code_repo_roots],
        "audit_log_path": str(pol.audit_log_path),
        "delete_supported": False,
    }


def safe_list(path: str = ".", *, policy: PolicyEngine | None = None) -> dict[str, Any]:
    """List directory entries inside allowlisted roots, omitting denied entries."""
    eng = _ensure_policy(policy)
    pol, _, resolved = eng.authorize("safe_list", path, require_write=False)
    if not resolved.is_dir():
        eng.audit("safe_list", path, str(resolved), False, "not a directory")
        raise FileNotFoundError(f"Directory not found: {resolved}")

    entries: list[dict[str, Any]] = []
    for child in sorted(resolved.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
        try:
            eng.authorize("safe_stat", str(child), require_write=False)
        except PolicyViolationError:
            continue
        try:
            st = child.lstat()
            entries.append({
                "name": child.name,
                "type": "symlink" if child.is_symlink() else ("dir" if child.is_dir() else "file"),
                "size": int(st.st_size),
            })
        except OSError:
            continue
    eng.audit("safe_list", path, str(resolved), True, f"count={len(entries)}")
    return {"ok": True, "path": str(resolved), "mode": pol.mode, "entries": entries}


def safe_stat(path: str, *, policy: PolicyEngine | None = None) -> dict[str, Any]:
    """Return metadata for a file or directory inside allowlisted roots."""
    eng = _ensure_policy(policy)
    pol, candidate, resolved = eng.authorize("safe_stat", path, require_write=False)
    if not resolved.exists() and not candidate.is_symlink():
        eng.audit("safe_stat", path, str(resolved), False, "not found")
        raise FileNotFoundError(f"Path not found: {resolved}")
    st = resolved.stat()
    kind = "symlink" if candidate.is_symlink() else ("dir" if stat.S_ISDIR(st.st_mode) else "file")
    eng.audit("safe_stat", path, str(resolved), True, kind)
    return {
        "ok": True,
        "path": str(resolved),
        "type": kind,
        "size": int(st.st_size),
        "mtime_utc": dt.datetime.fromtimestamp(st.st_mtime, tz=dt.timezone.utc).isoformat(),
        "readonly": not bool(st.st_mode & stat.S_IWRITE),
        "mode": pol.mode,
    }


def safe_read(
    path: str,
    *,
    offset: int = 0,
    limit: int = 200,
    policy: PolicyEngine | None = None,
) -> dict[str, Any]:
    """Read UTF-8 text slices safely with byte and line caps."""
    eng = _ensure_policy(policy)
    pol, _, resolved = eng.authorize("safe_read", path, require_write=False)
    if not resolved.is_file():
        eng.audit("safe_read", path, str(resolved), False, "file not found")
        raise FileNotFoundError(f"File not found: {resolved}")
    raw = resolved.read_bytes()
    if b"\x00" in raw[:4096]:
        eng.audit("safe_read", path, str(resolved), False, "binary file blocked")
        raise PolicyViolationError(f"Refusing binary read on '{resolved.name}'.")
    if len(raw) > pol.max_read_bytes:
        raw = raw[: pol.max_read_bytes]
        byte_truncated = True
    else:
        byte_truncated = False

    lines = raw.decode("utf-8", errors="replace").splitlines()
    start = max(0, int(offset))
    count = max(1, min(1000, int(limit)))
    sliced = lines[start : start + count]
    eng.audit("safe_read", path, str(resolved), True, f"lines={len(sliced)}")
    return {
        "ok": True,
        "path": str(resolved),
        "offset": start,
        "limit": count,
        "total_lines": len(lines),
        "truncated": byte_truncated or (start + count < len(lines)),
        "content": "\n".join(sliced),
    }


def safe_write_new(
    path: str,
    content: str,
    *,
    policy: PolicyEngine | None = None,
) -> dict[str, Any]:
    """Create a brand-new file exclusively (O_CREAT | O_EXCL); fails with FileExistsError if it exists."""
    eng = _ensure_policy(policy)
    pol, candidate, resolved = eng.authorize("safe_write_new", path, require_write=True)
    if ARCHIVE_DIR_NAME in resolved.parts:
        eng.audit("safe_write_new", path, str(resolved), False, "cannot write inside _old archive")
        raise PolicyViolationError("Refusing write inside '_old' archive directory.")

    encoded = (content or "").encode("utf-8")
    if len(encoded) > pol.max_write_bytes:
        eng.audit("safe_write_new", path, str(resolved), False, "content exceeds max_write_bytes")
        raise PolicyViolationError(f"Content exceeds max_write_bytes ({pol.max_write_bytes}).")

    if candidate.exists() or candidate.is_symlink() or resolved.exists():
        eng.audit("safe_write_new", path, str(resolved), False, "EEXIST overwrite blocked")
        raise FileExistsError(f"Refusing overwrite: '{resolved}' already exists (create-only policy).")

    resolved.parent.mkdir(parents=True, exist_ok=True)
    # Re-authorize resolved parent after mkdir to ensure no symlink traversal.
    eng.authorize("safe_write_new", str(resolved), require_write=True)
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    fd = os.open(str(resolved), flags, 0o644)
    try:
        view = memoryview(encoded)
        written = 0
        while written < len(encoded):
            written += os.write(fd, view[written:])
    finally:
        os.close(fd)

    eng.audit("safe_write_new", path, str(resolved), True, f"bytes={len(encoded)}")
    return {
        "ok": True,
        "path": str(resolved),
        "bytes_written": len(encoded),
        "mode": pol.mode,
    }


def safe_archive(
    path: str,
    *,
    reason: str = "",
    policy: PolicyEngine | None = None,
) -> dict[str, Any]:
    """Move an existing file/dir into <parent>/_old/<YYYYMMDD_HHMMSS>_<name> (never deletes)."""
    eng = _ensure_policy(policy)
    pol, candidate, resolved = eng.authorize("safe_archive", path, require_write=True)
    if not resolved.exists():
        eng.audit("safe_archive", path, str(resolved), False, "not found")
        raise FileNotFoundError(f"Path not found: {resolved}")
    if resolved.name == ARCHIVE_DIR_NAME or ARCHIVE_DIR_NAME in resolved.parts:
        eng.audit("safe_archive", path, str(resolved), False, "cannot archive _old recursively")
        raise PolicyViolationError("Refusing to archive inside '_old' directory.")
    if candidate.is_symlink():
        eng.audit("safe_archive", path, str(resolved), False, "symlink archive blocked")
        raise PolicyViolationError("Refusing to archive symlink directly.")

    old_dir = resolved.parent / ARCHIVE_DIR_NAME
    old_dir.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    dest = old_dir / f"{stamp}_{resolved.name}"
    idx = 1
    while dest.exists():
        dest = old_dir / f"{stamp}_{resolved.name}_{idx}"
        idx += 1

    shutil.move(str(resolved), str(dest))
    eng.audit("safe_archive", path, str(dest), True, f"from={resolved} reason={reason[:120]}")
    return {
        "ok": True,
        "original_path": str(resolved),
        "archived_path": str(dest),
        "reason": reason,
        "mode": pol.mode,
    }
