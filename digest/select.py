"""Merge duplicate stories and choose what goes in the digest."""
import re

from .config import MAX_ITEMS, MAX_PER_SOURCE

STOP = set("a an and are as at be by for from how in into is it its new of on or our s that the this to with your you".split())


def words(title: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", title.lower()) if w not in STOP}


def same_story(a: dict, b: dict) -> bool:
    x, y = words(a["title"]), words(b["title"])
    return min(len(x), len(y)) >= 3 and len(x & y) / len(x | y) >= 0.6


def merge(kept: dict, dup: dict) -> None:
    kept.setdefault("also", []).append({"source": dup["source"], "url": dup["url"]})
    kept["also"].extend(dup.get("also", []))


def dedupe(items: list[dict]) -> list[dict]:
    out: list[dict] = []
    for item in items:
        match = next((k for k in out if same_story(k, item)), None)
        if match:
            merge(match, item)
        else:
            out.append(dict(item))
    return out


def leftover(items: list[dict], picked: list[dict]) -> list[dict]:
    """Items that are neither picked nor linked from a picked story."""
    shown = {i["url"] for i in picked} | {a["url"] for i in picked for a in i.get("also", [])}
    return [i for i in items if i["url"] not in shown]


def choose(scored: list[dict], min_scores: dict[str, int]) -> list[dict]:
    """Best items first, one per story, with a cap per source."""
    picked, stories, per_source = [], {}, {}
    for item in sorted(scored, key=lambda i: (-i["score"], i["id"])):
        if item["score"] < min_scores.get(item["source"], 6):
            continue
        story = item.get("story")
        if story and story in stories:
            merge(stories[story], item)
            continue
        if len(picked) >= MAX_ITEMS or per_source.get(item["source"], 0) >= MAX_PER_SOURCE:
            continue
        per_source[item["source"]] = per_source.get(item["source"], 0) + 1
        picked.append(item)
        if story:
            stories[story] = item
    return picked
