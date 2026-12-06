"""Generative engines (ChatGPT, Perplexity, AI Overviews): quotable facts, sources, definitions, one consistent entity."""
import re

from ..doc import words
from . import Issue, intro

VAGUE = re.compile(
    r"\b(studies (show|suggest)|research (shows|suggests)|experts (say|agree|believe)|"
    r"many people|some (say|believe)|it is (said|believed)|according to (some|many))\b", re.I)
NUMBER = re.compile(r"\b\d[\d,.]*%?")


def _brand_fix(doc, ctx):
    pat = re.compile(re.escape(ctx.brand), re.I)
    doc.title, doc.description = pat.sub(ctx.brand, doc.title), pat.sub(ctx.brand, doc.description)
    for s in doc.sections:
        s.heading, s.body = pat.sub(ctx.brand, s.heading), pat.sub(ctx.brand, s.body)


def check(doc, ctx):
    out, wc = [], doc.word_count
    external = [u for u in doc.links if u.startswith("http") and not (ctx.domain and ctx.domain in u)]

    if wc >= 300 and len(NUMBER.findall(doc.body_text)) < wc / 300:
        bare = [s for s in doc.sections if s.paragraphs and not NUMBER.search(s.body)]
        target = max(bare, key=lambda s: len(words(s.body))).id if bare and ctx.facts else None
        out.append(Issue("geo", "few_stats",
                         "Add specific numbers from FACTS (prices, dates, measurements, results). AI answers quote concrete facts.",
                         target))

    need = max(1, wc // 500)
    if wc >= 300 and len(external) < need:
        out.append(Issue("geo", "few_sources", f"Cite sources: {len(external)} external links for {wc} words; aim for {need}+.", None))

    first = intro(doc)
    if ctx.keyword and first and not ctx.profile:  # local queries ("cafe in Pune") don't want a definition
        kw = re.escape(ctx.keyword)
        if not re.search(rf"\b{kw}\b[^.]{{0,40}}\b(is|are|means|refers to)\b", first.first_paragraph, re.I):
            out.append(Issue("geo", "no_definition",
                             f"Define '{ctx.keyword}' in one plain sentence near the top (\"{ctx.keyword} is ...\").",
                             first.id, 5))

    for s in doc.sections:
        for para in s.paragraphs:
            m = VAGUE.search(para)
            if m and "](http" not in para:
                out.append(Issue("geo", "vague_claim",
                                 f"Replace \"{m.group(0)}\" with a named source or a specific fact from FACTS, or write [ADD SOURCE].",
                                 s.id, 5))
                break

    for s in doc.sections:
        sentences = [x for x in re.split(r"(?<=[.!?])\s+", " ".join(s.paragraphs)) if words(x)]
        if len(sentences) >= 3:
            avg = sum(len(words(x)) for x in sentences) / len(sentences)
            if avg > 25:
                out.append(Issue("geo", "long_sentences",
                                 f"Average sentence is {avg:.0f} words; keep it under 20 so passages can be quoted alone.",
                                 s.id, 5))

    if ctx.brand:
        text = f"{doc.title}\n{doc.description}\n{doc.text}"
        variants = sorted({m.group(0) for m in re.finditer(re.escape(ctx.brand), text, re.I)} - {ctx.brand})
        if variants:
            out.append(Issue("geo", "brand_inconsistent", f"Brand written as {variants}; use '{ctx.brand}' everywhere.",
                             None, 5, autofix=_brand_fix))
    return out
