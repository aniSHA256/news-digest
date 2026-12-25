"""Store the keys as GitHub Actions secrets. Run from the project folder:

    .venv/bin/python scripts/setup_secrets.py [owner/repo]           Claude and Telegram
    .venv/bin/python scripts/setup_secrets.py [owner/repo] --email   Gmail (optional)

Keys are typed into a hidden prompt, checked, and handed straight to `gh`.
They are not printed or written to disk.
"""
import shutil
import smtplib
import subprocess
import sys
import time
from email.message import EmailMessage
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
    named = [a for a in sys.argv[1:] if not a.startswith("--")]
    if named:
        return named[0]
    r = subprocess.run([GH, "repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner"],
                       cwd=ROOT, capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"GitHub repo not found: {r.stderr.strip()}")
    return r.stdout.strip()


def save(repo: str, name: str, value: str) -> None:
    subprocess.run([GH, "secret", "set", name, "--repo", repo], input=value, text=True, check=True)


def find_chat(token: str, wait_seconds: int = 600) -> int:
    """Wait for a private message to the bot and confirm who it is from."""
    declined, deadline = set(), time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        for update in telegram(token, "getUpdates"):
            chat = update.get("message", {}).get("chat", {})
            if chat.get("type") != "private" or chat["id"] in declined:
                continue
            name = chat.get("first_name") or chat.get("username") or chat["id"]
            if input(f"Message received. Send the digest to {name}? [y/n] ").strip().lower() == "y":
                return chat["id"]
            declined.add(chat["id"])
        time.sleep(2)
    sys.exit("No message arrived in 10 minutes. Run this again when you are ready.")


def set_up_email(repo: str) -> None:
    address = input("Gmail address to send the digest from and to: ").strip()
    if input(f"Use {address}? [y/n] ").strip().lower() != "y":
        sys.exit("Stopped. Run this again with the right address.")
    # Google shows the password in groups separated by spaces.
    password = "".join(getpass("Gmail app password (16 letters, hidden): ").split())
    message = EmailMessage()
    message["Subject"] = "Your tech news digest will arrive here"
    message["From"] = message["To"] = address
    message.set_content("Email delivery is set up. The next daily digest will come here as well as Telegram.")
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as smtp:
            smtp.login(address, password)
            smtp.send_message(message)
    except (smtplib.SMTPAuthenticationError, UnicodeEncodeError):
        sys.exit("Gmail rejected that. Use an app password, not your normal password, and check the address.")
    except (OSError, smtplib.SMTPException) as e:
        sys.exit(f"Could not send through Gmail ({type(e).__name__}). Try again in a minute.")
    save(repo, "GMAIL_ADDRESS", address)
    save(repo, "GMAIL_APP_PASSWORD", password)
    print("\nDone. A test email is on its way and both Gmail secrets are saved.")


def main() -> None:
    repo = repo_name()
    if "--email" in sys.argv:
        return set_up_email(repo)
    print(f"Saving keys to {repo}. Nothing you paste will be shown.\n")

    key = getpass("Claude API key: ").strip()
    try:
        anthropic.Anthropic(api_key=key).models.list(limit=1)
    except anthropic.APIStatusError as e:
        sys.exit(f"Claude rejected the key ({e.status_code}).")
    except anthropic.APIConnectionError:
        sys.exit("Could not reach the Claude API. Check your connection and try again.")
    save(repo, "ANTHROPIC_API_KEY", key)
    print("Claude key works and is saved.\n")

    token = getpass("Telegram bot token: ").strip()
    bot = telegram(token, "getMe")["username"]
    save(repo, "TELEGRAM_BOT_TOKEN", token)
    print("Telegram token works and is saved.\n")
    print(f"Now open https://t.me/{bot} and send it the message: hi")
    print("Waiting for it here, no need to press anything...")
    chat_id = find_chat(token)
    telegram(token, "sendMessage", chat_id=chat_id, text="Your tech news digest will arrive here.")

    save(repo, "TELEGRAM_CHAT_ID", str(chat_id))
    print("\nDone. All three secrets are saved.")


if __name__ == "__main__":
    main()
