"""Small text helpers shared by the claim guard, the evidence check and the mock AI."""
import re

_FILLER = re.compile(
    r"\b(strong|solid|proven|excellent|hands[- ]on|deep|good|working|experience|experienced|with|in|of|"
    r"knowledge|proficiency|proficient|familiarity|familiar|understanding|skills?|ability to use|"
    r"background|expertise)\b",
    re.I,
)
_GENERIC_TAIL = re.compile(r"\s+(design|development|programming|frameworks?|tools?|concepts)$", re.I)
NUMBER_RE = re.compile(r"\$?\d[\d,]*(?:\.\d+)?\s*(?:%|percent|k\b|m\b|million|billion|x\b)?", re.I)


def normalize(text: str) -> str:
    text = text.lower().replace("’", "'")
    text = re.sub(r"[•\-–—*·]+\s", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def clean_skill(raw: str) -> str:
    """'Strong Python experience' -> 'Python'."""
    s = re.sub(r"^[\s•\-*·]+", "", raw).strip().rstrip(".;:")
    s = _FILLER.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip(" ,")


def skill_alternatives(skill: str) -> list[str]:
    """'FastAPI or Django' -> ['fastapi', 'django']; 'REST API design' -> ['rest api design', 'rest api']."""
    alts = []
    for part in re.split(r"\s+or\s+|/|,", skill, flags=re.I):
        p = normalize(part)
        if p:
            alts.append(p)
            short = _GENERIC_TAIL.sub("", p)
            if short != p:
                alts.append(short)
    return alts


def mentions(text: str, skill: str) -> bool:
    """Whole-word, case-insensitive check that any alternative of `skill` appears in `text`."""
    norm = normalize(text)
    for alt in skill_alternatives(skill):
        if re.search(rf"(?<![\w+#]){re.escape(alt)}(?:s|es)?(?![\w+#])", norm):  # 'REST API' matches 'REST APIs'
            return True
    return False


def numbers_in(text: str) -> set[str]:
    """Numbers as written, normalized ('2 million', '35%', '$1,200' -> '2million', '35%', '1200')."""
    out = set()
    for m in NUMBER_RE.finditer(text):
        token = re.sub(r"[\s,$]", "", m.group(0).lower()).replace("percent", "%")
        if token:
            out.add(token)
    return out


def quote_found(quote: str, source: str) -> bool:
    q = normalize(quote).strip(" .\"'")
    return len(q) >= 3 and q in normalize(source)
