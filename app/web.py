"""Shared web helpers: templates and lookups used by every router."""
from fastapi import HTTPException
from fastapi.templating import Jinja2Templates
from sqlmodel import Session

from app.config import BASE_DIR, get_settings
from app.models import APPLICATION_STATUSES, STEPS, Application

templates = Jinja2Templates(directory=BASE_DIR / "app" / "templates")
templates.env.globals.update(
    app_name=get_settings().app_name,
    STEPS=STEPS,
    STATUSES=APPLICATION_STATUSES,
)


def get_app_or_404(session: Session, app_id: int) -> Application:
    app = session.get(Application, app_id)
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")
    return app
