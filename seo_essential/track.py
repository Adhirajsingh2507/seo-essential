"""Weekly tracker: Search Console rankings and index status, a site audit, PageSpeed, Bing backlinks and AI citations.

Every source is free. A source whose key is missing is skipped with a note, never a crash.
Each run stores one snapshot per source in sqlite; alerts come from comparing it with the previous one.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import time
from contextlib import closing
from dataclasses import replace
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urljoin, urlparse
from urllib.request import Request, urlopen

from . import cache, measure, research
from .doc import Doc
from .rules import Context, run_all, scores

GSC = "https://www.googleapis.com/webmasters/v3/sites/{site}/searchAnalytics/query"
INSPECT = "https://searchconsole.googleapis.com/v1/urlInspection/index:inspect"
PSI = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"
BING = "https://ssl.bing.com/webmaster/api.svc/json/GetLinkCounts"
SCOPE = "https://www.googleapis.com/auth/webmasters.readonly"


# --- plumbing ---------------------------------------------------------------
def http_json(url: str, body=None, token: str | None = None, timeout: int = 120) -> dict:
    headers = {"User-Agent": research.UA}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if body is not None:
        data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
    try:
        with urlopen(Request(url, data, headers), timeout=timeout) as r:
            return json.load(r)
    except HTTPError as e:
        raw = e.read()[:4000].decode("utf-8", "replace")
        try:
            msg = json.loads(raw)["error"]["message"]
        except (ValueError, KeyError, TypeError):
            msg = raw[:300]
        raise RuntimeError(f"HTTP {e.code} from {urlparse(url).netloc}: {msg}") from None


def fetch_raw(url: str, timeout: int = 20) -> tuple[int, str, str]:
    """(status, final URL after redirects, html). Status 0 means unreachable."""
    try:
        with urlopen(Request(url, headers={"User-Agent": research.UA}), timeout=timeout) as r:
            return r.status, r.url, r.read(3_000_000).decode(r.headers.get_content_charset() or "utf-8", "replace")
    except HTTPError as e:
        return e.code, url, ""
    except (URLError, OSError):
        return 0, url, ""


def google_token() -> str:
    """Access token from GOOGLE_APPLICATION_CREDENTIALS (service account) or gcloud's application-default login."""
    try:
        import google.auth
        import google.auth.transport.requests
    except ImportError:
        raise RuntimeError("google-auth is not installed: pip install -e '.[track]'") from None
    creds, _ = google.auth.default(scopes=[SCOPE])
    creds.refresh(google.auth.transport.requests.Request())
    return creds.token


def connect():
    c = cache.connect()
    c.execute("create table if not exists snap (date text, kind text, key text, data text, primary key (date, kind, key))")
    return c


def save(date: str, kind: str, rows: dict) -> None:
    with closing(connect()) as c, c:
        c.execute("delete from snap where date = ? and kind = ?", (date, kind))
        c.executemany("insert into snap values (?, ?, ?, ?)", [(date, kind, k, json.dumps(v)) for k, v in rows.items()])


def load_prev(kind: str, before: str) -> dict:
    """The most recent snapshot of `kind` taken before `before`, or {}."""
    with closing(connect()) as c:
        row = c.execute("select max(date) from snap where kind = ? and date < ?", (kind, before)).fetchone()
        if not row[0]:
            return {}
        return {k: json.loads(v) for k, v in c.execute("select key, data from snap where kind = ? and date = ?", (kind, row[0]))}


# --- sources ----------------------------------------------------------------
def sitemap_urls(site: str, get=lambda u: fetch_raw(u)[2], limit: int = 500) -> list[str]:
    todo, seen, out = [urljoin(site, "/sitemap.xml")], set(), []
    while todo and len(seen) < 20:
        sm = todo.pop()
        seen.add(sm)
        for loc in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", get(sm)):
            if loc.endswith(".xml"):
                todo += [] if loc in seen else [loc]
            else:
                out.append(loc)
    return list(dict.fromkeys(out))[:limit]


def gsc(prop: str, token: str, end: dt.date, dim: str, post=http_json) -> dict:
    """Clicks, impressions, CTR and average position per query (or page) for the 7 days ending `end`."""
    body = {"startDate": (end - dt.timedelta(days=6)).isoformat(), "endDate": end.isoformat(),
            "dimensions": [dim], "rowLimit": 1000}
    data = post(GSC.format(site=quote(prop, safe="")), body, token)
    return {r["keys"][0]: {k: r[k] for k in ("clicks", "impressions", "ctr", "position")} for r in data.get("rows", [])}


def inspect(urls: list[str], prop: str, token: str, post=http_json) -> dict:
    """Google's own answer to 'is this page indexed?' for each URL. Quota: 2,000 a day."""
    out = {}
    for u in urls:
        r = post(INSPECT, {"inspectionUrl": u, "siteUrl": prop}, token).get("inspectionResult", {}).get("indexStatusResult", {})
        out[u] = {"verdict": r.get("verdict", "?"), "coverage": r.get("coverageState", ""), "last_crawl": r.get("lastCrawlTime", "")}
    return out


class _Head(HTMLParser):
    def __init__(self):
        super().__init__()
        self.meta, self.canonical, self.hrefs = {}, "", []

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        if tag == "link" and "canonical" in a.get("rel", "").lower().split():
            self.canonical = a.get("href", "")
        elif tag == "meta" and (key := (a.get("name") or a.get("property") or "").lower()):
            self.meta[key] = a.get("content", "")
        elif tag == "a" and a.get("href"):
            self.hrefs.append(a["href"])


def _norm(u: str) -> str:
    return u.split("#")[0].rstrip("/")


def audit(urls: list[str], ctx: Context, page_keywords: dict | None = None, get=fetch_raw, delay: float = 0.3) -> dict:
    """Crawl every sitemap URL: technical problems, the content rules' scores, broken internal links, orphans, duplicate titles."""
    out, linked_from = {}, {}
    host = urlparse(urls[0]).netloc if urls else ""
    for u in urls:
        status, final, html = get(u)
        p = [] if status == 200 else [f"HTTP {status or 'unreachable'}"]
        if html and _norm(final) != _norm(u):
            p.append(f"redirects to {final}")
        h = _Head()
        h.feed(html)
        doc = Doc.from_html(html) if html else Doc()
        if html:
            if "noindex" in h.meta.get("robots", "").lower():
                p.append("noindex tag: Google will drop this page")
            if not h.canonical:
                p.append("no canonical tag")
            elif _norm(urljoin(u, h.canonical)) != _norm(u):
                p.append(f"canonical points elsewhere: {h.canonical}")
            if not (h.meta.get("og:image") or h.meta.get("twitter:image")):
                p.append("no social preview image (og:image)")
            if not doc.schema_types:
                p.append("no structured data (JSON-LD)")
        issues = run_all(doc, replace(ctx, keyword=(page_keywords or {}).get(u, ""))) if html else []
        out[u] = {"status": status, "title": doc.title, "words": doc.word_count, "problems": p,
                  "scores": scores(issues, ctx) if html else {}, "issues": sorted({i.rule for i in issues})}
        for href in h.hrefs:
            t = urljoin(final, href).split("#")[0]
            if urlparse(t).netloc == host and _norm(t) != _norm(u):
                linked_from.setdefault(_norm(t), set()).add(u)
        time.sleep(delay)

    known = {_norm(u): u for u in urls}
    for t, pages in list(linked_from.items())[:300]:  # ponytail: caps link checks at 300 targets; raise for big sites
        if t in known:
            continue
        status = get(t)[0]
        if status != 200:
            for pg in pages:
                out[pg]["problems"].append(f"broken link to {t} (HTTP {status or 'unreachable'})")
        time.sleep(delay)
    home = _norm(urljoin(urls[0], "/")) if urls else ""
    for n, u in known.items():
        if n != home and n not in linked_from:
            out[u]["problems"].append("orphan: no other page links here")
    by_title = {}
    for u, r in out.items():
        if r["title"]:
            by_title.setdefault(r["title"], []).append(u)
    for t, us in by_title.items():
        for u in us if len(us) > 1 else []:
            out[u]["problems"].append(f"duplicate title, shared with {len(us) - 1} other page(s)")
    return out


def psi(urls: list[str], key: str, get=http_json) -> dict:
    """Lighthouse lab scores on mobile, which is what Google ranks on."""
    out, errors = {}, []
    for u in urls:
        url = f"{PSI}?url={quote(u, safe='')}&strategy=mobile&category=performance&key={key}"
        for attempt in range(2):  # slow pages sometimes time out once
            try:
                d = get(url, timeout=300)
                break
            except (RuntimeError, OSError) as e:
                err = e
        else:
            errors.append(f"{u}: {err}")
            continue
        lr = d["lighthouseResult"]
        a = lr["audits"]
        out[u] = {"perf": round(100 * (lr["categories"]["performance"]["score"] or 0)),
                  "lcp_ms": round(a["largest-contentful-paint"]["numericValue"]),
                  "cls": round(a["cumulative-layout-shift"]["numericValue"], 3),
                  "tbt_ms": round(a["total-blocking-time"]["numericValue"])}
    if errors and not out:
        raise RuntimeError("; ".join(errors))
    return out


def bing(site: str, key: str, get=http_json) -> dict:
    """Inbound links per page of yours, from Bing Webmaster Tools (Google's API has no backlink data)."""
    out, page = {}, 0
    while page < 20:
        d = get(f"{BING}?siteUrl={quote(site, safe='')}&page={page}&apikey={key}")["d"] or {}
        for link in d.get("Links") or []:
            out[link["Url"]] = {"count": link["Count"]}
        page += 1
        if page >= (d.get("TotalPages") or 1):
            break
    return out


def ai(questions: list[str], domain: str, brand: str, engines: dict | None = None) -> dict:
    rows = measure.check(questions, domain, brand, engines or {"claude": measure.via_cli("claude")})
    return {r["question"]: {k: r[k] for k in ("cited", "mentioned", "urls")} for r in rows}


# --- analysis (pure) --------------------------------------------------------
def diff(cur: dict, prev: dict) -> tuple[list[str], list[str]]:
    """Alerts (things that got worse or are broken) and wins, from two runs' snapshots."""
    alerts, wins = [], []
    q, pq = cur.get("query", {}), prev.get("query", {})
    for k, r in q.items():
        p = pq.get(k)
        if not p:
            if pq and r["impressions"] >= 5:
                wins.append(f"new query '{k}': #{r['position']:.0f}, {r['impressions']} impressions")
        elif max(r["impressions"], p["impressions"]) >= 10:
            if r["position"] - p["position"] >= 3:
                alerts.append(f"'{k}' fell from #{p['position']:.0f} to #{r['position']:.0f}")
            elif p["position"] - r["position"] >= 3:
                wins.append(f"'{k}' rose from #{p['position']:.0f} to #{r['position']:.0f}")
    if "query" in cur:
        for k, p in pq.items():
            if k not in q and p["impressions"] >= 10:
                alerts.append(f"'{k}' no longer appears in search ({p['impressions']} impressions the week before)")
    pages, ppages = cur.get("page", {}), prev.get("page", {})
    clicks, pclicks = sum(r["clicks"] for r in pages.values()), sum(r["clicks"] for r in ppages.values())
    if "page" in cur and pclicks >= 10 and clicks < 0.7 * pclicks:
        alerts.append(f"clicks fell {100 - 100 * clicks // pclicks}% ({pclicks} to {clicks})")

    pi = prev.get("index", {})
    for u, r in cur.get("index", {}).items():
        was = pi.get(u, {}).get("verdict")
        if was == "PASS" and r["verdict"] != "PASS":
            alerts.append(f"dropped out of Google's index: {u} ({r['coverage']})")
        elif was and was != "PASS" and r["verdict"] == "PASS":
            wins.append(f"now indexed: {u}")

    pa = prev.get("audit", {})
    for u, r in cur.get("audit", {}).items():
        if r["status"] != 200:
            alerts.append(f"{u} returns HTTP {r['status'] or 'nothing (unreachable)'}")
        if u in pa:
            for problem in r["problems"]:
                if problem not in pa[u]["problems"] and not problem.startswith("HTTP"):
                    alerts.append(f"new problem on {u}: {problem}")

    ps = prev.get("speed", {})
    for u, r in cur.get("speed", {}).items():
        if u in ps and ps[u]["perf"] - r["perf"] >= 10:
            alerts.append(f"speed score on {u} fell from {ps[u]['perf']} to {r['perf']}")

    pai = prev.get("ai", {})
    for question, r in cur.get("ai", {}).items():
        was = pai.get(question, {}).get("cited")
        if was and not r["cited"]:
            alerts.append(f"AI answer stopped citing you: '{question}'")
        elif was is not None and not was and r["cited"]:
            wins.append(f"AI answer now cites you: '{question}'")

    if "links" in cur and prev.get("links"):
        n, pn = sum(r["count"] for r in cur["links"].values()), sum(r["count"] for r in prev["links"].values())
        if n < pn:
            alerts.append(f"backlinks fell from {pn} to {n}")
        elif n > pn:
            wins.append(f"backlinks grew from {pn} to {n}")
    return alerts, wins


def opportunities(queries: dict) -> dict:
    """Free versions of Semrush's 'striking distance' and 'low CTR' reports."""
    striking = sorted(((k, r) for k, r in queries.items() if 4 <= r["position"] <= 20 and r["impressions"] >= 5),
                      key=lambda kr: -kr[1]["impressions"])
    low_ctr = sorted(((k, r) for k, r in queries.items() if r["position"] <= 5 and r["impressions"] >= 20 and r["ctr"] < 0.02),
                     key=lambda kr: -kr[1]["impressions"])
    return {"striking": striking[:20], "low_ctr": low_ctr[:20]}


def history() -> list[tuple[str, dict]]:
    """Per run date: site clicks, impressions, average position, indexed pages and AI citations."""
    with closing(connect()) as c:
        rows = c.execute("select date, kind, data from snap where kind in ('page', 'index', 'ai') order by date").fetchall()
    by = {}
    for date, kind, data in rows:
        d, h = json.loads(data), by.setdefault(date, {})
        if kind == "page":
            h["clicks"] = h.get("clicks", 0) + d["clicks"]
            h["impressions"] = h.get("impressions", 0) + d["impressions"]
            h["_pw"] = h.get("_pw", 0) + d["position"] * d["impressions"]
        elif kind == "index":
            h["indexed"] = h.get("indexed", 0) + (d["verdict"] == "PASS")
            h["pages"] = h.get("pages", 0) + 1
        else:
            h["ai_cited"] = h.get("ai_cited", 0) + bool(d["cited"])
            h["ai_asked"] = h.get("ai_asked", 0) + 1
    for h in by.values():
        pw = h.pop("_pw", 0)
        if h.get("impressions"):
            h["position"] = round(pw / h["impressions"], 1)
    return sorted(by.items())


# --- the weekly run ---------------------------------------------------------
def run(cfg: dict, log=print) -> dict:
    today = dt.date.today()
    date = today.isoformat()
    site, prop, brand = cfg["site"], cfg.get("gsc_property", ""), cfg.get("brand", "")
    domain = urlparse(site).netloc.removeprefix("www.")
    cur, notes = {}, []

    def step(kind, fn, missing=""):
        if missing:
            notes.append(f"{kind}: skipped, {missing}")
            return
        log(f"{kind} ...")
        try:
            cur[kind] = fn()
        except Exception as e:  # one broken source must not sink the weekly report
            notes.append(f"{kind}: failed: {e}")
            log(f"  failed: {e}")
            return
        save(date, kind, cur[kind])
        log(f"  {len(cur[kind])} rows")

    urls = sitemap_urls(site)
    log(f"{len(urls)} URLs in the sitemap")
    token, gmiss = None, "" if prop else "set gsc_property in the config"
    if prop:
        try:
            token = google_token()
        except Exception as e:
            gmiss = f"no Google login ({e})"
    end = today - dt.timedelta(days=3)  # Search Console data lags 2-3 days
    step("query", lambda: gsc(prop, token, end, "query"), gmiss)
    step("page", lambda: gsc(prop, token, end, "page"), gmiss)
    step("index", lambda: inspect(urls, prop, token), gmiss or ("" if urls else "the sitemap has no URLs"))
    step("audit", lambda: audit(urls, Context(brand=brand, domain=domain), cfg.get("page_keywords")),
         "" if urls else "the sitemap has no URLs")
    key = os.environ.get("PAGESPEED_API_KEY", "")
    step("speed", lambda: psi(urls[: cfg.get("speed_pages", 3)], key), "" if key else "set PAGESPEED_API_KEY")
    bkey = os.environ.get("BING_API_KEY", "")
    step("links", lambda: bing(site, bkey), "" if bkey else "set BING_API_KEY")
    qs = cfg.get("ai_questions", [])
    step("ai", lambda: ai(qs, domain, brand),
         "add ai_questions to the config" if not qs else
         "" if shutil.which("claude") else "the claude CLI is missing (on GitHub: set the CLAUDE_CODE_OAUTH_TOKEN secret)")

    prev = {k: load_prev(k, date) for k in cur}
    alerts, wins = diff(cur, prev)
    return {"date": date, "site": site, "window": f"{end - dt.timedelta(days=6)} to {end}", "cur": cur, "prev": prev,
            "alerts": alerts, "wins": wins, "notes": notes, "history": history(),
            "keywords": cfg.get("keywords", []), "opportunities": opportunities(cur.get("query", {}))}
