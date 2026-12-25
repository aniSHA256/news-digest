"""Fetch every source and return items not seen before."""
import calendar
import hashlib
import html
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import feedparser
import requests
import trafilatura

from .config import MAX_AGE_DAYS, Source

HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; tech-news-digest/1.0)"}
MAX_BYTES = 8_000_000
MAX_NEW_PAGES = 15
RETRY_SECONDS = 5
EXCERPT_CHARS = 400
TRACKING = re.compile(r"^(utm_.*|fbclid|gclid|ref|ref_src|source|cmpid|mc_cid|mc_eid)$")


def fetch(url: str, timeout: int = 20) -> bytes:
    """Download a page, trying once more after a server or connection error."""
    if urlsplit(url).scheme not in ("http", "https"):
        raise ValueError(f"unsupported link: {url}")
    try:
        return _download(url, timeout)
    except requests.HTTPError as e:
        if e.response.status_code < 500:
            raise
    except (requests.ConnectionError, requests.Timeout):
        pass
    time.sleep(RETRY_SECONDS)
    return _download(url, timeout)


def _download(url: str, timeout: int) -> bytes:
    with requests.get(url, headers=HEADERS, timeout=timeout, stream=True) as r:
        r.raise_for_status()
        body = b""
        for chunk in r.iter_content(65536):
            body += chunk
            if len(body) > MAX_BYTES:
                raise ValueError(f"response too large: {url}")
        return body


def clean_url(url: str) -> str:
    """Drop tracking parameters and fragments so one article has one URL."""
    p = urlsplit(url.strip())
    query = urlencode([(k, v) for k, v in parse_qsl(p.query) if not TRACKING.match(k)])
    return urlunsplit((p.scheme, p.netloc.lower(), p.path, query, ""))


def key(url: str) -> str:
    p = urlsplit(clean_url(url))
    host = p.netloc.removeprefix("www.")
    return hashlib.sha256(f"{host}{p.path.rstrip('/')}?{p.query}".encode()).hexdigest()[:16]


def plain(text: str) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    return re.sub(r"\s+", " ", text).strip()


def make_item(source: Source, title: str, url: str, published: datetime | None, excerpt: str) -> dict:
    url = clean_url(url)
    return {
        "id": key(url),
        "title": plain(title),
        "url": url,
        "source": source.name,
        "published": published.isoformat() if published else None,
        "excerpt": plain(excerpt)[:EXCERPT_CHARS],
    }


def read_feed(source: Source) -> list[dict]:
    feed = feedparser.parse(fetch(source.url))
    if not feed.entries:
        raise ValueError("feed has no entries")
    items = []
    for e in feed.entries:
        if not e.get("link") or not e.get("title"):
            continue
        stamp = e.get("published_parsed") or e.get("updated_parsed")
        published = datetime.fromtimestamp(calendar.timegm(stamp), timezone.utc) if stamp else None
        summary, link = e.get("summary", ""), e.link
        if source.link_in_summary:
            found = re.search(r'href="(https?://[^"]+)"', summary, re.I)
            link = html.unescape(found[1]) if found else link
        items.append(make_item(source, e.title, link, published, summary))
    return items


def read_page(source: Source, seen: dict) -> list[dict]:
    """For sites with no feed: follow new links on the listing page."""
    listing = fetch(source.url).decode("utf-8", "replace")
    # Article slugs have a hyphen; single words such as /news/policy are category pages.
    paths = re.findall(rf'href="({re.escape(source.link_prefix)}\w+-[\w-]+)"', listing)
    urls = [urljoin(source.url, p) for p in dict.fromkeys(paths)]
    if not urls:
        raise ValueError("no article links found, the page layout may have changed")
    items = []
    for url in [u for u in urls if key(u) not in seen][:MAX_NEW_PAGES]:
        try:
            meta = trafilatura.extract_metadata(fetch(url).decode("utf-8", "replace"))
        except (requests.RequestException, ValueError):
            continue
        if not meta or not meta.title:
            continue
        published = None
        if meta.date:
            published = datetime.fromisoformat(meta.date).replace(tzinfo=timezone.utc)
        items.append(make_item(source, meta.title, url, published, meta.description or ""))
    return items


def collect(sources: list[Source], state: dict, now: datetime) -> tuple[list[dict], dict]:
    """Return (new items, {source name: error}). Marks new items as seen in state."""

    def read(source):
        try:
            return (read_page(source, state["seen"]) if source.type == "page" else read_feed(source)), None
        except Exception as e:  # one broken source must not stop the others
            return [], f"{type(e).__name__}: {e}"[:200]

    with ThreadPoolExecutor(12) as pool:
        results = list(pool.map(read, sources))

    oldest = now - timedelta(days=MAX_AGE_DAYS)
    today = now.date().isoformat()
    fresh, errors = [], {}
    for source, (items, error) in zip(sources, results):
        if error:
            errors[source.name] = error
        for item in items:
            published = datetime.fromisoformat(item["published"]) if item["published"] else None
            too_old = published is not None and published < oldest
            if item["id"] in state["seen"]:
                continue
            # Old feed entries stay out of "seen" (feeds can hold thousands); old
            # page links go in, so their pages are not fetched again.
            if not too_old or source.type == "page":
                state["seen"][item["id"]] = today
            if not too_old:
                fresh.append(item)
    return fresh, errors
