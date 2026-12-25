"""Collect 👍/👎 taps from Telegram and turn them into guidance for scoring."""
from datetime import datetime, timedelta

from . import telegram

KEEP_DAYS = 90
SENT_DAYS = 14
EXAMPLES = 40  # most recent votes of each kind shown to the scoring model


def remember(state: dict, items: list[dict], now: datetime) -> None:
    """Record what was sent, so a later tap can be matched to its story."""
    day = now.date().isoformat()
    for i in items:
        state["sent"][i["id"]] = {"title": i["title"], "source": i["source"], "date": day}


def prune(state: dict, now: datetime) -> None:
    for name, days in (("sent", SENT_DAYS), ("feedback", KEEP_DAYS)):
        cutoff = (now - timedelta(days=days)).date().isoformat()
        state[name] = {k: v for k, v in state[name].items() if v["date"] >= cutoff}


def collect(state: dict, token: str, chat_id: str, now: datetime) -> int:
    """Read new taps into state["feedback"] and tick the tapped buttons."""
    taps, touched = 0, {}
    while updates := telegram.call(
        token, "getUpdates", offset=state["telegram_offset"], allowed_updates=["message", "callback_query"]
    ):
        for update in updates:
            state["telegram_offset"] = update["update_id"] + 1
            query = update.get("callback_query") or {}
            message = query.get("message") or {}
            # Anyone can find the bot, so only the owner's chat counts.
            if str(message.get("chat", {}).get("id")) != str(chat_id):
                continue
            vote, _, item_id = query.get("data", "").partition(":")
            story = state["sent"].get(item_id)
            if vote not in ("up", "down") or not story:
                continue
            state["feedback"].pop(item_id, None)  # keep the newest vote last
            state["feedback"][item_id] = {**story, "vote": vote, "date": now.date().isoformat()}
            touched[message["message_id"]] = message.get("reply_markup")
            taps += 1
    votes = {k: v["vote"] for k, v in state["feedback"].items()}
    for message_id, markup in touched.items():
        if not markup:
            continue
        try:
            telegram.call(token, "editMessageReplyMarkup", chat_id=chat_id, message_id=message_id,
                          reply_markup=telegram.tick(markup, votes))
        except RuntimeError as e:  # the vote is already recorded; the tick is cosmetic
            print(f"note: could not update buttons: {e}")
    return taps


def guidance(state: dict) -> str:
    """Describe past votes for the scoring prompt, or return an empty string."""
    def titles(vote):
        rows = [f"- {v['title']} ({v['source']})" for v in state["feedback"].values() if v["vote"] == vote]
        return "\n".join(rows[-EXAMPLES:]) or "- none yet"

    if not state["feedback"]:
        return ""
    return f"""# Stories the reader voted on

Raise the score of stories similar in topic and style to the liked ones, and lower it for ones similar to the disliked ones. One vote is weak evidence; a pattern across several is strong. Don't mark down a whole topic or source because of a single dislike.

Liked:
{titles("up")}

Disliked:
{titles("down")}"""
