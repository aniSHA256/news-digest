import json
import re
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import anthropic
import httpx2
import pytest

from digest import __main__ as cli
from digest import collect, feedback, llm, mail, store, telegram
from digest.config import MAX_ITEMS, SECTIONS, Source, load_sources
from digest.select import choose, dedupe, leftover

NOW = datetime(2026, 12, 25, 3, 0, tzinfo=timezone.utc)


def item(n, source="S", title=None, **kw):
    return {"id": str(n), "title": title or f"Unique{n} headline{n} number{n}", "url": f"https://x.com/{n}",
            "source": source, "published": NOW.isoformat(), "found": NOW.isoformat(), "excerpt": "text", **kw}


def rss(*entries):
    body = "".join(f"<item><title>{t}</title><link>{u}</link><pubDate>{d}</pubDate></item>" for t, u, d in entries)
    return f'<rss version="2.0"><channel><title>f</title>{body}</channel></rss>'.encode()


def test_sources_are_valid():
    sources = load_sources()
    assert len(sources) >= 15
    assert len({s.name for s in sources}) == len(sources)
    assert all(s.link_prefix for s in sources if s.type == "page")


def test_tracking_parameters_do_not_change_identity():
    assert collect.clean_url("https://M.com/a?utm_source=x&id=3#top") == "https://m.com/a?id=3"
    assert collect.key("https://www.m.com/a/?source=rss") == collect.key("https://m.com/a")
    assert collect.key("https://m.com/a?id=1") != collect.key("https://m.com/a?id=2")


def test_collect_skips_old_and_seen_and_survives_a_broken_source(monkeypatch):
    def fake(url, timeout=20):
        if "bad" in url:
            raise ValueError("boom")
        return rss(("New", "https://a.com/new", "Thu, 24 Dec 2026 10:00:00 GMT"),
                   ("Old", "https://a.com/old", "Tue, 01 Dec 2026 10:00:00 GMT"))

    monkeypatch.setattr(collect, "fetch", fake)
    state = {"seen": {}}
    sources = [Source("Good", "https://good"), Source("Bad", "https://bad")]
    items, errors = collect.collect(sources, state, NOW)
    assert [i["title"] for i in items] == ["New"]
    assert list(errors) == ["Bad"]
    assert len(state["seen"]) == 1
    assert collect.collect(sources, state, NOW)[0] == []


def test_page_source_reads_new_articles_once(monkeypatch):
    pages = {"https://a.com/news": b'<a href="/news/policy"></a><a href="/news/big-launch"></a><a href="/news/old-one"></a>'}
    for slug, date in (("big-launch", "2026-12-24"), ("old-one", "2026-11-01")):
        pages[f"https://a.com/news/{slug}"] = (
            f'<html><head><title>{slug}</title><meta property="og:title" content="{slug}">'
            f'<meta property="article:published_time" content="{date}"></head><body><p>x</p></body></html>').encode()
    calls = []
    monkeypatch.setattr(collect, "fetch", lambda url, timeout=20: calls.append(url) or pages[url])
    state, source = {"seen": {}}, Source("A", "https://a.com/news", "page", "/news/")
    items, errors = collect.collect([source], state, NOW)
    assert not errors and [i["url"] for i in items] == ["https://a.com/news/big-launch"]
    calls.clear()
    assert collect.collect([source], state, NOW)[0] == [] and calls == ["https://a.com/news"]


def test_fetch_rejects_other_schemes():
    with pytest.raises(ValueError):
        collect.fetch("file:///etc/passwd")


def test_fetch_retries_server_errors_once_but_not_missing_pages(monkeypatch):
    monkeypatch.setattr(collect.time, "sleep", lambda s: None)
    calls = []

    def respond(status):
        def download(url, timeout):
            calls.append(status)
            if status == 200 or (status == 502 and len(calls) > 1):
                return b"ok"
            raise collect.requests.HTTPError(response=SimpleNamespace(status_code=status))
        return download

    monkeypatch.setattr(collect, "_download", respond(502))
    assert collect.fetch("https://a.com") == b"ok" and len(calls) == 2
    calls.clear()
    monkeypatch.setattr(collect, "_download", respond(404))
    with pytest.raises(collect.requests.HTTPError):
        collect.fetch("https://a.com")
    assert len(calls) == 1


def test_similar_titles_merge_and_different_ones_do_not():
    out = dedupe([item(1, "A", "OpenAI launches GPT-6 model"), item(2, "B", "OpenAI launches the new GPT-6 model"),
                  item(3, "C", "Netflix rebuilds its cache layer")])
    assert [i["id"] for i in out] == ["1", "3"]
    assert out[0]["also"] == [{"source": "B", "url": "https://x.com/2"}]


def test_choose_applies_minimum_story_and_source_limits():
    scored = [item(1, "A", score=9, story="s"), item(2, "B", score=8, story="s"), item(3, "Strict", score=7, story="t")]
    scored += [item(n, "Busy", score=7, story=f"b{n}") for n in range(10, 16)]
    out = choose(scored, {"Strict": 8})
    assert [i["id"] for i in out] == ["1", "10", "11", "12"]
    assert out[0]["also"][0]["source"] == "B"
    many = [item(n, f"S{n}", score=8, story=f"m{n}") for n in range(100, 140)]
    assert len(choose(many, {})) == MAX_ITEMS


def test_due_once_per_day_after_send_time():
    before = datetime(2026, 12, 25, 1, 59, tzinfo=timezone.utc)  # 07:29 IST
    assert not cli.is_due(before, "2026-12-24")
    assert cli.is_due(NOW, "2026-12-24")
    assert not cli.is_due(NOW, "2026-12-25")
    assert not cli.is_due(datetime(2026, 12, 25, 20, 17, tzinfo=timezone.utc), "2026-12-25")  # 01:47 IST next day


def test_pending_items_expire():
    old = item(1, found=(NOW - timedelta(days=5)).isoformat())
    state = {"pending": [old]}
    cli.add_pending(state, [item(2)], NOW)
    assert [i["id"] for i in state["pending"]] == ["2"]


def test_state_round_trip_prunes_old_entries(tmp_path):
    path = tmp_path / "s" / "state.json"
    state = store.load(path)
    state["seen"] = {"old": "2026-01-01", "new": "2026-12-24"}
    store.save(path, state, NOW)
    assert store.load(path)["seen"] == {"new": "2026-12-24"}


def test_messages_are_escaped_split_and_complete():
    items = [item(n, title=f"<b>T{n}</b> & co", section=list(SECTIONS)[n % 6], summary="s" * 700, why="w") for n in range(15)]
    messages = telegram.build(items, NOW)
    assert len(messages) > 1 and all(len(m["text"]) <= 4096 for m in messages)
    text = "".join(m["text"] for m in messages)
    assert "&lt;b&gt;T3&lt;/b&gt; &amp; co" in text
    assert all(text.count(f'href="https://x.com/{n}"') == 1 for n in range(15))
    for m in (m["text"] for m in messages):
        for tag in ("b", "i", "a"):
            assert len(re.findall(rf"<{tag}[ >]", m)) == m.count(f"</{tag}>")


def test_telegram_failure_does_not_reveal_the_token(monkeypatch):
    def fail(url, **kw):
        raise telegram.requests.ConnectionError(url)

    monkeypatch.setattr(telegram.requests, "post", fail)
    with pytest.raises(RuntimeError) as e:
        telegram.send("SECRET", "1", [{"text": "hi"}])
    assert "SECRET" not in str(e.value) and e.value.__suppress_context__


def claude(handler):
    """A real SDK client whose network layer is replaced by `handler`."""
    def respond(request):
        status, out = handler(json.loads(request.content), request)
        if status != 200:
            return httpx2.Response(status, json={"type": "error", "error": {"type": "x", "message": "no"}})
        stop, text = out
        return httpx2.Response(200, json={
            "id": "m", "type": "message", "role": "assistant", "model": "m", "stop_reason": stop, "stop_sequence": None,
            "content": [{"type": "text", "text": text}] if text else [], "usage": {"input_tokens": 10, "output_tokens": 5}})
    return anthropic.Anthropic(api_key="test", max_retries=0, http_client=anthropic.DefaultHttpxClient(
        transport=httpx2.MockTransport(respond)))


def test_score_ignores_invented_ids_and_clamps():
    def handler(body, request):
        assert body["model"] == "claude-haiku-5-5"
        assert body["output_config"]["format"]["type"] == "json_schema"
        rows = [{"id": "1", "score": 14, "section": "tools", "story": "a"},
                {"id": "made-up", "score": 9, "section": "tools", "story": "b"}]
        return 200, ("end_turn", json.dumps({"items": rows}))

    out = llm.score(claude(handler), [item(1), item(2)], "p", llm.Usage())
    assert [(i["id"], i["score"], i["section"]) for i in out] == [("1", 10, "tools")]


def test_score_fails_loudly_when_nothing_is_scored():
    with pytest.raises(RuntimeError):
        llm.score(claude(lambda b, r: (500, None)), [item(1)], "p", llm.Usage())
    with pytest.raises(anthropic.AuthenticationError):
        llm.score(claude(lambda b, r: (401, None)), [item(1)], "p", llm.Usage())


def test_one_failed_summary_keeps_the_item():
    def handler(body, request):
        assert body["model"] == "claude-sonnet-5-6" and body["fallbacks"] == "default"
        assert "server-side-fallback-2026-07-01" in request.headers["anthropic-beta"]
        if "/bad" in body["messages"][0]["content"]:
            return 200, ("refusal", "")
        return 200, ("end_turn", json.dumps({"summary": "ok", "why_it_matters": "y"}))

    usage = llm.Usage()
    out = llm.summarise(claude(handler), [item(1), item(2, title="/bad")], {"1": "full"}, usage)
    assert out[0]["summary"] == "ok" and out[0]["why"] == "y"
    assert out[1]["summary"] == "text" and out[1]["unsummarised"]
    assert usage.tokens["claude-sonnet-5-6"][0] == 20


def test_run_sends_once_and_keeps_items_when_sending_fails(monkeypatch, tmp_path):
    path, sent = tmp_path / "state.json", []
    monkeypatch.setattr(cli, "STATE_FILE", path)
    monkeypatch.setattr(cli.collect, "collect", lambda s, state, now: ([item(1)], {}) if not path.exists() else ([], {}))
    monkeypatch.setattr(cli, "write_digest", lambda state, s: ([{**i, "section": "tools", "summary": "s"} for i in state["pending"]], []))
    monkeypatch.setattr(cli, "is_due", lambda now, last: last is None)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "1")
    monkeypatch.setattr("sys.argv", ["digest", "run"])
    monkeypatch.setattr(cli.feedback, "collect", lambda *a: 0)
    monkeypatch.setenv("GMAIL_ADDRESS", "me@example.com")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "p")
    mailed = []

    def mail_fails(*a):
        mailed.append(a)
        raise RuntimeError("mail down")

    monkeypatch.setattr(cli.mail, "send", mail_fails)

    def fail(*a):
        raise RuntimeError("down")

    monkeypatch.setattr(cli.telegram, "send", fail)
    with pytest.raises(RuntimeError):
        cli.main()
    assert len(store.load(path)["pending"]) == 1 and store.load(path)["last_sent"] is None

    monkeypatch.setattr(cli.telegram, "send", lambda t, c, m: sent.append(m))
    with pytest.raises(RuntimeError, match="mail down"):
        cli.main()
    cli.main()  # an email failure must not send Telegram twice
    assert len(sent) == 1 and len(mailed) == 1 and store.load(path)["pending"] == []
    assert list(store.load(path)["sent"]) == ["1"]


def test_buttons_match_the_numbered_stories():
    items = [item(n, section=list(SECTIONS)[n % 6], summary="s" * 700) for n in range(15)]
    seen = 0
    for m in telegram.build(items, NOW):
        buttons = [b for row in m["reply_markup"]["inline_keyboard"] for b in row]
        for up, down in zip(buttons[::2], buttons[1::2]):
            seen += 1
            n, item_id = up["text"].split()[0], up["callback_data"].removeprefix("up:")
            assert n == str(seen) and down["callback_data"] == f"down:{item_id}"
            assert f'<b>{n}.</b> <b><a href="https://x.com/{item_id}">' in m["text"]
    assert seen == 15


def test_votes_are_recorded_only_from_the_owner(monkeypatch):
    markup = telegram.keyboard([(1, item("a")), (2, item("b"))])

    def tap(update_id, data, chat):
        return {"update_id": update_id, "callback_query": {
            "data": data, "message": {"message_id": 5, "chat": {"id": chat}, "reply_markup": markup}}}

    batches = iter([[tap(1, "up:a", 7), tap(2, "down:b", 999), {"update_id": 3, "message": {"chat": {"id": 7}}}],
                    [tap(4, "down:a", 7), tap(5, "up:unknown", 7), tap(6, "junk", 7)], []])
    edits = []

    def call(token, method, **params):
        if method == "getUpdates":
            return next(batches)
        edits.append(params)

    monkeypatch.setattr(telegram, "call", call)
    state = store.load(store.Path("/nonexistent"))
    feedback.remember(state, [item("a", title="Story A"), item("b")], NOW)
    assert feedback.collect(state, "t", "7", NOW) == 2
    assert state["telegram_offset"] == 7
    assert {k: v["vote"] for k, v in state["feedback"].items()} == {"a": "down"}
    texts = [b["text"] for b in edits[0]["reply_markup"]["inline_keyboard"][0]]
    assert len(edits) == 1 and texts == ["1 👍", "1 👎 ✅", "2 👍", "2 👎"]
    assert "- Story A (S)" in feedback.guidance(state).split("Disliked:")[1]


def test_votes_reach_the_scoring_prompt():
    seen = []

    def handler(body, request):
        seen.append(body["system"])
        return 200, ("end_turn", json.dumps({"items": [{"id": "1", "score": 7, "section": "tools", "story": "a"}]}))

    assert feedback.guidance({"feedback": {}}) == ""
    llm.score(claude(handler), [item(1)], "p", llm.Usage(), "VOTES")
    assert "VOTES" in seen[0]


def test_email_is_escaped_and_has_every_link():
    items = [item(n, title=f"<i>T{n}</i>", section="tools", summary="s", why="w") for n in range(15)]
    message = mail.build(items, NOW, "me@example.com")
    html = message.get_body(("html",)).get_content()
    text = message.get_body(("plain",)).get_content()
    assert "15 stories" in message["Subject"] and "<i>" not in html
    assert all(f'href="https://x.com/{n}"' in html and f"https://x.com/{n}\n" in text for n in range(15))


def test_email_errors_do_not_reveal_the_address(monkeypatch):
    class Smtp:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def login(self, *a): pass
        def send_message(self, m): raise mail.smtplib.SMTPRecipientsRefused({"me@example.com": (550, b"no")})

    monkeypatch.setattr(mail.smtplib, "SMTP_SSL", Smtp)
    monkeypatch.setattr(mail.time, "sleep", lambda s: None)
    with pytest.raises(RuntimeError) as e:
        mail.send("me@example.com", "pw", mail.build([], NOW, "me@example.com"))
    assert "example.com" not in str(e.value)


def test_rest_lists_every_unpicked_story_within_telegram_limits():
    items = [item(n, title=f"<T{n}> " + "x" * 90, section=list(SECTIONS)[n % 6], score=n % 7) for n in range(200)]
    del items[0]["section"], items[0]["score"]  # one that was never scored
    messages = telegram.build_rest(items)
    text = "\n".join(m["text"] for m in messages)
    assert all(text.count(f'href="https://x.com/{n}"') == 1 for n in range(200))
    for m in messages:
        visible = re.sub(r"<[^>]+>", "", m["text"])
        assert len(visible) <= 4096 and m["text"].count("<a ") + m["text"].count("<b>") <= 100
        assert m["disable_notification"] and "reply_markup" not in m
    assert telegram.build_rest([]) == []


def test_picks_and_rest_cover_everything_with_no_extra_claude_calls(monkeypatch):
    calls = []

    def handler(body, request):
        calls.append(body["model"])
        if "haiku" in body["model"]:
            rows = [{"id": i["id"], "score": 9 if i["id"] in "12" else 2, "section": "tools",
                     "story": "same" if i["id"] in "12" else i["id"]}
                    for i in json.loads(body["messages"][0]["content"]) if i["id"] != "5"]
            return 200, ("end_turn", json.dumps({"items": rows}))
        return 200, ("end_turn", json.dumps({"summary": "ok", "why_it_matters": "y"}))

    client = claude(handler)
    monkeypatch.setattr(cli.anthropic, "Anthropic", lambda: client)
    monkeypatch.setattr(cli.article, "read_all", lambda items: {i["id"]: "text" for i in items})
    state = store.load(store.Path("/nonexistent"))
    state["pending"] = [item(n) for n in range(1, 6)]
    picks, rest = cli.write_digest(state, [])
    assert [i["id"] for i in picks] == ["1"]
    assert sorted(i["id"] for i in rest) == ["3", "4", "5"]  # 2 is linked from story 1
    assert calls == ["claude-haiku-5-5", "claude-sonnet-5-6"]  # one scoring call, one summary


def test_article_link_can_come_from_the_summary(monkeypatch):
    feed = (b'<rss version="2.0"><channel><title>f</title><item><title>T</title><link>https://agg.com/p1</link>'
            b'<description>&lt;A HREF="https://news.com/a?x=1&amp;amp;y=2"&gt;T&lt;/A&gt;</description></item></channel></rss>')
    monkeypatch.setattr(collect, "fetch", lambda url, timeout=20: feed)
    assert collect.read_feed(Source("Agg", "u", link_in_summary=True))[0]["url"] == "https://news.com/a?x=1&y=2"
    assert collect.read_feed(Source("Agg", "u"))[0]["url"] == "https://agg.com/p1"


def test_big_news_leaves_room_for_other_sections():
    news = [item(n, f"N{n}", score=9, story=f"n{n}", section="big_tech") for n in range(100, 120)]
    posts = [item(n, f"P{n}", score=7, story=f"p{n}", section="practices") for n in range(200, 205)]
    out = choose(news + posts, {})
    assert len(out) == MAX_ITEMS
    assert sum(i["section"] == "practices" for i in out) == 5
    assert len(choose(news, {})) == MAX_ITEMS  # a quiet day for posts still fills up
