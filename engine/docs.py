"""Ekstrak teks dari lampiran dan dokumen klien: PDF, DOCX, dan teks biasa."""

import io
import re
from pathlib import PurePath

from docx import Document
from pypdf import PdfReader
from pypdf.errors import PyPdfError

from .tools import html_to_text

TEXT_EXTS = {".txt", ".md", ".csv", ".json", ".log"}
HTML_EXTS = {".html", ".htm"}
PDF_MIME = "application/pdf"
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
IMAGE_MIMES = {"image/jpeg", "image/png", "image/webp", "image/heic", "image/heif", "image/gif"}


class UnreadableDocument(Exception):
    """Format tidak didukung, rusak, atau tidak berisi teks yang bisa dibaca."""


def kind_of(mime: str, filename: str) -> str | None:
    """'image' | 'pdf' | 'docx' | 'text' | None (tidak didukung)."""
    mime, ext = (mime or "").split(";")[0].strip().lower(), PurePath(filename or "").suffix.lower()
    if mime in IMAGE_MIMES:
        return "image"
    if mime == PDF_MIME or ext == ".pdf":
        return "pdf"
    if mime == DOCX_MIME or ext == ".docx":
        return "docx"
    if mime.startswith("text/") or mime == "application/json" or ext in TEXT_EXTS | HTML_EXTS:
        return "text"
    return None


def extract_text(data: bytes, mime: str, filename: str) -> str:
    kind = kind_of(mime, filename)
    try:
        if kind == "pdf":
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                raise UnreadableDocument("PDF terkunci password")
            text = "\n\n".join((page.extract_text() or "") for page in reader.pages)
        elif kind == "docx":
            doc = Document(io.BytesIO(data))
            parts = [p.text for p in doc.paragraphs]
            for table in doc.tables:
                parts += [" | ".join(c.text.strip() for c in row.cells) for row in table.rows]
            text = "\n".join(parts)
        elif kind == "text":
            text = data.decode("utf-8", errors="replace")
            if PurePath(filename or "").suffix.lower() in HTML_EXTS or "html" in (mime or ""):
                text = html_to_text(text)
        else:
            raise UnreadableDocument("format file tidak didukung")
    except UnreadableDocument:
        raise
    except (PyPdfError, ValueError, KeyError, OSError) as exc:
        raise UnreadableDocument("file rusak atau tidak bisa dibaca") from exc
    text = re.sub(r"[ \t]+", " ", text).strip()
    text = re.sub(r"\n{3,}", "\n\n", text)
    if not text:
        raise UnreadableDocument("tidak ada teks di dokumen (mungkin hasil scan)")
    return text
