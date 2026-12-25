# Tech News Digest Agent

Collects AI and software engineering news from 30+ sources, picks what is worth reading, and sends a short daily summary with links to Telegram and email.

## How it works

1. **Collect** (every few hours): fetch all sources in `sources.toml` and keep items not seen before.
2. **Merge**: combine different articles about the same story.
3. **Score**: Claude Haiku 5.5 rates each item against `profile.md` and assigns a section.
4. **Read**: fetch the full text of up to 15 chosen articles, falling back to the feed preview.
5. **Summarise**: Claude Sonnet 5.6 writes two or three sentences and why it matters.
6. **Send**: deliver to Telegram and, if set up, Gmail at about 8 AM IST. Telegram also gets every story that wasn't picked, as plain links with no summaries, so they cost no extra tokens.
7. **Learn**: 👍/👎 buttons on Telegram are read on every run, and recent votes guide the next day's scoring.

Links always come from the source feed, never from the model. A source, article or summary that fails doesn't stop the rest.

It runs on GitHub Actions. State between runs is `state/state.json`, committed by the workflow. It includes the titles you voted on, so in a public repository those are public. If a morning run is late or dropped, the next run sends the digest, and a failed run sends a Telegram alert.

## Run it locally

Needs Python 3.12.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m digest preview          # what's new; no keys needed
.venv/bin/python -m digest preview --write  # with summaries; needs ANTHROPIC_API_KEY
.venv/bin/python -m pytest -q
```

## Set up your own

Create a Telegram bot with [@BotFather](https://t.me/BotFather) and a [Claude API key](https://platform.claude.com/keys/api-keys), then run:

```bash
.venv/bin/python scripts/setup_secrets.py
```

It checks both and saves them as GitHub Actions secrets: `ANTHROPIC_API_KEY`, `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`.

For email, create a Gmail [app password](https://myaccount.google.com/apppasswords) and run the same script with `--email`. It adds `GMAIL_ADDRESS` and `GMAIL_APP_PASSWORD`.

To change what gets picked, edit `profile.md` and `sources.toml`.
