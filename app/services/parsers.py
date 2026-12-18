"""Turn uploaded PDF/DOCX files into plain text, with clear errors for bad uploads."""
import io
import re
import zipfile

from app.config import get_settings


class UploadError(ValueError):
    """A problem with the uploaded file that the user can fix. The message is shown as-is."""


def _check_size(data: bytes) -> None:
    limit = get_settings().max_upload_mb
    if not data:
        raise UploadError("The file is empty.")
    if len(data) > limit * 1024 * 1024:
        raise UploadError(f"The file is larger than {limit} MB. Please upload a smaller file.")


def _sniff(filename: str, data: bytes) -> str:
    """Return 'pdf' or 'docx' from the file's contents, not just its name."""
    name = filename.lower()
    if not name.endswith((".pdf", ".docx")):
        raise UploadError("Only PDF and DOCX files are supported.")
    if data.startswith(b"%PDF-"):
        kind = "pdf"
    elif data.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                if "word/document.xml" not in z.namelist():
                    raise UploadError("This file isn't a valid Word document.")
        except zipfile.BadZipFile:
            raise UploadError("This file isn't a valid Word document.") from None
        kind = "docx"
    else:
        raise UploadError("This file's contents don't match a PDF or DOCX. It may be renamed or damaged.")
    if not name.endswith(kind):
        raise UploadError(f"The file is named .{name.rsplit('.', 1)[-1]} but is actually a {kind.upper()}. Please rename it.")
    return kind


def _pdf_text(data: bytes) -> str:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception:
                raise UploadError("This PDF is password-protected. Please upload an unlocked copy.") from None
        pages = [page.extract_text() or "" for page in reader.pages]
    except UploadError:
        raise
    except (PdfReadError, Exception):
        raise UploadError("This PDF couldn't be read. It may be damaged.") from None
    return "\n".join(pages)


def _docx_text(data: bytes) -> str:
    import docx

    try:
        document = docx.Document(io.BytesIO(data))
    except Exception:
        raise UploadError("This Word document couldn't be read. It may be damaged.") from None
    lines = [p.text for p in document.paragraphs]
    for table in document.tables:  # many resume templates lay out sections in tables
        for row in table.rows:
            for cell in row.cells:
                lines.extend(p.text for p in cell.paragraphs)
    return "\n".join(lines)


def clean_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace(" ", " ")
    text = re.sub(r"[•●▪◦‣]", "•", text)  # unify bullet glyphs
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return "\n".join(line.strip() for line in text.split("\n")).strip()


def extract_text(filename: str, data: bytes) -> str:
    _check_size(data)
    kind = _sniff(filename, data)
    text = clean_text(_pdf_text(data) if kind == "pdf" else _docx_text(data))
    if len(text) < get_settings().min_text_chars:
        if kind == "pdf":
            raise UploadError(
                "Almost no text could be found in this PDF. It looks scanned or image-only. "
                "Please upload a text-based PDF or a DOCX."
            )
        raise UploadError("This document has almost no text in it.")
    return text
