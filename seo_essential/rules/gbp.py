"""Local / Google Business Profile: NAP (name, address, phone) must match the profile exactly."""
import re

from . import Issue, has_kw

PHONE = re.compile(r"\+?\d[\d\s().-]{6,}\d")


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s)


def check(doc, ctx):
    p = ctx.profile
    if not p:
        return []
    out, text = [], f"{doc.title}\n{doc.text}"

    name = p.get("name", "")
    if name and name not in text:
        out.append(Issue("gbp", "name_missing", f"Write the business name exactly as on Google: '{name}'.", None, 15))

    phone = p.get("phone", "")
    if phone:
        tail = _digits(phone)[-10:]
        found = [m.strip() for m in PHONE.findall(text) if _digits(m).endswith(tail)]
        if not found:
            out.append(Issue("gbp", "phone_missing", f"Show the phone number exactly as on Google: '{phone}'.", None, 10))
        elif any(f != phone for f in found):
            variants = sorted(set(found) - {phone})

            def _fix(doc, ctx, variants=variants):
                for s in doc.sections:
                    for v in variants:
                        s.body = s.body.replace(v, phone)

            out.append(Issue("gbp", "phone_format", f"Phone written as {variants}; use '{phone}' everywhere.", None, 5, autofix=_fix))

    address = p.get("address", "")
    if address and address not in text:
        out.append(Issue("gbp", "address_mismatch", f"Include the address exactly as on Google: '{address}'.", None, 10))

    city = p.get("city", "")
    if city and not (has_kw(doc.title, city) or any(has_kw(h.heading, city) for h in doc.h1s)):
        out.append(Issue("gbp", "city_not_in_title", f"Mention '{city}' in the title for local relevance.", "title", 10))
    return out
