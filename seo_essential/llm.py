"""The only place that talks to an LLM: Claude Code CLI (Claude subscription) or Codex CLI (ChatGPT subscription)."""
import json
import os
import shlex
import subprocess
import tempfile
from pathlib import Path

from .cache import cached

# Claude Code's default model may need extra usage credits; a named alias stays on the plan.
CLAUDE_MODEL = os.environ.get("SEO_MODEL", "sonnet")
# Keep each call lean: no user settings/hooks/plugins, no MCP servers, no skills, no saved session.
LEAN = ["--setting-sources", "", "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence"]
SYSTEM = "You are a precise assistant. Output only what is asked, with no commentary."
TIMEOUT = 600


@cached
def ask(prompt: str, *, system: str = SYSTEM, engine: str = "claude", web: bool = False, model: str | None = None) -> str:
    if engine == "claude":
        return _claude(prompt, system, web, model)
    if engine == "chatgpt":
        return _codex(prompt, system, web, model)
    raise ValueError(f"unknown engine {engine!r} (use claude or chatgpt)")


def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT, cwd=tempfile.gettempdir())
    except FileNotFoundError:
        hint = {"claude": "install Claude Code and run `claude` once to log in",
                "codex": "npm i -g @openai/codex && codex login"}[cmd[0]]
        raise RuntimeError(f"`{cmd[0]}` not found: {hint}") from None


def _claude(prompt, system, web, model):
    tools = "WebSearch,WebFetch" if web else ""
    cmd = ["claude", "-p", prompt, "--model", model or CLAUDE_MODEL, "--output-format", "json",
           "--system-prompt", system, "--tools", tools, *LEAN]
    if web:
        cmd += ["--allowedTools", tools]
    r = _run(cmd)
    try:
        data = json.loads(r.stdout)
    except ValueError:
        raise RuntimeError(f"claude failed: {(r.stderr or r.stdout)[-2000:]}") from None
    if data.get("is_error"):
        raise RuntimeError(f"claude: {data.get('result')}")
    return (data.get("result") or "").strip()


def _codex(prompt, system, web, model):
    # ponytail: codex flags drift between versions; add or override with SEO_CODEX_ARGS.
    with tempfile.TemporaryDirectory() as tmp:
        last = Path(tmp) / "last.txt"
        cmd = ["codex", "exec", "--skip-git-repo-check", "--sandbox", "read-only",
               "--output-last-message", str(last), *shlex.split(os.environ.get("SEO_CODEX_ARGS", ""))]
        if web:
            cmd += ["-c", "tools.web_search=true"]
        if model:
            cmd += ["-m", model]
        r = _run([*cmd, f"{system}\n\n{prompt}"])
        if r.returncode or not last.exists():
            raise RuntimeError(f"codex failed: {(r.stderr or r.stdout)[-2000:]}")
        return last.read_text().strip()
