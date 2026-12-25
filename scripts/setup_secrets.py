"""Store the three keys as GitHub Actions secrets. Run from the project folder:

    .venv/bin/python scripts/setup_secrets.py [owner/repo]

Keys are typed into a hidden prompt, checked, and handed straight to `gh`.
They are not printed or written to disk.
"""
import shutil
import subprocess
import sys
from getpass import getpass
from pathlib import Path

import anthropic
import requests

ROOT = Path(__file__).resolve().parent.parent
GH = shutil.which("gh") or str(Path.home() / ".local/bin/gh")


def telegram(token: str, method: str, **params) -> dict:
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/{method}", json=params, timeout=30)
        data = r.json()
    except (requests.RequestException, ValueError):
        sys.exit("Could not reach Telegram. Check your connection and try again.")
    if not data.get("ok"):
        sys.exit(f"Telegram said: {data.get('description')}. Check the token from BotFather.")
    return data["result"]


def repo_name() -> str:
    if len(sys.argv) > 1:
        return sys.argv[1]
    r = subprocess.run([GH, "repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner"],
                       cwd=ROOT, capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"GitHub repo not found: {r.stderr.strip()}")
    return r.stdout.strip()


def save(repo: str, name: str, value: str) -> None:
    subprocess.run([GH, "secret", "set", name, "--repo", repo], input=value, text=True, check=True)


def main() -> None:
    repo = repo_name()
    print(f"Saving keys to {repo}. Nothing you paste will be shown.\n")

    key = getpass("Claude API key: ").strip()
    try:
        anthropic.Anthropic(api_key=key).models.list(limit=1)
    except anthropic.APIStatusError as e:
        sys.exit(f"Claude rejected the key ({e.status_code}).")
    except anthropic.APIConnectionError:
        sys.exit("Could not reach the Claude API. Check your connection and try again.")
    print("Claude key works.\n")

    token = getpass("Telegram bot token: ").strip()
    bot = telegram(token, "getMe")["username"]
    input(f"Open https://t.me/{bot}, press Start, send it any message, then press Enter here... ")
    chats = {
        u["message"]["chat"]["id"]: u["message"]["chat"]
        for u in telegram(token, "getUpdates")
        if u.get("message", {}).get("chat", {}).get("type") == "private"
    }
    if not chats:
        sys.exit("No message found. Send the bot a message and run this again.")
    for chat_id, chat in chats.items():
        name = chat.get("first_name") or chat.get("username") or chat_id
        if input(f"Send the digest to {name}? [y/n] ").strip().lower() == "y":
            break
    else:
        sys.exit("No chat chosen.")
    telegram(token, "sendMessage", chat_id=chat_id, text="Your tech news digest will arrive here.")

    save(repo, "ANTHROPIC_API_KEY", key)
    save(repo, "TELEGRAM_BOT_TOKEN", token)
    save(repo, "TELEGRAM_CHAT_ID", str(chat_id))
    print("\nDone. All three secrets are saved.")


if __name__ == "__main__":
    main()
