# seo-essential

Checks a page against SEO, AEO, GEO and Google Business Profile rules, then fixes what fails.
**It needs only your Claude and ChatGPT subscriptions: no API keys and no paid services.**

How it saves tokens:
1. **Plain code does the checking.** Every rule is a Python function, so `analyze` is free.
2. **Code fixes come first.** Heading levels, a missing H1, NAP phone formats and brand spelling are fixed without an LLM.
3. **The LLM sees only what failed.** Each failing part (the title, the description, or one section) gets one call, never the whole page. Each part is tried at most twice.
4. **Nothing is paid for twice.** Every response is cached in sqlite (`~/.cache/seo-essential/seo.db`).
5. **Each call starts lean.** Claude Code runs with no user settings, hooks, MCP servers or skills. Measured overhead is about 560 tokens per call.

The fixer never invents facts. It uses only what is already on the page and in your `--facts` file. Anything else becomes an `[ADD: ...]` placeholder for you to fill in.

## Install

```bash
pip install -e .            # Python 3.10+, no dependencies
claude                      # log in once with your Claude subscription
npm i -g @openai/codex && codex login   # optional: ChatGPT subscription
```

## Use

```bash
seo analyze page.md -k "specialty coffee in Pune"            # scores + every issue, zero tokens
seo analyze https://example.com/page -k "..." --json
seo fix page.md -k "..." --facts facts.txt --brand "Brew Lab" --profile gbp.json   # -> page.optimized.md
seo fix page.md -k "..." --engine chatgpt
seo schema page.md --url https://example.com/page --profile gbp.json               # JSON-LD to paste in <head>
seo research "specialty coffee in Pune" --against page.md    # crawl the top results, list what you're missing
seo keywords "specialty coffee"                              # Autocomplete ideas + questions
seo measure --questions questions.txt --domain brewlab.in --brand "Brew Lab"   # are AI engines citing you?
seo history                                                  # citation rate over time
```

Pages can be written in Markdown with front matter (`title:` and `description:`), or given as HTML files or URLs.
`gbp.json` holds `name`, `phone`, `address`, `city` (optional: `region`, `postal_code`, `country`, `url`, `type`, `hours`, `profiles`). Spell each value exactly as it appears on your Google Business Profile.

## Weekly tracker (`seo track`)

A free stand-in for Semrush's rank tracking, site audit and monitoring. It runs every Monday on GitHub Actions, emails you a summary with an HTML dashboard attached, and keeps the history in `data/seo.db`.

| Semrush feature | Here | Source (all free) |
|---|---|---|
| Rank tracking | Google's own average position per query, week over week | Search Console API |
| Position tracking for chosen keywords | `keywords` in `track.json` | Search Console API |
| Index coverage | Indexed or not, and why, for every sitemap URL | URL Inspection API (2,000 a day) |
| Site audit | HTTP errors, redirects, noindex, canonicals, social images, JSON-LD, broken internal links, orphan pages, duplicate titles, plus every content rule above | Own crawler |
| Core Web Vitals | Mobile performance, LCP, CLS, TBT | PageSpeed Insights API |
| Backlinks | Inbound links per page | Bing Webmaster Tools API |
| AI visibility | Do AI answers cite your site or name you? | `claude` CLI on your subscription |
| Opportunities | Striking-distance queries (#4–20) and top-5 queries with low CTR | Search Console data |
| Alerts | Ranking drops, lost queries, click drops, de-indexed pages, new errors, speed drops, lost AI citations | Week-over-week diff |

**What a free tool cannot give you:** search volume for keywords you don't rank for, competitors' traffic, or a whole-web backlink index. Those come from Semrush's own crawls. `seo-premium volume` and `serp` cover the first two with paid DataForSEO calls.

```bash
pip install -e '.[track]'
seo track --config track.json --report reports/latest.html            # local run
seo track --config track.json --email                                  # and email it
```

Each source is skipped with a note when its key is missing, so it works from day one and fills in as you add keys.

| GitHub secret | What it unlocks | How to get it |
|---|---|---|
| `GSC_CREDENTIALS` | Rankings, clicks, index status | Service-account JSON key; add the account's email as a user on the Search Console property |
| `PAGESPEED_API_KEY` | Speed | Google Cloud > APIs & Services > Credentials > API key (enable PageSpeed Insights API) |
| `BING_API_KEY` | Backlinks | Bing Webmaster Tools > Settings > API access (import the site from Search Console first) |
| `GMAIL_USER`, `GMAIL_APP_PASSWORD`, `REPORT_TO` | Weekly email | Google Account > Security > App passwords (needs 2-step verification) |
| `CLAUDE_CODE_OAUTH_TOKEN` | AI citations in CI | `claude setup-token` |

## Layout

| File | Job |
|---|---|
| `doc.py` | Parses Markdown or HTML into sections and writes Markdown back out |
| `rules/seo.py` `aeo.py` `geo.py` `gbp.py` | The checks. Each returns `Issue`s, tagged **auto** (fixed by code), **llm** (fixed by one call) or **manual** (needs you) |
| `fix.py` | The loop: code fixes, then one LLM call per failing target, then re-score |
| `llm.py` | Calls `claude -p` or `codex exec`. The only place an LLM is called |
| `cache.py` | sqlite response cache and measurement history |
| `research.py` | Gets top URLs from the LLM's web search, crawls them (respecting robots.txt) and compares headings |
| `keywords.py` | Google Autocomplete expansion |
| `measure.py` | Asks engines your questions and checks whether your domain is cited |
| `schema.py` | Article, FAQPage and LocalBusiness JSON-LD from templates |
| `track.py` | Weekly collectors, the sqlite snapshots and the week-over-week alerts |
| `report.py` | HTML dashboard and the Gmail summary |

## Settings

| Env var | Default | Meaning |
|---|---|---|
| `SEO_MODEL` | `sonnet` | Claude Code model alias. `haiku` is cheaper on usage limits. Claude Code's own default may need extra usage credits |
| `SEO_CODEX_ARGS` | - | Extra `codex exec` flags if your Codex version differs |
| `SEO_CACHE` | `~/.cache/seo-essential/seo.db` | Where responses and measurement history are stored |

## Limits

- **Usage caps, not money, are the limit.** Each fix is one CLI call against your plan's usage window.
- **This is for your own use.** Running client work through a personal subscription isn't allowed. Use `seo-premium` for that.
- **The ChatGPT path is untested.** Codex CLI flags (`--output-last-message`, `-c tools.web_search=true`) weren't checked here because Codex isn't installed. If your version's flags differ, set `SEO_CODEX_ARGS`.
- **Some data sources are approximate.** "Top URLs" come from the LLM's web search, not live Google rankings, and the Autocomplete endpoint is unofficial. Real positions and search volumes are in `seo-premium`.
- **FAQ rich results are rare now.** Google shows them mainly for authoritative health and government sites. FAQPage markup still helps answer engines read the page.

## Test

```bash
python tests/test_core.py && python tests/test_track.py      # or: pytest
```
