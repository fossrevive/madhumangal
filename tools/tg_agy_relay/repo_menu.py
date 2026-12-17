"""Interactive 2-level Telegram inline-keyboard menu for /repo release channels."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
import urllib.parse

from .formatter import esc, strip_html_tags

REPO_CALLBACK_PREFIX = "repo:"

REPO_CHANNELS: dict[str, dict[str, Any]] = {
    "dev": {
        "key": "dev",
        "button_label": "🧪 Dev (/dev/repo)",
        "title": "🧪 Dev Channel (/dev/repo)",
        "url": "https://fossrevive.github.io/fdroid-repo/dev/repo",
        "fdroid_deeplink": "fdroidrepos://fossrevive.github.io/fdroid-repo/dev/repo",
        "fdroid_supported": True,
        "obtainium_url": "https://fossrevive.github.io/fdroid-repo/dev/repo",
        "obtainium_tag_filter": "",
        "app_id": "io.github.fossrevive.madhumangal.dev",
        "summary": "AI-verified dev builds (.dev track for Madhumangal + 5 companions).",
        "share_text": "FOSSRevive Dev F-Droid Repo (Madhumangal & companions)",
    },
    "main": {
        "key": "main",
        "button_label": "🚀 Main (/repo)",
        "title": "🚀 Main Channel (/repo)",
        "url": "https://fossrevive.github.io/fdroid-repo/repo",
        "fdroid_deeplink": "fdroidrepos://fossrevive.github.io/fdroid-repo/repo",
        "fdroid_supported": True,
        "obtainium_url": "https://fossrevive.github.io/fdroid-repo/repo",
        "obtainium_tag_filter": "",
        "app_id": "io.github.fossrevive.madhumangal.beta",
        "summary": "Public Main / Beta F-Droid repository (human-confirmed releases).",
        "share_text": "FOSSRevive Main F-Droid Repo (Madhumangal)",
    },
    "nightly": {
        "key": "nightly",
        "button_label": "🌙 Nightly (Obtainium)",
        "title": "🌙 Nightly Channel (Obtainium)",
        "url": "https://github.com/fossrevive/madhumangal/releases",
        "fdroid_deeplink": "",
        "fdroid_supported": False,
        "obtainium_url": "https://github.com/fossrevive/madhumangal/releases",
        "obtainium_tag_filter": "nightly-*",
        "app_id": "io.github.fossrevive.madhumangal",
        "summary": "Bleeding-edge GitHub prereleases tracked via Obtainium tag filter.",
        "share_text": "Madhumangal Nightly Releases (Obtainium tag filter: nightly-*)",
    },
}

REPO_COMMAND_SPEC: dict[str, Any] = {
    "command": "repo",
    "aliases": ["repos", "fdroid", "obtainium"],
    "category": "Distribution",
    "args": "[dev|main|nightly]",
    "usage": "/repo [dev|main|nightly]",
    "example": "/repo",
    "description": "Interactive F-Droid & Obtainium channel links (Dev, Main, Nightly)",
    "voice_hints": ["add repo", "fdroid repo", "obtainium link", "nightly repo"],
    "requires_confirm": False,
    "subcommands": [
        {"name": "dev", "args": "", "description": "Open Dev (/dev/repo) channel actions", "example": "/repo dev"},
        {"name": "main", "args": "", "description": "Open Main (/repo) channel actions", "example": "/repo main"},
        {"name": "nightly", "args": "", "description": "Open Nightly (Obtainium) channel actions", "example": "/repo nightly"},
    ],
}


@dataclass(frozen=True)
class RepoCallbackResult:
    """Result of handling a repo:* Telegram callback_query."""

    handled: bool
    toast_text: str = ""
    edit_html: str | None = None
    edit_reply_markup: dict[str, Any] | None = None
    send_html: str | None = None


def build_channel_picker_keyboard() -> dict[str, Any]:
    """Level-1 inline keyboard offering Dev, Main, and Nightly channels."""
    rows = [
        [{"text": ch["button_label"], "callback_data": f"repo:ch:{key}"}]
        for key, ch in REPO_CHANNELS.items()
    ]
    return {"inline_keyboard": rows}


def build_share_url(channel_key: str) -> str:
    """Build Telegram t.me/share/url link (https:// only, compliant with Bot API)."""
    ch = REPO_CHANNELS[channel_key]
    qs = urllib.parse.urlencode({"url": ch["url"], "text": ch["share_text"]})
    return f"https://t.me/share/url?{qs}"


def build_channel_actions_keyboard(channel_key: str) -> dict[str, Any]:
    """Level-2 inline keyboard for a specific release channel."""
    ch = REPO_CHANNELS[channel_key]
    share_btn = {"text": "🔗 Share Link", "url": build_share_url(channel_key)}
    if ch["fdroid_supported"]:
        rows = [
            [
                {"text": "📲 Add to F-Droid", "callback_data": f"repo:act:{channel_key}:fdroid"},
                {"text": "📦 Obtainium", "callback_data": f"repo:act:{channel_key}:obtainium"},
            ],
            [
                {"text": "📋 Copy Link", "callback_data": f"repo:act:{channel_key}:copy"},
                share_btn,
            ],
            [{"text": "⬅️ Back to Channels", "callback_data": "repo:back"}],
        ]
    else:
        rows = [
            [
                {"text": "📦 Obtainium", "callback_data": f"repo:act:{channel_key}:obtainium"},
                {"text": "📋 Copy Link", "callback_data": f"repo:act:{channel_key}:copy"},
            ],
            [share_btn],
            [{"text": "⬅️ Back to Channels", "callback_data": "repo:back"}],
        ]
    return {"inline_keyboard": rows}


def render_repo_home_html() -> str:
    """Render Level-1 HTML message listing all 3 channels."""
    return (
        "📦 <b>Madhumangal Release Channels</b>\n\n"
        "Pick a channel below for F-Droid, Obtainium, 1-tap copy, or share actions:\n"
        f"• <b>Dev:</b> <code>{esc(REPO_CHANNELS['dev']['url'])}</code>\n"
        f"• <b>Main:</b> <code>{esc(REPO_CHANNELS['main']['url'])}</code>\n"
        f"• <b>Nightly:</b> <code>{esc(REPO_CHANNELS['nightly']['url'])}</code> "
        f"(tag <code>{esc(REPO_CHANNELS['nightly']['obtainium_tag_filter'])}</code>)"
    )


def render_channel_card_html(channel_key: str, action: str | None = None) -> str:
    """Render Level-2 HTML card for a channel and optional selected action guide."""
    ch = REPO_CHANNELS[channel_key]
    lines = [
        f"<b>{esc(ch['title'])}</b>",
        esc(ch["summary"]),
        "",
        f"🌐 <b>Repo URL:</b> <code>{esc(ch['url'])}</code>",
    ]
    if ch["obtainium_tag_filter"]:
        lines.append(f"🏷️ <b>Obtainium Tag Filter:</b> <code>{esc(ch['obtainium_tag_filter'])}</code>")

    if action == "fdroid":
        lines.append("")
        if ch["fdroid_supported"]:
            lines.extend([
                "📲 <b>Add to F-Droid Setup</b>",
                "1. Open <b>F-Droid</b> → <b>Settings</b> → <b>Repositories</b> → <b>+</b>",
                f"2. Paste HTTPS URL: <code>{esc(ch['url'])}</code>",
                f"3. Or copy deep link: <code>{esc(ch['fdroid_deeplink'])}</code>",
                "<i>(Tap a link above to copy; Telegram disables fdroidrepos:// in URL buttons.)</i>",
            ])
        else:
            lines.extend([
                "ℹ️ <b>F-Droid Not Used for Nightly</b>",
                "Nightly builds use GitHub prereleases via Obtainium only (no 3rd F-Droid index).",
                f"Use <b>Obtainium</b> with tag filter <code>{esc(ch['obtainium_tag_filter'])}</code>.",
            ])
    elif action == "obtainium":
        lines.append("")
        lines.append("📦 <b>Obtainium Setup</b>")
        lines.append(f"• <b>Source URL:</b> <code>{esc(ch['obtainium_url'])}</code>")
        if ch["obtainium_tag_filter"]:
            lines.extend([
                f"• <b>Tag Filter:</b> <code>{esc(ch['obtainium_tag_filter'])}</code>",
                "• Enable <b>Include prereleases</b> in Obtainium → Add App.",
            ])
        else:
            lines.extend([
                f"• <b>App ID:</b> <code>{esc(ch['app_id'])}</code>",
                "• Paste URL in Obtainium → Add App (F-Droid Repo source).",
            ])
    else:
        lines.extend(["", "<i>Choose an action below:</i>"])

    return "\n".join(lines)


def render_copy_link_html(channel_key: str) -> str:
    """Render clean 1-tap copyable Telegram HTML message for the channel URL."""
    ch = REPO_CHANNELS[channel_key]
    lines = [
        f"📋 <b>{esc(ch['button_label'])} — 1-Tap Copy</b>",
        f"<code>{esc(ch['url'])}</code>",
    ]
    if ch["obtainium_tag_filter"]:
        lines.append(f"Obtainium tag filter: <code>{esc(ch['obtainium_tag_filter'])}</code>")
    return "\n".join(lines)


def render_repo_command(args: list[str], *, as_html: bool = True) -> tuple[str, dict[str, Any] | None]:
    """Build reply text and optional inline keyboard for `/repo [dev|main|nightly]`."""
    channel_key = args[0].strip().lower() if args else ""
    if channel_key in REPO_CHANNELS:
        html_text = render_channel_card_html(channel_key)
        markup = build_channel_actions_keyboard(channel_key)
    else:
        html_text = render_repo_home_html()
        markup = build_channel_picker_keyboard()
    if not as_html:
        return strip_html_tags(html_text), None
    return html_text, markup


def handle_repo_callback(data: str) -> RepoCallbackResult:
    """Parse and execute `repo:*` inline keyboard callback data."""
    raw = (data or "").strip()
    if not raw.startswith(REPO_CALLBACK_PREFIX):
        return RepoCallbackResult(handled=False)

    parts = raw.split(":")
    if raw == "repo:back":
        return RepoCallbackResult(
            handled=True,
            toast_text="Back to release channels",
            edit_html=render_repo_home_html(),
            edit_reply_markup=build_channel_picker_keyboard(),
        )

    if len(parts) == 3 and parts[1] == "ch" and parts[2] in REPO_CHANNELS:
        ch_key = parts[2]
        return RepoCallbackResult(
            handled=True,
            toast_text=f"Selected {REPO_CHANNELS[ch_key]['button_label']}",
            edit_html=render_channel_card_html(ch_key),
            edit_reply_markup=build_channel_actions_keyboard(ch_key),
        )

    if len(parts) == 4 and parts[1] == "act" and parts[2] in REPO_CHANNELS:
        ch_key, action = parts[2], parts[3]
        if action in ("fdroid", "obtainium"):
            toast = "📲 F-Droid instructions" if action == "fdroid" else "📦 Obtainium setup"
            return RepoCallbackResult(
                handled=True,
                toast_text=toast,
                edit_html=render_channel_card_html(ch_key, action=action),
                edit_reply_markup=build_channel_actions_keyboard(ch_key),
            )
        if action == "copy":
            return RepoCallbackResult(
                handled=True,
                toast_text="📋 Sent copyable link",
                send_html=render_copy_link_html(ch_key),
            )

    return RepoCallbackResult(handled=True, toast_text="Unknown or expired repo action")
