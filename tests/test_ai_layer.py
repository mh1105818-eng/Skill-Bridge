import pytest
from sqlmodel import Session

from app.config import Settings
from app.database import engine, init_db
from app.models import Application
from app.schemas import Analysis, ParsedJob, Rating, SkillMatch
from app.services import pipeline, redaction
from app.services.ai.base import AIError, AIProvider
from app.services.ai.providers import get_provider
from tests.conftest import SAMPLE_JOB, SAMPLE_RESUME


@pytest.fixture(autouse=True)
def _db():
    init_db()


def make_app() -> int:
    pii = redaction.detect(SAMPLE_RESUME)
    with Session(engine) as s:
        app = Application(job_text=SAMPLE_JOB, resume_text=redaction.redact(SAMPLE_RESUME, pii), pii=pii, step="queued")
        s.add(app)
        s.commit()
        return app.id


def test_pipeline_runs_offline_with_mock():
    app_id = make_app()
    pipeline.run_analysis(app_id)
    with Session(engine) as s:
        app = s.get(Application, app_id)
        assert app.step == "ready", app.error
        assert app.job_title == "Senior Backend Engineer"
        assert app.company == "Northwind Health"
        assert [j["employer"] for j in app.resume_parsed["experience"]] == ["Acme Analytics", "Brightline Labs"]
        status = {m["skill"]: m["status"] for m in app.analysis["matches"]}
        assert status["Python"] == "matched"
        assert status["PostgreSQL"] == "matched"
        assert status["Docker"] == "missing"
        assert status["AWS"] == "weak"  # only in certifications/skills, no bullet
        assert 0 < app.score < 100
        # every matched skill carries a quote that is really in the resume
        for m in app.analysis["matches"]:
            if m["status"] == "matched":
                assert m["evidence"] and m["evidence"].lower() in app.resume_text.lower()
        assert app.impact_questions
        # personal info never went into anything the AI saw
        assert "Jordan" not in app.resume_text and "jordan" not in str(app.resume_parsed).lower()


def test_ids_come_from_code():
    app_id = make_app()
    pipeline.run_analysis(app_id)
    with Session(engine) as s:
        app = s.get(Application, app_id)
        ids = [b["id"] for j in app.resume_parsed["experience"] for b in j["bullets"]]
        assert ids == ["j1b1", "j1b2", "j1b3", "j2b1", "j2b2", "j2b3"]


class FlakyProvider(AIProvider):
    name = "Flaky"

    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []

    def complete(self, system, user):
        self.calls.append(user)
        return self.answers.pop(0)


def test_one_retry_on_bad_json():
    p = FlakyProvider(["not json at all", '```json\n{"title": "Dev", "must_have": ["Go"]}\n```'])
    job = p.run("parse_job", {"job_text": "x"}, ParsedJob)
    assert job.must_have == ["Go"]
    assert len(p.calls) == 2
    assert "previous answer was invalid" in p.calls[1]


def test_gives_up_after_one_retry():
    p = FlakyProvider(["nope", '{"must_have": "not a list"}', "never reached"])
    with pytest.raises(AIError, match="invalid answer twice"):
        p.run("parse_job", {"job_text": "x"}, ParsedJob)
    assert len(p.calls) == 2


@pytest.mark.parametrize("name", ["anthropic", "openai", "gemini"])
def test_missing_key_is_a_clear_error(name):
    with pytest.raises(AIError, match="API key is not set"):
        get_provider(Settings(ai_provider=name, anthropic_api_key="", openai_api_key="", gemini_api_key=""))


def test_unknown_provider():
    with pytest.raises(AIError, match="Unknown AI_PROVIDER"):
        get_provider(Settings(ai_provider="skynet"))


def test_evidence_check_downgrades_invented_quotes():
    analysis = Analysis(
        matches=[
            SkillMatch(skill="Kubernetes", category="must", status="matched", evidence="Ran Kubernetes clusters"),
            SkillMatch(skill="Celery", category="must", status="matched", evidence="Led a Celery guild"),
            SkillMatch(skill="Python", category="must", status="matched", evidence="Built REST APIs in Python"),
        ],
        experience=Rating(score=50, label="x"), seniority=Rating(score=50, label="x"),
    )
    out = {m.skill: m.status for m in pipeline.verify_evidence(analysis, SAMPLE_RESUME).matches}
    assert out == {"Kubernetes": "missing", "Celery": "weak", "Python": "matched"}


def test_parser_inventions_are_dropped():
    from app.schemas import Bullet, Job, ParsedResume
    resume = ParsedResume(experience=[
        Job(id="", employer="Acme Analytics", title="Engineer", bullets=[
            Bullet(id="", text="Built REST APIs in Python and FastAPI serving 2 million requests per day"),
            Bullet(id="", text="Led a 40-person Kubernetes migration"),
        ]),
        Job(id="", employer="Google", title="Staff Engineer"),
    ])
    dropped = pipeline.verify_parsed(resume, SAMPLE_RESUME)
    assert [j.employer for j in resume.experience] == ["Acme Analytics"]
    assert len(resume.experience[0].bullets) == 1
    assert len(dropped) == 2
