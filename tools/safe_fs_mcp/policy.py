"""Persistent guardrail policy, immutable denylist, symlink guard, and JSONL audit log."""

from __future__ import annotations

import datetime as dt
import fnmatch
import json
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_POLICY_PATH = Path(__file__).resolve().with_name("guard_policy.json")
VALID_MODES = ("ro", "safe_write", "code_repo")
READ_TOOLS = ("safe_list", "safe_read", "safe_stat", "safe_policy_status")
WRITE_TOOLS = ("safe_write_new", "safe_archive")

# Immutable hard denylist: NEVER overridable via JSON config or user/agent requests.
IMMUTABLE_DENIED_SEGMENTS = frozenset(
    {
        ".madhu_keystores",
        ".ssh",
        ".gnupg",
        ".aws",
        "windows",
        "system32",
        "syswow64",
        "appdata",
        "notify.env",
    }
)
IMMUTABLE_DENIED_GLOBS = ("*.p12", "*.key", "*.pem", "*.jks", "*.keystore", "*.pfx", "notify.env")


class PolicyViolationError(PermissionError):
    """Raised when an operation violates guardrail mode, sandbox root, or denylist."""


@dataclass(frozen=True)
class GuardPolicy:
    """Snapshot of active guard policy loaded from persistent JSON."""

    mode: str
    profile: str
    allowed_roots: tuple[Path, ...]
    code_repo_roots: tuple[Path, ...]
    max_read_bytes: int
    max_write_bytes: int
    policy_path: Path
    override_path: Path | None
    audit_log_path: Path

    @property
    def enabled_tools(self) -> tuple[str, ...]:
        if self.mode == "ro":
            return READ_TOOLS
        return READ_TOOLS + WRITE_TOOLS


def _read_json(path: Path | None) -> dict[str, Any]:
    if path is None or not path.is_file():
        return {}
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else {}
    except (OSError, ValueError):
        return {}


def _is_temp_sandbox_root(root: Path) -> bool:
    low_parts = [p.lower() for p in root.resolve().parts]
    if "appdata" not in low_parts:
        return False
    idx = low_parts.index("appdata")
    return (
        len(low_parts) > idx + 3
        and low_parts[idx : idx + 3] == ["appdata", "local", "temp"]
    )


def _matches_denied_segment(segment: str) -> bool:
    low = segment.strip().lower()
    if low in IMMUTABLE_DENIED_SEGMENTS:
        return True
    return any(fnmatch.fnmatch(low, pat) for pat in IMMUTABLE_DENIED_GLOBS)


def _check_denylist(candidate: Path, resolved: Path, matched_root: Path | None) -> str | None:
    """Return denial reason if candidate or realpath hits the immutable denylist."""
    allow_temp_prefix = matched_root is not None and _is_temp_sandbox_root(matched_root)
    rel_parts: tuple[str, ...] = ()
    if matched_root is not None:
        try:
            rel_parts = resolved.relative_to(matched_root).parts
        except ValueError:
            rel_parts = resolved.parts

    for seg in rel_parts:
        if _matches_denied_segment(seg):
            return f"Blocked by immutable denylist segment '{seg}'."

    for path_obj in (candidate, resolved):
        for seg in path_obj.parts:
            low = seg.strip().lower()
            if low == "appdata":
                if allow_temp_prefix and matched_root is not None:
                    if resolved == matched_root or matched_root in resolved.parents:
                        continue
                return "Blocked by immutable denylist ('AppData')."
            if _matches_denied_segment(seg):
                return f"Blocked by immutable denylist segment '{seg}'."
    return None


class PolicyEngine:
    """Manages persistent guard policy reload, path authorization, and JSONL auditing."""

    def __init__(
        self,
        *,
        default_policy_path: Path = DEFAULT_POLICY_PATH,
        override_path: Path | None = None,
        audit_log_path: Path | None = None,
    ) -> None:
        self.default_policy_path = Path(default_policy_path)
        self.override_path = Path(override_path) if override_path is not None else None
        resolved_def = self.default_policy_path.resolve()
        repo_fallback = resolved_def.parents[2] if len(resolved_def.parents) > 2 else resolved_def.parent
        self.audit_log_path = Path(
            audit_log_path
            if audit_log_path is not None
            else (repo_fallback / ".shared" / "safe_fs_mcp_audit.jsonl")
        )
        self._lock = threading.RLock()

    def load(self) -> GuardPolicy:
        with self._lock:
            merged = _read_json(self.default_policy_path)
            merged.update(_read_json(self.override_path))
            mode = str(merged.get("mode") or "safe_write").strip().lower()
            if mode not in VALID_MODES:
                mode = "safe_write"
            profile = str(
                merged.get("profile")
                or ("git_repo" if mode == "code_repo" else ("read_only" if mode == "ro" else "desktop_personal"))
            )
            allowed = tuple(Path(str(p)).resolve() for p in (merged.get("allowed_roots") or []) if str(p).strip())
            code_repos = tuple(Path(str(p)).resolve() for p in (merged.get("code_repo_roots") or []) if str(p).strip())
            return GuardPolicy(
                mode=mode,
                profile=profile,
                allowed_roots=allowed,
                code_repo_roots=code_repos,
                max_read_bytes=max(4096, int(merged.get("max_read_bytes", 262144))),
                max_write_bytes=max(4096, int(merged.get("max_write_bytes", 2097152))),
                policy_path=self.default_policy_path,
                override_path=self.override_path,
                audit_log_path=self.audit_log_path,
            )

    def set_mode(self, mode_raw: str) -> GuardPolicy:
        mode = (mode_raw or "").strip().lower()
        if mode not in VALID_MODES:
            raise PolicyViolationError(f"Unsupported mode '{mode_raw}'. Allowed: {', '.join(VALID_MODES)}")
        with self._lock:
            target = self.override_path or self.default_policy_path
            cur = _read_json(self.default_policy_path)
            cur.update(_read_json(target))
            cur["mode"] = mode
            cur["profile"] = "git_repo" if mode == "code_repo" else ("read_only" if mode == "ro" else "desktop_personal")
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(".tmp")
            tmp.write_text(json.dumps(cur, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp, target)
            return self.load()

    def audit(self, op: str, path_str: str, resolved_str: str, allowed: bool, detail: str = "") -> None:
        pol = self.load()
        entry = {
            "ts": dt.datetime.now(dt.timezone.utc).isoformat(),
            "op": op,
            "mode": pol.mode,
            "path": path_str,
            "resolved_path": resolved_str,
            "allowed": bool(allowed),
            "detail": detail[:300],
        }
        try:
            with self._lock:
                self.audit_log_path.parent.mkdir(parents=True, exist_ok=True)
                with self.audit_log_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def authorize(self, op: str, raw_path: str, *, require_write: bool = False) -> tuple[GuardPolicy, Path, Path]:
        """Validate operation against mode, active roots, symlink escape, and immutable denylist."""
        pol = self.load()
        if op not in pol.enabled_tools:
            self.audit(op, raw_path, "", False, f"mode={pol.mode} denies {op}")
            raise PolicyViolationError(f"Operation '{op}' is disabled in guard mode '{pol.mode}'.")
        if require_write and pol.mode == "ro":
            self.audit(op, raw_path, "", False, "read-only mode blocks writes")
            raise PolicyViolationError("Write/archive operations are blocked in 'ro' mode.")

        raw = str(raw_path or "").strip()
        if not raw or "\x00" in raw:
            self.audit(op, raw_path, "", False, "empty or null-byte path")
            raise PolicyViolationError("Path cannot be empty.")

        candidate = Path(raw)
        if not candidate.is_absolute() and pol.allowed_roots:
            base = pol.code_repo_roots[0] if (pol.mode == "code_repo" and pol.code_repo_roots) else pol.allowed_roots[0]
            candidate = base / candidate
        resolved = Path(os.path.realpath(candidate))

        active_roots = pol.code_repo_roots if pol.mode == "code_repo" else pol.allowed_roots
        matched_root: Path | None = None
        for root in active_roots:
            real_root = Path(os.path.realpath(root))
            if pol.mode == "code_repo" and not (real_root / ".git").exists():
                continue
            if resolved == real_root or real_root in resolved.parents:
                matched_root = real_root
                break

        denial = _check_denylist(candidate, resolved, matched_root)
        if denial:
            self.audit(op, raw_path, str(resolved), False, denial)
            raise PolicyViolationError(denial)

        if matched_root is None:
            scope_lbl = "allowlisted Git repositories" if pol.mode == "code_repo" else "allowlisted roots"
            msg = f"Path '{resolved}' is outside {scope_lbl} (mode={pol.mode})."
            self.audit(op, raw_path, str(resolved), False, msg)
            raise PolicyViolationError(msg)

        if resolved != matched_root and (candidate.exists() or candidate.is_symlink()):
            lex_parent = Path(os.path.realpath(candidate.parent))
            if lex_parent != matched_root and matched_root not in lex_parent.parents:
                msg = f"Symlink escape blocked for '{raw_path}'."
                self.audit(op, raw_path, str(resolved), False, msg)
                raise PolicyViolationError(msg)

        return pol, candidate, resolved
