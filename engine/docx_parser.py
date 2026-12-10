"""Ekstrak data dari formulir intake .docx.

Pencocokan berbasis teks label (kolom kiri tabel), bukan posisi baris, jadi tetap
jalan kalau urutan baris berubah atau ada baris tambahan. Teks sel dibaca langsung
dari XML (semua w:t) supaya checkbox content-control (w14:checkbox) ikut terbaca.
"""

import re
from io import BytesIO
from pathlib import Path
from typing import BinaryIO

from docx import Document
from docx.oxml.ns import qn

from .schemas import (
    ClientInfo,
    ConsentInfo,
    DosAndDonts,
    HandoverTriggers,
    IntakeForm,
    ParseResult,
    PersonaConfig,
)

CHECKED_MARKS = set("xX✓✔√☑☒")
CHECKBOX_RE = re.compile(r"\[\s*(\S?)\s*\]|([☐☑☒])")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
FILLER_RE = re.compile(r"[.…_]{3,}")
LIST_SPLIT_RE = re.compile(r"[,;\n]")
BULLET_RE = re.compile(r"^\s*[-•*\d.)]+\s+")

LABELS = {
    "contact_person": "nama lengkap klien",
    "position": "jabatan / posisi",
    "company_name": "nama perusahaan",
    "industry": "sektor industri",
    "contact_email": "alamat email",
    "phone": "nomor telepon",
    "persona_name": "nama persona",
    "primary_goal": "tujuan utama",
    "tone_style": "gaya bahasa",
    "keywords": "karakteristik",
    "channels": "kanal penggunaan",
    "vocabulary": "kosakata",
    "off_limit_topics": "topik terlarang",
    "handover": "pemicu eskalasi",
}

REQUIRED = {
    "client.company_name": "Nama Perusahaan / Merek",
    "client.contact_person": "Nama Lengkap Klien",
    "client.contact_email": "Alamat Email Kontak (valid)",
    "persona.persona_name": "Nama Persona",
    "persona.primary_goal": "Tujuan Utama Chatbot",
    "persona.tone_style": "Gaya Bahasa & Tone of Voice",
}

HANDOVER_OPTIONS = {
    "hukum": "on_legal_complaint",
    "nilai besar": "on_high_value_transaction",
    "agen manusia": "on_user_request",
    "gagal paham": "on_repeat_failure_count",
}


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace(":", " ")).strip().lower()


def _text_of(element) -> str:
    """Teks sebuah w:tc / w:p, paragraf dipisah newline."""
    paragraphs = [element] if element.tag == qn("w:p") else element.iter(qn("w:p"))
    lines = []
    for p in paragraphs:
        parts = []
        for node in p.iter():
            if node.tag == qn("w:t"):
                parts.append(node.text or "")
            elif node.tag == qn("w:tab"):
                parts.append("\t")
            elif node.tag == qn("w:br"):
                parts.append("\n")
        lines.append("".join(parts))
    return "\n".join(lines)


def clean(value: str) -> str:
    """Buang placeholder ("[ ..... ]", "[ Contoh: ... ]"), titik pengisi, dan kurung pembungkus."""
    value = value.strip()
    if re.match(r"^\[\s*(contoh|sebutkan)\b.*\]$", value, re.I | re.S):
        return ""
    if value.startswith("[") and value.endswith("]") and value.count("[") == 1:
        value = value[1:-1]
    value = FILLER_RE.sub("", value)
    return re.sub(r"[ \t]+", " ", value).strip()


def split_list(text: str) -> list[str]:
    items = []
    for raw in LIST_SPLIT_RE.split(clean(text)):
        item = clean(BULLET_RE.sub("", raw))
        if item and item not in items:
            items.append(item)
    return items


def checked_options(text: str) -> list[str]:
    """Label opsi yang dicentang dari teks seperti '[X] Ramah   [  ] Formal'."""
    matches = list(CHECKBOX_RE.finditer(text))
    selected = []
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        mark = m.group(1) or m.group(2) or ""
        label = text[m.end():end].strip()
        if mark in CHECKED_MARKS and label:
            selected.append(label)
    return selected


def parse_vocabulary(text: str) -> DosAndDonts:
    result = DosAndDonts()
    bucket = None
    for line in text.split("\n"):
        header = re.match(r"\s*kata yang (dianjurkan|dilarang)\s*:?\s*(.*)", line, re.I)
        if header:
            bucket = result.dos if header.group(1).lower() == "dianjurkan" else result.donts
            line = header.group(2)
        if bucket is not None:
            bucket.extend(i for i in split_list(line) if i not in bucket)
    return result


def parse_off_limit(text: str) -> list[str]:
    lines = text.split("\n")
    if lines and lines[0].strip().lower().startswith("sebutkan"):
        lines = lines[1:]
    return split_list("\n".join(lines))


def parse_handover(text: str) -> HandoverTriggers:
    triggers = HandoverTriggers()
    for label in checked_options(text):
        for needle, field in HANDOVER_OPTIONS.items():
            if needle in label.lower():
                if field == "on_repeat_failure_count":
                    count = re.search(r"(\d+)\s*x", label)
                    triggers.on_repeat_failure_count = int(count.group(1)) if count else 2
                else:
                    setattr(triggers, field, True)
    return triggers


def _label_value_pairs(doc) -> list[tuple[str, str]]:
    pairs = []
    for table in doc.element.body.iter(qn("w:tbl")):
        for row in table.iter(qn("w:tr")):
            cells = row.findall(qn("w:tc"))
            if len(cells) == 2:
                pairs.append((_norm(_text_of(cells[0])), _text_of(cells[1])))
    return pairs


def _find(pairs: list[tuple[str, str]], key: str) -> str:
    needle = LABELS[key]
    for label, value in pairs:
        if needle in label:
            return value
    return ""


def _parse_signature(doc) -> tuple[str, str, str]:
    """Nama / Jabatan / Tanggal dari sel 'Pihak Klien' di lembar tanda tangan."""
    for tc in doc.element.body.iter(qn("w:tc")):
        text = _text_of(tc)
        if _norm(text).startswith("pihak klien"):
            def field(name: str) -> str:
                m = re.search(rf"^\s*{name}\s*:(.*)$", text, re.I | re.M)
                return clean(m.group(1)) if m else ""
            return field("nama"), field("jabatan"), field("tanggal")
    return "", "", ""


def _parse_consent_text(doc) -> str:
    """Poin-poin persetujuan di Bagian 4 (antara judul Bagian 4 dan Bagian 5)."""
    lines, active = [], False
    for p in doc.element.body.iter(qn("w:p")):
        text = _text_of(p).strip()
        upper = text.upper()
        if upper.startswith("BAGIAN 4"):
            active = True
        elif upper.startswith("BAGIAN 5"):
            break
        elif active and text:
            lines.append(text)
    return "\n".join(lines)


def _missing(form: IntakeForm) -> list[str]:
    missing = []
    for path, title in REQUIRED.items():
        section, field = path.split(".")
        value = getattr(getattr(form, section), field)
        if not value or (field == "contact_email" and not EMAIL_RE.match(value)):
            missing.append(title)
    return missing


def parse_docx(source: str | Path | BinaryIO | bytes) -> ParseResult:
    if isinstance(source, bytes):
        source = BytesIO(source)
    doc = Document(source)
    pairs = _label_value_pairs(doc)

    def text(key: str) -> str:
        return clean(_find(pairs, key))

    name, position, signed = _parse_signature(doc)
    form = IntakeForm(
        client=ClientInfo(
            contact_person=text("contact_person"),
            position=text("position"),
            company_name=text("company_name"),
            industry=text("industry"),
            contact_email=text("contact_email"),
            phone=text("phone"),
        ),
        persona=PersonaConfig(
            persona_name=text("persona_name"),
            primary_goal=checked_options(_find(pairs, "primary_goal")),
            tone_style=checked_options(_find(pairs, "tone_style")),
            keywords=split_list(_find(pairs, "keywords")),
            channels=checked_options(_find(pairs, "channels")),
            dos_and_donts=parse_vocabulary(_find(pairs, "vocabulary")),
            off_limit_topics=parse_off_limit(_find(pairs, "off_limit_topics")),
            handover_triggers=parse_handover(_find(pairs, "handover")),
        ),
        consent=ConsentInfo(
            consent_text=_parse_consent_text(doc),
            signer_name=name,
            signer_position=position,
            signed_date=signed,
        ),
    )
    return ParseResult(
        form=form,
        missing_fields=_missing(form),
        consent_given=form.consent.consent_given,
    )
