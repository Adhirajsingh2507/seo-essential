"""seo: analyze | fix | schema | research | keywords | measure | history | track"""
from __future__ import annotations

import argparse
import functools
import json
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from . import keywords, llm, measure, research
from .doc import Doc
from .fix import optimize
from .rules import Context, run_all, scores
from .schema import render


@dataclass
class Deps:
    """Everything that costs money or touches the network. seo-premium swaps these for paid APIs."""
    ask: Callable = llm.ask  # ask(prompt, *, system, engine, web) -> str
    top_urls: Callable = research.top_urls  # (query, n) -> [url]
    fetch: Callable = research.fetch  # (url) -> html
    suggest: Callable = keywords.suggest  # (seed) -> [suggestion]
    engines: dict = field(default_factory=lambda: {"claude": measure.via_cli("claude"),
                                                   "chatgpt": measure.via_cli("chatgpt")})
    llm_engines: tuple = ("claude", "chatgpt")


def load(source: str, fetch) -> Doc:
    if source.startswith(("http://", "https://")):
        return Doc.from_html(fetch(source))
    text = Path(source).read_text(encoding="utf-8")
    return Doc.from_html(text) if source.endswith((".html", ".htm")) else Doc.from_markdown(text)


def context(args) -> Context:
    profile = getattr(args, "profile", None)
    facts = getattr(args, "facts", None)
    return Context(keyword=getattr(args, "keyword", ""), brand=getattr(args, "brand", ""),
                   domain=getattr(args, "domain", ""),
                   profile=json.loads(Path(profile).read_text()) if profile else None,
                   facts=Path(facts).read_text(encoding="utf-8") if facts else "")


def report(doc: Doc, ctx: Context, as_json: bool = False) -> None:
    issues = run_all(doc, ctx)
    sc = scores(issues, ctx)
    if as_json:
        print(json.dumps({"scores": sc, "issues": [
            {k: v for k, v in asdict(i).items() if k != "autofix"} | {"how": i.how} for i in issues]}, indent=2))
        return
    print("  ".join(f"{k.upper()} {v}" for k, v in sc.items()))
    for i in issues:
        print(f"  [{i.channel}] {i.rule:<20} {i.how:<6} {i.hint}")


def build_parser(engines: tuple = ("claude", "chatgpt"), prog: str = "seo"):
    p = argparse.ArgumentParser(prog=prog, description="SEO / AEO / GEO / GBP checker and fixer.")
    sub = p.add_subparsers(dest="cmd", required=True)

    def page(name, help):
        sp = sub.add_parser(name, help=help)
        sp.add_argument("source", help="Markdown file, HTML file, or URL")
        sp.add_argument("-k", "--keyword", default="", help="target search query")
        sp.add_argument("--brand", default="", help="brand name, spelled the one right way")
        sp.add_argument("--domain", default="", help="your domain, e.g. example.com")
        sp.add_argument("--profile", help="JSON with your Google Business Profile details (enables GBP rules)")
        return sp

    a = page("analyze", "score a page against every rule (zero tokens)")
    a.add_argument("--json", action="store_true")

    f = page("fix", "fix failing rules: code first, then one LLM call per failing part")
    f.add_argument("-o", "--out", help="output Markdown (default: <source>.optimized.md)")
    f.add_argument("--facts", help="text file of real facts the LLM may use (prices, results, specs)")
    f.add_argument("--engine", default=engines[0], choices=engines)
    f.add_argument("--rounds", type=int, default=3)

    s = sub.add_parser("schema", help="print JSON-LD (Article, FAQPage, LocalBusiness)")
    s.add_argument("source")
    s.add_argument("--url", default="")
    s.add_argument("--author", default="")
    s.add_argument("--profile")

    r = sub.add_parser("research", help="crawl the top results for a query and find what you're missing")
    r.add_argument("query")
    r.add_argument("--against", help="your page (file or URL) to compare")
    r.add_argument("-n", type=int, default=8)

    k = sub.add_parser("keywords", help="keyword and question ideas from Google Autocomplete")
    k.add_argument("seed")

    m = sub.add_parser("measure", help="ask AI engines your questions; record citations of your domain")
    m.add_argument("--questions", required=True, help="text file, one question per line")
    m.add_argument("--domain", required=True)
    m.add_argument("--brand", default="")
    m.add_argument("--engines", help="comma list (default: all)")

    sub.add_parser("history", help="citation rate over time from past measure runs")

    t = sub.add_parser("track", help="weekly run: rankings, indexing, site audit, speed, backlinks, AI citations")
    t.add_argument("--config", default="track.json")
    t.add_argument("--report", default="reports/latest.html", help="where to write the HTML dashboard")
    t.add_argument("--email", action="store_true", help="email it via Gmail (GMAIL_USER, GMAIL_APP_PASSWORD, REPORT_TO)")
    return p, sub


def run(args, deps: Deps) -> int:
    if args.cmd == "analyze":
        report(load(args.source, deps.fetch), context(args), args.json)

    elif args.cmd == "fix":
        doc, ctx = load(args.source, deps.fetch), context(args)
        print("before:")
        report(doc, ctx)
        doc, changes = optimize(doc, ctx, functools.partial(deps.ask, engine=args.engine), args.rounds)
        out = Path(args.out) if args.out else (
            Path("optimized.md") if args.source.startswith("http") else Path(args.source).with_suffix(".optimized.md"))
        md = doc.to_markdown()
        out.write_text(md, encoding="utf-8")
        print("\nchanges:", *changes or ["none"], sep="\n  ")
        print("\nafter:")
        report(doc, ctx)
        if (todo := md.count("[ADD")):
            print(f"\n{todo} [ADD ...] placeholder(s) need your real facts.")
        print(f"\nwrote {out}")

    elif args.cmd == "schema":
        print(render(load(args.source, deps.fetch), args.url, args.author,
                     json.loads(Path(args.profile).read_text()) if args.profile else None))

    elif args.cmd == "research":
        results = research.outlines(args.query, args.n, deps.top_urls, deps.fetch)
        for url, d in results:
            print(f"{d.word_count:>6} words  {url}")
        ours = load(args.against, deps.fetch) if args.against else Doc()
        print(json.dumps(research.gap(ours, [d for _, d in results]), indent=2))

    elif args.cmd == "keywords":
        ideas = deps.suggest(args.seed)
        qs = keywords.questions(ideas)
        print("questions (AEO/FAQ material):", *qs, sep="\n  ")
        print("\nother ideas:", *[i for i in ideas if i not in qs], sep="\n  ")

    elif args.cmd == "measure":
        questions = [q.strip() for q in Path(args.questions).read_text().splitlines() if q.strip()]
        names = args.engines.split(",") if args.engines else list(deps.engines)
        rows = measure.check(questions, args.domain, args.brand, {n: deps.engines[n] for n in names})
        for r in rows:
            print(f"  {r['engine']:<11} cited={'Y' if r['cited'] else '-'} mentioned={'Y' if r['mentioned'] else '-'}  {r['question']}")
        for n in names:
            mine = [r for r in rows if r["engine"] == n]
            if mine:
                print(f"{n}: cited in {sum(r['cited'] for r in mine)}/{len(mine)}")

    elif args.cmd == "history":
        print("date        engine       runs  cited%  mentioned%")
        for date, engine, runs, cited, mentioned in measure.history():
            print(f"{date}  {engine:<11} {runs:>5}  {cited:>6.0f}  {mentioned:>10.0f}")

    elif args.cmd == "track":
        from . import report, track
        res = track.run(json.loads(Path(args.config).read_text()))
        page = report.html(res)
        out = Path(args.report)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(page, encoding="utf-8")
        print("\n" + report.text(res) + f"\n\nwrote {out}")
        if args.email:
            user, pw = os.environ.get("GMAIL_USER"), os.environ.get("GMAIL_APP_PASSWORD")
            if not (user and pw):
                raise RuntimeError("--email needs GMAIL_USER and GMAIL_APP_PASSWORD")
            report.send(res, page, user, pw, os.environ.get("REPORT_TO") or user)
            print("emailed", os.environ.get("REPORT_TO") or user)
    return 0


def main(argv=None, deps: Deps | None = None) -> int:
    deps = deps or Deps()
    parser, _ = build_parser(deps.llm_engines)
    args = parser.parse_args(argv)
    try:
        return run(args, deps)
    except (RuntimeError, OSError, PermissionError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
