"""Format the digest and send it with the Telegram Bot API."""
import time
from datetime import datetime
from html import escape

import requests

from .config import SECTIONS

LIMIT = 4000  # Telegram allows 4096 characters per message
MAX_LINKS = 60  # and 100 formatted parts, such as links, per message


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


def order(items: list[dict]) -> list[dict]:
    """Items in reading order: by section, best first."""
    return [i for section in SECTIONS for i in items if i["section"] == section]


def keyboard(numbered: list[tuple[int, dict]]) -> dict:
    """Two stories per row, each with a 👍 and a 👎."""
    buttons = [
        {"text": f"{n} {emoji}", "callback_data": f"{vote}:{item['id']}"}
        for n, item in numbered
        for vote, emoji in (("up", "👍"), ("down", "👎"))
    ]
    return {"inline_keyboard": [buttons[i : i + 4] for i in range(0, len(buttons), 4)]}


def tick(markup: dict, votes: dict[str, str]) -> dict:
    """Mark the buttons that match recorded votes."""
    rows = []
    for row in markup["inline_keyboard"]:
        rows.append([])
        for button in row:
            vote, _, item_id = button.get("callback_data", "").partition(":")
            text = button["text"].removesuffix(" ✅")
            rows[-1].append({**button, "text": f"{text} ✅" if votes.get(item_id) == vote else text})
    return {"inline_keyboard": rows}


def build(items: list[dict], today: datetime) -> list[dict]:
    """Return messages under Telegram's length limit, each with its vote buttons."""
    header = (f"<b>Tech News Digest · {today.day} {today:%b %Y}</b>\n{len(items)} stories. "
              "Vote below each message; ticks appear within a few hours.")
    messages, text, numbered, section = [], header, [], None
    for n, item in enumerate(order(items), 1):
        block = f"<b>{n}.</b> {entry(item)}"
        if item["section"] != section:
            section = item["section"]
            block = f"<b>▪️ {SECTIONS[section].upper()}</b>\n\n{block}"
        if numbered and len(text) + len(block) + 2 > LIMIT:
            messages.append({"text": text, "reply_markup": keyboard(numbered)})
            text, numbered = block, []
        else:
            text = f"{text}\n\n{block}"
        numbered.append((n, item))
    return messages + [{"text": text, "reply_markup": keyboard(numbered)}]


def build_rest(items: list[dict]) -> list[dict]:
    """List the stories that were not picked as plain links, best first, without buttons."""
    lines = []
    for section, title in [*SECTIONS.items(), (None, "Not scored")]:
        rows = sorted((i for i in items if i.get("section") == section), key=lambda i: -i.get("score", 0))
        for n, item in enumerate(rows):
            name, source = item["title"][:150], item["source"]
            line = f'• <a href="{escape(item["url"])}">{escape(name)}</a> · {escape(source)}'
            size = len(name) + len(source) + 6
            if n == 0:
                line = f"\n<b>{escape(title)}</b>\n{line}"
                size += len(title) + 2
            lines.append((line, size))
    messages, text, length, links = [], f"<b>Everything else today</b> · {len(items)} links", 50, 0
    for line, size in lines:
        # Telegram counts the visible text, so link addresses are left out of the length.
        if links and (length + size > LIMIT - 200 or links >= MAX_LINKS):
            messages.append(text)
            text, length, links = line.lstrip("\n"), size, 1
        else:
            text, length, links = f"{text}\n{line}", length + size, links + 1
    return [{"text": t, "disable_notification": True} for t in messages + [text]] if items else []


def call(token: str, method: str, **params):
    """Call the Bot API and return its result."""
    for attempt in range(4):
        try:
            r = requests.post(f"https://api.telegram.org/bot{token}/{method}", json=params, timeout=30)
            data = r.json()
        except (requests.RequestException, ValueError) as e:
            # The exception text holds the URL, which holds the token.
            raise RuntimeError(f"Telegram request failed: {type(e).__name__}") from None
        if r.status_code == 429 and attempt < 3:
            time.sleep(min(data.get("parameters", {}).get("retry_after", 5), 60))
            continue
        if not r.ok:
            raise RuntimeError(f"Telegram error {r.status_code}: {data.get('description')}")
        return data["result"]


def send(token: str, chat_id: str, messages: list[dict]) -> None:
    for message in messages:
        call(token, "sendMessage", chat_id=chat_id, parse_mode="HTML",
             link_preview_options={"is_disabled": True}, **message)
        time.sleep(1)
