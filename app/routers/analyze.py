"""Input, personal-info review, progress, and the decisions dashboard."""
from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlmodel import Session, select

from app.config import get_settings
from app.database import get_session
from app.models import STEPS, Application, MasterResume, MetricAnswer, SkillDecision, utcnow
from app.schemas import ParsedResume
from app.services import jobs, pipeline, redaction, scoring
from app.services.parsers import UploadError, clean_text, extract_text
from app.web import get_app_or_404, templates

router = APIRouter()

MAX_JOB_CHARS = 20_000


def _home(request: Request, session: Session, error: str = "", form: dict | None = None, status: int = 200):
    master = session.exec(select(MasterResume)).first()
    recent = session.exec(select(Application).where(Application.step != "review")
                          .order_by(Application.created_at.desc()).limit(5)).all()
    return templates.TemplateResponse(request, "index.html", {
        "master": master, "recent": recent, "error": error, "form": form or {},
    }, status_code=status)


@router.get("/", response_class=HTMLResponse)
def index(request: Request, session: Session = Depends(get_session)):
    return _home(request, session)


@router.post("/analyze")
async def analyze(
    request: Request,
    job_text: str = Form(""),
    job_title: str = Form(""),
    company: str = Form(""),
    job_url: str = Form(""),
    resume_mode: str = Form("upload"),
    resume_paste: str = Form(""),
    use_master: bool = Form(False),
    resume: UploadFile | None = File(None),
    session: Session = Depends(get_session),
):
    form = {"job_text": job_text, "job_title": job_title, "company": company, "job_url": job_url,
            "resume_mode": resume_mode, "resume_paste": resume_paste}
    job_text = job_text.strip()
    job_url = job_url.strip()
    if len(job_text) < 100:
        return _home(request, session, "Please paste the full job description (at least 100 characters).", form, 422)
    if len(job_text) > MAX_JOB_CHARS:
        return _home(request, session, f"The job description is too long (over {MAX_JOB_CHARS:,} characters).", form, 422)
    if job_url and not job_url.lower().startswith(("http://", "https://")):
        return _home(request, session, "The job posting link should start with http:// or https://.", form, 422)

    if resume_mode == "paste":
        text = clean_text(resume_paste)
        if len(text) < get_settings().min_text_chars:
            return _home(request, session, "Please paste your whole resume (it looks too short).", form, 422)
        if len(text) > MAX_JOB_CHARS:
            return _home(request, session, "The pasted resume is too long.", form, 422)
        filename = "Pasted resume"
    elif resume_mode == "master" or (use_master and not (resume and resume.filename)):
        master = session.exec(select(MasterResume)).first()
        if not master:
            return _home(request, session, "No master resume is saved yet. Upload a resume instead.", form, 422)
        text, filename = master.raw_text, master.filename
    elif resume is not None and resume.filename:
        try:
            text = extract_text(resume.filename, await resume.read())
        except UploadError as exc:
            return _home(request, session, str(exc), form, 422)
        filename = resume.filename
    else:
        return _home(request, session, "Please upload a resume (PDF or DOCX) or use your master resume.", form, 422)

    app = Application(job_text=job_text, job_title=job_title.strip(), company=company.strip(), job_url=job_url,
                      resume_filename=filename, original_text=text, pii=redaction.detect(text), step="review")
    session.add(app)
    session.commit()
    return RedirectResponse(f"/analyze/{app.id}/review", status_code=303)


@router.get("/analyze/{app_id}/review", response_class=HTMLResponse)
def review(request: Request, app_id: int, session: Session = Depends(get_session)):
    app = get_app_or_404(session, app_id)
    if app.step != "review":
        return RedirectResponse(f"/analyze/{app_id}", status_code=303)
    preview = redaction.redact(app.original_text, app.pii)
    return templates.TemplateResponse(request, "review.html", {"app": app, "preview": preview})


@router.post("/analyze/{app_id}/review/preview")
async def review_preview(request: Request, app_id: int, session: Session = Depends(get_session)):
    """Live preview of what the AI will see, as the user corrects the detected details."""
    app = get_app_or_404(session, app_id)
    pii = _pii_from_form(await request.form())
    return JSONResponse({"text": redaction.redact(app.original_text, pii)})


def _pii_from_form(form) -> dict:
    links = [ln.strip() for ln in str(form.get("links", "")).split("\n") if ln.strip()]
    return {k: str(form.get(k, "")).strip() for k in ("name", "email", "phone", "address")} | {"links": links}


@router.post("/analyze/{app_id}/start")
async def start(request: Request, app_id: int, session: Session = Depends(get_session)):
    app = get_app_or_404(session, app_id)
    if app.step != "review":
        return RedirectResponse(f"/analyze/{app_id}", status_code=303)
    app.pii = _pii_from_form(await request.form())
    app.resume_text = redaction.redact(app.original_text, app.pii)
    app.original_text = ""  # no longer needed: the redacted text plus pii rebuild it locally
    app.step = "queued"
    app.updated_at = utcnow()
    session.add(app)
    session.commit()
    jobs.submit(pipeline.run_analysis, app_id)
    return RedirectResponse(f"/analyze/{app_id}", status_code=303)


@router.get("/analyze/{app_id}/status")
def status(app_id: int, session: Session = Depends(get_session)):
    app = get_app_or_404(session, app_id)
    order = ["queued", "parsing_resume", "parsing_job", "matching", "scoring", "ready"]
    progress = (order.index(app.step) + 1) / len(order) if app.step in order else (
        0.5 if app.step == "generating" else 1.0)
    return {"step": app.step, "label": STEPS.get(app.step, app.step), "error": app.error,
            "progress": round(progress, 2), "finished": app.step in ("ready", "done", "error")}


@router.post("/analyze/{app_id}/retry")
def retry(app_id: int, session: Session = Depends(get_session)):
    app = get_app_or_404(session, app_id)
    if app.step != "error":
        return RedirectResponse(f"/analyze/{app_id}", status_code=303)
    tailoring = app.analysis is not None  # analysis finished, so it was tailoring that failed
    app.step, app.error = ("generating" if tailoring else "queued"), ""
    session.add(app)
    session.commit()
    jobs.submit(pipeline.run_generation if tailoring else pipeline.run_analysis, app_id)
    return RedirectResponse(f"/analyze/{app_id}", status_code=303)


def _dashboard_context(session: Session, app: Application) -> dict:
    resume = ParsedResume.model_validate(app.resume_parsed)
    decisions = {d.skill.lower(): d for d in pipeline.decisions_for(session, app.id)}
    answers = {a.bullet_id: a for a in session.exec(select(MetricAnswer).where(MetricAnswer.application_id == app.id))}
    matches = app.analysis["matches"]
    claimed = pipeline.claimed_skills(list(decisions.values()))
    breakdown = scoring.score(scoring.effective_statuses(matches, claimed))
    bullets = resume.all_bullets()
    gaps = [m for m in matches if m["status"] != "matched"]
    chosen = [decisions[g["skill"].lower()].choice for g in gaps if g["skill"].lower() in decisions]
    return {
        "base_score": scoring.score(scoring.effective_statuses(matches, set())).total,
        "gaps": gaps,
        "counts": {"claim": chosen.count("claim"), "learn": chosen.count("learn"),
                   "open": len(gaps) - len(chosen)},
        "app": app,
        "resume": resume,
        "matches": matches,
        "analysis": app.analysis,
        "decisions": decisions,
        "answers": answers,
        "breakdown": breakdown,
        "projected": scoring.projected_score(matches, claimed),
        "places": resume.places(),
        "questions": [q | {"bullet": bullets[q["bullet_id"]].text} for q in (app.impact_questions or [])
                      if q["bullet_id"] in bullets],
        "failed_dealbreakers": [d for d in app.analysis.get("dealbreakers", []) if d["status"] == "failed"],
    }


@router.get("/analyze/{app_id}", response_class=HTMLResponse)
def analysis_page(request: Request, app_id: int, session: Session = Depends(get_session)):
    app = get_app_or_404(session, app_id)
    if app.step == "review":
        return RedirectResponse(f"/analyze/{app_id}/review", status_code=303)
    if app.step == "done":
        return RedirectResponse(f"/results/{app_id}", status_code=303)
    if app.step == "ready":
        return templates.TemplateResponse(request, "dashboard.html", _dashboard_context(session, app))
    return templates.TemplateResponse(request, "progress.html", {"app": app})


@router.post("/analyze/{app_id}/decision")
async def save_decision(app_id: int, request: Request, session: Session = Depends(get_session)):
    """Claim (with proof and where it was used) or Learn one skill. Returns the new score."""
    app = get_app_or_404(session, app_id)
    data = await request.json()
    skill = str(data.get("skill", ""))
    match = next((m for m in (app.analysis or {}).get("matches", []) if m["skill"] == skill), None)
    if not match:
        return JSONResponse({"error": "Unknown skill."}, status_code=400)
    choice = data.get("choice")
    proof = str(data.get("proof", "")).strip()[:1000]
    used_at = str(data.get("used_at", ""))
    valid_places = {pid for pid, _ in ParsedResume.model_validate(app.resume_parsed).places()}
    if choice not in ("claim", "learn", "clear"):
        return JSONResponse({"error": "Choose Claim or Learn."}, status_code=400)
    if choice == "claim" and len(proof) < 15:
        return JSONResponse({"error": "Describe how you used this skill (at least a sentence)."}, status_code=400)
    if choice == "claim" and used_at not in valid_places:
        return JSONResponse({"error": "Pick where you used this skill."}, status_code=400)

    existing = session.exec(select(SkillDecision).where(
        SkillDecision.application_id == app_id, SkillDecision.skill == skill)).first()
    if choice == "clear":
        if existing:
            session.delete(existing)
    else:
        d = existing or SkillDecision(application_id=app_id, skill=skill, category=match["category"], choice=choice)
        d.choice, d.proof, d.used_at = choice, proof if choice == "claim" else "", used_at if choice == "claim" else ""
        session.add(d)
    session.commit()
    pipeline.recompute_score(session, app)
    session.commit()
    claimed = pipeline.claimed_skills(pipeline.decisions_for(session, app_id))
    return {"score": app.score, "projected": scoring.projected_score(app.analysis["matches"], claimed)}


@router.post("/analyze/{app_id}/metric")
async def save_metric(app_id: int, request: Request, session: Session = Depends(get_session)):
    app = get_app_or_404(session, app_id)
    data = await request.json()
    bullet_id = str(data.get("bullet_id", ""))
    q = next((q for q in (app.impact_questions or []) if q["bullet_id"] == bullet_id), None)
    if not q:
        return JSONResponse({"error": "Unknown question."}, status_code=400)
    row = session.exec(select(MetricAnswer).where(
        MetricAnswer.application_id == app_id, MetricAnswer.bullet_id == bullet_id)).first()
    row = row or MetricAnswer(application_id=app_id, bullet_id=bullet_id, question=q["question"])
    row.answer = str(data.get("answer", "")).strip()[:300]
    session.add(row)
    session.commit()
    return {"ok": True}


@router.post("/analyze/{app_id}/generate")
def generate(app_id: int, session: Session = Depends(get_session)):
    app = get_app_or_404(session, app_id)
    if app.step not in ("ready", "done"):
        return RedirectResponse(f"/analyze/{app_id}", status_code=303)
    app.step = "generating"
    session.add(app)
    session.commit()
    jobs.submit(pipeline.run_generation, app_id)
    return RedirectResponse(f"/analyze/{app_id}", status_code=303)


@router.post("/analyze/{app_id}/back")
def back_to_decisions(app_id: int, session: Session = Depends(get_session)):
    """Reopen the decisions screen. Generating again replaces the current edits."""
    app = get_app_or_404(session, app_id)
    if app.step == "done":
        app.step = "ready"
        session.add(app)
        session.commit()
    return RedirectResponse(f"/analyze/{app_id}", status_code=303)
