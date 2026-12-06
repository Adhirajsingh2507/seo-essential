"""Keyword ideas from Google Autocomplete. Free, no volume numbers (Google keeps those)."""
import json
import time
from urllib.parse import quote
from urllib.request import Request, urlopen

# ponytail: unofficial endpoint, no SLA; it can change or rate-limit without notice.
URL = "https://suggestqueries.google.com/complete/search?client=firefox&hl={hl}&q={q}"
PREFIX = ["how", "what", "why", "best", "is", "can"]
SUFFIX = ["", "vs", "for", "near me", "cost", "price", "review"]
QWORDS = {"how", "what", "why", "when", "where", "which", "who", "is", "can", "does", "do", "are", "should"}


def _get(q: str, hl: str) -> list[str]:
    req = Request(URL.format(hl=hl, q=quote(q)), headers={"User-Agent": "Mozilla/5.0"})
    with urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode("utf-8", "replace"))[1]


def suggest(seed: str, hl: str = "en", delay: float = 0.3) -> list[str]:
    queries = [f"{seed} {s}".strip() for s in SUFFIX] + [f"{p} {seed}" for p in PREFIX]
    out = []
    for q in queries:
        try:
            out += _get(q, hl)
        except Exception:
            continue
        time.sleep(delay)
    return list(dict.fromkeys(s.strip() for s in out if s.strip()))


def questions(suggestions: list[str]) -> list[str]:
    return [s for s in suggestions if s.split()[0].lower() in QWORDS or s.endswith("?")]
