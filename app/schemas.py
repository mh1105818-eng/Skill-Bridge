"""Structured data passed between the parsers, the AI layer and the app.

Every AI response is validated against one of these models, so a malformed
answer fails loudly instead of leaking into the resume.
"""
from typing import Literal

from pydantic import BaseModel, Field

Category = Literal["must", "nice", "domain"]
MatchStatus = Literal["matched", "weak", "missing"]


# ---------- Resume ----------

class Bullet(BaseModel):
    id: str
    text: str


class Job(BaseModel):
    id: str
    employer: str
    title: str
    start: str = ""
    end: str = ""
    location: str = ""
    bullets: list[Bullet] = Field(default_factory=list)


class Project(BaseModel):
    id: str
    name: str
    bullets: list[Bullet] = Field(default_factory=list)


class Education(BaseModel):
    institution: str
    degree: str = ""
    start: str = ""
    end: str = ""


class ParsedResume(BaseModel):
    summary: str = ""
    experience: list[Job] = Field(default_factory=list)
    projects: list[Project] = Field(default_factory=list)
    education: list[Education] = Field(default_factory=list)
    certifications: list[str] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)

    def all_bullets(self) -> dict[str, Bullet]:
        out: dict[str, Bullet] = {}
        for job in self.experience:
            for b in job.bullets:
                out[b.id] = b
        for proj in self.projects:
            for b in proj.bullets:
                out[b.id] = b
        return out

    def places(self) -> list[tuple[str, str]]:
        """(id, label) for every job and project, used by the 'Where did you use this?' dropdown."""
        items = [(j.id, f"{j.title} — {j.employer}") for j in self.experience]
        items += [(p.id, f"Project: {p.name}") for p in self.projects]
        return items


# ---------- Job description ----------

class ParsedJob(BaseModel):
    title: str = ""
    company: str = ""
    must_have: list[str] = Field(default_factory=list)
    nice_to_have: list[str] = Field(default_factory=list)
    domain_keywords: list[str] = Field(default_factory=list)
    min_years: int | None = None
    seniority: str = ""
    dealbreakers: list[str] = Field(default_factory=list)


# ---------- Analysis ----------

class SkillMatch(BaseModel):
    skill: str
    category: Category
    status: MatchStatus
    evidence: str = ""  # exact quote from the resume; verified by Python
    note: str = ""


class Rating(BaseModel):
    score: int = Field(ge=0, le=100)
    label: str
    note: str = ""


class Dealbreaker(BaseModel):
    requirement: str
    status: Literal["met", "unclear", "failed"]
    note: str = ""


class Analysis(BaseModel):
    matches: list[SkillMatch]
    experience: Rating
    seniority: Rating
    dealbreakers: list[Dealbreaker] = Field(default_factory=list)


class ImpactQuestion(BaseModel):
    bullet_id: str
    question: str


# ---------- Tailoring ----------

class BulletRewrite(BaseModel):
    bullet_id: str
    revised: str
    reason: str


class TailorResult(BaseModel):
    summary: str = ""
    rewrites: list[BulletRewrite] = Field(default_factory=list)


class RoadmapItem(BaseModel):
    skill: str
    why: str
    steps: list[str]
    project_idea: str
    est_weeks: int = Field(ge=1, le=52)
    interview_tip: str = ""  # how to talk about it honestly while still learning


class Roadmap(BaseModel):
    items: list[RoadmapItem] = Field(default_factory=list)


class InterviewQuestion(BaseModel):
    question: str
    kind: Literal["strength", "gap"]


class ApplicationKit(BaseModel):
    cover_letter: str
    recruiter_message: str
    interview_questions: list[InterviewQuestion] = Field(default_factory=list)
    interview_points: list[str] = Field(default_factory=list)  # kits saved before interview_questions
