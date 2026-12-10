from io import BytesIO
from pathlib import Path

import pytest
from docx import Document
from fastapi.testclient import TestClient

from engine.app import create_app
from engine.config import Settings
from engine.docx_parser import checked_options, parse_docx
from engine.prompt_builder import build_system_prompt

TEMPLATE = Path(__file__).parent.parent / "formulir-data-klien-persetujuan.docx"


def set_cell(cell, text: str) -> None:
    paragraphs = cell.paragraphs
    lines = text.split("\n")
    for p, line in zip(paragraphs, lines):
        for run in p.runs[1:]:
            run._r.getparent().remove(run._r)
        if p.runs:
            p.runs[0].text = line
        else:
            p.add_run(line)
    for line in lines[len(paragraphs):]:
        cell.add_paragraph(line)


def fill(replacements: dict[str, str], signature: str | None = None) -> bytes:
    doc = Document(TEMPLATE)
    for table in doc.tables:
        for row in table.rows:
            label = row.cells[0].text.strip().lower()
            for key, value in replacements.items():
                if key in label:
                    set_cell(row.cells[1], value)
    if signature is not None:
        doc.tables[-1].rows[0].cells[0].text = signature
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


FILLED = {
    "nama lengkap klien": "[ Budi Santoso ]",
    "jabatan / posisi": "Head of CX",
    "nama perusahaan": "PT Kopi Nusantara",
    "sektor industri": "F&B",
    "alamat email": "budi@kopinusantara.co.id",
    "nomor telepon": "081234567890",
    "nama persona": "Sabrina",
    "tujuan utama": "[X] Customer Support   [  ] Sales / Lead Gen   [x] Internal Assistant",
    "gaya bahasa": "[  ] Formal & Profesional   [X] Ramah & Kasual   [X] Empatis & Edukatif",
    "karakteristik": "Cepat, Solutif; Empatis",
    "kanal penggunaan": "[X] WhatsApp   [X] Website Live Chat   [  ] Instagram / Social Media   [  ] API/App",
    "kosakata": (
        "Kata yang dianjurkan: kak, siap dibantu, dengan senang hati\n"
        "Kata yang dilarang: gak tau, pokoknya"
    ),
    "topik terlarang": (
        "Sebutkan isu/topik yang dilarang dibahas oleh AI:\n"
        "Politik, Isu Hukum\n- SARA\n- Strategi Internal Perusahaan"
    ),
    "pemicu eskalasi": (
        "[X] Komplain sensitif / klaim hukum   [  ] Transaksi nilai besar\n"
        "[X] Pengguna minta agen manusia   [X] Gagal paham 2x berturut-turut"
    ),
}

SIGNATURE = (
    "Pihak Klien (Pemberi Data & Persetujuan):\n\n\n\n"
    "_____________________________________\n"
    "Nama: Budi Santoso\nJabatan: Head of CX\nTanggal: 23 Oktober 2026"
)


@pytest.fixture
def result():
    return parse_docx(fill(FILLED, SIGNATURE))


def test_client_fields(result):
    c = result.form.client
    assert c.contact_person == "Budi Santoso"
    assert c.position == "Head of CX"
    assert c.company_name == "PT Kopi Nusantara"
    assert c.industry == "F&B"
    assert c.contact_email == "budi@kopinusantara.co.id"
    assert c.phone == "081234567890"


def test_persona_fields(result):
    p = result.form.persona
    assert p.persona_name == "Sabrina"
    assert p.primary_goal == ["Customer Support", "Internal Assistant"]
    assert p.tone_style == ["Ramah & Kasual", "Empatis & Edukatif"]
    assert p.keywords == ["Cepat", "Solutif", "Empatis"]
    assert p.channels == ["WhatsApp", "Website Live Chat"]


def test_guardrails(result):
    p = result.form.persona
    assert p.dos_and_donts.dos == ["kak", "siap dibantu", "dengan senang hati"]
    assert p.dos_and_donts.donts == ["gak tau", "pokoknya"]
    assert p.off_limit_topics == ["Politik", "Isu Hukum", "SARA", "Strategi Internal Perusahaan"]
    h = p.handover_triggers
    assert (h.on_legal_complaint, h.on_high_value_transaction, h.on_user_request) == (True, False, True)
    assert h.on_repeat_failure_count == 2


def test_consent(result):
    assert result.consent_given
    assert result.form.consent.signer_name == "Budi Santoso"
    assert result.form.consent.signed_date == "23 Oktober 2026"
    assert "Tujuan Pengolahan Data" in result.form.consent.consent_text
    assert result.ready


def test_blank_template_reports_everything_missing():
    result = parse_docx(TEMPLATE)
    assert not result.ready
    assert not result.consent_given
    assert len(result.missing_fields) == 6
    p = result.form.persona
    assert p.keywords == [] and p.off_limit_topics == []
    assert p.dos_and_donts.dos == [] and p.dos_and_donts.donts == []
    assert p.handover_triggers.on_repeat_failure_count == 0


def test_invalid_email_flagged():
    data = fill({**FILLED, "alamat email": "bukan-email"}, SIGNATURE)
    assert "Alamat Email Kontak (valid)" in parse_docx(data).missing_fields


def test_checkbox_glyph_variants():
    assert checked_options("☑ A   ☐ B   [✓] C   [ ] D") == ["A", "C"]


def test_system_prompt(result):
    prompt = build_system_prompt(result.form)
    assert prompt.startswith("Kamu adalah Sabrina, asisten AI resmi dari PT Kopi Nusantara.")
    assert "Tujuan utama kamu: Customer Support, Internal Assistant." in prompt
    assert "Topik Terlarang: Politik, Isu Hukum, SARA, Strategi Internal Perusahaan" in prompt


def make_client():
    app = create_app(Settings(database_url="sqlite://", admin_api_key="adm", idle_sweeper=False), llm=None)
    return TestClient(app, headers={"x-api-key": "adm"})


def test_api_roundtrip():
    client = make_client()
    data = fill(FILLED, SIGNATURE)
    res = client.post("/api/v1/intake/parse-docx", files={"file": ("form.docx", data)})
    body = res.json()
    assert res.status_code == 200
    assert body["ready"] is True
    assert body["form"]["persona"]["persona_name"] == "Sabrina"
    assert "Sabrina" in body["system_prompt"]


def test_api_rejects_non_docx():
    client = make_client()
    assert client.post("/api/v1/intake/parse-docx", files={"file": ("a.txt", b"x")}).status_code == 400
    assert client.post("/api/v1/intake/parse-docx", files={"file": ("a.docx", b"x")}).status_code == 400
