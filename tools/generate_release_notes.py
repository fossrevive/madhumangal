#!/usr/bin/env python3
"""
Release notes and SHA-256 checksum generator for Madhumangal multi-ABI APK releases.
Uses Python 3 standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ABI_SPECS: list[tuple[str, str, str]] = [
    ("arm64-v8a", "Modern 64-bit ARM phones & tablets (recommended)", r"(?<![a-z0-9])arm64[-_]v8a(?![a-z0-9])"),
    ("armeabi-v7a", "Older 32-bit ARM Android devices", r"(?<![a-z0-9])armeabi[-_]v7a(?![a-z0-9])"),
    ("x86_64", "64-bit Android emulators & Chromebooks", r"(?<![a-z0-9])x86[-_]64(?![a-z0-9])"),
    ("x86", "Legacy 32-bit x86 Android emulators", r"(?<![a-z0-9])x86(?![-_]64)(?![a-z0-9])"),
    ("universal", "All-in-one fallback APK (any ABI)", r"(?<![a-z0-9])universal(?![a-z0-9])"),
]


@dataclass(frozen=True)
class ApkArtifact:
    path: Path
    name: str
    abi: str
    size_bytes: int
    sha256: str
    flavor: str = "standard"


@dataclass(frozen=True)
class ReleaseHighlightsBlock:
    version_name: str
    release_date: str
    summary: str
    highlights: list[tuple[str, str]]


def compute_sha256(file_path: Path, chunk_size: int = 65536) -> str:
    digest = hashlib.sha256()
    with file_path.open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def format_size(num_bytes: int) -> str:
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{num_bytes / (1024 * 1024):.2f} MB"


def detect_flavor(filename: str) -> str:
    lowered = filename.lower()
    if re.search(r"(?<![a-z0-9])core(?![a-z0-9])", lowered):
        return "core"
    if re.search(r"(?<![a-z0-9])full(?![a-z0-9])", lowered):
        return "full"
    return "standard"


def detect_abi(filename: str) -> str:
    lowered = filename.lower()
    for abi, _desc, pattern in ABI_SPECS:
        if re.search(pattern, lowered):
            return abi
    return "other"


def scan_apks(apk_dir: Path) -> list[ApkArtifact]:
    if not apk_dir.is_dir():
        raise FileNotFoundError(f"APK directory does not exist: {apk_dir}")
    apk_paths = sorted(p for p in apk_dir.iterdir() if p.is_file() and p.suffix.lower() == ".apk")
    if not apk_paths:
        raise FileNotFoundError(f"No .apk files found in: {apk_dir}")

    artifacts: list[ApkArtifact] = []
    for apk_path in apk_paths:
        artifacts.append(
            ApkArtifact(
                path=apk_path,
                name=apk_path.name,
                abi=detect_abi(apk_path.name),
                size_bytes=apk_path.stat().st_size,
                sha256=compute_sha256(apk_path),
                flavor=detect_flavor(apk_path.name),
            )
        )
    return artifacts


def write_checksums(artifacts: list[ApkArtifact], out_checksums: Path) -> str:
    lines = [f"{art.sha256}  {art.name}" for art in artifacts]
    checksums_text = "\n".join(lines) + "\n"
    out_checksums.parent.mkdir(parents=True, exist_ok=True)
    out_checksums.write_text(checksums_text, encoding="utf-8")

    for art in artifacts:
        sidecar = art.path.with_name(f"{art.name}.sha256")
        sidecar.write_text(f"{art.sha256}  {art.name}\n", encoding="utf-8")

    return checksums_text


def _unescape_kotlin_str(raw: str) -> str:
    return raw.replace('\\"', '"').replace("\\n", " ").replace("\\\\", "\\")


def extract_release_highlights(kt_path: Path | None) -> ReleaseHighlightsBlock | None:
    if kt_path is None or not kt_path.is_file():
        return None
    content = kt_path.read_text(encoding="utf-8")
    entry_match = re.search(r"ReleaseEntry\s*\((.*?)\n\s*\)", content, flags=re.DOTALL)
    if not entry_match:
        return None
    block = entry_match.group(1)

    def _field(name: str) -> str:
        m = re.search(rf'{name}\s*=\s*"((?:[^"\\]|\\.)*)"', block)
        return _unescape_kotlin_str(m.group(1)) if m else ""

    highlights: list[tuple[str, str]] = []
    for m in re.finditer(
        r'ReleaseHighlight\(\s*"((?:[^"\\]|\\.)*)"\s*,\s*"((?:[^"\\]|\\.)*)"\s*\)',
        block,
    ):
        highlights.append((_unescape_kotlin_str(m.group(1)), _unescape_kotlin_str(m.group(2))))

    return ReleaseHighlightsBlock(
        version_name=_field("versionName"),
        release_date=_field("releaseDate"),
        summary=_field("summary"),
        highlights=highlights,
    )


def _run_git(repo_root: Path, args: list[str]) -> str | None:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
    except Exception:
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.strip()


def collect_git_changelog(repo_root: Path, tag: str, limit: int = 25) -> tuple[str | None, list[str]]:
    tags_raw = _run_git(repo_root, ["tag", "--sort=-creatordate"])
    prev_tag: str | None = None
    if tags_raw:
        tags = [t.strip() for t in tags_raw.splitlines() if t.strip() and t.strip() != tag]
        if tags:
            prev_tag = tags[0]

    rev_range = f"{prev_tag}..HEAD" if prev_tag else "HEAD"
    log_raw = _run_git(repo_root, ["log", rev_range, "--no-merges", f"-n{limit}", "--pretty=format:%h %s"])
    if not log_raw:
        log_raw = _run_git(repo_root, ["log", rev_range, f"-n{limit}", "--pretty=format:%h %s"])
    if not log_raw:
        return prev_tag, []
    return prev_tag, [line.strip() for line in log_raw.splitlines() if line.strip()]


def format_signing_badge(signed_mode: str) -> str:
    mode = (signed_mode or "").strip().lower()
    if mode in {"release", "keystore", "signed"}:
        return "Release Keystore (Signed)"
    if mode in {"debug", "debug-fallback", "fallback"}:
        return "Debug Keystore Fallback (Installable)"
    return signed_mode.strip() or "Debug Keystore Fallback (Installable)"


def _append_abi_table(lines: list[str], artifacts: list[ApkArtifact]) -> None:
    lines.extend([
        "| Architecture (ABI) | APK File | Size | Best For | SHA-256 (prefix) |",
        "|---|---|---|---|---|",
    ])
    by_abi: dict[str, list[ApkArtifact]] = {}
    for art in artifacts:
        by_abi.setdefault(art.abi, []).append(art)

    seen_names: set[str] = set()
    for abi, desc, _pattern in ABI_SPECS:
        for art in by_abi.get(abi, []):
            seen_names.add(art.name)
            lines.append(
                f"| `{abi}` | `{art.name}` | {format_size(art.size_bytes)} | {desc} | `{art.sha256[:12]}...` |"
            )

    for art in artifacts:
        if art.name not in seen_names:
            lines.append(
                f"| `{art.abi}` | `{art.name}` | {format_size(art.size_bytes)} | Architecture-specific APK | `{art.sha256[:12]}...` |"
            )
    lines.append("")


def build_release_notes(
    tag: str,
    artifacts: list[ApkArtifact],
    checksums_text: str,
    signed_mode: str = "debug",
    custom_notes: str = "",
    highlights_block: ReleaseHighlightsBlock | None = None,
    prev_tag: str | None = None,
    commits: list[str] | None = None,
    channel: str = "standard",
    build_created_at: str = "",
    cert_sha256_prefix: str = "",
) -> str:
    version_display = tag[1:] if tag.startswith("v") else tag
    signing_badge = format_signing_badge(signed_mode)
    channel_norm = (channel or "standard").strip().lower()
    cert_prefix = (cert_sha256_prefix or "").strip()[:16]

    meta_parts = [
        f"**Version:** `{version_display}`",
        f"**Channel:** `{channel_norm}`",
        f"**Signing:** `{signing_badge}`",
        f"**APKs:** `{len(artifacts)}`",
    ]
    if cert_prefix:
        meta_parts.append(f"**Cert SHA-256:** `{cert_prefix}`")
    if build_created_at and build_created_at.strip():
        meta_parts.append(f"**Built:** `{build_created_at.strip()}`")

    lines: list[str] = [
        f"# Madhumangal {tag}",
        "",
        " | ".join(meta_parts),
        "",
    ]

    if channel_norm == "beta":
        lines.extend([
            "## Upgradable Beta Channel & Obtainium",
            "",
            "- **Package ID:** `io.github.fossrevive.madhumangal.beta` (installs side-by-side with F-Droid `io.github.fossrevive.madhumangal`).",
            "- **In-Place Upgrades:** Fixed package ID and beta keystore preserve your Room database, Tink keys, Accessibility unlock, and Default Digital Assistant role across updates.",
            "- **Obtainium / Direct Update:** Track `https://github.com/Saurabhkumargoel/madhumangal` with pre-releases enabled (or install `Madhumangal-Beta-*-arm64-v8a.apk` directly over your existing Beta install).",
            "",
        ])
    elif channel_norm == "dev":
        lines.extend([
            "## Rolling Dev Channel",
            "",
            "- **Package ID:** `io.github.fossrevive.madhumangal.dev` (fixed dev package ID, installs side-by-side with Beta `.beta` and F-Droid normal builds).",
            "- **In-Place Upgrades:** Signed with the persistent release key and monotonic `versionCode` for clean upgrades via `/dev/repo` or direct APK install.",
            "- Use the `arm64-v8a` APK for modern phones or `universal` for any Android device.",
            "",
        ])

    if custom_notes and custom_notes.strip():
        lines.extend(["## Release Notes", "", custom_notes.strip(), ""])

    lines.extend(["## Which APK Should I Download?", ""])

    core_artifacts = [art for art in artifacts if art.flavor == "core"]
    full_artifacts = [art for art in artifacts if art.flavor == "full"]
    standard_artifacts = [art for art in artifacts if art.flavor not in ("core", "full")]

    if core_artifacts or full_artifacts:
        if core_artifacts:
            lines.extend([
                "### Core APKs (Lightweight — Recommended)",
                "",
                "Smallest APK with Smart Mode default and optional on-demand offline voice model download on first launch.",
                "",
            ])
            _append_abi_table(lines, core_artifacts)
        if full_artifacts:
            lines.extend([
                "### Full Bundle APKs (All Plugins Pre-Enabled)",
                "",
                "All-in-one bundle with all plugins pre-enabled (`PRE_ENABLE_ALL_PLUGINS=true`) using the same `io.github.fossrevive.madhumangal` app ID.",
                "",
            ])
            _append_abi_table(lines, full_artifacts)
        if standard_artifacts:
            lines.extend(["### Other APKs", ""])
            _append_abi_table(lines, standard_artifacts)
    else:
        _append_abi_table(lines, artifacts)

    if highlights_block and (highlights_block.summary or highlights_block.highlights):
        lines.extend(["## App Highlights", ""])
        if highlights_block.summary:
            lines.append(highlights_block.summary)
            lines.append("")
        for category, text in highlights_block.highlights:
            lines.append(f"- **[{category}]** {text}")
        lines.append("")

    lines.append("## Git Changelog")
    lines.append("")
    if prev_tag:
        lines.append(f"Changes since `{prev_tag}`:")
    else:
        lines.append("Recent commits:")
    lines.append("")
    if commits:
        for entry in commits:
            lines.append(f"- {entry}")
    else:
        lines.append("- No commit history available.")
    lines.append("")

    lines.extend([
        "## SHA-256 Checksums",
        "",
        "Verify downloaded APKs against `SHA256SUMS.txt` or per-file `.sha256` sidecars:",
        "",
        "```text",
        checksums_text.rstrip(),
        "```",
        "",
        "```bash",
        "sha256sum -c SHA256SUMS.txt",
        "```",
        "",
        "```powershell",
        "Get-FileHash .\\Madhumangal-*.apk -Algorithm SHA256",
        "```",
        "",
    ])

    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate Madhumangal APK SHA-256 checksums and release notes.")
    parser.add_argument("--tag", required=True, help="Release tag (e.g., v0.1.0-alpha.1)")
    parser.add_argument("--apk-dir", required=True, type=Path, help="Directory containing built .apk files")
    parser.add_argument("--out-notes", required=True, type=Path, help="Output Markdown path for RELEASE_NOTES.md")
    parser.add_argument("--out-checksums", required=True, type=Path, help="Output path for SHA256SUMS.txt")
    parser.add_argument("--custom-notes", default="", help="Optional custom release notes text")
    parser.add_argument("--signed-mode", default="debug", help="Signing mode badge (release or debug)")
    parser.add_argument("--channel", default="standard", help="Release channel (standard, beta, dev)")
    parser.add_argument("--build-created-at", default="", help="UTC ISO-8601 build creation timestamp")
    parser.add_argument("--cert-sha256-prefix", default="", help="Verified signing certificate SHA-256 prefix (16 hex chars)")
    parser.add_argument("--release-notes-kt", type=Path, default=None, help="Path to ReleaseNotes.kt (defaults to repo app/src/.../ReleaseNotes.kt)")
    parser.add_argument("--repo-root", type=Path, default=Path("."), help="Git repository root")
    args = parser.parse_args(argv)

    repo_root = args.repo_root.resolve()
    kt_path = args.release_notes_kt or (repo_root / "app" / "src" / "main" / "java" / "com" / "madhumangal" / "ui" / "releasenotes" / "ReleaseNotes.kt")

    artifacts = scan_apks(args.apk_dir)
    checksums_text = write_checksums(artifacts, args.out_checksums)
    highlights_block = extract_release_highlights(kt_path)
    prev_tag, commits = collect_git_changelog(repo_root, args.tag)

    notes_md = build_release_notes(
        tag=args.tag,
        artifacts=artifacts,
        checksums_text=checksums_text,
        signed_mode=args.signed_mode,
        custom_notes=args.custom_notes,
        highlights_block=highlights_block,
        prev_tag=prev_tag,
        commits=commits,
        channel=args.channel,
        build_created_at=args.build_created_at,
        cert_sha256_prefix=args.cert_sha256_prefix,
    )

    args.out_notes.parent.mkdir(parents=True, exist_ok=True)
    args.out_notes.write_text(notes_md, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
