"""The fix loop: code fixes first (free), then one LLM call per failing target, then re-score."""
import re
from collections import Counter, defaultdict

from .doc import Doc
from .rules import Context, run_all

SYSTEM = (
    "You are a precise SEO editor. Follow the fix instructions exactly. Never invent facts, numbers, "
    "names, prices, quotes or sources: use only what is already in the text or in the FACTS block. "
    "Where a fix needs a fact you do not have, write [ADD: what is needed]. Keep the author's voice and "
    "every existing link and image. Write as the page itself: never mention headings, sections, rules, "
    "keywords or the editing task. Output only the requested text: no commentary, no code fences."
)
MAX_TRIES = 2  # per target, so a rule the model can't satisfy doesn't burn calls forever


def _clean(text: str) -> str:
    text = text.strip()
    m = re.match(r"^```[\w-]*\n(.*?)\n```$", text, re.S)
    return (m.group(1) if m else text).strip()


def _order(target):
    # Sections bottom-up, so a rewrite that adds a heading can't shift ids still queued; then title/description/faq.
    return (1, 0) if isinstance(target, str) else (0, -target)


def optimize(doc: Doc, ctx: Context, ask, max_rounds: int = 3) -> tuple[Doc, list[str]]:
    """ask(prompt, system=...) -> str. Returns the doc (edited in place) and a change log."""
    changes, tries = [], Counter()
    for rnd in range(1, max_rounds + 1):
        for issue in run_all(doc, ctx):
            if issue.autofix:
                issue.autofix(doc, ctx)
                changes.append(f"round {rnd}: code fix {issue.rule}")
        todo = defaultdict(list)
        for issue in run_all(doc, ctx):
            if issue.how == "llm" and tries[issue.target] < MAX_TRIES:
                todo[issue.target].append(issue)
        if not todo:
            break
        for target in sorted(todo, key=_order):
            tries[target] += 1
            _apply(doc, ctx, ask, target, todo[target])
            changes.append(f"round {rnd}: llm fix {target} ({', '.join(i.rule for i in todo[target])})")
    return doc, changes


def _apply(doc: Doc, ctx: Context, ask, target, issues) -> None:
    fixes = "\n".join(f"- {i.hint}" for i in issues)
    kw = f"Target keyword: {ctx.keyword}\n" if ctx.keyword else ""
    facts = f"\n\nFACTS (the only new facts you may use):\n{ctx.facts.strip()}" if ctx.facts.strip() else ""

    if target in ("title", "description"):
        what = "SEO title tag" if target == "title" else "meta description"
        h1 = doc.h1s[0].heading if doc.h1s else ""
        prompt = (f"{kw}Write a new {what} for this page.\nFix:\n{fixes}\n\n"
                  f"Current {what}: {getattr(doc, target) or '(none)'}\nH1: {h1}\n"
                  f"Page opening: {doc.body_text[:600]}{facts}\n\nReturn only the {what} on one line.")
        lines = _clean(ask(prompt, system=SYSTEM)).splitlines()
        setattr(doc, target, lines[0].strip().strip('"') if lines else getattr(doc, target))

    elif target == "faq":
        outline = "\n".join(f"{'#' * s.level} {s.heading}" for s in doc.sections if s.level)
        prompt = (f"{kw}Write an FAQ section for this page.\nFix:\n{fixes}\n"
                  "Answer only from the page text or FACTS. Format: '## FAQ', then each question as "
                  "'### Question?' followed by a 40-60 word answer.\n\n"
                  f"OUTLINE:\n{outline}\n\nPAGE TEXT:\n{doc.body_text[:6000]}{facts}")
        doc.sections += [s for s in Doc.from_markdown(_clean(ask(prompt, system=SYSTEM))).sections if s.level]

    else:
        old = doc[target]
        shape = "starting with its heading line" if old.level else "with no heading"
        prompt = (f"{kw}Rewrite this section of a web page.\nFix:\n{fixes}\n"
                  f"Keep the heading unless a fix requires changing it. Return the section in Markdown, {shape}."
                  f"\n\nSECTION:\n{old.to_markdown()}{facts}")
        new = Doc.from_markdown(_clean(ask(prompt, system=SYSTEM))).sections
        if not new:
            return
        if old.level and not new[0].level:  # model dropped the heading: put it back
            new[0].heading, new[0].level = old.heading, old.level
        i = doc.sections.index(old)
        doc.sections[i:i + 1] = new
    doc.renumber()
