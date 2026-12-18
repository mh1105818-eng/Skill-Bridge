"""Find personal info so it never reaches the AI, then put it back locally.

Regex finds emails, phones and links well, but names and addresses only roughly,
so detection is a suggestion: the user checks and corrects it before analysis.
"""
import re

PLACEHOLDERS = {
    "name": "[NAME]",
    "email": "[EMAIL]",
    "phone": "[PHONE]",
    "address": "[ADDRESS]",
}

EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# North American shapes, or an international number that starts with +. Separators never span lines.
PHONE_RE = re.compile(r"(?<![\w(])(?:\+1[ .-]?)?(?:\(\d{3}\)|\d{3})[ .-]?\d{3}[ .-]\d{4}(?![\w])|\+\d{1,3}[ .-]?\d[\d .-]{6,14}\d")
LINK_RE = re.compile(r"(?:https?://)?(?:www\.)?(?:linkedin\.com|github\.com|gitlab\.com|behance\.net)/[\w\-/.%]+", re.I)
ADDRESS_RE = re.compile(
    r"\d{1,5} +[\w .'-]{2,40}\b(?i:street|st|avenue|ave|road|rd|lane|ln|drive|dr|blvd|boulevard|way|court|ct|place|pl)\b[\w ,.#-]{0,60}"
    r"|[A-Z][a-zA-Z .'-]+,\s*[A-Z]{2}\s+\d{5}(?:-\d{4})?",
)
_NAME_LINE = re.compile(r"^[A-Z][a-zA-Z'’.-]+(?:\s+[A-Z][a-zA-Z'’.-]+){1,3}$")
_NOT_NAMES = {"resume", "curriculum vitae", "cv", "summary", "experience", "education", "skills", "profile"}


def detect(text: str) -> dict:
    """Best-effort guess at personal info. Returns {name, email, phone, address, links[]}."""
    name = ""
    for line in text.split("\n")[:6]:
        candidate = line.strip()
        if _NAME_LINE.match(candidate) and candidate.lower() not in _NOT_NAMES:
            name = candidate
            break
    email = EMAIL_RE.search(text)
    phone = PHONE_RE.search(text)
    address = ADDRESS_RE.search("\n".join(text.split("\n")[:10]))  # contact block only
    links = list(dict.fromkeys(m.group(0).rstrip(".,") for m in LINK_RE.finditer(text)))
    return {
        "name": name,
        "email": email.group(0) if email else "",
        "phone": phone.group(0).strip() if phone else "",
        "address": address.group(0).strip(" ,") if address else "",
        "links": links,
    }


def _pairs(pii: dict) -> list[tuple[str, str]]:
    """(real value, placeholder) pairs, longest value first so overlaps replace cleanly."""
    pairs = [(pii.get(k, "").strip(), ph) for k, ph in PLACEHOLDERS.items()]
    pairs += [(link.strip(), f"[LINK{i + 1}]") for i, link in enumerate(pii.get("links", []))]
    pairs = [(v, ph) for v, ph in pairs if v]
    return sorted(pairs, key=lambda p: len(p[0]), reverse=True)


def redact(text: str, pii: dict) -> str:
    out = text
    for value, ph in _pairs(pii):
        out = re.sub(re.escape(value), ph, out, flags=re.I)
    # The surname often appears alone too ("Rivera-Smith led the team"). It is
    # replaced as a whole word; restore() turns it back into the full name.
    parts = pii.get("name", "").split()
    if len(parts) >= 2 and len(parts[-1]) >= 4:
        out = re.sub(rf"(?<![\w-]){re.escape(parts[-1])}(?![\w-])", "[NAME]", out)
    # Catch anything the user didn't list (a second email or phone number).
    out = EMAIL_RE.sub("[EMAIL]", out)
    out = PHONE_RE.sub("[PHONE]", out)
    return out


def restore(text: str, pii: dict) -> str:
    """Put personal info back for local previews and exports. Never call this on AI input."""
    out = text
    for value, ph in _pairs(pii):
        out = out.replace(ph, value)
    return out
