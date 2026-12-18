"""Saved applications and the master resume."""
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlmodel import Session, delete, select

from app.database import get_session
from app.models import (
    APPLICATION_STATUSES, Application, MasterResume, MetricAnswer, ResumeEdit, SkillDecision, utcnow,
)
from app.services.parsers import UploadError, extract_text
from app.web import get_app_or_404, templates

router = APIRouter()


@router.get("/applications", response_class=HTMLResponse)
def list_applications(request: Request, status: str = "", session: Session = Depends(get_session)):
    query = select(Application).where(Application.step != "review").order_by(Application.created_at.desc())
    if status in APPLICATION_STATUSES:
        query = query.where(Application.status == status)
    apps = session.exec(query).all()
    master = session.exec(select(MasterResume)).first()
    return templates.TemplateResponse(request, "applications.html", {
        "apps": apps, "filter": status, "master": master, "error": request.query_params.get("error", ""),
        "saved": request.query_params.get("saved", ""),
    })


@router.post("/applications/{app_id}/status")
async def set_status(app_id: int, request: Request, session: Session = Depends(get_session)):
    app = get_app_or_404(session, app_id)
    status = (await request.form()).get("status", "")
    if status in APPLICATION_STATUSES:
        app.status = status
        app.updated_at = utcnow()
        session.add(app)
        session.commit()
    return RedirectResponse(request.headers.get("referer") or "/applications", status_code=303)


@router.post("/applications/{app_id}/delete")
def delete_application(app_id: int, session: Session = Depends(get_session)):
    app = get_app_or_404(session, app_id)
    for table in (ResumeEdit, SkillDecision, MetricAnswer):
        session.exec(delete(table).where(table.application_id == app_id))
    session.delete(app)
    session.commit()
    return RedirectResponse("/applications", status_code=303)


@router.post("/master-resume")
async def save_master(resume: UploadFile = File(...), session: Session = Depends(get_session)):
    try:
        text = extract_text(resume.filename or "", await resume.read())
    except UploadError as exc:
        return RedirectResponse(f"/applications?error={quote(str(exc))}", status_code=303)
    master = session.exec(select(MasterResume)).first() or MasterResume(filename="", raw_text="")
    master.filename, master.raw_text, master.updated_at = resume.filename, text, utcnow()
    session.add(master)
    session.commit()
    return RedirectResponse("/applications?saved=1", status_code=303)
