import io
import os
import tempfile

import pytest

# Each test run gets its own throwaway database and the offline mock AI.
_db = os.path.join(tempfile.mkdtemp(), "test.db")
os.environ["DATABASE_URL"] = f"sqlite:///{_db}"
os.environ["AI_PROVIDER"] = "mock"

SAMPLE_RESUME = """Jordan Rivera
42 Elm Street, Springfield, IL 62704
jordan.rivera@example.com | (555) 123-4567 | linkedin.com/in/jordanrivera

SUMMARY
Backend engineer with 5 years of experience building Python web services.

EXPERIENCE
Senior Software Engineer | Acme Analytics | Jan 2021 - Present
• Built REST APIs in Python and FastAPI serving 2 million requests per day
• Migrated reporting jobs from cron scripts to Celery workers
• Mentored three junior engineers through code review

Software Engineer | Brightline Labs | Jun 2018 - Dec 2020
• Developed Django features for a customer billing portal
• Wrote SQL queries and PostgreSQL migrations for the billing database
• Set up automated tests with pytest

PROJECTS
Recipe Finder
• Built a search app with React and a Flask API

EDUCATION
B.S. Computer Science | University of Illinois | 2014 - 2018

CERTIFICATIONS
AWS Certified Cloud Practitioner

SKILLS
Python, FastAPI, Django, Flask, SQL, PostgreSQL, Celery, pytest, Git, React
"""

SAMPLE_JOB = """Senior Backend Engineer - Northwind Health

We are looking for a Senior Backend Engineer with 5+ years of experience.

Requirements:
- Strong Python experience
- FastAPI or Django
- PostgreSQL
- Docker
- Kubernetes
- REST API design

Nice to have:
- AWS
- Terraform
- GraphQL

Domain: healthcare, HIPAA, HL7

Must be authorized to work in the US.
"""


def make_docx(text: str) -> bytes:
    import docx

    d = docx.Document()
    for line in text.split("\n"):
        d.add_paragraph(line)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def make_pdf(text: str) -> bytes:
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    y = 750
    for line in text.split("\n"):
        c.drawString(50, y, line.replace("•", "-"))
        y -= 14
        if y < 50:
            c.showPage()
            y = 750
    c.save()
    return buf.getvalue()


def make_blank_pdf() -> bytes:
    """A PDF with no text layer, like a scanned page."""
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.rect(50, 50, 400, 600, fill=1)
    c.save()
    return buf.getvalue()


@pytest.fixture
def resume_docx() -> bytes:
    return make_docx(SAMPLE_RESUME)


@pytest.fixture
def resume_pdf() -> bytes:
    return make_pdf(SAMPLE_RESUME)
