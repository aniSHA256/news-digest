"""Format the digest and send it with the Telegram Bot API."""
import time
from datetime import datetime
from html import escape

import requests

from .config import SECTIONS

LIMIT = 4000  # Telegram allows 4096 characters per message


def entry(item: dict) -> str:
    lines = [f'<b><a href="{escape(item["url"])}">{escape(item["title"][:200])}</a></b>']
    notes = [item["source"]]
    if item.get("excerpt_only"):
        notes.append("from the preview only")
    lines.append(f"<i>{escape(' · '.join(notes))}</i>")
    if item.get("summary"):
        lines.append(escape(item["summary"][:900]))
    if item.get("why"):
        lines.append(f"→ {escape(item['why'][:400])}")
    also = [f'<a href="{escape(a["url"])}">{escape(a["source"])}</a>' for a in item.get("also", [])[:3]]
    if also:
        lines.append("Also: " + ", ".join(also))
    return "\n".join(lines)


def build(items: list[dict], today: datetime) -> list[str]:
    """Return the digest as messages under Telegram's length limit."""
    blocks = [f"<b>Tech News Digest · {today.day} {today:%b %Y}</b>\n{len(items)} stories"]
    for section, title in SECTIONS.items():
        entries = [entry(i) for i in items if i["section"] == section]
        if entries:
            # Keep each heading attached to its first entry.
            entries[0] = f"<b>▪️ {title.upper()}</b>\n\n{entries[0]}"
            blocks.extend(entries)
    messages, current = [], ""
    for block in blocks:
        if current and len(current) + len(block) + 2 > LIMIT:
            messages.append(current)
            current = block
        else:
            current = f"{current}\n\n{block}" if current else block
    return messages + [current]


def send(token: str, chat_id: str, messages: list[str]) -> None:
    for text in messages:
        for attempt in range(4):
            try:
                r = requests.post(
                    f"https://api.telegram.org/bot{token}/sendMessage",
                    json={
                        "chat_id": chat_id,
                        "text": text,
                        "parse_mode": "HTML",
                        "link_preview_options": {"is_disabled": True},
                    },
                    timeout=30,
                )
            except requests.RequestException as e:
                # The exception text holds the URL, which holds the token.
                raise RuntimeError(f"Telegram request failed: {type(e).__name__}") from None
            if r.status_code == 429 and attempt < 3:
                time.sleep(min(r.json().get("parameters", {}).get("retry_after", 5), 60))
                continue
            if not r.ok:
                raise RuntimeError(f"Telegram error {r.status_code}: {r.json().get('description')}")
            break
        time.sleep(1)
