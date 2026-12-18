"""The claim guard must block invented skills and metrics, whatever the AI says."""
import pytest
from sqlmodel import Session, select

from app.database import engine, init_db
from app.models import Application, MetricAnswer, ResumeEdit, SkillDecision
from app.schemas import BulletRewrite, TailorResult
from app.services import claim_guard, pipeline
from app.services.ai import mock
from tests.test_ai_layer import make_app

JOB_SKILLS = ["Python", "FastAPI or Django", "PostgreSQL", "Docker", "Kubernetes", "AWS", "Terraform"]
ORIGINAL = "Built REST APIs in Python and FastAPI serving 2 million requests per day"


def test_plain_rewording_passes():
    r = claim_guard.check(ORIGINAL, "Designed and built Python and FastAPI REST APIs handling 2 million daily requests", [], JOB_SKILLS)
    assert r.ok, r.problems


@pytest.mark.parametrize("revised, needle", [
    (ORIGINAL + ", cutting latency by 40%", "40%"),
    ("Built REST APIs serving 5 million requests per day", "5million"),
    ("Built REST APIs for 2 million requests per day, saving $300k", "300k"),
    (ORIGINAL + " on Kubernetes", "Kubernetes"),
    (ORIGINAL + ", deployed with Docker", "Docker"),
    (ORIGINAL + " using Terraform", "Terraform"),
    (ORIGINAL + " backed by Redis", "Redis"),  # a known tool the job doesn't even ask for
])
def test_planted_claims_are_blocked(revised, needle):
    r = claim_guard.check(ORIGINAL, revised, [], JOB_SKILLS)
    assert not r.ok
    assert any(needle.lower() in p.lower().replace(" ", "") for p in r.problems), r.problems


def test_proof_allows_the_skill():
    sources = ["Docker: I containerised these APIs with Docker and wrote the compose files"]
    assert claim_guard.check(ORIGINAL, ORIGINAL + ", containerised with Docker", sources, JOB_SKILLS).ok


def test_metric_answer_allows_the_number():
    assert claim_guard.check(ORIGINAL, ORIGINAL + ", cutting latency by 40%", ["cut latency by 40%"], JOB_SKILLS).ok


def test_everyday_words_are_not_tools():
    r = claim_guard.check("Shipped the billing portal", "Helped the team go live with the rest of the billing portal", [], JOB_SKILLS)
    assert r.ok, r.problems


# ---------- end to end through the pipeline ----------

@pytest.fixture
def analysed_app():
    init_db()
    app_id = make_app()
    pipeline.run_analysis(app_id)
    return app_id


def _run_with_planted(monkeypatch, app_id, rewrites, summary=""):
    real = mock.MockProvider._TASKS["tailor"]
    monkeypatch.setitem(mock.MockProvider._TASKS, "tailor",
                        lambda p: TailorResult(summary=summary, rewrites=[BulletRewrite(**r) for r in rewrites]))
    try:
        pipeline.run_generation(app_id)
    finally:
        mock.MockProvider._TASKS["tailor"] = real
    with Session(engine) as s:
        return {e.bullet_id: e for e in s.exec(select(ResumeEdit).where(ResumeEdit.application_id == app_id))}


def test_pipeline_blocks_planted_skill_and_metric(monkeypatch, analysed_app):
    edits = _run_with_planted(monkeypatch, analysed_app, [
        {"bullet_id": "j1b1", "revised": ORIGINAL + " on Kubernetes", "reason": "x"},
        {"bullet_id": "j1b2", "revised": "Migrated 40 reporting jobs from cron scripts to Celery workers", "reason": "x"},
        {"bullet_id": "j1b3", "revised": "Mentored three junior engineers through thorough code review", "reason": "x"},
        {"bullet_id": "j9b9", "revised": "Invented bullet", "reason": "x"},
    ], summary="Backend engineer with 10 years of Kubernetes experience.")
    assert edits["j1b1"].state == "blocked"
    assert edits["j1b2"].state == "blocked"
    assert edits["j1b3"].state == "pending"
    assert "j9b9" not in edits  # unknown ids can't add bullets
    assert edits["summary"].state == "blocked"


def test_blocked_edit_cannot_reach_the_resume(monkeypatch, analysed_app):
    _run_with_planted(monkeypatch, analysed_app, [{"bullet_id": "j1b1", "revised": ORIGINAL + " on Kubernetes", "reason": "x"}])
    with Session(engine) as s:
        app = s.get(Application, analysed_app)
        final = pipeline.final_resume(s, app)
        assert final.experience[0].bullets[0].text == ORIGINAL


def test_claim_only_allowed_in_the_job_where_it_was_used(monkeypatch, analysed_app):
    with Session(engine) as s:
        s.add(SkillDecision(application_id=analysed_app, skill="Docker", category="must", choice="claim",
                            proof="Containerised the billing portal with Docker", used_at="j2"))
        s.commit()
    edits = _run_with_planted(monkeypatch, analysed_app, [
        {"bullet_id": "j1b1", "revised": ORIGINAL + " using Docker", "reason": "wrong job"},
        {"bullet_id": "j2b1", "revised": "Developed Django features for a customer billing portal using Docker", "reason": "right job"},
    ])
    assert edits["j1b1"].state == "blocked"
    assert edits["j2b1"].state == "pending"


def test_mock_tailor_uses_answers_and_claims_and_passes_guard(analysed_app):
    with Session(engine) as s:
        s.add(SkillDecision(application_id=analysed_app, skill="Docker", category="must", choice="claim",
                            proof="Containerised the billing portal with Docker", used_at="j2"))
        s.add(SkillDecision(application_id=analysed_app, skill="Kubernetes", category="must", choice="learn"))
        s.add(MetricAnswer(application_id=analysed_app, bullet_id="j1b2", question="q", answer="Cut nightly run time by 50%"))
        s.commit()
    pipeline.run_generation(analysed_app)
    with Session(engine) as s:
        app = s.get(Application, analysed_app)
        assert app.step == "done", app.error
        edits = {e.bullet_id: e for e in s.exec(select(ResumeEdit).where(ResumeEdit.application_id == analysed_app))}
        assert "50%" in edits["j1b2"].revised and edits["j1b2"].state == "pending"
        assert "Docker" in edits["j2b1"].revised and edits["j2b1"].state == "pending"
        assert not any(e.state == "blocked" for e in edits.values())
        assert not any("Kubernetes" in e.revised for e in edits.values())  # learn != claim
        assert [i["skill"] for i in app.roadmap["items"]] == ["Kubernetes"]
        # claimed skill is added to Skills; the learn skill is not
        final = pipeline.final_resume(s, app)
        assert "Docker" in final.skills and "Kubernetes" not in final.skills
