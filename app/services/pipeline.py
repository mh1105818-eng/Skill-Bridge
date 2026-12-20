"""Analysis and tailoring pipeline. AI answers pass through Python checks at every step."""
import hashlib
import json
import logging

from pydantic import BaseModel
from sqlmodel import Session, select

from app.database import engine
from app.models import Application, MetricAnswer, ResumeEdit, SkillDecision, utcnow
from app.schemas import (
    Analysis, ApplicationKit, ImpactQuestion, ParsedJob, ParsedResume, Roadmap, SkillMatch, TailorResult,
)
from app.services import claim_guard, scoring
from app.services.ai.base import AIError
from app.services.ai.providers import get_provider
from app.services.text_utils import mentions, quote_found

log = logging.getLogger(__name__)


class ImpactQuestions(BaseModel):
    questions: list[ImpactQuestion]


# ---------- checks on AI output ----------

def assign_ids(resume: ParsedResume) -> ParsedResume:
    """IDs come from code, never from the AI, so rewrites can only target real bullets."""
    for i, job in enumerate(resume.experience, 1):
        job.id = f"j{i}"
        for k, b in enumerate(job.bullets, 1):
            b.id = f"j{i}b{k}"
    for i, proj in enumerate(resume.projects, 1):
        proj.id = f"p{i}"
        for k, b in enumerate(proj.bullets, 1):
            b.id = f"p{i}b{k}"
    return resume


def verify_parsed(resume: ParsedResume, text: str) -> list[str]:
    """Drop anything the parser 'found' that isn't actually in the resume text."""
    dropped = []
    for job in list(resume.experience):
        if job.employer and not quote_found(job.employer, text):
            dropped.append(f"employer “{job.employer}”")
            resume.experience.remove(job)
            continue
        for b in list(job.bullets):
            if not quote_found(b.text, text):
                dropped.append(f"bullet “{b.text[:60]}”")
                job.bullets.remove(b)
    for proj in resume.projects:
        for b in list(proj.bullets):
            if not quote_found(b.text, text):
                dropped.append(f"bullet “{b.text[:60]}”")
                proj.bullets.remove(b)
    resume.education = [e for e in resume.education if quote_found(e.institution, text)]
    resume.certifications = [c for c in resume.certifications if quote_found(c, text)]
    resume.skills = [s for s in resume.skills if quote_found(s, text)]
    if dropped:
        log.warning("parser output not found in resume text, dropped: %s", dropped)
    return dropped


def verify_evidence(analysis: Analysis, resume_text: str) -> Analysis:
    """A skill can't be Matched unless Python finds the AI's quote in the resume."""
    for m in analysis.matches:
        if m.status == "missing":
            m.evidence = ""
            continue
        if quote_found(m.evidence, resume_text):
            continue
        m.evidence = ""
        if mentions(resume_text, m.skill):
            m.status = "weak"
            m.note = "Mentioned in your resume, but the AI's quote couldn't be verified."
        else:
            m.status = "missing"
            m.note = "The AI's evidence couldn't be found in your resume."
    return analysis


# ---------- helpers ----------

def _set_step(session: Session, app: Application, step: str, error: str = "") -> None:
    app.step = step
    app.error = error
    app.updated_at = utcnow()
    session.add(app)
    session.commit()


def decisions_for(session: Session, app_id: int) -> list[SkillDecision]:
    return list(session.exec(select(SkillDecision).where(SkillDecision.application_id == app_id)))


def claimed_skills(decisions: list[SkillDecision]) -> set[str]:
    return {d.skill.lower() for d in decisions if d.choice == "claim" and d.proof.strip()}


def recompute_score(session: Session, app: Application) -> None:
    matches = (app.analysis or {}).get("matches", [])
    claimed = claimed_skills(decisions_for(session, app.id))
    app.score = scoring.score(scoring.effective_statuses(matches, claimed)).total
    session.add(app)


def job_skills(job: ParsedJob) -> list[str]:
    return [*job.must_have, *job.nice_to_have, *job.domain_keywords]


# ---------- step 1: analysis ----------

def run_analysis(app_id: int) -> None:
    ai = get_provider()
    with Session(engine) as session:
        app = session.get(Application, app_id)
        try:
            _set_step(session, app, "parsing_resume")
            resume = ai.run("parse_resume", {"resume_text": app.resume_text}, ParsedResume)
            verify_parsed(resume, app.resume_text)
            resume = assign_ids(resume)
            if not resume.experience and not resume.projects:
                raise AIError("No work experience or projects could be found in this resume.")
            app.resume_parsed = resume.model_dump()

            _set_step(session, app, "parsing_job")
            job = ai.run("parse_job", {"job_text": app.job_text}, ParsedJob)
            if not job_skills(job):
                raise AIError("No skills or requirements could be found in the job description.")
            app.job_parsed = job.model_dump()
            app.job_title = app.job_title or job.title
            app.company = app.company or job.company

            _set_step(session, app, "matching")
            analysis = ai.run("analyze", {"resume_text": app.resume_text, "resume": app.resume_parsed,
                                          "job": app.job_parsed}, Analysis)
            # Keep only skills the job actually listed, each once, in the job's category.
            wanted = {(s.lower()): c for c, items in (("domain", job.domain_keywords), ("nice", job.nice_to_have),
                                                      ("must", job.must_have)) for s in items}
            seen, kept = set(), []
            for m in analysis.matches:
                key = m.skill.lower()
                if key in wanted and key not in seen:
                    seen.add(key)
                    kept.append(m.model_copy(update={"category": wanted[key]}))
            for skill in job_skills(job):  # anything the AI skipped counts as missing
                if skill.lower() not in seen:
                    seen.add(skill.lower())
                    kept.append(SkillMatch(skill=skill, category=wanted[skill.lower()], status="missing"))
            analysis.matches = kept
            analysis = verify_evidence(analysis, app.resume_text)
            app.analysis = analysis.model_dump()

            questions = ai.run("impact_questions", {"resume": app.resume_parsed, "job": app.job_parsed},
                               ImpactQuestions).questions
            bullets = resume.all_bullets()
            app.impact_questions = [q.model_dump() for q in questions if q.bullet_id in bullets][:5]

            _set_step(session, app, "scoring")
            recompute_score(session, app)
            _set_step(session, app, "ready")
        except AIError as exc:
            session.rollback()
            app = session.get(Application, app_id)
            _set_step(session, app, "error", str(exc))
        except Exception:
            log.exception("analysis failed for application %s", app_id)
            session.rollback()
            app = session.get(Application, app_id)
            _set_step(session, app, "error", "Analysis failed unexpectedly. Please try again.")


# ---------- step 2: tailoring ----------

def _place_of(bullet_id: str) -> str:
    """'j2b3' -> 'j2' (the job or project a bullet belongs to)."""
    return bullet_id.split("b")[0]


def run_generation(app_id: int) -> None:
    ai = get_provider()
    with Session(engine) as session:
        app = session.get(Application, app_id)
        try:
            _set_step(session, app, "generating")
            resume = ParsedResume.model_validate(app.resume_parsed)
            job = ParsedJob.model_validate(app.job_parsed)
            decisions = decisions_for(session, app_id)
            answers = list(session.exec(select(MetricAnswer).where(MetricAnswer.application_id == app_id)))
            claims = [d for d in decisions if d.choice == "claim" and d.proof.strip()]
            matched = [m for m in app.analysis["matches"] if m["status"] == "matched"]

            result = ai.run("tailor", {
                "resume": app.resume_parsed,
                "job": app.job_parsed,
                "matched": matched,
                "verified_skills": [{"skill": d.skill, "proof": d.proof, "used_at": d.used_at} for d in claims],
                "metric_answers": [{"bullet_id": a.bullet_id, "question": a.question, "answer": a.answer}
                                   for a in answers if a.answer.strip()],
            }, TailorResult)

            for old in session.exec(select(ResumeEdit).where(ResumeEdit.application_id == app_id)):
                session.delete(old)

            bullets = resume.all_bullets()
            skills = job_skills(job)
            answer_by_bullet = {a.bullet_id: a.answer for a in answers}
            done = set()
            for rw in result.rewrites:
                if rw.bullet_id not in bullets or rw.bullet_id in done:
                    continue  # unknown or duplicate id: ignored, the original stays
                done.add(rw.bullet_id)
                original = bullets[rw.bullet_id].text
                if rw.revised.strip() == original.strip():
                    continue
                place = _place_of(rw.bullet_id)
                sources = [f"{d.skill}: {d.proof}" for d in claims if d.used_at == place]
                if answer_by_bullet.get(rw.bullet_id):
                    sources.append(answer_by_bullet[rw.bullet_id])
                verdict = claim_guard.check(original, rw.revised, sources, skills)
                if not verdict.ok:
                    log.info("claim guard blocked %s: %s", rw.bullet_id, verdict.problems)
                session.add(ResumeEdit(
                    application_id=app_id, bullet_id=rw.bullet_id, original=original, revised=rw.revised,
                    reason=rw.reason, state="blocked" if not verdict.ok else "pending",
                    warnings=verdict.problems,
                ))

            if result.summary.strip() and result.summary.strip() != resume.summary.strip():
                sources = [app.resume_text] + [f"{d.skill}: {d.proof}" for d in claims] + \
                          [a.answer for a in answers if a.answer.strip()]
                verdict = claim_guard.check(resume.summary, result.summary, sources, skills)
                session.add(ResumeEdit(
                    application_id=app_id, bullet_id="summary", original=resume.summary,
                    revised=result.summary, reason="A summary aimed at this job.",
                    state="blocked" if not verdict.ok else "pending", warnings=verdict.problems,
                ))

            learn = [d.skill for d in decisions if d.choice == "learn"]
            if learn:
                app.roadmap = ai.run("roadmap", {"job": app.job_parsed, "learn_skills": learn}, Roadmap).model_dump()
            else:
                app.roadmap = {"items": []}
            app.kit = None  # built lazily from accepted edits
            app.kit_edits_signature = ""
            _set_step(session, app, "done")
        except AIError as exc:
            session.rollback()
            app = session.get(Application, app_id)
            _set_step(session, app, "error", str(exc))
        except Exception:
            log.exception("generation failed for application %s", app_id)
            session.rollback()
            app = session.get(Application, app_id)
            _set_step(session, app, "error", "Tailoring failed unexpectedly. Please try again.")


# ---------- the final resume ----------

def accepted_edits(session: Session, app_id: int) -> list[ResumeEdit]:
    return list(session.exec(select(ResumeEdit).where(
        ResumeEdit.application_id == app_id, ResumeEdit.state == "accepted")))


def final_resume(session: Session, app: Application) -> ParsedResume:
    """The original structure with accepted edits applied. Locked facts are copied as-is."""
    resume = ParsedResume.model_validate(app.resume_parsed)
    edits = {e.bullet_id: e.revised for e in accepted_edits(session, app.id)}
    if "summary" in edits:
        resume.summary = edits["summary"]
    for place in [*resume.experience, *resume.projects]:
        for b in place.bullets:
            if b.id in edits:
                b.text = edits[b.id]
    claimed = [d.skill for d in decisions_for(session, app.id) if d.choice == "claim" and d.proof.strip()]
    have = {s.lower() for s in resume.skills}
    resume.skills += [s for s in claimed if s.lower() not in have]
    return resume


def edits_signature(session: Session, app_id: int) -> str:
    rows = sorted((e.bullet_id, e.revised) for e in accepted_edits(session, app_id))
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()[:16]


def build_kit(session: Session, app: Application) -> ApplicationKit:
    resume = final_resume(session, app)
    learn = [d.skill for d in decisions_for(session, app.id) if d.choice == "learn"]
    kit = get_provider().run("kit", {"resume": resume.model_dump(), "job": app.job_parsed, "learn_skills": learn},
                             ApplicationKit)
    app.kit = kit.model_dump()
    app.kit_edits_signature = edits_signature(session, app.id)
    session.add(app)
    session.commit()
    return kit
