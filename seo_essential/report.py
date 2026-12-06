"""Turn a track.run() result into a self-contained HTML dashboard and a plain-text email."""
from __future__ import annotations

import smtplib
from email.message import EmailMessage
from html import escape

CSS = """body{font:14px/1.5 system-ui,sans-serif;max-width:1100px;margin:2rem auto;padding:0 1rem;color:#1d1d1f}
h1{font-size:1.5rem;margin:0}h2{font-size:1.1rem;margin:2rem 0 .5rem;border-bottom:1px solid #ddd;padding-bottom:.25rem}
.muted{color:#6e6e73}.cards{display:flex;flex-wrap:wrap;gap:12px;margin-top:1rem}
.card{border:1px solid #ddd;border-radius:8px;padding:10px 14px;min-width:180px}.card b{font-size:1.4rem;display:block}
ul.alerts li{color:#b3261e}ul.wins li{color:#1b7f3b}table{border-collapse:collapse;width:100%;font-size:13px}
th,td{text-align:left;padding:4px 8px;border-bottom:1px solid #eee;vertical-align:top}th{background:#f5f5f7}
td.n{text-align:right;font-variant-numeric:tabular-nums}svg{display:block;color:#0a66c2}
@media (prefers-color-scheme:dark){body{background:#111;color:#eee}th{background:#222}td,th{border-color:#333}
.card{border-color:#333}svg{color:#6cb4ff}}"""


def spark(values: list[float], lower_is_better: bool = False, w: int = 160, h: int = 36) -> str:
    vals = [v for v in values if v is not None]
    if len(vals) < 2:
        return '<span class="muted">trend after 2+ weeks</span>'
    lo, span = min(vals), (max(vals) - min(vals)) or 1
    y = (lambda v: 3 + (v - lo) / span * (h - 6)) if lower_is_better else (lambda v: h - 3 - (v - lo) / span * (h - 6))
    pts = " ".join(f"{i * w / (len(vals) - 1):.1f},{y(v):.1f}" for i, v in enumerate(vals))
    label = ", ".join(f"{v:g}" for v in vals)
    return (f'<svg width="{w}" height="{h}" role="img" aria-label="weekly values: {label}">'
            f'<polyline fill="none" stroke="currentColor" stroke-width="2" points="{pts}"/></svg>')


def table(head: list[str], rows: list[list], numeric: set[int] = frozenset()) -> str:
    if not rows:
        return '<p class="muted">No data yet.</p>'
    th = "".join(f"<th>{escape(h)}</th>" for h in head)
    body = "".join("<tr>" + "".join(f'<td{" class=n" if i in numeric else ""}>{escape(str(c))}</td>'
                                    for i, c in enumerate(r)) + "</tr>" for r in rows)
    return f"<table><tr>{th}</tr>{body}</table>"


def _short(url: str, site: str) -> str:
    return url.replace(site.rstrip("/"), "") or "/"


def _delta(now: float, before: float | None, lower_is_better: bool = False) -> str:
    if before is None:
        return "new"
    d = round(now - before, 1)
    if not d:
        return "="
    better = d < 0 if lower_is_better else d > 0
    return f"{'▲' if better else '▼'} {abs(d):g}"


def headline(res: dict) -> dict:
    return dict(res["history"]).get(res["date"], {})


def html(res: dict) -> str:
    site, cur, prev = res["site"], res["cur"], res["prev"]
    hist = res["history"]
    series = lambda k: [h.get(k) for _, h in hist]  # noqa: E731
    now = headline(res)

    def card(title, value, values, lower=False):
        return f'<div class="card">{escape(title)}<b>{escape(str(value))}</b>{spark(values, lower)}</div>'

    ai_rate = [round(100 * h["ai_cited"] / h["ai_asked"]) if h.get("ai_asked") else None for _, h in hist]
    cards = "".join([
        card("Clicks (7 days)", now.get("clicks", "–"), series("clicks")),
        card("Impressions", now.get("impressions", "–"), series("impressions")),
        card("Avg position", now.get("position", "–"), series("position"), lower=True),
        card("Pages indexed", f"{now['indexed']}/{now['pages']}" if "pages" in now else "–", series("indexed")),
        card("AI answers citing you", f"{ai_rate[-1]}%" if ai_rate and ai_rate[-1] is not None else "–", ai_rate),
    ])

    def lst(items, cls):
        return f'<ul class="{cls}">' + "".join(f"<li>{escape(i)}</li>" for i in items) + "</ul>" if items else \
            '<p class="muted">None.</p>'

    q, pq = cur.get("query", {}), prev.get("query", {})
    tracked = []
    for kw in res["keywords"]:
        r = q.get(kw.lower())
        tracked.append([kw, f"{r['position']:.1f}" if r else "not in Search Console data",
                        _delta(r["position"], pq.get(kw.lower(), {}).get("position"), True) if r else "",
                        r["impressions"] if r else 0, r["clicks"] if r else 0])
    top = sorted(q.items(), key=lambda kr: -kr[1]["impressions"])[:30]
    top_rows = [[k, f"{r['position']:.1f}", _delta(r["position"], pq.get(k, {}).get("position"), True),
                 r["impressions"], r["clicks"], f"{100 * r['ctr']:.1f}%"] for k, r in top]
    opp = res["opportunities"]
    striking = [[k, f"{r['position']:.1f}", r["impressions"]] for k, r in opp["striking"]]
    low_ctr = [[k, f"{r['position']:.1f}", r["impressions"], f"{100 * r['ctr']:.1f}%"] for k, r in opp["low_ctr"]]

    index = sorted(cur.get("index", {}).items(), key=lambda kr: kr[1]["verdict"] == "PASS")
    index_rows = [[_short(u, site), r["verdict"], r["coverage"], r["last_crawl"][:10]] for u, r in index]
    audit = sorted(cur.get("audit", {}).items(), key=lambda kr: -len(kr[1]["problems"]))
    audit_rows = [[_short(u, site), r["status"], " / ".join(f"{k.upper()} {v}" for k, v in r["scores"].items()),
                   "; ".join(r["problems"]) or "ok", ", ".join(r["issues"])] for u, r in audit]
    speed_rows = [[_short(u, site), r["perf"], f"{r['lcp_ms'] / 1000:.1f}s", r["cls"], f"{r['tbt_ms']} ms"]
                  for u, r in cur.get("speed", {}).items()]
    link_rows = [[_short(u, site), r["count"]] for u, r in sorted(cur.get("links", {}).items(), key=lambda kr: -kr[1]["count"])]
    ai_rows = [[qn, "yes" if r["cited"] else "no", "yes" if r["mentioned"] else "no", " ".join(r["urls"][:3])]
               for qn, r in cur.get("ai", {}).items()]

    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>SEO report {escape(res['date'])}</title>
<style>{CSS}</style></head><body>
<h1>SEO weekly: {escape(site)}</h1>
<p class="muted">Run {escape(res['date'])}. Search data covers {escape(res['window'])} (Search Console lags 2–3 days).</p>
<div class="cards">{cards}</div>
<h2>Alerts</h2>{lst(res['alerts'], 'alerts')}
<h2>Wins</h2>{lst(res['wins'], 'wins')}
<h2>Tracked keywords</h2>
<p class="muted">Positions are Google's own averages from Search Console. "Not in data" means you got no impressions, so you're not in the results people actually saw.</p>
{table(['Keyword', 'Position', 'Change', 'Impressions', 'Clicks'], tracked, {3, 4})}
<h2>Top queries</h2>{table(['Query', 'Position', 'Change', 'Impressions', 'Clicks', 'CTR'], top_rows, {3, 4})}
<h2>Opportunities</h2>
<p><b>Striking distance</b> <span class="muted">(positions 4–20): improve these pages and get links to them to reach the top 3.</span></p>
{table(['Query', 'Position', 'Impressions'], striking, {2})}
<p><b>Low click-through</b> <span class="muted">(top 5 but under 2% CTR): rewrite the title and description.</span></p>
{table(['Query', 'Position', 'Impressions', 'CTR'], low_ctr, {2})}
<h2>Index status</h2>{table(['Page', 'Verdict', 'Coverage', 'Last crawl'], index_rows)}
<h2>Site audit</h2>{table(['Page', 'HTTP', 'Scores', 'Problems', 'Content rules failing'], audit_rows)}
<h2>Speed (mobile)</h2>
<p class="muted">Targets: performance 90+, LCP under 2.5s, CLS under 0.1, TBT under 200 ms.</p>
{table(['Page', 'Performance', 'LCP', 'CLS', 'TBT'], speed_rows, {1})}
<h2>Backlinks (Bing)</h2>{table(['Your page', 'Inbound links'], link_rows, {1})}
<h2>AI answers</h2>{table(['Question', 'Cites your site', 'Names you', 'Top sources'], ai_rows)}
<h2>Skipped sources</h2>{lst(res['notes'], 'notes')}
</body></html>"""


def text(res: dict) -> str:
    now = headline(res)
    lines = [f"SEO weekly for {res['site']} ({res['date']})"]
    if now:
        bits = [f"{now[k]} {label}" for k, label in (("clicks", "clicks"), ("impressions", "impressions")) if k in now]
        if "position" in now:
            bits.append(f"avg position {now['position']}")
        if "pages" in now:
            bits.append(f"{now['indexed']}/{now['pages']} pages indexed")
        if now.get("ai_asked"):
            bits.append(f"cited in {now['ai_cited']}/{now['ai_asked']} AI answers")
        lines.append(", ".join(bits))
    for title, items in (("Alerts", res["alerts"]), ("Wins", res["wins"]), ("Skipped", res["notes"])):
        if items:
            lines += ["", f"{title}:", *[f"- {i}" for i in items]]
    lines += ["", "Full report attached (open seo-report.html in a browser)."]
    return "\n".join(lines)


def send(res: dict, report_html: str, user: str, password: str, to: str) -> None:
    """Gmail SMTP with an app password (Google Account > Security > App passwords; needs 2-step verification)."""
    msg = EmailMessage()
    n = len(res["alerts"])
    msg["Subject"] = f"SEO weekly {res['date']}: {n} alert{'s' * (n != 1)}" if n else f"SEO weekly {res['date']}: all clear"
    msg["From"], msg["To"] = user, to
    msg.set_content(text(res))
    msg.add_attachment(report_html.encode(), maintype="text", subtype="html", filename="seo-report.html")
    password = password.replace(" ", "")  # Google shows app passwords in groups of four
    errors = []
    for connect in (lambda: smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60), _starttls):
        stage = "connect"
        try:
            with connect() as s:
                stage = "login"
                s.login(user.strip(), password)
                stage = "send"
                s.send_message(msg)
            return
        except (smtplib.SMTPException, OSError) as e:
            if stage == "login":  # Gmail now drops the connection instead of answering 535
                raise RuntimeError(f"Gmail rejected the login for {user.strip()!r}. GMAIL_USER must be the full Gmail "
                                   "address and GMAIL_APP_PASSWORD a 16-letter app password, not your normal password") from None
            errors.append(f"{stage}: {type(e).__name__}: {e}")
    raise RuntimeError("could not send via Gmail: " + "; ".join(errors))


def _starttls():
    s = smtplib.SMTP("smtp.gmail.com", 587, timeout=60)
    s.starttls()
    return s
