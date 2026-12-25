"""Command line entry point.

python -m digest run               collect, and send if today's digest is due
python -m digest run --force       send now, even if one was already sent today
python -m digest preview           show what is new; no keys, nothing sent or saved
python -m digest preview --write   the same with scores and summaries (needs a Claude key)
"""
import argparse
import os
from datetime import datetime, timedelta, timezone

import anthropic

from . import article, collect, feedback, llm, mail, store, telegram
from .config import (
    MAX_AGE_DAYS, MAX_CANDIDATES, PROFILE_FILE, SEND_AFTER, STATE_FILE, TIMEZONE, load_sources,
)
from .select import choose, dedupe, leftover


def is_due(now: datetime, last_sent: str | None) -> bool:
    local = now.astimezone(TIMEZONE)
    return local.time() >= SEND_AFTER and last_sent != local.date().isoformat()


def add_pending(state: dict, items: list[dict], now: datetime) -> None:
    """Queue new items, dropping any that have waited too long."""
    for item in items:
        item["found"] = now.isoformat()
    cutoff = (now - timedelta(days=MAX_AGE_DAYS)).isoformat()
    state["pending"] = [i for i in state["pending"] + items if i["found"] >= cutoff]


def write_digest(state: dict, sources: list) -> tuple[list[dict], list[dict]]:
    """Return the summarised picks and everything else, which costs no extra tokens."""
    items = state["pending"]
    client, usage = anthropic.Anthropic(), llm.Usage()
    newest = sorted(items, key=lambda i: i["published"] or i["found"], reverse=True)
    stories = dedupe(newest)
    scored = llm.score(client, stories[:MAX_CANDIDATES], PROFILE_FILE.read_text(), usage,
                       feedback.guidance(state))
    chosen = choose(scored, {s.name: s.min_score for s in sources})
    scored_ids = {i["id"] for i in scored}
    rest = leftover(scored + [i for i in stories if i["id"] not in scored_ids], chosen)
    for item in chosen:
        print(f"  {item['score']:>2} {item['section']:<11} [{item['source']}] {item['title']}")
    texts = article.read_all(chosen)
    for item in chosen:
        item["excerpt_only"] = not texts[item["id"]]
    written = llm.summarise(client, chosen, texts, usage)
    print(f"scored {len(scored)}, chose {len(chosen)}. Tokens: {usage}")
    if written and all(i.get("unsummarised") for i in written):
        raise RuntimeError("every summary failed")
    return written, rest


def main() -> None:
    parser = argparse.ArgumentParser(prog="digest")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("run").add_argument("--force", action="store_true")
    sub.add_parser("preview").add_argument("--write", action="store_true")
    args = parser.parse_args()

    now = datetime.now(timezone.utc)
    sources = load_sources()
    state = store.load(STATE_FILE)
    items, errors = collect.collect(sources, state, now)
    print(f"{len(items)} new items from {len(sources) - len(errors)} of {len(sources)} sources")
    for name, error in errors.items():
        print(f"warning: {name}: {error}")
    if len(errors) == len(sources):
        raise SystemExit("every source failed")
    add_pending(state, items, now)

    if args.command == "preview":
        if args.write:
            picks, rest = write_digest(state, sources)
            messages = telegram.build(picks, now.astimezone(TIMEZONE)) + telegram.build_rest(rest)
            print("\n\n=====\n\n".join(m["text"] for m in messages))
        else:
            for i in dedupe(state["pending"]):
                print(f"- [{i['source']}] {i['title']}\n  {i['url']}")
        return

    state["source_errors"] = {
        name: state["source_errors"].get(name, 0) + 1 for name in errors
    }  # consecutive failures
    feedback.prune(state, now)
    token, chat_id = os.environ["TELEGRAM_BOT_TOKEN"], os.environ["TELEGRAM_CHAT_ID"]
    try:
        print(f"{feedback.collect(state, token, chat_id, now)} new votes, {len(state['feedback'])} in total")
    except RuntimeError as e:  # the next run reads them again
        print(f"warning: could not read votes: {e}")
    store.save(STATE_FILE, state, now)  # keep what was collected even if sending fails

    if not (args.force or is_due(now, state["last_sent"])):
        print("digest not due")
        return
    digest, rest = write_digest(state, sources) if state["pending"] else ([], [])
    local = now.astimezone(TIMEZONE)
    if digest:
        telegram.send(token, chat_id, telegram.build(digest, local))
    else:
        telegram.send(token, chat_id, [{"text": "No stories worth your time today."}])
    state["last_sent"] = local.date().isoformat()
    state["pending"] = []
    feedback.remember(state, digest, now)
    # Saved here so a problem with the extra links or email can't send the picks twice.
    store.save(STATE_FILE, state, now)
    print(f"sent {len(digest)} stories to Telegram")
    if rest:
        telegram.send(token, chat_id, telegram.build_rest(rest))
        print(f"sent {len(rest)} other links")

    address, password = os.environ.get("GMAIL_ADDRESS"), os.environ.get("GMAIL_APP_PASSWORD")
    if digest and address and password:
        mail.send(address, password, mail.build(digest, local, address))
        print("sent the email")
    elif digest:
        print("email is not set up")


if __name__ == "__main__":
    main()
