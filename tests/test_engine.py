import hashlib
import hmac
import json
import uuid
from datetime import timedelta

from sqlalchemy import select

from engine.db import ConsentLog, Conversation, Message, as_utc, utcnow
from engine.llm import LLMError
from engine.guardrails import match_off_limit, wants_human
from engine.channels.base import chunk_text
from tests.conftest import ADMIN, APP_SECRET


# ---------- helpers ----------

def connect_telegram(api, client_id) -> dict:
    res = api.post(
        f"/api/v1/clients/{client_id}/channels",
        json={"channel": "telegram", "credentials": {"bot_token": "123:abc"}},
        headers=ADMIN,
    )
    assert res.status_code == 201, res.text
    return res.json()


def tg_secret(engine, account_id) -> str:
    from engine.db import ChannelAccount

    with engine.session() as db:
        return engine.box.decrypt(db.get(ChannelAccount, uuid.UUID(account_id)).credentials_enc)["webhook_secret"]


def tg_say(api, engine, account_id, text, update_id, chat=555):
    body = {"update_id": update_id, "message": {"message_id": 1, "text": text, "chat": {"id": chat, "type": "private"}, "from": {"id": chat, "is_bot": False}}}
    return api.post(
        f"/webhooks/telegram/{account_id}",
        json=body,
        headers={"x-telegram-bot-api-secret-token": tg_secret(engine, account_id)},
    )


def consent(api, engine, account_id, update_id=1):
    tg_say(api, engine, account_id, "SETUJU", update_id)


def sign(body: bytes, secret=APP_SECRET) -> dict:
    return {"x-hub-signature-256": "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()}


# ---------- Telegram ----------

def test_telegram_connect_verifies_token_and_registers_webhook(api, client_id, platforms):
    acct = connect_telegram(api, client_id)
    assert acct["external_id"] == "777" and acct["label"] == "@kopi_bot"
    assert acct["webhook"]["registered"] is True
    hook = platforms.sent("setWebhook")[0]
    assert hook["url"] == f"https://bot.example.com/webhooks/telegram/{acct['id']}"
    assert hook["secret_token"]


def test_telegram_bad_token_rejected_and_nothing_saved(api, client_id):
    res = api.post(
        f"/api/v1/clients/{client_id}/channels",
        json={"channel": "telegram", "credentials": {"bot_token": "badtoken"}},
        headers=ADMIN,
    )
    assert res.status_code == 400
    assert api.get(f"/api/v1/clients/{client_id}/channels", headers=ADMIN).json() == []


def test_telegram_requires_secret_header(api, client_id, engine):
    acct = connect_telegram(api, client_id)
    res = api.post(f"/webhooks/telegram/{acct['id']}", json={"update_id": 1}, headers={"x-telegram-bot-api-secret-token": "salah"})
    assert res.status_code == 403


def test_telegram_consent_then_chat(api, client_id, engine, llm, platforms):
    acct = connect_telegram(api, client_id)
    aid = acct["id"]

    tg_say(api, engine, aid, "Halo", 1)
    assert "Balas SETUJU" in platforms.texts("sendMessage")[-1]
    assert llm.calls == []

    consent(api, engine, aid, 2)
    with engine.session() as db:
        log = db.scalars(select(ConsentLog)).one()
        assert log.consent_given and log.end_user_id == "telegram:555"
        assert not db.scalars(select(Message)).all()

    llm.script = ["Kopi kami ada 3 varian, kak!"]
    tg_say(api, engine, aid, "Ada kopi apa aja?", 3)
    assert platforms.texts("sendMessage")[-1] == "Kopi kami ada 3 varian, kak!"
    system, messages = llm.calls[0]
    assert system.startswith("Kamu adalah Sabrina, asisten AI resmi dari PT Kopi Nusantara.")
    assert "[[TIDAK_PAHAM]]" in system
    assert messages == [{"role": "user", "content": "Ada kopi apa aja?"}]


def test_history_is_sent_to_llm(api, client_id, engine, llm):
    aid = connect_telegram(api, client_id)["id"]
    consent(api, engine, aid)
    llm.script = ["Jawaban satu", "Jawaban dua"]
    tg_say(api, engine, aid, "pertanyaan satu", 2)
    tg_say(api, engine, aid, "pertanyaan dua", 3)
    roles = [m["role"] for m in llm.calls[1][1]]
    assert roles == ["user", "assistant", "user"]


def test_duplicate_update_is_ignored(api, client_id, engine, llm):
    aid = connect_telegram(api, client_id)["id"]
    consent(api, engine, aid)
    tg_say(api, engine, aid, "Halo", 9)
    tg_say(api, engine, aid, "Halo", 9)
    assert len(llm.calls) == 1


def test_decline_consent_stores_nothing(api, client_id, engine, llm, platforms):
    aid = connect_telegram(api, client_id)["id"]
    tg_say(api, engine, aid, "tidak", 1)
    tg_say(api, engine, aid, "Halo", 2)
    with engine.session() as db:
        assert [c.consent_given for c in db.scalars(select(ConsentLog))] == [False]
        assert not db.scalars(select(Message)).all()
    assert llm.calls == []


def test_revoke_consent_closes_conversation(api, client_id, engine, llm):
    aid = connect_telegram(api, client_id)["id"]
    consent(api, engine, aid)
    tg_say(api, engine, aid, "Halo", 2)
    tg_say(api, engine, aid, "/stop", 3)
    with engine.session() as db:
        assert db.scalars(select(Conversation)).one().status == "closed"
        assert [c.consent_given for c in db.scalars(select(ConsentLog).order_by(ConsentLog.timestamp))] == [True, False]


def test_non_text_gets_a_note(api, client_id, engine, platforms):
    aid = connect_telegram(api, client_id)["id"]
    body = {"update_id": 5, "message": {"message_id": 1, "sticker": {"file_id": "s1"}, "chat": {"id": 555, "type": "private"}, "from": {"id": 555, "is_bot": False}}}
    api.post(f"/webhooks/telegram/{aid}", json=body, headers={"x-telegram-bot-api-secret-token": tg_secret(engine, aid)})
    assert "pesan teks" in platforms.texts("sendMessage")[-1]


def test_group_chats_are_ignored(api, client_id, engine, llm, platforms):
    aid = connect_telegram(api, client_id)["id"]
    body = {"update_id": 5, "message": {"message_id": 1, "text": "hi", "chat": {"id": -100, "type": "supergroup"}, "from": {"id": 1, "is_bot": False}}}
    api.post(f"/webhooks/telegram/{aid}", json=body, headers={"x-telegram-bot-api-secret-token": tg_secret(engine, aid)})
    assert platforms.sent("sendMessage") == [] and llm.calls == []


# ---------- guardrails & eskalasi ----------

def test_off_limit_topic_blocks_llm(api, client_id, engine, llm, platforms):
    aid = connect_telegram(api, client_id)["id"]
    consent(api, engine, aid)
    tg_say(api, engine, aid, "Menurutmu partai politik mana yang bagus? soal Politik", 2)
    assert llm.calls == []
    assert "tidak bisa membahas topik itu" in platforms.texts("sendMessage")[-1]


def test_user_request_escalates_and_agent_can_reply(api, client_id, engine, llm, platforms):
    aid = connect_telegram(api, client_id)["id"]
    consent(api, engine, aid)
    tg_say(api, engine, aid, "Saya mau bicara dengan agen manusia", 2)
    assert llm.calls == []
    assert "Aku hubungkan kamu dengan tim PT Kopi Nusantara" in platforms.texts("sendMessage")[-1]

    convs = api.get("/api/v1/conversations", headers=ADMIN).json()
    assert len(convs) == 1 and convs[0]["handover_reason"] == "user_request"
    cid = convs[0]["id"]

    # pesan user berikutnya tidak dijawab bot
    n = len(platforms.sent("sendMessage"))
    tg_say(api, engine, aid, "halo? ada orang?", 3)
    assert len(platforms.sent("sendMessage")) == n and llm.calls == []

    res = api.post(f"/api/v1/conversations/{cid}/reply", json={"text": "Halo kak, saya Dina dari tim CS."}, headers=ADMIN)
    assert res.status_code == 200
    assert platforms.texts("sendMessage")[-1] == "Halo kak, saya Dina dari tim CS."
    assert platforms.sent("sendMessage")[-1]["chat_id"] == "555"

    msgs = api.get(f"/api/v1/conversations/{cid}/messages", headers=ADMIN).json()
    assert msgs[-1]["source"] == "human"

    assert api.post(f"/api/v1/conversations/{cid}/resolve", json={"action": "resume_bot"}, headers=ADMIN).json() == {"status": "active_bot"}
    tg_say(api, engine, aid, "terima kasih", 4)
    assert len(llm.calls) == 1


def test_agent_cannot_reply_to_non_escalated(api, client_id, engine):
    aid = connect_telegram(api, client_id)["id"]
    consent(api, engine, aid)
    tg_say(api, engine, aid, "Halo", 2)
    with engine.session() as db:
        cid = db.scalars(select(Conversation.id)).one()
    assert api.post(f"/api/v1/conversations/{cid}/reply", json={"text": "x"}, headers=ADMIN).status_code == 409


def test_legal_complaint_escalates(api, client_id, engine, llm):
    aid = connect_telegram(api, client_id)["id"]
    consent(api, engine, aid)
    tg_say(api, engine, aid, "Saya akan lapor ke pengacara, ini penipuan!", 2)
    assert llm.calls == []
    assert api.get("/api/v1/conversations", headers=ADMIN).json()[0]["handover_reason"] == "legal_or_negative"


def test_repeat_failure_escalates_on_second_miss(api, client_id, engine, llm, platforms):
    aid = connect_telegram(api, client_id)["id"]
    consent(api, engine, aid)
    llm.script = ["Maaf, aku belum tahu soal itu. [[TIDAK_PAHAM]]", "Maaf lagi, aku tidak paham. [[TIDAK_PAHAM]]"]
    tg_say(api, engine, aid, "tanya aneh 1", 2)
    assert platforms.texts("sendMessage")[-1] == "Maaf, aku belum tahu soal itu."
    assert api.get("/api/v1/conversations", headers=ADMIN).json() == []
    tg_say(api, engine, aid, "tanya aneh 2", 3)
    texts = platforms.texts("sendMessage")
    assert texts[-2] == "Maaf lagi, aku tidak paham." and "Aku hubungkan" in texts[-1]
    assert api.get("/api/v1/conversations", headers=ADMIN).json()[0]["handover_reason"] == "repeat_failure"


def test_success_resets_failure_count(api, client_id, engine, llm):
    aid = connect_telegram(api, client_id)["id"]
    consent(api, engine, aid)
    llm.script = ["Hmm [[TIDAK_PAHAM]]", "Oke, ini jawabannya.", "Hmm lagi [[TIDAK_PAHAM]]"]
    for i in range(3):
        tg_say(api, engine, aid, f"pesan {i}", 2 + i)
    assert api.get("/api/v1/conversations", headers=ADMIN).json() == []


def test_llm_outage_apologises_and_escalates_after_repeat(api, client_id, engine, llm, platforms):
    aid = connect_telegram(api, client_id)["id"]
    consent(api, engine, aid)
    llm.script = [LLMError("down"), LLMError("down")]
    tg_say(api, engine, aid, "halo", 2)
    assert "kendala" in platforms.texts("sendMessage")[-1]
    tg_say(api, engine, aid, "halo lagi", 3)
    assert api.get("/api/v1/conversations", headers=ADMIN).json()[0]["handover_reason"] == "repeat_failure"


def test_rate_limit(api, client_id, engine, llm):
    aid = connect_telegram(api, client_id)["id"]
    consent(api, engine, aid)
    object.__setattr__(engine.settings, "rate_limit_per_minute", 3)
    for i in range(6):
        tg_say(api, engine, aid, f"p{i}", 10 + i)
    assert len(llm.calls) <= 3


# ---------- Meta ----------

def connect_instagram(api, client_id):
    res = api.post(
        f"/api/v1/clients/{client_id}/channels",
        json={"channel": "instagram", "credentials": {"access_token": "IGTOKEN"}},
        headers=ADMIN,
    )
    assert res.status_code == 201, res.text
    return res.json()


def ig_event(text="Halo", mid="m1", sender="u42", echo=False):
    message = {"mid": mid, "text": text}
    if echo:
        message["is_echo"] = True
    return {"object": "instagram", "entry": [{"id": "1784", "time": 1, "messaging": [{"sender": {"id": sender}, "recipient": {"id": "1784"}, "timestamp": 1, "message": message}]}]}


def post_meta(api, payload, headers=None):
    body = json.dumps(payload).encode()
    return api.post("/webhooks/meta", content=body, headers={"content-type": "application/json", **(headers if headers is not None else sign(body))})


def test_meta_verification_handshake(api):
    ok = api.get("/webhooks/meta", params={"hub.mode": "subscribe", "hub.verify_token": "vt", "hub.challenge": "12345"})
    assert ok.status_code == 200 and ok.text == "12345"
    bad = api.get("/webhooks/meta", params={"hub.mode": "subscribe", "hub.verify_token": "x", "hub.challenge": "1"})
    assert bad.status_code == 403


def test_instagram_connect_and_conversation(api, client_id, platforms, llm):
    acct = connect_instagram(api, client_id)
    assert acct["external_id"] == "1784" and acct["label"] == "@kopi.id"

    assert post_meta(api, ig_event("Halo", "m1")).status_code == 200
    sent = [r for r in platforms.requests if r.method == "POST" and "graph.instagram.com" in str(r.url)]
    assert str(sent[-1].url).endswith("/me/messages")
    assert sent[-1].headers["authorization"] == "Bearer IGTOKEN"
    body = json.loads(sent[-1].content)
    assert body["recipient"] == {"id": "u42"} and "Balas SETUJU" in body["message"]["text"]

    post_meta(api, ig_event("SETUJU", "m2"))
    llm.script = ["Halo kak, ada yang bisa dibantu?"]
    post_meta(api, ig_event("Halo", "m3"))
    assert platforms.texts("graph.instagram.com")[-1] == "Halo kak, ada yang bisa dibantu?"


def test_instagram_rejects_bad_signature(api, client_id, platforms):
    connect_instagram(api, client_id)
    res = post_meta(api, ig_event(), headers=sign(b"lain"))
    assert res.status_code == 403
    assert post_meta(api, ig_event(), headers={}).status_code == 403
    assert platforms.sent("graph.instagram.com") == []


def test_instagram_ignores_echo_and_unknown_accounts(api, client_id, platforms):
    connect_instagram(api, client_id)
    post_meta(api, ig_event(echo=True, mid="e1"))
    unknown = ig_event(mid="m9")
    unknown["entry"][0]["id"] = "999"
    post_meta(api, unknown)
    assert platforms.sent("graph.instagram.com") == []


def test_instagram_long_reply_is_chunked(api, client_id, platforms, llm):
    connect_instagram(api, client_id)
    post_meta(api, ig_event("SETUJU", "m1"))
    llm.script = ["kata " * 400]
    post_meta(api, ig_event("panjang", "m2"))
    chunks = [t for t in platforms.texts("graph.instagram.com")[1:]]
    assert len(chunks) >= 2 and all(len(c.encode()) <= 950 for c in chunks)


def test_whatsapp_flow(api, client_id, platforms, llm):
    res = api.post(
        f"/api/v1/clients/{client_id}/channels",
        json={"channel": "whatsapp", "credentials": {"access_token": "WATOKEN", "phone_number_id": "5550001"}},
        headers=ADMIN,
    )
    assert res.status_code == 201 and res.json()["external_id"] == "5550001"

    def wa(text, wid):
        return {"object": "whatsapp_business_account", "entry": [{"id": "WABA", "changes": [{"field": "messages", "value": {
            "metadata": {"phone_number_id": "5550001"},
            "messages": [{"from": "628111", "id": wid, "type": "text", "text": {"body": text}}]}}]}]}

    post_meta(api, wa("SETUJU", "w1"))
    llm.script = ["Siap kak!"]
    post_meta(api, wa("Halo", "w2"))
    last = [r for r in platforms.requests if r.method == "POST" and "5550001/messages" in str(r.url)][-1]
    assert json.loads(last.content) == {"messaging_product": "whatsapp", "to": "628111", "type": "text", "text": {"body": "Siap kak!"}}
    assert last.headers["authorization"] == "Bearer WATOKEN"


def test_messenger_flow(api, client_id, platforms, llm):
    res = api.post(f"/api/v1/clients/{client_id}/channels", json={"channel": "messenger", "credentials": {"access_token": "PAGETOKEN"}}, headers=ADMIN)
    assert res.json()["external_id"] == "9001"
    payload = {"object": "page", "entry": [{"id": "9001", "messaging": [{"sender": {"id": "psid1"}, "message": {"mid": "mm1", "text": "SETUJU"}}]}]}
    post_meta(api, payload)
    req = [r for r in platforms.requests if r.method == "POST" and "graph.facebook.com" in str(r.url)][-1]
    assert "access_token=PAGETOKEN" in str(req.url)
    assert json.loads(req.content)["recipient"] == {"id": "psid1"}


def test_per_account_app_secret_is_accepted(api, client_id):
    res = api.post(
        f"/api/v1/clients/{client_id}/channels",
        json={"channel": "instagram", "credentials": {"access_token": "T", "app_secret": "klien-secret"}},
        headers=ADMIN,
    )
    assert res.status_code == 201
    body = json.dumps(ig_event("Halo", "z1")).encode()
    ok = api.post("/webhooks/meta", content=body, headers={"content-type": "application/json", **sign(body, "klien-secret")})
    assert ok.status_code == 200


# ---------- web widget ----------

def test_web_widget_consent_logs_ip_and_chat(api, client_id, engine, llm):
    web = api.post(f"/api/v1/clients/{client_id}/channels", json={"channel": "web"}, headers=ADMIN).json()
    key, user = web["external_id"], "visitor-abcdef12"

    cfg = api.get(f"/api/v1/web/{key}/config").json()
    assert cfg["persona_name"] == "Sabrina" and "SETUJU" in cfg["consent_text"]

    blocked = api.post(f"/api/v1/web/{key}/chat", json={"end_user_id": user, "message": "Halo"}).json()
    assert "Balas SETUJU" in blocked["replies"][0] and llm.calls == []

    api.post(f"/api/v1/web/{key}/consent", json={"end_user_id": user, "agreed": True}, headers={"x-forwarded-for": "203.0.113.9"})
    with engine.session() as db:
        log = db.scalars(select(ConsentLog)).one()
        assert log.ip_address == "203.0.113.9" and log.end_user_id == f"web:{user}"

    llm.script = ["Selamat datang!"]
    res = api.post(f"/api/v1/web/{key}/chat", json={"end_user_id": user, "message": "Halo"}).json()
    assert res == {"replies": ["Selamat datang!"], "typing_ms": [0], "escalated": False}


def test_web_widget_agent_reply_polling(api, client_id, engine):
    web = api.post(f"/api/v1/clients/{client_id}/channels", json={"channel": "web"}, headers=ADMIN).json()
    key, user = web["external_id"], "visitor-abcdef12"
    api.post(f"/api/v1/web/{key}/consent", json={"end_user_id": user, "agreed": True})
    res = api.post(f"/api/v1/web/{key}/chat", json={"end_user_id": user, "message": "mau bicara dengan CS"}).json()
    assert res["escalated"] is True
    cid = api.get("/api/v1/conversations", headers=ADMIN).json()[0]["id"]
    api.post(f"/api/v1/conversations/{cid}/reply", json={"text": "Halo, ini manusia"}, headers=ADMIN)
    polled = api.get(f"/api/v1/web/{key}/messages", params={"end_user_id": user}).json()
    assert [m["content"] for m in polled] == ["Halo, ini manusia"]


def test_web_rejects_bad_user_id(api, client_id):
    web = api.post(f"/api/v1/clients/{client_id}/channels", json={"channel": "web"}, headers=ADMIN).json()
    res = api.post(f"/api/v1/web/{web['external_id']}/chat", json={"end_user_id": "x", "message": "hi"})
    assert res.status_code == 422


# ---------- sesi, memori, erasure ----------

def test_idle_session_is_summarised_and_summary_reused(api, client_id, engine, llm):
    aid = connect_telegram(api, client_id)["id"]
    consent(api, engine, aid)
    tg_say(api, engine, aid, "Halo, mau tanya kopi", 2)
    with engine.session() as db:
        conv = db.scalars(select(Conversation)).one()
        conv.updated_at = utcnow() - timedelta(minutes=45)
        cid = conv.id

    llm.script = ["Pengguna bertanya soal kopi; sudah dijawab."]
    assert engine.close_idle_sessions() == 1
    with engine.session() as db:
        conv = db.get(Conversation, cid)
        assert conv.status == "closed" and conv.session_summary == "Pengguna bertanya soal kopi; sudah dijawab."
    assert engine.store.window(str(cid)) == []
    assert engine.close_idle_sessions() == 0

    tg_say(api, engine, aid, "Halo lagi", 3)
    assert "Pengguna bertanya soal kopi; sudah dijawab." in llm.calls[-1][0]
    with engine.session() as db:
        assert len(db.scalars(select(Conversation)).all()) == 2


def test_recent_session_is_not_closed(api, client_id, engine):
    aid = connect_telegram(api, client_id)["id"]
    consent(api, engine, aid)
    tg_say(api, engine, aid, "Halo", 2)
    assert engine.close_idle_sessions() == 0


def test_window_is_rebuilt_from_db_after_cache_loss(api, client_id, engine, llm):
    aid = connect_telegram(api, client_id)["id"]
    consent(api, engine, aid)
    llm.script = ["jawab 1", "jawab 2"]
    tg_say(api, engine, aid, "satu", 2)
    with engine.session() as db:
        engine.store.clear(str(db.scalars(select(Conversation.id)).one()))
    tg_say(api, engine, aid, "dua", 3)
    assert [m["content"] for m in llm.calls[1][1]] == ["satu", "jawab 1", "dua"]


def test_window_is_limited(engine):
    for i in range(30):
        engine.store.append("c", "user", str(i), engine.settings.window_size)
    w = engine.store.window("c")
    assert len(w) == 20 and w[0]["content"] == "10"


def test_end_user_erasure(api, client_id, engine):
    aid = connect_telegram(api, client_id)["id"]
    consent(api, engine, aid)
    tg_say(api, engine, aid, "Halo", 2)
    res = api.delete(f"/api/v1/clients/{client_id}/end-users/telegram:555", headers=ADMIN)
    assert res.json()["conversations"] == 1 and res.json()["consent_logs"] == 1
    with engine.session() as db:
        assert not db.scalars(select(Conversation)).all()
        assert not db.scalars(select(Message)).all()
        assert not db.scalars(select(ConsentLog)).all()


def test_delete_client_removes_everything(api, client_id, engine):
    aid = connect_telegram(api, client_id)["id"]
    consent(api, engine, aid)
    tg_say(api, engine, aid, "Halo", 2)
    secret = tg_secret(engine, aid)
    assert api.delete(f"/api/v1/clients/{client_id}", headers=ADMIN).json()["deleted"] is True
    res = api.post(f"/webhooks/telegram/{aid}", json={"update_id": 3}, headers={"x-telegram-bot-api-secret-token": secret})
    assert res.status_code == 404
    with engine.session() as db:
        assert not db.scalars(select(Message)).all() and not db.scalars(select(ConsentLog)).all()


def test_credentials_are_encrypted_at_rest(tmp_path):
    from cryptography.fernet import Fernet
    from engine.security import SecretBox

    box = SecretBox(Fernet.generate_key().decode())
    stored = box.encrypt({"bot_token": "123:secret"})
    assert stored.startswith("enc:") and "secret" not in stored
    assert box.decrypt(stored) == {"bot_token": "123:secret"}


# ---------- admin / intake ----------

def test_admin_endpoints_require_key(api, client_id):
    assert api.get("/api/v1/conversations").status_code == 401
    assert api.get("/api/v1/conversations", headers={"x-api-key": "salah"}).status_code == 401


def test_admin_fails_closed_without_configured_key(llm):
    from fastapi.testclient import TestClient
    from engine.app import create_app
    from engine.config import Settings

    app = create_app(Settings(database_url="sqlite://", idle_sweeper=False), llm=llm)
    with TestClient(app) as c:
        assert c.get("/api/v1/conversations", headers={"x-api-key": ""}).status_code == 503


def test_submit_prd_payload(api, client_id):
    payload = {
        "client_id": client_id,
        "persona_name": "Mita",
        "primary_goal": "Customer Support & Product Inquiry",
        "tone_style": "Ramah, Kasual, Empatis",
        "keywords": ["Cepat", "Solutif"],
        "dos_and_donts": {"dos": ["Gunakan salam hangat"], "donts": ["Jangan berjanji"]},
        "off_limit_topics": ["Politik"],
        "handover_triggers": {"on_legal_complaint": True, "on_repeat_failure_count": 2, "on_user_request": True},
    }
    assert api.post("/api/v1/intake/submit", json=payload, headers=ADMIN).status_code == 201
    prompt = api.get(f"/api/v1/clients/{client_id}/system-prompt", headers=ADMIN).json()["system_prompt"]
    assert prompt.startswith("Kamu adalah Mita,") and "Customer Support & Product Inquiry" in prompt
    assert api.post("/api/v1/intake/submit", json={**payload, "client_id": str(uuid.uuid4())}, headers=ADMIN).status_code == 404


def test_new_intake_replaces_active_persona(api, client_id):
    data = {"client_id": client_id, "persona_name": "Mita", "primary_goal": ["Sales"], "tone_style": ["Formal"]}
    api.post("/api/v1/intake/submit", json=data, headers=ADMIN)
    prompt = api.get(f"/api/v1/clients/{client_id}/system-prompt", headers=ADMIN).json()["system_prompt"]
    assert "Kamu adalah Mita" in prompt


def test_upload_blank_template_is_rejected(api):
    from tests.test_docx_parser import TEMPLATE

    res = api.post("/api/v1/intake/upload-docx", files={"file": ("f.docx", TEMPLATE.read_bytes())}, headers=ADMIN)
    assert res.status_code == 422 and len(res.json()["detail"]["missing_fields"]) == 6


def test_reupload_same_email_updates_client(api, client_id):
    from tests.test_docx_parser import FILLED, SIGNATURE, fill

    data = fill({**FILLED, "nama persona": "Aisyah"}, SIGNATURE)
    again = api.post("/api/v1/intake/upload-docx", files={"file": ("f.docx", data)}, headers=ADMIN)
    assert again.json()["client_id"] == client_id
    prompt = api.get(f"/api/v1/clients/{client_id}/system-prompt", headers=ADMIN).json()["system_prompt"]
    assert "Kamu adalah Aisyah" in prompt


def test_duplicate_channel_conflicts(api, client_id):
    connect_instagram(api, client_id)
    res = api.post(f"/api/v1/clients/{client_id}/channels", json={"channel": "instagram", "credentials": {"access_token": "T"}}, headers=ADMIN)
    assert res.status_code == 409


# ---------- unit ----------

def test_off_limit_matching_is_phrase_based():
    assert match_off_limit("soal isu hukum dong", ["Isu Hukum"]) == "Isu Hukum"
    assert match_off_limit("politikus", ["Politik"]) is None
    assert match_off_limit("ngobrol soal SARA", ["SARA"]) == "SARA"


def test_human_request_detection():
    assert wants_human("tolong sambungkan ke CS")
    assert wants_human("I want to talk to a human")
    assert not wants_human("Kopi apa yang paling enak?")
    assert not wants_human("jam buka admin gedung berapa")


def test_chunk_text_respects_byte_limit():
    parts = chunk_text("halo dunia. " * 300, 100)
    assert all(len(p.encode()) <= 100 for p in parts) and "".join(parts).replace(" ", "")


def test_web_tools_are_offered_to_the_llm(api, client_id, engine, llm):
    aid = connect_telegram(api, client_id)["id"]
    consent(api, engine, aid)
    tg_say(api, engine, aid, "Halo", 2)
    assert "web_search" in llm.calls[0][0] and "tidak tepercaya" in llm.calls[0][0]
    assert engine.tools is not None
