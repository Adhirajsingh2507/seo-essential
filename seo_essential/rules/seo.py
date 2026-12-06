"""Classic search: title, meta description, headings, keyword placement, links, images."""
import re

from ..doc import Section, words
from . import Issue, has_kw, intro, kw_pattern


def _add_h1(doc, ctx):
    heading = doc.title or ctx.keyword.capitalize()
    if doc.sections and doc.sections[0].level == 0:
        doc.sections[0].level, doc.sections[0].heading = 1, heading
    else:
        doc.sections.insert(0, Section(0, heading, 1))
    doc.renumber()


def _demote_extra_h1s(doc, ctx):
    for s in doc.h1s[1:]:
        s.level = 2


def _fix_levels(doc, ctx):
    prev = 0
    for s in doc.sections:
        if s.level:
            if prev and s.level > prev + 1:
                s.level = prev + 1
            prev = s.level


def _skips(doc) -> bool:
    levels = [s.level for s in doc.sections if s.level]
    return any(b > a + 1 for a, b in zip(levels, levels[1:]))


def check(doc, ctx):
    out, kw = [], ctx.keyword

    if not doc.title:
        out.append(Issue("seo", "title_missing", "Write an SEO title of 30-60 characters that contains the keyword.", "title", 20))
    else:
        if not 30 <= len(doc.title) <= 60:
            out.append(Issue("seo", "title_length", f"Title must be 30-60 characters (now {len(doc.title)}).", "title"))
        if kw and not has_kw(doc.title, kw):
            out.append(Issue("seo", "title_keyword", f"Put '{kw}' in the title, near the start.", "title"))

    if not doc.description:
        out.append(Issue("seo", "description_missing", "Write a meta description of 70-160 characters with the keyword and a reason to click.", "description", 15))
    else:
        if not 70 <= len(doc.description) <= 160:
            out.append(Issue("seo", "description_length", f"Meta description must be 70-160 characters (now {len(doc.description)}).", "description", 5))
        if kw and not has_kw(doc.description, kw):
            out.append(Issue("seo", "description_keyword", f"Use '{kw}' in the meta description.", "description", 5))

    h1s = doc.h1s
    if not h1s:
        out.append(Issue("seo", "h1_missing", "Add exactly one H1.", None, 15, autofix=_add_h1))
    elif len(h1s) > 1:
        out.append(Issue("seo", "h1_multiple", f"Use exactly one H1 (found {len(h1s)}).", None, 10, autofix=_demote_extra_h1s))
    if h1s and kw and not has_kw(h1s[0].heading, kw):
        out.append(Issue("seo", "h1_keyword", f"Put '{kw}' in the H1 heading.", h1s[0].id))
    if _skips(doc):
        out.append(Issue("seo", "heading_skip", "Heading levels skip (e.g. H2 -> H4).", None, 5, autofix=_fix_levels))

    first = intro(doc)
    if kw and first and not has_kw(" ".join(words(doc.body_text)[:100]), kw):
        out.append(Issue("seo", "keyword_intro", f"Use '{kw}' naturally in the first 100 words.", first.id))

    wc = doc.word_count
    if wc == 0:
        out.append(Issue("seo", "no_rendered_text",
                         "The HTML has no text: it is drawn by JavaScript, so AI crawlers (GPTBot, ClaudeBot, "
                         "PerplexityBot) see a blank page and Google indexes it late. Pre-render or server-render it.",
                         None, 40))
    elif wc < 300:
        out.append(Issue("seo", "thin_content", f"Only {wc} words. Pages that rank usually need 300+ words of real substance.", None, 15))
    elif kw:
        pat = kw_pattern(kw)
        hits = len(pat.findall(doc.body_text))
        density = hits * len(words(kw)) / wc
        if density > 0.03:
            worst = max(doc.sections, key=lambda s: len(pat.findall(s.body)))
            out.append(Issue("seo", "keyword_stuffing", f"Keyword density {density:.1%} is too high. Replace some uses of '{kw}' with synonyms or pronouns.", worst.id))

    links = doc.links
    internal = [u for u in links if u.startswith("/") or (ctx.domain and ctx.domain in u)]
    external = [u for u in links if u.startswith("http") and u not in internal]
    if not internal:
        out.append(Issue("seo", "no_internal_links", "Link to at least one related page on your own site.", None, 5))
    if not external:
        out.append(Issue("seo", "no_external_links", "Cite at least one authoritative external source.", None, 5))

    no_alt = [src for alt, src in doc.images if not alt.strip()]
    if no_alt:
        out.append(Issue("seo", "image_alt", f"{len(no_alt)} image(s) have no alt text: {', '.join(no_alt[:3])}", None, 5))
    return out
