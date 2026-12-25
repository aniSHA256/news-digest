"""State kept between runs, as one JSON file committed to the repository."""
import json
from datetime import datetime, timedelta
from pathlib import Path

SEEN_DAYS = 45


def load(path: Path) -> dict:
    state = {"seen": {}, "pending": [], "last_sent": None, "source_errors": {},
             "sent": {}, "feedback": {}, "telegram_offset": 0}
    if path.exists():
        state.update(json.loads(path.read_text()))
    return state


def save(path: Path, state: dict, now: datetime) -> None:
    cutoff = (now - timedelta(days=SEEN_DAYS)).date().isoformat()
    state["seen"] = {k: v for k, v in sorted(state["seen"].items()) if v >= cutoff}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1, ensure_ascii=False) + "\n")
    tmp.replace(path)
