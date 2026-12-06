"""GEO tracking: ask AI engines your target questions, record whether they cite your domain or name your brand."""
import datetime as dt
import json
import re
from contextlib import closing

from . import cache, llm

PROMPT = ("Answer this question the way an AI search assistant would, using web search.\n\nQuestion: {q}\n\n"
          "After the answer, write a line 'SOURCES:' and then every source URL you used, one per line.")


def via_cli(engine: str):
    """Engine backed by a subscription CLI. Uncached: measurement must be fresh."""

    def run(question: str) -> tuple[str, list[str]]:
        text = llm.ask.uncached(PROMPT.format(q=question), engine=engine, web=True, system=llm.SYSTEM)
        body, _, sources = text.partition("SOURCES:")
        return body.strip(), re.findall(r"https?://[^\s)>\]]+", sources or text)

    return run


def check(questions: list[str], domain: str, brand: str, engines: dict, log=print) -> list[dict]:
    today, rows = dt.date.today().isoformat(), []
    domain = domain.lower().removeprefix("www.")
    for q in questions:
        for name, run in engines.items():
            try:
                text, urls = run(q)
            except Exception as e:
                log(f"  {name}: {e}")
                continue
            rows.append({"date": today, "engine": name, "question": q,
                         "cited": any(domain in u.lower() for u in urls),
                         "mentioned": bool(brand) and brand.lower() in text.lower(),
                         "urls": urls[:10]})
    with closing(cache.connect()) as c, c:
        c.executemany("insert into measure values (?, ?, ?, ?, ?, ?)",
                      [(r["date"], r["engine"], r["question"], r["cited"], r["mentioned"], json.dumps(r["urls"])) for r in rows])
    return rows


def history() -> list[tuple]:
    with closing(cache.connect()) as c:
        return c.execute("select date, engine, count(*), round(100.0 * avg(cited)), round(100.0 * avg(mentioned)) "
                         "from measure group by date, engine order by date, engine").fetchall()
