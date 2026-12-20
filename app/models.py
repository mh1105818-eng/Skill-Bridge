"""Database tables. Structured blobs are stored as JSON columns."""
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import JSON, Column
from sqlmodel import Field, SQLModel


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


APPLICATION_STATUSES = ["draft", "applied", "interview", "offer", "rejected"]

# Analysis steps, in order; the progress page shows these.
STEPS = {
    "review": "Check your personal info",
    "queued": "Waiting to start",
    "parsing_resume": "Reading your resume",
    "parsing_job": "Reading the job description",
    "matching": "Matching skills with evidence",
    "scoring": "Calculating your fit score",
    "ready": "Analysis ready",
    "generating": "Tailoring your resume",
    "done": "Tailored resume ready",
    "error": "Something went wrong",
}


class MasterResume(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    filename: str
    raw_text: str  # original extracted text; stays local and is redacted per application
    updated_at: datetime = Field(default_factory=utcnow)


class Application(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    job_title: str = ""
    company: str = ""
    job_url: str = ""
    job_text: str
    resume_filename: str = ""
    resume_text: str = ""  # redacted: the only version the AI ever sees
    original_text: str = ""  # held only until the user confirms the personal-info review
    pii: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))  # local only
    resume_parsed: dict[str, Any] | None = Field(default=None, sa_column=Column(JSON))
    job_parsed: dict[str, Any] | None = Field(default=None, sa_column=Column(JSON))
    analysis: dict[str, Any] | None = Field(default=None, sa_column=Column(JSON))
    impact_questions: list[dict[str, Any]] | None = Field(default=None, sa_column=Column(JSON))
    tailored_summary: str = ""
    roadmap: dict[str, Any] | None = Field(default=None, sa_column=Column(JSON))
    kit: dict[str, Any] | None = Field(default=None, sa_column=Column(JSON))
    kit_edits_signature: str = ""  # accepted-edit fingerprint the kit was built from
    score: float | None = None
    status: str = "draft"
    step: str = "queued"
    error: str = ""
    compact: bool = False  # export spacing toggle
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class SkillDecision(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    application_id: int = Field(foreign_key="application.id", index=True)
    skill: str
    category: str
    choice: str  # claim | learn
    proof: str = ""
    used_at: str = ""  # job or project id from the parsed resume


class MetricAnswer(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    application_id: int = Field(foreign_key="application.id", index=True)
    bullet_id: str
    question: str
    answer: str = ""


class ResumeEdit(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    application_id: int = Field(foreign_key="application.id", index=True)
    bullet_id: str  # "summary" for the summary line
    original: str
    revised: str
    reason: str = ""
    state: str = "pending"  # pending | accepted | rejected | blocked (by the claim guard)
    user_edited: bool = False
    warnings: list[str] = Field(default_factory=list, sa_column=Column(JSON))
