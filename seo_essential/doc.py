"""Page model: Markdown or HTML in, sections the rules can check, Markdown out."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9'’-]*")
_LINK = re.compile(r"(?<!!)\[([^\]]*)\]\(([^)\s]+)[^)]*\)")
_IMG = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)[^)]*\)")
_HEADING = re.compile(r"(#{1,6})\s+(.+?)(?:\s+#+)?\s*$")


def words(text: str) -> list[str]:
    return _WORD.findall(text)


def plain(md: str) -> str:
    """Markdown -> plain text: links keep their text, images and markup go."""
    md = _IMG.sub("", md)
    md = _LINK.sub(r"\1", md)
    md = re.sub(r"^\s*([-*+]|\d+[.)]|>)\s+", "", md, flags=re.M)
    md = re.sub(r"[*_`|#]", " ", md)
    return re.sub(r"[ \t]+", " ", md).strip()


def _is_list(block: str) -> bool:
    return bool(re.match(r"\s*([-*+]|\d+[.)])\s", block))


def _is_table(block: str) -> bool:
    return block.lstrip().startswith("|")


def _is_struct(block: str) -> bool:
    return _is_list(block) or _is_table(block) or block.lstrip().startswith(("![", "```", "<"))


@dataclass
class Section:
    id: int
    heading: str = ""  # "" for the intro before the first heading
    level: int = 0  # 0 = intro, 1 = H1, 2 = H2 ...
    body: str = ""  # Markdown under the heading

    @property
    def blocks(self) -> list[str]:
        return [b.strip() for b in re.split(r"\n\s*\n", self.body) if b.strip()]

    @property
    def paragraphs(self) -> list[str]:
        return [b for b in self.blocks if not _is_struct(b)]

    @property
    def first_paragraph(self) -> str:
        p = self.paragraphs
        return p[0] if p else ""

    @property
    def has_list(self) -> bool:
        return any(_is_list(b) for b in self.blocks)

    @property
    def has_table(self) -> bool:
        return any(_is_table(b) for b in self.blocks)

    @property
    def is_question(self) -> bool:
        return self.heading.rstrip().endswith("?")

    def to_markdown(self) -> str:
        head = f"{'#' * self.level} {self.heading}\n" if self.level else ""
        body = self.body.strip()
        return head + ("\n" if head and body else "") + (body + "\n" if body else "")


@dataclass
class Doc:
    title: str = ""  # <title> tag, from front matter in Markdown
    description: str = ""  # meta description
    sections: list[Section] = field(default_factory=list)
    schema_types: list[str] = field(default_factory=list)  # JSON-LD @types found on the page

    def __getitem__(self, sid: int) -> Section:
        return next(s for s in self.sections if s.id == sid)

    def renumber(self) -> None:
        for i, s in enumerate(self.sections):
            s.id = i

    @property
    def h1s(self) -> list[Section]:
        return [s for s in self.sections if s.level == 1]

    @property
    def text(self) -> str:
        return "\n\n".join(f"{s.heading}\n{s.body}" for s in self.sections)

    @property
    def body_text(self) -> str:
        return plain("\n\n".join(s.body for s in self.sections))

    @property
    def word_count(self) -> int:
        return len(words(plain(self.text)))

    @property
    def links(self) -> list[str]:
        return [url for _, url in _LINK.findall(self.text)]

    @property
    def images(self) -> list[tuple[str, str]]:
        return _IMG.findall(self.text)

    # --- Markdown ---------------------------------------------------------
    @classmethod
    def from_markdown(cls, md: str) -> Doc:
        doc = cls()
        md = md.replace("\r\n", "\n")
        fm = re.match(r"---\n(.*?)\n---\n", md, re.S)
        if fm:
            for line in fm.group(1).splitlines():
                key, _, val = line.partition(":")
                key, val = key.strip().lower(), val.strip().strip("\"'")
                if key == "title":
                    doc.title = val
                elif key in ("description", "meta_description"):
                    doc.description = val
            md = md[fm.end():]
        sections, fence = [Section(0)], False
        for line in md.split("\n"):
            if line.lstrip().startswith("```"):
                fence = not fence
            m = None if fence else _HEADING.match(line)
            if m:
                sections.append(Section(0, m.group(2), len(m.group(1))))
            else:
                sections[-1].body += line + "\n"
        if not sections[0].body.strip() and len(sections) > 1:
            sections.pop(0)
        doc.sections = sections
        doc.renumber()
        return doc

    def to_markdown(self) -> str:
        head = ""
        if self.title or self.description:
            head = "---\n"
            head += f"title: {self.title}\n" if self.title else ""
            head += f"description: {self.description}\n" if self.description else ""
            head += "---\n\n"
        return head + "\n".join(s.to_markdown() for s in self.sections)

    # --- HTML -------------------------------------------------------------
    @classmethod
    def from_html(cls, html: str) -> Doc:
        p = _HTMLToMarkdown()
        p.feed(html)
        p.close()
        doc = cls.from_markdown(p.markdown())
        doc.title = " ".join(p.title.split())
        doc.description = p.description
        doc.schema_types = list(dict.fromkeys(p.schema_types))
        return doc


def _ld_types(data) -> list[str]:
    if isinstance(data, list):
        return [t for d in data for t in _ld_types(d)]
    if not isinstance(data, dict):
        return []
    if "@graph" in data:
        return _ld_types(data["@graph"])
    t = data.get("@type", [])
    return t if isinstance(t, list) else [t]


class _HTMLToMarkdown(HTMLParser):
    """Rough HTML -> Markdown: headings, paragraphs, lists, tables, links, images, JSON-LD.

    ponytail: heuristic main-content extraction (drops nav/footer/aside only);
    swap in trafilatura if boilerplate text skews competitor word counts.
    """

    SKIP = {"script", "style", "noscript", "svg", "nav", "footer", "aside", "form", "iframe", "template"}
    BLOCK = {"p", "div", "section", "article", "main", "header", "ul", "ol", "table", "blockquote",
             "hr", "figure", "figcaption", "dd", "dt", "pre", "h1", "h2", "h3", "h4", "h5", "h6"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = self.description = ""
        self.schema_types: list[str] = []
        self.lines: list[str] = []
        self.buf: str | None = None
        self.prefix = ""
        self.skip = 0
        self.in_title = False
        self.ld: str | None = None
        self.hrefs: list[str | None] = []

    def _flush(self):
        if self.buf is not None:
            text = " ".join(self.buf.split())
            if self.prefix == "|":
                text = "| " + text.rstrip(" |") + " |"
            elif text:
                text = self.prefix + text
            if text.strip(" |"):
                self.lines.append(text)
        self.buf, self.prefix = None, ""

    def _open(self, prefix=""):
        self._flush()
        self.buf, self.prefix = "", prefix

    def _text(self, s):
        if self.buf is None:
            self._open()
        self.buf += s

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "script" and (a.get("type") or "").lower() == "application/ld+json":
            self.ld = ""
            return
        if tag in self.SKIP:
            self.skip += 1
            return
        if self.skip:
            return
        if tag == "title":
            self.in_title = True
        elif tag == "meta" and (a.get("name") or "").lower() == "description":
            self.description = " ".join((a.get("content") or "").split())
        elif re.fullmatch(r"h[1-6]", tag):
            self._open("#" * int(tag[1]) + " ")
        elif tag == "li":
            self._open("- ")
        elif tag == "tr":
            self._open("|")
        elif tag == "br":
            self._text(" ")
        elif tag in self.BLOCK:
            self._flush()
        elif tag == "a":
            href = a.get("href") or ""
            ok = href.startswith(("http", "/"))
            self.hrefs.append(href if ok else None)
            if ok:
                self._text("[")
        elif tag == "img" and a.get("src"):
            self._text(f" ![{(a.get('alt') or '').strip()}]({a['src']}) ")

    def handle_endtag(self, tag):
        if tag == "script" and self.ld is not None:
            try:
                self.schema_types += [t for t in _ld_types(json.loads(self.ld)) if isinstance(t, str)]
            except ValueError:
                pass
            self.ld = None
            return
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
            return
        if self.skip:
            return
        if tag == "title":
            self.in_title = False
        elif tag in ("td", "th"):
            self._text(" | ")
        elif tag == "a" and self.hrefs:
            href = self.hrefs.pop()
            if href:
                self._text(f"]({href})")
        elif tag in self.BLOCK or tag in ("li", "tr"):
            self._flush()

    def handle_data(self, data):
        if self.ld is not None:
            self.ld += data
        elif self.skip:
            return
        elif self.in_title:
            self.title += data
        elif data.strip() or self.buf:
            self._text(data)

    def markdown(self) -> str:
        self._flush()
        out, prev = [], ""
        for line in self.lines:
            kind = line[:2] if line[:2] in ("- ", "| ") else ""
            out.append(("\n" if kind and kind == prev else "\n\n") + line)
            prev = kind
        return "".join(out).strip() + "\n"
