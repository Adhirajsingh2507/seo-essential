"""Tracker self-checks: fake HTTP, no keys, no network. Run: python tests/test_track.py (or pytest)."""
import datetime as dt
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["SEO_CACHE"] = str(Path(tempfile.mkdtemp()) / "track.db")

from seo_essential import report, track  # noqa: E402
from seo_essential.rules import Context  # noqa: E402

S = "https://ex.com"
PAGE = """<html><head><title>{t}</title><link rel="canonical" href="{c}">
<meta name="description" content="A page about things that is long enough to count as a description here.">
<meta property="og:image" content="/og.png"><script type="application/ld+json">{{"@type":"Person"}}</script></head>
<body><h1>{t}</h1><p>Hello there.</p>{links}</body></html>"""


def fake_site(url):
    pages = {
        f"{S}/": PAGE.format(t="Home", c=f"{S}/", links='<a href="/a/">a</a> <a href="/gone">x</a>'),
        f"{S}/a/": PAGE.format(t="Home", c=f"{S}/b/", links='<a href="/">home</a>'),
        f"{S}/orphan/": "<html><head><title>O</title><meta name=robots content=noindex></head><body><p>x</p></body></html>",
    }
    return (200, url, pages[url]) if url in pages else (404, url, "")


def test_sitemap_index_is_followed():
    xml = {f"{S}/sitemap.xml": "<sitemapindex><sitemap><loc>https://ex.com/s1.xml</loc></sitemap></sitemapindex>",
           f"{S}/s1.xml": "<urlset><url><loc>https://ex.com/</loc></url><url><loc> https://ex.com/a/ </loc></url></urlset>"}
    assert track.sitemap_urls(S + "/", get=xml.__getitem__) == [f"{S}/", f"{S}/a/"]


def test_audit_finds_technical_problems():
    out = track.audit([f"{S}/", f"{S}/a/", f"{S}/orphan/"], Context(), get=fake_site, delay=0)
    home, a, orphan = out[f"{S}/"]["problems"], out[f"{S}/a/"]["problems"], out[f"{S}/orphan/"]["problems"]
    assert any("broken link" in p and "/gone" in p for p in home), home
    assert any("canonical points elsewhere" in p for p in a), a
    assert any("duplicate title" in p for p in home) and any("duplicate title" in p for p in a)
    assert any("noindex" in p for p in orphan) and any("orphan" in p for p in orphan), orphan
    assert not any("orphan" in p for p in home + a)  # home is exempt; /a/ is linked from home
    assert out[f"{S}/"]["scores"]["seo"] <= 100


def test_api_parsers():
    seen = {}

    def post(url, body, token):
        seen["url"], seen["body"] = url, body
        if "inspect" in url:
            return {"inspectionResult": {"indexStatusResult": {"verdict": "NEUTRAL", "coverageState": "Discovered - currently not indexed"}}}
        return {"rows": [{"keys": ["adhiraj singh"], "clicks": 1, "impressions": 40, "ctr": 0.025, "position": 7.5}]}

    rows = track.gsc("sc-domain:ex.com", "t", dt.date(2026, 12, 3), "query", post=post)
    assert rows == {"adhiraj singh": {"clicks": 1, "impressions": 40, "ctr": 0.025, "position": 7.5}}
    assert "sc-domain%3Aex.com" in seen["url"] and seen["body"]["startDate"] == "2026-11-27"
    assert track.inspect([f"{S}/"], "sc-domain:ex.com", "t", post=post)[f"{S}/"]["verdict"] == "NEUTRAL"

    lh = {"lighthouseResult": {"categories": {"performance": {"score": 0.87}}, "audits": {
        "largest-contentful-paint": {"numericValue": 2400.4}, "cumulative-layout-shift": {"numericValue": 0.01234},
        "total-blocking-time": {"numericValue": 150.2}}}}
    assert track.psi([f"{S}/"], "k", get=lambda u, timeout=0: lh)[f"{S}/"] == {"perf": 87, "lcp_ms": 2400, "cls": 0.012, "tbt_ms": 150}

    calls = iter([OSError("timed out"), lh, OSError("x"), OSError("x")])

    def flaky(u, timeout=0):
        r = next(calls)
        if isinstance(r, Exception):
            raise r
        return r
    assert list(track.psi([f"{S}/", f"{S}/a/"], "k", get=flaky)) == [f"{S}/"]  # retried once; a page failing twice is dropped

    pages = iter([{"d": {"Links": [{"Url": f"{S}/", "Count": 3}], "TotalPages": 2}},
                  {"d": {"Links": [{"Url": f"{S}/a/", "Count": 1}], "TotalPages": 2}}])
    assert track.bing(S, "k", get=lambda u: next(pages)) == {f"{S}/": {"count": 3}, f"{S}/a/": {"count": 1}}


def q(pos, imp=50, clicks=2, ctr=0.04):
    return {"position": pos, "impressions": imp, "clicks": clicks, "ctr": ctr}


def test_diff_alerts_and_wins():
    prev = {"query": {"falls": q(3), "rises": q(12), "vanishes": q(5)},
            "page": {"/": q(3, clicks=20)},
            "index": {"/x": {"verdict": "PASS"}, "/y": {"verdict": "NEUTRAL"}},
            "audit": {"/x": {"status": 200, "problems": []}},
            "speed": {"/x": {"perf": 95}},
            "ai": {"who?": {"cited": True}, "what?": {"cited": False}},
            "links": {"/": {"count": 5}}}
    cur = {"query": {"falls": q(8), "rises": q(4), "brand new": q(9, imp=6)},
           "page": {"/": q(3, clicks=5)},
           "index": {"/x": {"verdict": "NEUTRAL", "coverage": "Crawled - currently not indexed"}, "/y": {"verdict": "PASS"}},
           "audit": {"/x": {"status": 404, "problems": ["HTTP 404", "no canonical tag"]}},
           "speed": {"/x": {"perf": 70}},
           "ai": {"who?": {"cited": False}, "what?": {"cited": True}},
           "links": {"/": {"count": 7}}}
    alerts, wins = track.diff(cur, prev)
    text = "\n".join(alerts)
    for needle in ("'falls' fell from #3 to #8", "'vanishes' no longer appears", "clicks fell 75%",
                   "dropped out of Google's index: /x", "/x returns HTTP 404", "new problem on /x: no canonical tag",
                   "speed score on /x fell from 95 to 70", "stopped citing you: 'who?'"):
        assert needle in text, (needle, alerts)
    assert not any("HTTP 404" in a and "new problem" in a for a in alerts)  # reported once, not twice
    wtext = "\n".join(wins)
    for needle in ("'rises' rose from #12 to #4", "new query 'brand new'", "now indexed: /y",
                   "now cites you: 'what?'", "backlinks grew from 5 to 7"):
        assert needle in wtext, (needle, wins)
    assert track.diff(cur, {}) == (["/x returns HTTP 404"], [])  # first run: no history, only what's broken now


def test_opportunities():
    o = track.opportunities({"close": q(6, imp=30), "far": q(40), "top low ctr": q(2, imp=100, ctr=0.01), "tiny": q(5, imp=2)})
    assert [k for k, _ in o["striking"]] == ["close"]
    assert [k for k, _ in o["low_ctr"]] == ["top low ctr"]


def test_history_and_report():
    track.save("2026-11-30", "page", {"/": q(10, imp=100, clicks=3)})
    track.save("2026-12-07", "page", {"/": q(6, imp=100, clicks=5), "/a": q(12, imp=50, clicks=1)})
    track.save("2026-12-07", "index", {"/": {"verdict": "PASS"}, "/a": {"verdict": "NEUTRAL"}})
    track.save("2026-12-07", "ai", {"who?": {"cited": True}, "what?": {"cited": False}})
    assert track.load_prev("page", "2026-12-07") == {"/": q(10, imp=100, clicks=3)}
    assert track.load_prev("page", "2026-11-30") == {}
    hist = dict(track.history())
    assert hist["2026-12-07"] == {"clicks": 6, "impressions": 150, "position": 8.0, "indexed": 1, "pages": 2,
                                  "ai_cited": 1, "ai_asked": 2}, hist

    res = {"date": "2026-12-07", "site": S, "window": "w", "cur": {"query": {"adhiraj singh": q(7)}}, "prev": {},
           "alerts": ["<b>bad</b>"], "wins": [], "notes": ["links: skipped, set BING_API_KEY"],
           "history": track.history(), "keywords": ["Adhiraj Singh", "nobody"],
           "opportunities": track.opportunities({"adhiraj singh": q(7)})}
    page = report.html(res)
    assert "&lt;b&gt;bad&lt;/b&gt;" in page and "<b>bad</b>" not in page  # escaped
    assert "<svg" in page and "not in Search Console data" in page
    body = report.text(res)
    assert "6 clicks" in body and "avg position 8.0" in body and "1/2 pages indexed" in body and "- <b>bad</b>" in body


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
