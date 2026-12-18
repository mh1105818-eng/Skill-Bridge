import pytest

from app.services import redaction
from app.services.parsers import UploadError, extract_text
from tests.conftest import SAMPLE_RESUME, make_blank_pdf, make_docx


def test_docx_text_extracted(resume_docx):
    text = extract_text("resume.docx", resume_docx)
    assert "Acme Analytics" in text
    assert "Built REST APIs" in text


def test_pdf_text_extracted(resume_pdf):
    text = extract_text("resume.pdf", resume_pdf)
    assert "Brightline Labs" in text


def test_scanned_pdf_rejected():
    with pytest.raises(UploadError, match="scanned"):
        extract_text("scan.pdf", make_blank_pdf())


def test_oversized_rejected():
    with pytest.raises(UploadError, match="larger than"):
        extract_text("big.pdf", b"%PDF-" + b"0" * (6 * 1024 * 1024))


def test_empty_rejected():
    with pytest.raises(UploadError, match="empty"):
        extract_text("x.pdf", b"")


def test_fake_pdf_rejected():
    with pytest.raises(UploadError, match="don't match"):
        extract_text("resume.pdf", b"MZ\x90\x00 this is actually an exe" * 50)


def test_docx_renamed_to_pdf_rejected(resume_docx):
    with pytest.raises(UploadError, match="actually a DOCX"):
        extract_text("resume.pdf", resume_docx)


def test_zip_that_is_not_docx_rejected():
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("hello.txt", "hi")
    with pytest.raises(UploadError, match="valid Word"):
        extract_text("resume.docx", buf.getvalue())


def test_wrong_extension_rejected():
    with pytest.raises(UploadError, match="Only PDF and DOCX"):
        extract_text("resume.txt", b"hello")


def test_corrupt_pdf_rejected():
    with pytest.raises(UploadError):
        extract_text("resume.pdf", b"%PDF-1.4\n" + b"garbage" * 100)


def test_short_docx_rejected():
    with pytest.raises(UploadError, match="almost no text"):
        extract_text("r.docx", make_docx("Hi"))


# ---------- redaction ----------

def test_detects_contact_details():
    pii = redaction.detect(SAMPLE_RESUME)
    assert pii["name"] == "Jordan Rivera"
    assert pii["email"] == "jordan.rivera@example.com"
    assert pii["phone"] == "(555) 123-4567"
    assert "42 Elm Street" in pii["address"]
    assert pii["links"] == ["linkedin.com/in/jordanrivera"]


def test_redact_removes_everything_and_restore_round_trips():
    pii = redaction.detect(SAMPLE_RESUME)
    red = redaction.redact(SAMPLE_RESUME, pii)
    for value in ("Jordan Rivera", "jordan.rivera@example.com", "123-4567", "42 Elm Street", "linkedin.com"):
        assert value not in red
    assert "[NAME]" in red and "[EMAIL]" in red
    assert redaction.restore(red, pii) == SAMPLE_RESUME


def test_user_correction_is_applied():
    text = "J. R. Rivera-Smith\nSome resume body mentioning Rivera-Smith again"
    pii = redaction.detect(text)
    pii["name"] = "J. R. Rivera-Smith"  # regex missed it; the user corrected it
    red = redaction.redact(text, pii)
    assert "Rivera-Smith" not in red


def test_dates_and_metrics_are_not_phones():
    text = "Jan 2019 - Dec 2021\n2019-2021\nServed 2 million requests\nCut costs 35%"
    assert redaction.redact(text, {"links": []}) == text
