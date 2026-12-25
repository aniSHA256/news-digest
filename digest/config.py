"""Settings and source list."""
import tomllib
from dataclasses import dataclass
from datetime import time
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
STATE_FILE = ROOT / "state" / "state.json"
PROFILE_FILE = ROOT / "profile.md"
SOURCES_FILE = ROOT / "sources.toml"

TIMEZONE = ZoneInfo("Asia/Kolkata")
SEND_AFTER = time(7, 30)  # the first run after this local time sends the digest

SCORING_MODEL = "claude-haiku-5-5"
SUMMARY_MODEL = "claude-sonnet-5-6"

MAX_AGE_DAYS = 3
MAX_CANDIDATES = 240  # newest items scored per digest, a guard against runaway cost
MAX_ITEMS = 15
MAX_PER_SOURCE = 3
SECTION_SHARE = 7  # a section goes past this only if other sections leave room
DEFAULT_MIN_SCORE = 6

SECTIONS = {
    "big_tech": "Big tech",
    "launches": "Launches",
    "startups": "AI startups",
    "tools": "Tools worth trying",
    "practices": "Practices that work",
    "engineering": "Software engineering",
}


@dataclass(frozen=True)
class Source:
    name: str
    url: str
    type: str = "feed"
    link_prefix: str = ""
    min_score: int = DEFAULT_MIN_SCORE
    link_in_summary: bool = False


def load_sources(path: Path = SOURCES_FILE) -> list[Source]:
    with open(path, "rb") as f:
        return [Source(**entry) for entry in tomllib.load(f)["source"]]
