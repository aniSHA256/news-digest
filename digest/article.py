"""Get the readable text of the chosen articles."""
from concurrent.futures import ThreadPoolExecutor

import trafilatura

from .collect import fetch

MAX_CHARS = 8000
MIN_CHARS = 600  # less than this usually means a paywall or a blocked page


def read(url: str) -> str:
    try:
        text = trafilatura.extract(fetch(url).decode("utf-8", "replace")) or ""
    except Exception as e:  # any site can fail; the feed excerpt is the fallback
        print(f"note: could not read {url}: {type(e).__name__}")
        return ""
    return text[:MAX_CHARS] if len(text) >= MIN_CHARS else ""


def read_all(items: list[dict]) -> dict[str, str]:
    with ThreadPoolExecutor(6) as pool:
        texts = pool.map(lambda i: read(i["url"]), items)
        return {i["id"]: t for i, t in zip(items, texts)}
