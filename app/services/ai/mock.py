"""Offline provider: answers every AI task with deterministic heuristics.

It lets the whole app run, and the tests pass, without an API key. Its output
is plainer than a real model's but follows the same schemas and rules.
"""
import re
from datetime import date

from pydantic import BaseModel

from app.schemas import (
    Analysis, ApplicationKit, Bullet, BulletRewrite, Dealbreaker, Education, ImpactQuestion,
    InterviewQuestion, Job, ParsedJob, ParsedResume, Project, Rating, Roadmap, RoadmapItem, SkillMatch, TailorResult,
)
from app.services.ai.base import AIProvider
from app.services.text_utils import clean_skill, mentions, normalize, numbers_in


class ImpactQuestions(BaseModel):
    questions: list[ImpactQuestion]


SECTION_ALIASES = {
    "summary": ["summary", "profile", "professional summary", "about", "objective"],
    "experience": ["experience", "work experience", "professional experience", "employment", "work history"],
    "projects": ["projects", "personal projects", "selected projects"],
    "education": ["education"],
    "certifications": ["certifications", "certificates", "licenses & certifications", "licenses"],
    "skills": ["skills", "technical skills", "core skills", "technologies"],
}
_HEADER_LOOKUP = {alias: key for key, aliases in SECTION_ALIASES.items() for alias in aliases}
_BULLET = re.compile(r"^\s*[•\-*·]\s*")
_DATE_RANGE = re.compile(
    r"((?:[A-Za-z]{3,9}\.?\s+)?\d{4})\s*[-–—to]+\s*((?:[A-Za-z]{3,9}\.?\s+)?\d{4}|present|current|now)", re.I
)
_YEARS = re.compile(r"(\d+)\+?\s*(?:years|yrs)", re.I)
_DEALBREAKER_HINTS = re.compile(
    r"authori[sz]ed to work|work authori[sz]ation|citizen|clearance|visa|sponsorship|must be located|"
    r"on-?site|relocat|degree (?:is )?required|must have a degree",
    re.I,
)
_SENIOR_WORDS = ["intern", "junior", "associate", "mid", "senior", "lead", "staff", "principal", "head", "director"]


def _header_key(line: str) -> str | None:
    return _HEADER_LOOKUP.get(line.strip().rstrip(":").lower())


def _split_sections(text: str) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {"_top": []}
    current = "_top"
    for line in text.split("\n"):
        key = _header_key(line)
        if key:
            current = key
            sections.setdefault(current, [])
        elif line.strip():
            sections.setdefault(current, []).append(line.strip())
    return sections


def _split_header(line: str) -> list[str]:
    parts = [p.strip() for p in re.split(r"\s*[|•]\s*|\s+[–—]\s+|\s{2,}", line) if p.strip()]
    return parts


def _parse_jobs(lines: list[str]) -> list[Job]:
    jobs: list[Job] = []
    for line in lines:
        if _BULLET.match(line) and jobs:
            jobs[-1].bullets.append(Bullet(id="", text=_BULLET.sub("", line)))
            continue
        if _BULLET.match(line):
            continue
        dates = _DATE_RANGE.search(line)
        head = _DATE_RANGE.sub("", line) if dates else line
        parts = [p for p in _split_header(head) if p not in ("-", "|")]
        if " at " in head and len(parts) == 1:
            parts = [p.strip() for p in head.split(" at ", 1)]
        title = parts[0] if parts else head
        employer = parts[1] if len(parts) > 1 else ""
        if jobs and not dates and not employer and jobs[-1].bullets:
            # a wrapped bullet line: glue it onto the previous bullet
            jobs[-1].bullets[-1].text += " " + line
            continue
        jobs.append(Job(
            id="", title=title, employer=employer,
            start=dates.group(1) if dates else "", end=dates.group(2) if dates else "",
            location=parts[2] if len(parts) > 2 else "",
        ))
    return jobs


def _parse_projects(lines: list[str]) -> list[Project]:
    projects: list[Project] = []
    for line in lines:
        if _BULLET.match(line):
            if not projects:
                projects.append(Project(id="", name="Project"))
            projects[-1].bullets.append(Bullet(id="", text=_BULLET.sub("", line)))
        else:
            projects.append(Project(id="", name=_split_header(line)[0]))
    return projects


def _parse_education(lines: list[str]) -> list[Education]:
    out = []
    for line in lines:
        dates = _DATE_RANGE.search(line)
        parts = _split_header(_DATE_RANGE.sub("", line))
        if not parts:
            continue
        degree_first = bool(re.match(r"(b\.?s|b\.?a|m\.?s|m\.?a|ph\.?d|bachelor|master|associate|mba)", parts[0], re.I))
        degree, inst = (parts[0], parts[1] if len(parts) > 1 else "") if degree_first else (parts[1] if len(parts) > 1 else "", parts[0])
        out.append(Education(institution=inst, degree=degree,
                             start=dates.group(1) if dates else "", end=dates.group(2) if dates else ""))
    return out


def parse_resume(text: str) -> ParsedResume:
    s = _split_sections(text)
    skills = []
    for line in s.get("skills", []):
        skills += [x.strip() for x in re.split(r"[,;|•]", line.split(":", 1)[-1]) if x.strip()]
    return ParsedResume(
        summary=" ".join(s.get("summary", [])),
        experience=_parse_jobs(s.get("experience", [])),
        projects=_parse_projects(s.get("projects", [])),
        education=_parse_education(s.get("education", [])),
        certifications=[_BULLET.sub("", c) for c in s.get("certifications", [])],
        skills=skills,
    )


def parse_job(text: str) -> ParsedJob:
    lines = [ln.strip() for ln in text.split("\n") if ln.strip()]
    must, nice, domain, dealbreakers = [], [], [], []
    bucket = None
    for line in lines:
        low = line.lower().rstrip(":")
        if re.match(r"^(requirements|required|must[- ]haves?|qualifications|what you('ll)? need|you have)\b", low):
            bucket = must
            continue
        if re.match(r"^(nice[- ]to[- ]haves?|preferred|bonus|pluses|plus)\b", low):
            bucket = nice
            continue
        if low.startswith("domain"):
            domain += [clean_skill(x) for x in line.split(":", 1)[-1].split(",") if clean_skill(x)]
            bucket = None
            continue
        if _DEALBREAKER_HINTS.search(line):
            dealbreakers.append(_BULLET.sub("", line).rstrip("."))
            continue
        if bucket is not None and _BULLET.match(line):
            item = clean_skill(line)
            if item and not _YEARS.search(item):
                bucket.append(item)
        elif not _BULLET.match(line):
            bucket = None  # a plain paragraph ends the list
    years = _YEARS.search(text)
    first = lines[0] if lines else ""
    title, company = first, ""
    m = re.match(r"(.+?)\s+(?:[-–—|@]|at)\s+(.+)", first)
    if m:
        title, company = m.group(1), m.group(2)
    seniority = next((w for w in _SENIOR_WORDS if re.search(rf"\b{w}\b", first, re.I)), "")
    return ParsedJob(title=title, company=company, must_have=must, nice_to_have=nice,
                     domain_keywords=domain, min_years=int(years.group(1)) if years else None,
                     seniority=seniority, dealbreakers=dealbreakers)


def _year(value: str) -> int | None:
    if re.search(r"present|current|now", value, re.I):
        return date.today().year
    m = re.search(r"\d{4}", value)
    return int(m.group(0)) if m else None


def analyze(payload: dict) -> Analysis:
    resume = ParsedResume.model_validate(payload["resume"])
    job = ParsedJob.model_validate(payload["job"])
    bullets = list(resume.all_bullets().values())
    skills_line = ", ".join(resume.skills)
    matches = []
    for cat, items in (("must", job.must_have), ("nice", job.nice_to_have), ("domain", job.domain_keywords)):
        for skill in items:
            hit = next((b.text for b in bullets if mentions(b.text, skill)), None)
            if hit:
                matches.append(SkillMatch(skill=skill, category=cat, status="matched", evidence=hit))
            elif any(mentions(s, skill) for s in [skills_line, resume.summary, *resume.certifications]):
                src = next(s for s in [*resume.skills, *resume.certifications, resume.summary] if mentions(s, skill))
                matches.append(SkillMatch(skill=skill, category=cat, status="weak", evidence=src,
                                          note="Listed, but no bullet shows you using it."))
            else:
                matches.append(SkillMatch(skill=skill, category=cat, status="missing"))

    years = 0
    for j in resume.experience:
        start, end = _year(j.start), _year(j.end)
        if start and end and end >= start:
            years += end - start
    need = job.min_years or 0
    exp_score = 100 if not need else min(100, round(100 * years / need))
    experience = Rating(score=exp_score, label=f"About {years} years",
                        note=f"The job asks for {need}+ years." if need else "No minimum stated.")

    titles = " ".join(j.title for j in resume.experience).lower()
    want = job.seniority.lower()
    have = max((i for i, w in enumerate(_SENIOR_WORDS) if re.search(rf"\b{w}\b", titles)), default=3)
    want_i = _SENIOR_WORDS.index(want) if want in _SENIOR_WORDS else have
    sen_score = 100 if have >= want_i else max(30, 100 - 25 * (want_i - have))
    seniority = Rating(score=sen_score, label=(job.seniority or "Not stated").title(),
                       note="Your titles match the level." if sen_score == 100 else "Your titles are below the level asked for.")

    dealbreakers = [Dealbreaker(requirement=d, status="unclear", note="Your resume doesn't say. Check this yourself.")
                    for d in job.dealbreakers]
    return Analysis(matches=matches, experience=experience, seniority=seniority, dealbreakers=dealbreakers)


def impact_questions(payload: dict) -> ImpactQuestions:
    resume = ParsedResume.model_validate(payload["resume"])
    qs = []
    for b in resume.all_bullets().values():
        if not numbers_in(b.text):
            qs.append(ImpactQuestion(
                bullet_id=b.id,
                question="What measurable result came from this? (time saved, % change, users, money)",
            ))
        if len(qs) == 5:
            break
    return ImpactQuestions(questions=qs)


def tailor(payload: dict) -> TailorResult:
    resume = ParsedResume.model_validate(payload["resume"])
    job = ParsedJob.model_validate(payload["job"])
    answers = {a["bullet_id"]: a["answer"].strip() for a in payload.get("metric_answers", []) if a.get("answer", "").strip()}
    proofs = payload.get("verified_skills", [])
    rewrites: list[BulletRewrite] = []

    for place in [*resume.experience, *resume.projects]:
        to_add = [p["skill"] for p in proofs if p.get("used_at") == place.id
                  and not any(mentions(b.text, p["skill"]) for b in place.bullets)]
        for i, b in enumerate(place.bullets):
            text, reasons = b.text.rstrip("."), []
            if b.id in answers:
                text += f", {answers[b.id][0].lower()}{answers[b.id][1:].rstrip('.')}"
                reasons.append("adds the result you reported")
            if i == 0 and to_add:
                text += f" using {', '.join(to_add)}"
                reasons.append(f"shows {', '.join(to_add)} where you said you used it")
            if reasons:
                rewrites.append(BulletRewrite(bullet_id=b.id, revised=text, reason="This " + " and ".join(reasons) + "."))

    verified = [m["skill"] for m in payload.get("matched", [])] + [p["skill"] for p in proofs]
    focus = ", ".join(dict.fromkeys(verified[:4]))
    summary = resume.summary.strip()
    if focus and summary:
        summary = f"{summary.rstrip('.')}. Skilled in {focus}."
    return TailorResult(summary=summary if summary != resume.summary.strip() else "", rewrites=rewrites)


def roadmap(payload: dict) -> Roadmap:
    job = ParsedJob.model_validate(payload["job"])
    items = []
    for skill in payload.get("learn_skills", []):
        items.append(RoadmapItem(
            skill=skill,
            why=f"{job.title or 'This role'} lists {skill} as a requirement.",
            steps=[
                f"Work through the official {skill} getting-started guide.",
                f"Rebuild one small feature from your past work using {skill}.",
                f"Read how {skill} is used in production and note common pitfalls.",
                "Write a short README explaining what you built and what you learned.",
            ],
            project_idea=f"Add {skill} to an existing project of yours and publish it on GitHub.",
            est_weeks=3,
            interview_tip=f"“I haven't used {skill} at work yet. I'm learning it now, and here's the project I built with it.”",
        ))
    return Roadmap(items=items)


def kit(payload: dict) -> ApplicationKit:
    job = ParsedJob.model_validate(payload["job"])
    resume = ParsedResume.model_validate(payload["resume"])
    role = job.title or "this role"
    company = job.company or "your team"
    highlights = [b.text for j in resume.experience for b in j.bullets][:3]
    recent = resume.experience[0] if resume.experience else None
    intro = f"In my current role as {recent.title} at {recent.employer}, " if recent and recent.employer else ""
    cover = (
        f"Dear Hiring Manager,\n\nI'm applying for the {role} position at {company}. "
        f"{intro}I've focused on work that lines up closely with what you're looking for.\n\n"
        + "\n".join(f"- {h}" for h in highlights)
        + f"\n\nI'd welcome the chance to talk about how this experience could help {company}.\n\nSincerely,\n[NAME]"
    )
    message = f"Hi, I just applied for the {role} role at {company}. " + (
        f"I {highlights[0][0].lower()}{highlights[0][1:].rstrip('.')}. " if highlights else ""
    ) + "Happy to share more if helpful."
    questions = [InterviewQuestion(question=f"Tell us more about this: {h.rstrip('.')}.", kind="strength")
                 for h in highlights[:3]]
    questions += [InterviewQuestion(question=f"What's your experience with {s}?", kind="gap")
                  for s in payload.get("learn_skills", [])[:3]]
    return ApplicationKit(cover_letter=cover, recruiter_message=message[:600], interview_questions=questions)


class MockProvider(AIProvider):
    name = "Mock"

    _TASKS = {
        "parse_resume": lambda p: parse_resume(p["resume_text"]),
        "parse_job": lambda p: parse_job(p["job_text"]),
        "analyze": analyze,
        "impact_questions": impact_questions,
        "tailor": tailor,
        "roadmap": roadmap,
        "kit": kit,
    }

    def run(self, task, payload, schema):
        result = self._TASKS[task](payload)
        return schema.model_validate(result.model_dump())

    def complete(self, system: str, user: str) -> str:  # not used; run() is overridden
        raise NotImplementedError
