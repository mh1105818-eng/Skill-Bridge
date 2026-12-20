"""Background jobs. Each step saves its progress, so the status route reports real progress.

A small thread pool is enough for one person running the app locally. A
multi-user deployment would swap this for a proper queue (see README).
"""
import logging
from concurrent.futures import ThreadPoolExecutor

from sqlmodel import Session, select

from app.config import ON_VERCEL
from app.database import engine
from app.models import Application

log = logging.getLogger(__name__)
_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="skillbridge-job")
RUNNING_STEPS = {"queued", "parsing_resume", "parsing_job", "matching", "scoring", "generating"}

# Tests set this to run jobs inline, so results are ready when the request returns.
# Serverless functions freeze after responding, so background threads never finish there.
run_inline = ON_VERCEL


def submit(fn, app_id: int) -> None:
    if run_inline:
        fn(app_id)
    else:
        _pool.submit(fn, app_id)


def recover_interrupted() -> None:
    """Jobs don't survive a restart; mark them failed so the user can retry."""
    if ON_VERCEL:
        return  # instances cold-start constantly and share one database; this would fail jobs still running elsewhere
    with Session(engine) as session:
        for app in session.exec(select(Application).where(Application.step.in_(RUNNING_STEPS))):
            app.step = "error"
            app.error = "The app restarted before this finished. Please run it again."
            session.add(app)
        session.commit()
