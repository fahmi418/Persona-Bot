import pytest
from sqlalchemy import select

from engine.db import Message
from engine.emoji import policy_for_persona
from engine.prompt_builder import build_system_prompt
from engine.schemas import CloneProfile, ClientInfo, DosAndDonts, ExampleTurn, IntakeForm, PersonaConfig
from tests.conftest import ADMIN
from tests.test_engine import connect_telegram, consent, tg_say

PROFILE = {
    "owner_name": "Budi Santoso",
    "profession": "Software Engineer dan Content Creator",
    "expertise": "Web Development, AI Product Design",
    "principles": "Praktis, efisien, to-the-point, mengutamakan data tapi tetap empatik",
    "experience": "5 tahun di bidang UX, suka membaca buku filsafat stoikisme",
    "formality": "Santai",
    "sentence_length": "Ringkas, suka variasi kalimat pendek beritme, tidak berbelit-belit",
    "quirks": ["Jujur ya...", "Here's the thing...", "Menurutku..."],
    "emoji_usage": "rare",
    "emoji_note": "Suka pakai tanda kurung untuk catatan sampingan",
    "language": "Bahasa Indonesia santai campuran istilah Inggris teknis",
    "examples": [
        {"user": "Bagaimana cara mengatasi burnout saat kerja?",
         "assistant": "Jujur ya, kalau aku pribadi, kunci pertamanya adalah stop paksain diri."},
        {"user": "Menurutmu mending pilih opsi A atau B?",
         "assistant": "Kalau ditimbang-timbang, opsi A lebih aman di jangka pendek."},
    ],
}
DOS = ["Berikan jawaban yang solutif dan langsung ke poin utama.", "Gunakan bahasa sehari-hari yang wajar."]
DONTS = ['JANGAN gunakan bahasa kaku khas robot (seperti "Berdasarkan pengetahuan saya...").', "JANGAN memberi paragraf panjang tanpa jeda."]


def form(profile=PROFILE, dos=DOS, donts=DONTS, off=()):
    return IntakeForm(
        client=ClientInfo(company_name="PT X", contact_person="B", contact_email="b@x.id"),
        persona=PersonaConfig(
            persona_name="Bud", dos_and_donts=DosAndDonts(dos=list(dos), donts=list(donts)), off_limit_topics=list(off),
            clone_profile=CloneProfile.model_validate(profile) if profile else None,
        ),
    )


def sections(prompt):
    return [line for line in prompt.splitlines() if line.startswith("[") and line.endswith("]")]


# ---------- penyusunan prompt ----------

def test_prompt_follows_the_template_structure():
    prompt = build_system_prompt(form())
    assert sections(prompt) == [
        "[ROLE & IDENTITAS]", "[PROFIL & LATAR BELAKANG]", "[TONE OF VOICE & GAYA BAHASA]",
        "[ATURAN INTERAKSI (DO'S & DON'TS)]", "[CONTOH PERCAKAPAN (FEW-SHOT EXAMPLES)]",
    ]
    assert "Anda adalah AI Clone / Asisten Digital dari Budi Santoso." in prompt
    assert "nada bicara yang persis seperti Budi Santoso." in prompt
    assert "- Profesi/Fokus: Software Engineer dan Content Creator" in prompt
    assert "- Nilai & Prinsip Utama: Praktis, efisien" in prompt
    assert "- Tingkat Formalitas: Santai" in prompt
    assert '- Kata / Frasa Khas (Conversational Quirks): "Jujur ya...", "Here\'s the thing...", "Menurutku..."' in prompt
    assert "- Penggunaan Emoji & Tanda Baca: Jarang memakai emoji; Suka pakai tanda kurung untuk catatan sampingan" in prompt
    assert "- Bahasa: Bahasa Indonesia santai campuran istilah Inggris teknis" in prompt
    assert "- DO:\n  * Berikan jawaban yang solutif" in prompt and "- DON'T:\n  * JANGAN gunakan bahasa kaku" in prompt
    assert 'User: "Bagaimana cara mengatasi burnout saat kerja?"\nAssistant: "Jujur ya, kalau aku pribadi' in prompt


def test_empty_fields_and_sections_are_dropped_not_left_as_placeholders():
    prompt = build_system_prompt(form({"owner_name": "Dina"}, dos=[], donts=[]))
    assert sections(prompt) == ["[ROLE & IDENTITAS]"]
    assert "Dina" in prompt and "[NAMA" not in prompt and "Contoh:" not in prompt

    prompt = build_system_prompt(form({"owner_name": "Dina", "formality": "Formal", "language": "Bahasa baku"}, dos=["Ringkas"], donts=[]))
    assert sections(prompt) == ["[ROLE & IDENTITAS]", "[TONE OF VOICE & GAYA BAHASA]", "[ATURAN INTERAKSI (DO'S & DON'TS)]"]
    assert "- Panjang Kalimat" not in prompt and "- DON'T" not in prompt and "- DO:" in prompt


def test_off_limit_topics_survive_in_clone_mode():
    prompt = build_system_prompt(form(off=["Politik", "SARA"]))
    assert "[BATASAN TOPIK]" in prompt and "Politik, SARA" in prompt


def test_business_template_is_used_without_a_clone_profile_or_owner_name():
    for profile in (None, {}, {"owner_name": "", "profession": "Dev"}):
        prompt = build_system_prompt(form(profile))
        assert prompt.startswith("Kamu adalah Bud, asisten AI resmi dari PT X.") and "[ROLE" not in prompt


# ---------- batas input ----------

@pytest.mark.parametrize("bad", [
    {"owner_name": "x" * 101},
    {"owner_name": "A", "formality": "Sangat formal"},
    {"owner_name": "A", "emoji_usage": "banyak"},
    {"owner_name": "A", "examples": [{"user": "q", "assistant": "a"}] * 9},
    {"owner_name": "A", "examples": [{"user": "", "assistant": "a"}]},
    {"owner_name": "A", "quirks": ["x"] * 16},
    {"owner_name": "A", "quirks": ["x" * 121]},
    {"owner_name": "A", "principles": "x" * 601},
])
def test_profile_limits_are_enforced(api, client_id, bad):
    body = {"client_id": client_id, "persona_name": "Bud", "primary_goal": "g", "tone_style": "t", "clone_profile": bad}
    assert api.post("/api/v1/intake/submit", json=body, headers=ADMIN).status_code == 422


# ---------- API ----------

def submit(api, client_id, profile=PROFILE, **extra):
    body = {
        "client_id": client_id, "persona_name": "Bud", "primary_goal": "Asisten digital", "tone_style": "Santai",
        "dos_and_donts": {"dos": DOS, "donts": DONTS}, "clone_profile": profile, **extra,
    }
    res = api.post("/api/v1/intake/submit", json=body, headers=ADMIN)
    assert res.status_code == 201, res.text
    return res


def test_saved_profile_is_returned_and_used_by_the_bot(api, client_id, engine, llm):
    submit(api, client_id)
    detail = api.get(f"/api/v1/clients/{client_id}", headers=ADMIN).json()["intake"]
    assert detail["clone_profile"]["owner_name"] == "Budi Santoso" and len(detail["clone_profile"]["examples"]) == 2
    assert detail["dos_and_donts"]["dos"] == DOS

    saved = api.get(f"/api/v1/clients/{client_id}/system-prompt", headers=ADMIN).json()["system_prompt"]
    assert saved.startswith("[ROLE & IDENTITAS]\nAnda adalah AI Clone / Asisten Digital dari Budi Santoso.")

    aid = connect_telegram(api, client_id)["id"]
    consent(api, engine, aid)
    tg_say(api, engine, aid, "Halo", 2)
    system = llm.calls[0][0]
    assert system.startswith("[ROLE & IDENTITAS]") and "Budi Santoso" in system
    assert "Aturan Operasional" in system and "asisten AI, bukan manusia" in system  # kejujuran AI tetap berlaku


def test_resubmitting_without_a_profile_returns_to_the_business_template(api, client_id):
    submit(api, client_id)
    submit(api, client_id, profile=None)
    detail = api.get(f"/api/v1/clients/{client_id}", headers=ADMIN).json()["intake"]
    assert detail["clone_profile"] is None
    assert api.get(f"/api/v1/clients/{client_id}/system-prompt", headers=ADMIN).json()["system_prompt"].startswith("Kamu adalah Bud,")


def test_preview_builds_from_a_draft_without_saving(api, client_id):
    before = api.get(f"/api/v1/clients/{client_id}/system-prompt", headers=ADMIN).json()["system_prompt"]
    res = api.post(
        f"/api/v1/clients/{client_id}/system-prompt/preview",
        json={"persona_name": "Bud", "dos_and_donts": {"dos": ["Ringkas"], "donts": []}, "clone_profile": {"owner_name": "Rani", "formality": "Semi-formal"}},
        headers=ADMIN,
    ).json()
    assert res["template"] == "clone" and "dari Rani" in res["system_prompt"] and res["characters"] == len(res["system_prompt"])
    assert "- Tingkat Formalitas: Semi-formal" in res["system_prompt"] and "- DO:\n  * Ringkas" in res["system_prompt"]
    assert api.get(f"/api/v1/clients/{client_id}/system-prompt", headers=ADMIN).json()["system_prompt"] == before


def test_preview_of_an_empty_draft_and_unknown_client(api, client_id):
    res = api.post(f"/api/v1/clients/{client_id}/system-prompt/preview", json={"persona_name": "Bud"}, headers=ADMIN).json()
    assert res["template"] == "bisnis"
    import uuid
    assert api.post(f"/api/v1/clients/{uuid.uuid4()}/system-prompt/preview", json={}, headers=ADMIN).status_code == 404
    assert api.post(f"/api/v1/clients/{client_id}/system-prompt/preview", json={}).status_code == 401
    bad = api.post(f"/api/v1/clients/{client_id}/system-prompt/preview", json={"clone_profile": {"owner_name": "A", "formality": "x"}}, headers=ADMIN)
    assert bad.status_code == 422


# ---------- emoji mengikuti pilihan profil ----------

@pytest.mark.parametrize("usage, expected", [("none", 0), ("rare", 1), ("moderate", 2), ("often", 4)])
def test_emoji_choice_in_profile_sets_the_limit(usage, expected):
    persona = form({"owner_name": "A", "emoji_usage": usage}).persona
    assert policy_for_persona(persona).max_per_reply == expected


def test_without_an_explicit_choice_emoji_follows_the_tone():
    kasual = PersonaConfig(tone_style=["Ramah & Kasual"], clone_profile=CloneProfile(owner_name="A"))
    assert policy_for_persona(kasual).max_per_reply == 3
    assert policy_for_persona(PersonaConfig(tone_style=["Formal"])).max_per_reply == 0


def test_bot_replies_respect_the_profile_emoji_limit(api, client_id, engine, llm):
    submit(api, client_id, profile={**PROFILE, "emoji_usage": "none", "emoji_note": ""})
    aid = connect_telegram(api, client_id)["id"]
    consent(api, engine, aid)
    llm.script = ["Siap kak 😊🙏 ditunggu ya ✨"]
    tg_say(api, engine, aid, "Halo", 2)
    with engine.session() as db:
        reply = db.scalars(select(Message).where(Message.role == "assistant")).all()[-1].content
    assert reply == "Siap kak ditunggu ya"
    assert "Jangan memakai emoji" in llm.calls[0][0]


# ---------- mode personal: tidak ada kata bisnis di pesan bot ----------

def test_profile_needs_only_a_name(api):
    res = api.post("/api/v1/clients", json={"company_name": "Rani"}, headers=ADMIN)
    assert res.status_code == 201
    detail = api.get(f"/api/v1/clients/{res.json()['client_id']}", headers=ADMIN).json()
    assert detail["company_name"] == "Rani" and detail["contact_person"] == "Rani" and detail["contact_email"].endswith("@profil.lokal")
    again = api.post("/api/v1/clients", json={"company_name": "Rani"}, headers=ADMIN)
    assert again.status_code == 201 and again.json()["client_id"] != res.json()["client_id"]  # nama sama boleh, tiap profil unik
    assert api.post("/api/v1/clients", json={"company_name": "  "}, headers=ADMIN).status_code in (201, 422)
    assert api.post("/api/v1/clients", json={"company_name": "A", "contact_email": "bukan-email"}, headers=ADMIN).status_code == 422


def test_consent_and_welcome_say_it_is_an_ai_imitating_the_owner(api, client_id, engine, platforms):
    submit(api, client_id)
    aid = connect_telegram(api, client_id)["id"]
    tg_say(api, engine, aid, "Halo", 1)
    first = platforms.texts("sendMessage")[-1]
    assert "asisten virtual Budi Santoso" in first and "SETUJU" in first and "meniru" not in first
    assert "PT Kopi Nusantara" not in first and "asisten AI dari" not in first
    consent(api, engine, aid, 2)
    assert platforms.texts("sendMessage")[-1] == "Terima kasih! Lanjut ngobrol, mau bahas apa?"


def test_consent_text_when_assistant_name_equals_owner(api, client_id, engine, platforms):
    submit(api, client_id, persona_name="budi santoso")
    aid = connect_telegram(api, client_id)["id"]
    tg_say(api, engine, aid, "Halo", 1)
    assert "Halo! Aku asisten virtual Budi Santoso." in platforms.texts("sendMessage")[-1]


def test_web_widget_consent_uses_the_personal_text(api, client_id):
    submit(api, client_id)
    key = api.post(f"/api/v1/clients/{client_id}/channels", json={"channel": "web"}, headers=ADMIN).json()["external_id"]
    cfg = api.get(f"/api/v1/web/{key}/config").json()
    assert "asisten virtual Budi Santoso" in cfg["consent_text"] and "PT Kopi" not in cfg["consent_text"]


def test_refusal_and_handover_speak_as_the_owner_not_a_company(api, client_id, engine, llm, platforms):
    submit(api, client_id, off_limit_topics=["Politik"], handover_triggers={"on_user_request": True})
    aid = connect_telegram(api, client_id)["id"]
    consent(api, engine, aid)
    tg_say(api, engine, aid, "menurutmu Politik hari ini gimana?", 2)
    refusal = platforms.texts("sendMessage")[-1]
    assert refusal == "Maaf, aku tidak bisa membahas topik itu. Ada hal lain yang bisa kita obrolkan?"
    tg_say(api, engine, aid, "aku mau bicara dengan orangnya langsung", 3)
    handover = platforms.texts("sendMessage")[-1]
    assert handover == "Aku sampaikan ke Budi Santoso ya. Mohon tunggu, nanti dibalas langsung."
    assert llm.calls == []


def test_business_wording_is_unchanged_without_a_clone_profile(api, client_id, engine, platforms):
    aid = connect_telegram(api, client_id)["id"]
    tg_say(api, engine, aid, "Halo", 1)
    assert "asisten AI dari PT Kopi Nusantara" in platforms.texts("sendMessage")[-1]


def test_reference_context_wording_is_neutral(api, client_id, engine, llm):
    submit(api, client_id)
    api.post(f"/api/v1/clients/{client_id}/knowledge/text", json={"title": "Catatan", "text": "Jadwal olahraga pagi setiap Selasa dan Kamis jam enam."}, headers=ADMIN)
    aid = connect_telegram(api, client_id)["id"]
    consent(api, engine, aid)
    tg_say(api, engine, aid, "jadwal olahraga pagi kapan?", 2)
    system = llm.calls[0][0]
    assert "Bahan referensi" in system and "fakta bisnis" not in system and "klien" not in system.lower()


@pytest.mark.parametrize("text, expected", [
    ("aku mau bicara dengan orangnya langsung", True),
    ("pengen ngobrol sama aslinya dong", True),
    ("mana orangnya? aku butuh yang asli", True),
    ("bisa ketemu pemiliknya?", True),
    ("aku mau tau orangnya kayak apa", False),
    ("temanku bilang orangnya baik banget", False),
    ("ceritain dong aslinya gimana awal kariernya", False),
])
def test_asking_for_the_real_person_is_recognised_without_false_alarms(text, expected):
    from engine.guardrails import wants_human

    assert wants_human(text) is expected


@pytest.mark.parametrize("text, expected", [
    ("Saya mau ngobrol sama timnya langsung", True),
    ("bisa diskusi dengan tim ethermind?", True),
    ("tolong hubungkan saya ke team kalian", True),
    ("timnya siapa aja kak?", False),
    ("saya punya tim 5 orang, butuh dashboard", False),
    ("mau bikin aplikasi chat untuk timbangan digital", False),
])
def test_asking_to_talk_to_the_team(text, expected):
    from engine.guardrails import wants_human

    assert wants_human(text) is expected
