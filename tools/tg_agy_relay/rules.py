"""Persistent static formatting and guardrail rules for Telegram AGY relay."""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_RULES_PATH = Path(__file__).resolve().with_name("telegram_rules.json")
DEFAULT_HOST_OVERRIDE_PATH = Path(r"C:\Users\saura\.madhu_master\tg_relay_rules.json")
VALID_EFFORTS = ("none", "low", "medium", "high", "xhigh", "max")
_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON", "PRN", "AUX", "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)


@dataclass(frozen=True)
class FilenameSanitizerConfig:
    """Rules controlling attachment filename sanitization."""

    max_length: int = 96
    replace_char: str = "_"
    strip_hidden_dot_prefix: bool = True
    fallback_name: str = "attachment.bin"


@dataclass(frozen=True)
class TelegramRules:
    """Immutable persistent rules for Telegram formatting and relay safety."""

    version: int = 1
    omit_redundant_timestamps: bool = True
    max_chars: int = 3600
    convert_markdown_tables: bool = True
    use_expandable_blockquote: bool = True
    expandable_min_lines: int = 5
    expandable_min_chars: int = 420
    max_file_mb: int = 20
    max_bundle_mb: int = 50
    max_buffered_items: int = 50
    ist_offset_minutes: int = 330
    min_free_ram_gb: float = 4.0
    trim_low_value_patterns: tuple[str, ...] = field(default_factory=tuple)
    filename_sanitizer: FilenameSanitizerConfig = field(default_factory=FilenameSanitizerConfig)
    sources: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        """Serialize rules to a JSON-compatible dictionary."""
        data = asdict(self)
        data["trim_low_value_patterns"] = list(self.trim_low_value_patterns)
        data["sources"] = list(self.sources)
        return data


def _read_json_dict(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else {}
    except (OSError, ValueError):
        return {}


def _merge_rules_dict(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, val in override.items():
        if key == "filename_sanitizer" and isinstance(val, dict):
            sub = dict(merged.get("filename_sanitizer") or {})
            sub.update(val)
            merged["filename_sanitizer"] = sub
        else:
            merged[key] = val
    return merged


def load_rules(
    repo_root: Path | None = None,
    *,
    default_path: Path = DEFAULT_RULES_PATH,
    host_override_path: Path | None = DEFAULT_HOST_OVERRIDE_PATH,
    extra_override_path: Path | None = None,
) -> TelegramRules:
    """Load persistent rules with cascade: package default -> host -> workspace -> extra."""
    merged: dict[str, Any] = {}
    sources: list[str] = []

    candidates: list[Path | None] = [default_path, host_override_path]
    if repo_root is not None:
        candidates.append(Path(repo_root) / ".shared" / "tg_relay_rules.json")
    candidates.append(extra_override_path)

    for cand in candidates:
        if cand is None:
            continue
        data = _read_json_dict(cand)
        if data:
            merged = _merge_rules_dict(merged, data)
            sources.append(str(cand))

    fn_raw = merged.get("filename_sanitizer") or {}
    rep_char = str(fn_raw.get("replace_char") or "_")[:1] or "_"
    if rep_char in ("/", "\\", ".", "\x00"):
        rep_char = "_"
    fn_cfg = FilenameSanitizerConfig(
        max_length=max(16, min(200, int(fn_raw.get("max_length", 96)))),
        replace_char=rep_char,
        strip_hidden_dot_prefix=bool(fn_raw.get("strip_hidden_dot_prefix", True)),
        fallback_name=str(fn_raw.get("fallback_name") or "attachment.bin"),
    )

    raw_patterns = merged.get("trim_low_value_patterns") or []
    patterns = tuple(str(p) for p in raw_patterns if str(p).strip())

    return TelegramRules(
        version=int(merged.get("version", 1)),
        omit_redundant_timestamps=bool(merged.get("omit_redundant_timestamps", True)),
        max_chars=max(400, min(4096, int(merged.get("max_chars", 3600)))),
        convert_markdown_tables=bool(merged.get("convert_markdown_tables", True)),
        use_expandable_blockquote=bool(merged.get("use_expandable_blockquote", True)),
        expandable_min_lines=max(2, int(merged.get("expandable_min_lines", 5))),
        expandable_min_chars=max(100, int(merged.get("expandable_min_chars", 420))),
        max_file_mb=max(1, min(50, int(merged.get("max_file_mb", 20)))),
        max_bundle_mb=max(1, min(200, int(merged.get("max_bundle_mb", 50)))),
        max_buffered_items=max(1, min(200, int(merged.get("max_buffered_items", 50)))),
        ist_offset_minutes=int(merged.get("ist_offset_minutes", 330)),
        min_free_ram_gb=max(1.0, float(merged.get("min_free_ram_gb", 4.0))),
        trim_low_value_patterns=patterns,
        filename_sanitizer=fn_cfg,
        sources=tuple(sources),
    )


def save_workspace_rules(repo_root: Path, overrides: dict[str, Any]) -> Path:
    """Atomically persist workspace-scoped rule overrides to .shared/tg_relay_rules.json."""
    target = Path(repo_root) / ".shared" / "tg_relay_rules.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    existing = _read_json_dict(target)
    updated = _merge_rules_dict(existing, overrides)
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps(updated, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, target)
    return target


def sanitize_filename(raw_name: str, rules: TelegramRules | None = None) -> str:
    """Sanitize a Telegram attachment filename against traversal and invalid OS characters."""
    cfg = (rules or load_rules(host_override_path=None)).filename_sanitizer
    name = (raw_name or "").replace("\\", "/").split("/")[-1]
    name = "".join(ch for ch in name if ord(ch) >= 32)
    name = name.replace("..", "")
    if cfg.strip_hidden_dot_prefix:
        name = name.lstrip(".")
    name = name.strip(" .")

    p = Path(name) if name else Path("")
    ext = re.sub(r"[^A-Za-z0-9.]", "", p.suffix)[:16]
    stem = p.stem if p.suffix else name
    stem = re.sub(r"[^A-Za-z0-9_-]+", cfg.replace_char, stem)
    stem = re.sub(rf"{re.escape(cfg.replace_char)}+", cfg.replace_char, stem).strip(cfg.replace_char + "._-")
    if not stem:
        fallback = Path(cfg.fallback_name)
        stem = fallback.stem or "attachment"
        if not ext:
            ext = fallback.suffix or ".bin"
    if stem.upper() in _WINDOWS_RESERVED_NAMES:
        stem = f"file_{stem}"

    max_stem = max(4, cfg.max_length - len(ext))
    stem = stem[:max_stem].rstrip(cfg.replace_char + "._-") or "file"
    return f"{stem}{ext}"


def normalize_effort(raw_effort: str | None, default: str = "medium") -> str:
    """Normalize and validate an AGY effort level (supports xhigh/extra-high)."""
    if raw_effort is None or not str(raw_effort).strip():
        return default
    cleaned = str(raw_effort).strip().lower()
    if cleaned in ("extra-high", "extra_high", "extra high", "extrahigh", "x-high"):
        cleaned = "xhigh"
    if cleaned not in VALID_EFFORTS:
        allowed = "|".join(VALID_EFFORTS)
        raise ValueError(f"Unsupported effort '{raw_effort}'. Allowed: {allowed}")
    return cleaned
