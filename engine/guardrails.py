"""Guardrails berbasis aturan: topik terlarang dan pemicu eskalasi.

Ini lapisan cepat dan murah sebelum LLM. Penegakan semantik tetap lewat System Prompt;
pencocokan di sini hanya menangkap frasa yang jelas.
"""

import re

UNDERSTAND_FAIL_MARKER = "[[TIDAK_PAHAM]]"
HIGH_VALUE_MARKER = "[[NILAI_BESAR]]"
LEAD_READY_MARKER = "[[SIAP_DIPROSES]]"

AGREE = {"setuju", "saya setuju", "ya", "iya", "ok", "oke", "yes", "agree", "/setuju", "lanjut"}
DECLINE = {"tidak", "tidak setuju", "tolak", "no", "/tolak", "nggak", "gak", "ga"}
REVOKE = {"/stop", "cabut persetujuan", "hapus data saya"}

_HUMAN_REQUEST = re.compile(
    r"\b(agen manusia|agent manusia|human agent|live agent|customer service|"
    r"talk to (a )?(human|person|agent)|speak (to|with) (a )?(human|person|agent)|real person)\b"
    r"|\b(bicara|ngobrol|bicarakan|hubungi|hubungkan|sambungkan|transfer|minta|mau|ingin|butuh|pengen)\b"
    r".{0,25}\b(manusia|orang asli|cs|admin|operator|petugas|agen|agent|human)\b"
    r"|\b(bicara|ngobrol|ngomong|chat|hubungi|telepon|telpon|ketemu|bertemu)\b.{0,15}"
    r"\b(orangnya|aslinya|yang asli|orang beneran|pemiliknya)\b"
    r"|\bmana\s+(orangnya|aslinya)\b"
    r"|\b(bicara|ngobrol|ngomong|chat|diskusi|konsultasi|hubungi|hubungkan|sambungkan|telepon|telpon|ketemu|meeting)\b"
    r".{0,25}\b(tim|team)(nya)?\b",
    re.I,
)
_LEGAL_OR_ANGRY = re.compile(
    r"\b(pengacara|lawyer|somasi|gugat\w*|menggugat|pengadilan|polisi|lapor(kan)? ke|"
    r"pidana|perdata|ylki|bpsk|penipu\w*|menipu|tipu\w*|sue|legal action|"
    r"bajingan|anjing|bangsat|sampah|muak|marah banget|kecewa berat)\b",
    re.I,
)


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower()).strip(" .!")


def match_off_limit(text: str, topics: list[str]) -> str | None:
    lowered = text.lower()
    for topic in topics:
        phrase = topic.strip().lower()
        if phrase and re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", lowered):
            return topic
    return None


def wants_human(text: str) -> bool:
    return bool(_HUMAN_REQUEST.search(text))


def is_legal_or_angry(text: str) -> bool:
    return bool(_LEGAL_OR_ANGRY.search(text))


def strip_markers(text: str) -> tuple[str, set[str]]:
    found = {m for m in (UNDERSTAND_FAIL_MARKER, HIGH_VALUE_MARKER, LEAD_READY_MARKER) if m in text}
    for m in found:
        text = text.replace(m, "")
    return text.strip(), found
