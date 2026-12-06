"""Competitor research: top URLs via the LLM's web search, your own polite crawler, plain-code gap analysis."""
import json
import re
import statistics
import time
from collections import Counter
from functools import lru_cache
from urllib.parse import urlparse
from urllib.request import Request, urlopen
from urllib.robotparser import RobotFileParser

from .doc import Doc, words

UA = "Mozilla/5.0 (compatible; seo-essential/0.1)"
STOP = {"the", "and", "for", "with", "your", "you", "are", "how", "what", "why", "when", "which", "best",
        "can", "does", "from", "that", "this", "into", "about", "our", "its", "their"}


@lru_cache(maxsize=256)
def _robots(root: str) -> RobotFileParser | None:
    rp = RobotFileParser(f"{root}/robots.txt")
    try:
        rp.read()
    except Exception:
        return None  # unreachable robots.txt: treat as allowed
    return rp


def fetch(url: str, timeout: int = 15) -> str:
    """GET a page, honouring robots.txt. Raises PermissionError when robots.txt says no."""
    p = urlparse(url)
    rp = _robots(f"{p.scheme}://{p.netloc}")
    if rp and not rp.can_fetch(UA, url):
        raise PermissionError(f"robots.txt disallows {url}")
    req = Request(url, headers={"User-Agent": UA, "Accept": "text/html,application/xhtml+xml"})
    with urlopen(req, timeout=timeout) as r:
        return r.read(3_000_000).decode(r.headers.get_content_charset() or "utf-8", "replace")


def _json_list(text: str) -> list[str]:
    try:
        data = json.loads(text[text.index("["): text.rindex("]") + 1])
        return [u for u in data if isinstance(u, str) and u.startswith("http")]
    except ValueError:
        return re.findall(r"https?://[^\s\"'<>\])]+", text)


def top_urls(query: str, n: int = 10, ask=None) -> list[str]:
    from . import llm
    ask = ask or llm.ask
    out = ask(f'Search the web for: "{query}". Reply ONLY with a JSON array of the top {n} organic result URLs '
              "in ranking order. No ads, no commentary.",
              web=True, system="You are a search assistant. Output only what is asked.")
    return list(dict.fromkeys(_json_list(out)))[:n]


def outlines(query: str, n: int, top_urls=top_urls, fetch=fetch, log=print, delay: float = 1.0) -> list[tuple[str, Doc]]:
    results = []
    for url in top_urls(query, n):
        try:
            results.append((url, Doc.from_html(fetch(url))))
        except Exception as e:
            log(f"  skip {url}: {e}")
        time.sleep(delay)
    return results


def _toks(s: str) -> frozenset[str]:
    return frozenset(w.lower() for w in words(s) if len(w) > 2) - STOP


def _covered(heading: str, ours: list[str]) -> bool:
    t = _toks(heading)
    return any(len(t & _toks(o)) / max(1, len(t | _toks(o))) >= 0.5 for o in ours)


def gap(ours: Doc, competitors: list[Doc], min_sites: int = 2) -> dict:
    """What at least `min_sites` competitors cover that you don't. Pure code.

    ponytail: headings grouped by exact keyword set; embed + cluster if near-duplicates split too much.
    """
    count, example = Counter(), {}
    for d in competitors:
        for key in {_toks(s.heading) for s in d.sections if s.level >= 2 and _toks(s.heading)}:
            count[key] += 1
        for s in d.sections:
            example.setdefault(_toks(s.heading), s.heading)
    our_heads = [s.heading for s in ours.sections if s.heading]
    common = [example[k] for k, c in count.most_common() if c >= min_sites]
    missing = [h for h in common if not _covered(h, our_heads)]
    schema = Counter(t for d in competitors for t in set(d.schema_types))
    wcs = [d.word_count for d in competitors]
    return {
        "competitors": len(competitors),
        "median_words": int(statistics.median(wcs)) if wcs else 0,
        "your_words": ours.word_count,
        "missing_topics": [h for h in missing if not h.endswith("?")][:20],
        "missing_questions": [h for h in missing if h.endswith("?")][:20],
        "missing_schema": [t for t, c in schema.most_common() if c >= min_sites and t not in ours.schema_types],
    }
