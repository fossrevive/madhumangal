"""Telegram reply-quote extraction, IST timestamping, and safe attachment downloader."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
from pathlib import Path
from typing import Any, Callable, Iterable

from .rules import TelegramRules, sanitize_filename

DownloadCallback = Callable[[str, int], tuple[str, Iterable[bytes] | bytes]]


class BufferError(ValueError):
    """Structured error raised for guardrail or state-machine violations."""


def format_ist_timestamp(unix_ts: int | float | None, offset_minutes: int = 330) -> str:
    """Format a Unix timestamp in IST (UTC+05:30 by default) for AGY prompt context."""
    if unix_ts is None:
        return "unknown"
    try:
        tz = dt.timezone(dt.timedelta(minutes=offset_minutes))
        return dt.datetime.fromtimestamp(float(unix_ts), tz=dt.timezone.utc).astimezone(tz).strftime(
            "%Y-%m-%d %H:%M:%S IST"
        )
    except (TypeError, ValueError, OSError):
        return "unknown"


def _format_sender(user_obj: dict[str, Any] | None, chat_obj: dict[str, Any] | None = None) -> tuple[str, bool]:
    if isinstance(user_obj, dict) and user_obj:
        first = str(user_obj.get("first_name") or "").strip()
        last = str(user_obj.get("last_name") or "").strip()
        uname = str(user_obj.get("username") or "").strip()
        name = " ".join(p for p in (first, last) if p) or uname or f"user_{user_obj.get('id', '?')}"
        label = f"{name} (@{uname})" if uname and uname not in name else name
        return label, bool(user_obj.get("is_bot", False))
    if isinstance(chat_obj, dict) and chat_obj:
        title = str(chat_obj.get("title") or chat_obj.get("username") or chat_obj.get("id") or "chat").strip()
        return title, False
    return "unknown", False


def _detect_media_kind(msg: dict[str, Any]) -> str:
    for kind in ("document", "photo", "audio", "voice", "video", "video_note", "animation"):
        if msg.get(kind):
            return kind
    return ""


def extract_reply_context(msg: dict[str, Any], ist_offset_minutes: int = 330) -> dict[str, Any] | None:
    """Extract quoted message text/caption, sender/bot label, and original IST timestamp."""
    reply = msg.get("reply_to_message")
    if not isinstance(reply, dict) or not reply:
        return None
    sender_label, is_bot = _format_sender(reply.get("from"), reply.get("sender_chat"))
    unix_ts = reply.get("date")
    body = str(reply.get("text") or reply.get("caption") or "").strip()
    quote_obj = msg.get("quote")
    quote_text = str(quote_obj.get("text") or "").strip() if isinstance(quote_obj, dict) else ""
    return {
        "message_id": reply.get("message_id"),
        "sender": sender_label,
        "is_bot": is_bot,
        "unix_ts": unix_ts,
        "timestamp_ist": format_ist_timestamp(unix_ts, ist_offset_minutes),
        "text": body,
        "quote_text": quote_text,
        "media_kind": _detect_media_kind(reply),
    }


def extract_attachment_specs(msg: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract normalized attachment descriptors from Telegram message payloads."""
    specs: list[dict[str, Any]] = []
    if isinstance(msg.get("document"), dict):
        doc = msg["document"]
        specs.append({
            "kind": "document",
            "file_id": str(doc.get("file_id") or ""),
            "file_name": str(doc.get("file_name") or f"document_{doc.get('file_unique_id', 'file')}.bin"),
            "mime_type": str(doc.get("mime_type") or ""),
            "file_size": int(doc.get("file_size") or 0),
        })
    photos = msg.get("photo")
    if isinstance(photos, list) and photos:
        best = max(
            (p for p in photos if isinstance(p, dict)),
            key=lambda p: (int(p.get("file_size") or 0), int(p.get("width") or 0) * int(p.get("height") or 0)),
            default=None,
        )
        if best:
            uid = best.get("file_unique_id") or best.get("file_id") or "photo"
            specs.append({
                "kind": "photo",
                "file_id": str(best.get("file_id") or ""),
                "file_name": f"photo_{uid}.jpg",
                "mime_type": "image/jpeg",
                "file_size": int(best.get("file_size") or 0),
            })
    for kind, ext in (("audio", ".mp3"), ("voice", ".ogg"), ("video", ".mp4"), ("video_note", ".mp4"), ("animation", ".mp4")):
        media = msg.get(kind)
        if isinstance(media, dict):
            uid = media.get("file_unique_id") or media.get("file_id") or kind
            raw_name = str(media.get("file_name") or f"{kind}_{uid}{ext}")
            specs.append({
                "kind": kind,
                "file_id": str(media.get("file_id") or ""),
                "file_name": raw_name,
                "mime_type": str(media.get("mime_type") or ""),
                "file_size": int(media.get("file_size") or 0),
            })
    return [s for s in specs if s.get("file_id") or s.get("local_path")]


def atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    """Atomically write JSON via temp file and os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def unique_dest_path(base_dir: Path, filename: str) -> Path:
    """Resolve a unique destination strictly inside base_dir without overwriting existing files."""
    resolved_dir = base_dir.resolve()
    candidate = (resolved_dir / filename).resolve()
    if resolved_dir not in candidate.parents:
        raise BufferError(f"Path traversal blocked for filename '{filename}'")
    if not candidate.exists():
        return candidate
    stem, suffix = candidate.stem, candidate.suffix
    idx = 1
    while True:
        alt = (resolved_dir / f"{stem}_{idx}{suffix}").resolve()
        if resolved_dir not in alt.parents:
            raise BufferError(f"Path traversal blocked for filename '{filename}'")
        if not alt.exists():
            return alt
        idx += 1


def download_attachment_safely(
    spec: dict[str, Any],
    attachments_dir: Path,
    rules: TelegramRules,
    remaining_bundle_bytes: int,
    fetcher: DownloadCallback | None,
) -> dict[str, Any]:
    """Download or copy an attachment with streaming size caps, traversal check, and SHA-256."""
    attachments_dir.mkdir(parents=True, exist_ok=True)
    max_file_bytes = rules.max_file_mb * 1024 * 1024
    declared = int(spec.get("file_size") or 0)
    if declared > max_file_bytes:
        raise BufferError(f"Attachment '{spec.get('file_name')}' exceeds {rules.max_file_mb} MB file cap.")
    if declared > remaining_bundle_bytes:
        raise BufferError(f"Attachment '{spec.get('file_name')}' exceeds {rules.max_bundle_mb} MB bundle cap.")

    raw_name = str(spec.get("file_name") or "attachment.bin")
    local_src = spec.get("local_path")
    hasher = hashlib.sha256()
    buf = bytearray()

    if local_src:
        src_path = Path(str(local_src))
        if not src_path.is_file():
            raise BufferError(f"Missing local attachment: {src_path}")
        size = src_path.stat().st_size
        if size > max_file_bytes or size > remaining_bundle_bytes:
            raise BufferError(f"Attachment '{raw_name}' exceeds size limit.")
        data = src_path.read_bytes()
        buf.extend(data)
        hasher.update(data)
    else:
        if fetcher is None:
            raise BufferError("Telegram file downloader is not configured for remote attachments.")
        remote_path, stream = fetcher(str(spec["file_id"]), min(max_file_bytes, remaining_bundle_bytes))
        if remote_path and "." in Path(remote_path).name and "." not in raw_name:
            raw_name = raw_name + Path(remote_path).suffix
        chunks = [stream] if isinstance(stream, (bytes, bytearray)) else stream
        for chunk in chunks:
            if not chunk:
                continue
            if len(buf) + len(chunk) > max_file_bytes:
                raise BufferError(f"Attachment '{raw_name}' exceeded {rules.max_file_mb} MB during transfer.")
            if len(buf) + len(chunk) > remaining_bundle_bytes:
                raise BufferError(f"Bundle exceeded {rules.max_bundle_mb} MB during transfer.")
            buf.extend(chunk)
            hasher.update(chunk)

    safe_name = sanitize_filename(raw_name, rules=rules)
    dest = unique_dest_path(attachments_dir, safe_name)
    tmp_part = dest.with_name(f".{dest.name}.part")
    tmp_part.write_bytes(bytes(buf))
    os.replace(tmp_part, dest)

    return {
        "kind": str(spec.get("kind") or "document"),
        "file_id": str(spec.get("file_id") or ""),
        "original_name": raw_name,
        "stored_name": dest.name,
        "stored_path": str(dest),
        "mime_type": str(spec.get("mime_type") or ""),
        "size_bytes": len(buf),
        "sha256": hasher.hexdigest(),
    }


def prepare_buffered_item(
    msg: dict[str, Any],
    *,
    stage_att_dir: Path,
    used_bytes: int,
    rules: TelegramRules,
    file_downloader: DownloadCallback | None,
) -> tuple[dict[str, Any], list[dict[str, Any]], str] | None:
    """Download/sanitize attachments and build a normalized BufferStore item, or None if noop."""
    text_body = str(msg.get("text") or msg.get("caption") or "").strip()
    reply_ctx = extract_reply_context(msg, ist_offset_minutes=rules.ist_offset_minutes)
    att_specs = extract_attachment_specs(msg)
    if not text_body and not att_specs and reply_ctx is None:
        return None
    bundle_cap = rules.max_bundle_mb * 1024 * 1024
    saved_atts: list[dict[str, Any]] = []
    for spec in att_specs:
        meta = download_attachment_safely(spec, stage_att_dir, rules, max(0, bundle_cap - used_bytes), file_downloader)
        used_bytes += meta["size_bytes"]
        saved_atts.append(meta)
    item = {
        "message_id": msg.get("message_id"),
        "unix_ts": msg.get("date"),
        "timestamp_ist": format_ist_timestamp(msg.get("date"), rules.ist_offset_minutes),
        "kind": "media" if saved_atts else "text",
        "text": text_body,
        "reply_context": reply_ctx,
        "attachment_names": [a["stored_name"] for a in saved_atts],
    }
    notes = [p for p in (f"+{len(saved_atts)} file(s)" if saved_atts else "", f"quote@{reply_ctx['timestamp_ist']}" if reply_ctx else "") if p]
    return item, saved_atts, (f" ({', '.join(notes)})" if notes else "")
