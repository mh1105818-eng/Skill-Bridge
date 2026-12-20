"""Results: review edits, preview, roadmap, Application Kit and export."""
import re

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlmodel import Session, select

from app.database import get_session
from app.models import ResumeEdit
from app.schemas import ParsedJob, ParsedResume
from app.services import claim_guard, export, pipeline, scoring
from app.services.ai.base import AIError
from app.services.diff import word_diff
from app.services.text_utils import mentions
from app.web import get_app_or_404, templates

router = APIRouter()


def _done_app(session: Session, app_id: int):
    app = get_app_or_404(session, app_id)
    return app if app.step == "done" else None


def _edits(session: Session, app_id: int) -> list[ResumeEdit]:
    rows = session.exec(select(ResumeEdit).where(ResumeEdit.application_id == app_id)).all()
    order = {"summary": (0, 0)}

    def key(e: ResumeEdit):
        if e.bullet_id in order:
            return order[e.bullet_id]
        m = re.match(r"([jp])(\d+)b(\d+)", e.bullet_id)
        return (1 if m.group(1) == "j" else 2, int(m.group(2)) * 1000 + int(m.group(3)))
    return sorted(rows, key=key)


def _kit_state(session: Session, app) -> str:
    if not app.kit:
        return "none"
    return "fresh" if app.kit_edits_signature == pipeline.edits_signature(session, app.id) else "outdated"


@router.get("/results/{app_id}", response_class=HTMLResponse)
def results(request: Request, app_id: int, tab: str = "changes", session: Session = Depends(get_session)):
    app = _done_app(session, app_id)
    if not app:
        return RedirectResponse(f"/analyze/{app_id}", status_code=303)
    resume = ParsedResume.model_validate(app.resume_parsed)
    places = {}
    for place in [*resume.experience, *resume.projects]:
        label = f"{place.title} — {place.employer}" if hasattr(place, "employer") else f"Project: {place.name}"
        for b in place.bullets:
            places[b.id] = label
    edits = _edits(session, app_id)
    final = pipeline.final_resume(session, app)
    job = ParsedJob.model_validate(app.job_parsed)
    skills = pipeline.job_skills(job)
    tier = {d.skill.lower(): d.category for d in pipeline.decisions_for(session, app_id)}
    roadmap = [i | {"priority": "Learn first" if tier.get(i["skill"].lower()) == "must" else "High-value bonus"}
               for i in (app.roadmap or {}).get("items", [])]
    roadmap.sort(key=lambda i: i["priority"] != "Learn first")
    kit = app.kit
    if kit and not kit.get("interview_questions"):  # kits saved before questions had a kind
        kit = kit | {"interview_questions": [{"question": p, "kind": "strength"} for p in kit.get("interview_points", [])]}
    return templates.TemplateResponse(request, "results.html", {
        "app": app,
        "tab": tab if tab in ("studio", "roadmap", "kit") else "studio",
        "view": "ats" if request.query_params.get("view") == "ats" else "resume",
        "edits": edits,
        "diffs": {e.id: word_diff(e.original, e.revised) for e in edits},
        "keywords": {e.id: [s for s in skills if mentions(e.revised, s) and not mentions(e.original, s)] for e in edits},
        "places": places,
        "counts": {s: sum(1 for e in edits if e.state == s) for s in ("pending", "accepted", "rejected", "blocked")},
        "base_score": scoring.score(scoring.effective_statuses(app.analysis["matches"], set())).total,
        "sections": export.sections(final, app.pii),
        "ats_text": export.to_text(final, app.pii),
        "export_missing": export.check_pdf(final, app.pii, app.compact),
        "roadmap": roadmap,
        "kit": kit,
        "kit_state": _kit_state(session, app),
        "job": job,
    })


@router.post("/results/{app_id}/edits/{edit_id}")
async def update_edit(app_id: int, edit_id: int, request: Request, session: Session = Depends(get_session)):
    """Accept, reject, or rewrite one change. Manual text is checked but only warned about."""
    app = _done_app(session, app_id)
    edit = session.get(ResumeEdit, edit_id)
    if not app or not edit or edit.application_id != app_id:
        return JSONResponse({"error": "Not found."}, status_code=404)
    data = await request.json()
    action = data.get("action")
    if action == "accept":
        if edit.state == "blocked":
            return JSONResponse({"error": "The claim guard blocked this change. Edit it yourself to use it."},
                                status_code=400)
        edit.state = "accepted"
    elif action == "reject":
        edit.state = "rejected"
    elif action == "undo":
        edit.state = "blocked" if edit.warnings and not edit.user_edited else "pending"
    elif action == "edit":
        text = re.sub(r"\s+", " ", str(data.get("text", ""))).strip()
        if not text:
            return JSONResponse({"error": "The text can't be empty."}, status_code=400)
        if len(text) > 600:
            return JSONResponse({"error": "Keep it under 600 characters."}, status_code=400)
        job = ParsedJob.model_validate(app.job_parsed)
        claims = [d for d in pipeline.decisions_for(session, app_id) if d.choice == "claim" and d.proof.strip()]
        sources = [f"{d.skill}: {d.proof}" for d in claims]
        if edit.bullet_id == "summary":
            sources.append(app.resume_text)
        verdict = claim_guard.check(edit.original, text, sources, pipeline.job_skills(job))
        edit.revised, edit.user_edited, edit.state = text, True, "accepted"
        edit.warnings = verdict.problems  # shown as warnings; the user's words are theirs to keep
    else:
        return JSONResponse({"error": "Unknown action."}, status_code=400)
    session.add(edit)
    session.commit()
    skills = pipeline.job_skills(ParsedJob.model_validate(app.job_parsed))
    return {"state": edit.state, "revised": edit.revised, "warnings": edit.warnings,
            "diff": word_diff(edit.original, edit.revised), "kit_state": _kit_state(session, app),
            "keywords": [s for s in skills if mentions(edit.revised, s) and not mentions(edit.original, s)]}


@router.post("/results/{app_id}/edits")
async def bulk_edits(app_id: int, request: Request, session: Session = Depends(get_session)):
    """Accept or reject every pending change at once."""
    app = _done_app(session, app_id)
    if not app:
        return JSONResponse({"error": "Not found."}, status_code=404)
    action = (await request.json()).get("action")
    if action not in ("accept", "reject"):
        return JSONResponse({"error": "Unknown action."}, status_code=400)
    for e in session.exec(select(ResumeEdit).where(ResumeEdit.application_id == app_id,
                                                   ResumeEdit.state == "pending")):
        e.state = "accepted" if action == "accept" else "rejected"
        session.add(e)
    session.commit()
    return {"ok": True}


@router.get("/results/{app_id}/preview", response_class=HTMLResponse)
def preview(request: Request, app_id: int, session: Session = Depends(get_session)):
    app = _done_app(session, app_id)
    if not app:
        return HTMLResponse("Not ready", status_code=404)
    final = pipeline.final_resume(session, app)
    return templates.TemplateResponse(request, "_preview.html", {
        "app": app, "sections": export.sections(final, app.pii), "ats_text": export.to_text(final, app.pii),
        "view": "ats" if request.query_params.get("view") == "ats" else "resume",
        "export_missing": export.check_pdf(final, app.pii, app.compact)})


@router.post("/results/{app_id}/kit")
def kit(app_id: int, session: Session = Depends(get_session)):
    app = _done_app(session, app_id)
    if not app:
        return JSONResponse({"error": "Not found."}, status_code=404)
    try:
        pipeline.build_kit(session, app)
    except AIError as exc:
        return JSONResponse({"error": str(exc)}, status_code=502)
    return RedirectResponse(f"/results/{app_id}?tab=kit", status_code=303)


@router.post("/results/{app_id}/spacing")
def spacing(app_id: int, session: Session = Depends(get_session)):
    app = _done_app(session, app_id)
    if app:
        app.compact = not app.compact
        session.add(app)
        session.commit()
    return RedirectResponse(f"/results/{app_id}?tab=studio", status_code=303)


def _filename(app, ext: str) -> str:
    name = (app.pii.get("name") or "resume").strip()
    company = app.company or "tailored"
    slug = re.sub(r"[^A-Za-z0-9]+", "_", f"{name}_{company}").strip("_")
    return f"{slug}_resume.{ext}"


@router.get("/results/{app_id}/export/{fmt}")
def download(app_id: int, fmt: str, session: Session = Depends(get_session)):
    app = _done_app(session, app_id)
    if not app:
        return Response("Not ready", status_code=404)
    final = pipeline.final_resume(session, app)
    if fmt == "pdf":
        body, mime = export.to_pdf(final, app.pii, app.compact), "application/pdf"
    elif fmt == "docx":
        body = export.to_docx(final, app.pii, app.compact)
        mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    elif fmt == "txt":
        body, mime = export.to_text(final, app.pii).encode("utf-8"), "text/plain; charset=utf-8"
    else:
        return Response("Unknown format", status_code=404)
    return Response(body, media_type=mime,
                    headers={"Content-Disposition": f'attachment; filename="{_filename(app, fmt)}"'})
