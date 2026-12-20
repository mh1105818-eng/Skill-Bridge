"""Render the final resume as raw ATS text, DOCX and PDF.

Personal info is restored here, locally, for previews and exports. It is never
sent to the AI. PDF uses WeasyPrint when its system libraries are installed
and falls back to ReportLab otherwise (the usual case on Windows).
"""
import io
import logging
from xml.sax.saxutils import escape

from app.schemas import ParsedResume
from app.services.redaction import restore

log = logging.getLogger(__name__)


def _dates(start: str, end: str) -> str:
    return f"{start} – {end}" if start and end else start or end


def contact_line(pii: dict) -> str:
    parts = [pii.get("email", ""), pii.get("phone", ""), pii.get("address", ""), *pii.get("links", [])]
    return " | ".join(p for p in parts if p)


def sections(resume: ParsedResume, pii: dict) -> dict:
    """One plain structure shared by every format, with personal info put back."""
    r = lambda s: restore(s, pii)  # noqa: E731
    return {
        "name": pii.get("name", "") or "Your Name",
        "contact": contact_line(pii),
        "summary": r(resume.summary),
        "experience": [
            {"heading": " | ".join(x for x in (r(j.title), r(j.employer), _dates(j.start, j.end), j.location) if x),
             "bullets": [r(b.text) for b in j.bullets]}
            for j in resume.experience
        ],
        "projects": [{"heading": r(p.name), "bullets": [r(b.text) for b in p.bullets]} for p in resume.projects],
        "education": [" | ".join(x for x in (e.degree, e.institution, _dates(e.start, e.end)) if x)
                      for e in resume.education],
        "certifications": [r(c) for c in resume.certifications],
        "skills": ", ".join(resume.skills),
    }


def to_text(resume: ParsedResume, pii: dict) -> str:
    """Raw ATS text: what an applicant tracking system will read."""
    s = sections(resume, pii)
    out = [s["name"], s["contact"], ""]
    if s["summary"]:
        out += ["SUMMARY", s["summary"], ""]
    if s["experience"]:
        out.append("EXPERIENCE")
        for job in s["experience"]:
            out.append(job["heading"])
            out += [f"• {b}" for b in job["bullets"]]
            out.append("")
    if s["projects"]:
        out.append("PROJECTS")
        for p in s["projects"]:
            out.append(p["heading"])
            out += [f"• {b}" for b in p["bullets"]]
            out.append("")
    for title, key in (("EDUCATION", "education"), ("CERTIFICATIONS", "certifications")):
        if s[key]:
            out += [title, *s[key], ""]
    if s["skills"]:
        out += ["SKILLS", s["skills"]]
    return "\n".join(out).strip() + "\n"


def to_docx(resume: ParsedResume, pii: dict, compact: bool = False) -> bytes:
    import docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt

    s = sections(resume, pii)
    d = docx.Document()
    base = d.styles["Normal"]
    base.font.name = "Calibri"
    base.font.size = Pt(10 if compact else 11)
    gap = Pt(2 if compact else 6)
    for sec in d.sections:
        margin = docx.shared.Inches(0.6 if compact else 0.9)
        sec.left_margin = sec.right_margin = sec.top_margin = sec.bottom_margin = margin

    def para(text, bold=False, size=None, align=None, after=gap, style=None):
        p = d.add_paragraph(style=style)
        run = p.add_run(text)
        run.bold = bold
        if size:
            run.font.size = Pt(size)
        if align is not None:
            p.alignment = align
        p.paragraph_format.space_after = after
        return p

    para(s["name"], bold=True, size=18 if compact else 20, align=WD_ALIGN_PARAGRAPH.CENTER, after=Pt(0))
    if s["contact"]:
        para(s["contact"], align=WD_ALIGN_PARAGRAPH.CENTER)

    def heading(text):
        para(text.upper(), bold=True, size=11 if compact else 12, after=Pt(2))

    if s["summary"]:
        heading("Summary")
        para(s["summary"])
    for title, key in (("Experience", "experience"), ("Projects", "projects")):
        if s[key]:
            heading(title)
            for item in s[key]:
                para(item["heading"], bold=True, after=Pt(1))
                for b in item["bullets"]:
                    para(b, style="List Bullet", after=Pt(1))
    for title, key in (("Education", "education"), ("Certifications", "certifications")):
        if s[key]:
            heading(title)
            for line in s[key]:
                para(line, after=Pt(1))
    if s["skills"]:
        heading("Skills")
        para(s["skills"])

    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def to_html(resume: ParsedResume, pii: dict, compact: bool = False) -> str:
    """Standalone HTML used for WeasyPrint. The web preview uses its own template."""
    s = sections(resume, pii)
    e = escape
    size, gap = ("10pt", "2pt") if compact else ("11pt", "6pt")
    parts = [f"<h1>{e(s['name'])}</h1><p class=c>{e(s['contact'])}</p>"]
    if s["summary"]:
        parts.append(f"<h2>Summary</h2><p>{e(s['summary'])}</p>")
    for title, key in (("Experience", "experience"), ("Projects", "projects")):
        if s[key]:
            parts.append(f"<h2>{title}</h2>")
            for item in s[key]:
                parts.append(f"<h3>{e(item['heading'])}</h3><ul>" + "".join(f"<li>{e(b)}</li>" for b in item["bullets"]) + "</ul>")
    for title, key in (("Education", "education"), ("Certifications", "certifications")):
        if s[key]:
            parts.append(f"<h2>{title}</h2>" + "".join(f"<p>{e(x)}</p>" for x in s[key]))
    if s["skills"]:
        parts.append(f"<h2>Skills</h2><p>{e(s['skills'])}</p>")
    css = (f"@page{{margin:{'0.5in' if compact else '0.75in'}}}body{{font-family:Helvetica,Arial,sans-serif;font-size:{size}}}"
           f"h1{{text-align:center;margin:0}}.c{{text-align:center}}h2{{font-size:12pt;text-transform:uppercase;"
           f"border-bottom:1px solid #444;margin:{gap} 0 2pt}}h3{{font-size:{size};margin:{gap} 0 1pt}}"
           f"p,li{{margin:0 0 {gap}}}ul{{margin:0;padding-left:16pt}}")
    return f"<html><head><meta charset=utf-8><style>{css}</style></head><body>{''.join(parts)}</body></html>"


def _pdf_weasyprint(resume, pii, compact) -> bytes | None:
    try:
        from weasyprint import HTML  # needs GTK/Pango system libraries
    except Exception:  # ImportError, or OSError when the libraries are missing
        return None
    try:
        return HTML(string=to_html(resume, pii, compact)).write_pdf()
    except Exception:
        log.exception("WeasyPrint failed; falling back to ReportLab")
        return None


def _pdf_reportlab(resume: ParsedResume, pii: dict, compact: bool) -> bytes:
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import inch
    from reportlab.platypus import HRFlowable, ListFlowable, ListItem, Paragraph, SimpleDocTemplate, Spacer

    s = sections(resume, pii)
    size = 9.5 if compact else 10.5
    gap = 2 if compact else 5
    body = ParagraphStyle("body", fontName="Helvetica", fontSize=size, leading=size * 1.3, spaceAfter=gap)
    bold = ParagraphStyle("bold", parent=body, fontName="Helvetica-Bold", spaceAfter=1, spaceBefore=gap)
    name = ParagraphStyle("name", parent=body, fontName="Helvetica-Bold", fontSize=18, leading=22, alignment=TA_CENTER)
    centre = ParagraphStyle("centre", parent=body, alignment=TA_CENTER)
    head = ParagraphStyle("head", parent=body, fontName="Helvetica-Bold", fontSize=size + 1.5, spaceBefore=gap * 2, spaceAfter=1)

    e = escape
    story = [Paragraph(e(s["name"]), name)]
    if s["contact"]:
        story.append(Paragraph(e(s["contact"]), centre))

    def heading(text):
        story.extend([Paragraph(text.upper(), head), HRFlowable(width="100%", thickness=0.6, spaceAfter=3)])

    def bullets(items):
        story.append(ListFlowable([ListItem(Paragraph(e(b), body), leftIndent=10) for b in items],
                                  bulletType="bullet", start="•", leftIndent=10, bulletFontSize=size))

    if s["summary"]:
        heading("Summary")
        story.append(Paragraph(e(s["summary"]), body))
    for title, key in (("Experience", "experience"), ("Projects", "projects")):
        if s[key]:
            heading(title)
            for item in s[key]:
                story.append(Paragraph(e(item["heading"]), bold))
                if item["bullets"]:
                    bullets(item["bullets"])
    for title, key in (("Education", "education"), ("Certifications", "certifications")):
        if s[key]:
            heading(title)
            story += [Paragraph(e(x), body) for x in s[key]]
    if s["skills"]:
        heading("Skills")
        story.append(Paragraph(e(s["skills"]), body))
    story.append(Spacer(1, 1))

    buf = io.BytesIO()
    margin = (0.5 if compact else 0.75) * inch
    doc = SimpleDocTemplate(buf, pagesize=letter, leftMargin=margin, rightMargin=margin,
                            topMargin=margin, bottomMargin=margin, title=f"{s['name']} - Resume")
    doc.build(story)
    return buf.getvalue()


def to_pdf(resume: ParsedResume, pii: dict, compact: bool = False) -> bytes:
    return _pdf_weasyprint(resume, pii, compact) or _pdf_reportlab(resume, pii, compact)


def check_pdf(resume: ParsedResume, pii: dict, compact: bool = False) -> list[str]:
    """Export the PDF, read its text back, and list any locked fact that didn't survive."""
    from app.services.parsers import _pdf_text, clean_text
    from app.services.text_utils import normalize

    text = normalize(clean_text(_pdf_text(to_pdf(resume, pii, compact))))
    facts = [x for j in resume.experience for x in (j.employer, j.title, j.start, j.end)]
    facts += [x for e in resume.education for x in (e.degree, e.institution, e.start, e.end)]
    facts += resume.certifications
    return [f for f in dict.fromkeys(f.strip() for f in facts) if f and normalize(f) not in text]
