"""Format the digest as an email and send it through Gmail."""
import smtplib
import time
from datetime import datetime
from email.message import EmailMessage
from html import escape

from .config import SECTIONS

HOST, PORT = "smtp.gmail.com", 465


def _entry(item: dict) -> str:
    source = item["source"] + (" · from the preview only" if item.get("excerpt_only") else "")
    parts = [
        f'<p style="margin:0 0 4px"><a href="{escape(item["url"])}" style="color:#1a56b0;font-weight:600;'
        f'font-size:16px">{escape(item["title"])}</a></p>',
        f'<p style="margin:0 0 6px;color:#666;font-size:13px">{escape(source)}</p>',
    ]
    if item.get("summary"):
        parts.append(f'<p style="margin:0 0 6px">{escape(item["summary"])}</p>')
    if item.get("why"):
        parts.append(f'<p style="margin:0 0 6px"><b>Why it matters:</b> {escape(item["why"])}</p>')
    also = ", ".join(f'<a href="{escape(a["url"])}">{escape(a["source"])}</a>' for a in item.get("also", []))
    if also:
        parts.append(f'<p style="margin:0;font-size:13px">Also: {also}</p>')
    return f'<div style="margin:0 0 22px">{"".join(parts)}</div>'


def _plain(item: dict) -> str:
    lines = [item["title"], item["source"], item.get("summary", "")]
    if item.get("why"):
        lines.append(f"Why it matters: {item['why']}")
    lines.append(item["url"])
    lines += [f"Also: {a['source']} {a['url']}" for a in item.get("also", [])]
    return "\n".join(line for line in lines if line)


def build(items: list[dict], today: datetime, address: str) -> EmailMessage:
    html, text = [], []
    for section, title in SECTIONS.items():
        rows = [i for i in items if i["section"] == section]
        if rows:
            html.append(f'<h2 style="font-size:18px;margin:28px 0 14px;border-bottom:1px solid #ddd;'
                        f'padding-bottom:6px">{escape(title)}</h2>' + "".join(map(_entry, rows)))
            text.append(f"== {title} ==\n\n" + "\n\n".join(map(_plain, rows)))
    day = f"{today.day} {today:%b %Y}"
    message = EmailMessage()
    message["Subject"] = f"Tech News Digest · {day} · {len(items)} stories"
    message["From"] = message["To"] = address
    message.set_content(f"Tech News Digest, {day}\n\n" + "\n\n\n".join(text) + "\n")
    message.add_alternative(
        '<html><body style="font-family:-apple-system,Segoe UI,Roboto,Arial,sans-serif;font-size:15px;'
        f'line-height:1.5;color:#222;max-width:640px;margin:0 auto;padding:16px"><h1 style="font-size:22px;'
        f'margin:0">Tech News Digest</h1><p style="color:#666;margin:4px 0 0">{day} · {len(items)} stories</p>'
        f'{"".join(html)}</body></html>', subtype="html")
    return message


def send(address: str, app_password: str, message: EmailMessage) -> None:
    for attempt in range(3):
        try:
            with smtplib.SMTP_SSL(HOST, PORT, timeout=30) as smtp:
                smtp.login(address, app_password)
                smtp.send_message(message)
            return
        except smtplib.SMTPAuthenticationError:
            raise RuntimeError("Gmail rejected the address or app password") from None
        except (OSError, smtplib.SMTPException) as e:
            # Only the error type: the text can include the address, and logs are public.
            error = type(e).__name__
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"could not send the email: {error}")
