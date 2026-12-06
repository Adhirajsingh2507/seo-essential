"""Self-checks, no network, no LLM. Run: python tests/test_core.py (or pytest)."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["SEO_CACHE"] = str(Path(tempfile.mkdtemp()) / "test.db")

from seo_essential import cache, measure, research  # noqa: E402
from seo_essential.doc import Doc  # noqa: E402
from seo_essential.fix import optimize  # noqa: E402
from seo_essential.rules import Context, run_all, scores  # noqa: E402
from seo_essential.schema import faq, render  # noqa: E402

KW = "running shoes for flat feet"
FILLER = " ".join(["Cushioning and stability both matter for comfort on long runs."] * 60)
SAMPLE = f"""---
title: Shoes
---
# Guide to picking a pair

{FILLER}

## What are the best running shoes for flat feet?

Short answer.

## Evidence

Studies show that support helps. Call Acme Run on +91 98765-43210 today.
"""


def rules_of(doc, ctx):
    return {i.rule for i in run_all(doc, ctx)}


def test_markdown_roundtrip():
    d = Doc.from_markdown(SAMPLE)
    assert d.title == "Shoes"
    assert [s.level for s in d.sections] == [1, 2, 2]
    assert d.sections[1].is_question
    md = d.to_markdown()
    assert Doc.from_markdown(md).to_markdown() == md


def test_rules_catch_problems():
    d = Doc.from_markdown(SAMPLE)
    found = rules_of(d, Context(keyword=KW))
    assert {"title_length", "title_keyword", "description_missing", "h1_keyword", "keyword_intro",
            "answer_length", "vague_claim", "no_external_links", "few_questions"} <= found, found


def test_gbp_rules_and_autofix():
    d = Doc.from_markdown(SAMPLE)
    ctx = Context(profile={"name": "Acme Run", "phone": "+91 98765 43210", "city": "Pune", "address": "12 MG Road"})
    found = rules_of(d, ctx)
    assert {"phone_format", "address_mismatch", "city_not_in_title"} <= found and "name_missing" not in found
    next(i for i in run_all(d, ctx) if i.rule == "phone_format").autofix(d, ctx)
    assert "phone_format" not in rules_of(d, ctx)


def test_html_parse():
    html = """<html><head><title> T </title><meta name="description" content="D">
    <script type="application/ld+json">{"@graph":[{"@type":"FAQPage"},{"@type":"Organization"}]}</script>
    <script>var x = 1;</script></head><body><nav>menu</nav><h1>Hello</h1>
    <p>Para with <a href="https://x.com/a">a link</a><br>and more.</p><ul><li>a</li><li>b</li></ul>
    <table><tr><th>k</th><th>v</th></tr><tr><td>1</td><td>2</td></tr></table>
    <img src="/i.png"><footer>foot</footer></body></html>"""
    d = Doc.from_html(html)
    assert (d.title, d.description) == ("T", "D")
    assert d.schema_types == ["FAQPage", "Organization"]
    s = d.sections[0]
    assert s.heading == "Hello" and s.has_list and s.has_table
    assert "https://x.com/a" in d.links and d.images == [("", "/i.png")]
    assert "menu" not in d.text and "foot" not in d.text and "var x" not in d.text


def fake_llm(calls):
    answer = " ".join(["word"] * 45)

    def ask(prompt, system=""):
        calls.append(prompt)
        if "SEO title tag" in prompt:
            return "Best Running Shoes for Flat Feet: Buyer's Guide"
        if "meta description" in prompt:
            return "Find the best running shoes for flat feet: what support to look for, how to test fit, and which features matter."
        if "FAQ section" in prompt:
            return f"## FAQ\n\n### Do running shoes for flat feet need arch support?\n\n{answer}.\n\n### How long do they last?\n\n{answer}."
        section = prompt.split("SECTION:\n", 1)[1]
        heading = section.splitlines()[0] if section.startswith("#") else ""
        if heading.startswith("# "):
            heading = "# Running shoes for flat feet: a guide"
        body = f"Running shoes for flat feet are shoes built with arch support. {answer}."
        return f"{heading}\n\n{body}" if heading else body

    return ask


def test_fix_loop_only_calls_what_fails():
    d = Doc.from_markdown(SAMPLE)
    ctx = Context(keyword=KW)
    before = scores(run_all(d, ctx), ctx)
    calls = []
    d, changes = optimize(d, ctx, fake_llm(calls))
    after = scores(run_all(d, ctx), ctx)
    assert after["seo"] > before["seo"] and after["aeo"] > before["aeo"], (before, after)
    targets = [c for c in changes if "llm fix" in c]
    assert len(calls) == len(targets)  # one call per failing target, nothing wasted
    assert len(calls) <= 2 * len({c.split("llm fix ")[1].split(" (")[0] for c in targets})  # MAX_TRIES respected
    assert "few_questions" not in rules_of(d, ctx)
    n = len(calls)
    optimize(d, ctx, fake_llm(calls))
    assert len(calls) - n <= len(targets)  # a second pass only touches what still fails


def test_schema():
    d = Doc.from_markdown("# T\n\n## Is it good?\n\nYes, it is [very](https://x.com) good.\n")
    assert faq(d)["mainEntity"][0]["acceptedAnswer"]["text"] == "Yes, it is very good."
    out = render(d, profile={"name": "Acme", "city": "Pune"})
    assert out.count("application/ld+json") == 3 and '"addressLocality": "Pune"' in out


def test_gap():
    ours = Doc.from_markdown("# Shoes\n\n## Price guide\n\ntext\n")
    a = Doc.from_markdown("# A\n\n## Sizing guide\n\nx\n\n## Price guide for shoes\n\nx\n\n## How do I clean them?\n\nx\n")
    b = Doc.from_markdown("# B\n\n## Sizing guide\n\nx\n\n## How do I clean them?\n\nx\n")
    a.schema_types, b.schema_types = ["FAQPage"], ["FAQPage"]
    g = research.gap(ours, [a, b])
    assert g["missing_topics"] == ["Sizing guide"], g
    assert g["missing_questions"] == ["How do I clean them?"]
    assert g["missing_schema"] == ["FAQPage"]


def test_json_list_and_cache():
    assert research._json_list('Here: ["https://a.com/x", "nope", "https://b.com"]') == ["https://a.com/x", "https://b.com"]
    hits = []

    @cache.cached
    def f(x):
        hits.append(x)
        return f"v{x}"

    assert f(1) == f(1) == "v1" and hits == [1]
    assert f.uncached(1) == "v1" and hits == [1, 1]


def test_measure():
    engines = {"e": lambda q: ("Acme Run is great", ["https://www.acme.com/shoes", "https://other.com"])}
    rows = measure.check(["q1"], "acme.com", "Acme Run", engines, log=lambda *_: None)
    assert rows[0]["cited"] and rows[0]["mentioned"]
    assert measure.history()[-1][1:] == ("e", 1, 100.0, 100.0)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
