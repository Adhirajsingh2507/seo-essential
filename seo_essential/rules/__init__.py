"""Rules: plain-code checks, zero tokens. Each channel module exposes check(doc, ctx) -> list[Issue]."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable

CHANNELS = ("seo", "aeo", "geo", "gbp")


@dataclass
class Issue:
    channel: str
    rule: str
    hint: str  # goes straight into the fix prompt, so write it as an instruction
    target: object = None  # "title" | "description" | "faq" | section id | None (needs a human)
    weight: int = 10
    autofix: Callable | None = None  # code-only fix, zero tokens: fn(doc, ctx)

    @property
    def how(self) -> str:
        return "auto" if self.autofix else "llm" if self.target is not None else "manual"


@dataclass
class Context:
    keyword: str = ""
    brand: str = ""
    domain: str = ""  # your site, for internal-link detection
    profile: dict | None = None  # Google Business Profile details; enables GBP rules
    facts: str = ""  # the only facts the LLM may add


def kw_pattern(kw: str) -> re.Pattern:
    return re.compile(r"(?<!\w)" + re.escape(kw) + r"(?!\w)", re.I)


def has_kw(text: str, kw: str) -> bool:
    return bool(kw) and kw_pattern(kw).search(text) is not None


def intro(doc):
    """Where the page's opening answer lives: first real paragraph from the H1 on (taglines above the H1 don't count)."""
    start = next((i for i, s in enumerate(doc.sections) if s.level == 1), 0)
    return next((s for s in doc.sections[start:] if s.first_paragraph), None) or \
        next((s for s in doc.sections if s.first_paragraph), None)


def run_all(doc, ctx: Context) -> list[Issue]:
    from . import aeo, gbp, geo, seo
    return [*seo.check(doc, ctx), *aeo.check(doc, ctx), *geo.check(doc, ctx), *gbp.check(doc, ctx)]


def scores(issues: list[Issue], ctx: Context) -> dict[str, int]:
    out = {c: 100 for c in CHANNELS if c != "gbp" or ctx.profile}
    if any(i.rule == "no_rendered_text" for i in issues):  # crawlers see a blank page on every channel
        return dict.fromkeys(out, 0)
    for i in issues:
        if i.channel in out:
            out[i.channel] = max(0, out[i.channel] - i.weight)
    return out
