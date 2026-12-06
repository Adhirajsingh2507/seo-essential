"""JSON-LD from templates: Article, FAQPage, LocalBusiness. No LLM."""
import json

from .doc import Doc, plain

CTX = "https://schema.org"


def _drop_empty(d: dict) -> dict:
    return {k: v for k, v in d.items() if v not in ("", None, [], {})}


def article(doc: Doc, url: str = "", author: str = "") -> dict:
    headline = doc.title or (doc.h1s[0].heading if doc.h1s else "")
    return _drop_empty({"@context": CTX, "@type": "Article", "headline": headline, "description": doc.description,
                        "url": url, "author": {"@type": "Person", "name": author} if author else None})


def faq(doc: Doc) -> dict | None:
    qs = [s for s in doc.sections if s.is_question and s.first_paragraph]
    if not qs:
        return None
    return {"@context": CTX, "@type": "FAQPage", "mainEntity": [
        {"@type": "Question", "name": s.heading,
         "acceptedAnswer": {"@type": "Answer", "text": plain(s.first_paragraph)}} for s in qs]}


def local_business(p: dict) -> dict:
    address = _drop_empty({"@type": "PostalAddress", "streetAddress": p.get("address"), "addressLocality": p.get("city"),
                           "addressRegion": p.get("region"), "postalCode": p.get("postal_code"),
                           "addressCountry": p.get("country")})
    return _drop_empty({"@context": CTX, "@type": p.get("type", "LocalBusiness"), "name": p.get("name"),
                        "telephone": p.get("phone"), "url": p.get("url"),
                        "address": address if len(address) > 1 else None,
                        "openingHours": p.get("hours"), "sameAs": p.get("profiles")})


def render(doc: Doc, url: str = "", author: str = "", profile: dict | None = None) -> str:
    blocks = [article(doc, url, author), faq(doc), local_business(profile) if profile else None]
    return "\n".join(f'<script type="application/ld+json">\n{json.dumps(b, indent=2, ensure_ascii=False)}\n</script>'
                     for b in blocks if b)
