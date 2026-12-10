import json
import random

import pytest
from fastapi.testclient import TestClient

from engine.humanize import humanize, split_bubbles
from tests.conftest import ADMIN, create_client
from tests.test_engine import connect_telegram, consent, post_meta, sign, tg_say

LONG = (
    "Halo kak, terima kasih sudah menghubungi kami. Senang bisa membantu kakak hari ini.\n\n"
    "Untuk pesanan kopi, pengiriman memakan waktu 2-3 hari kerja ke seluruh Indonesia.\n\n"
    "Kalau ada pertanyaan lain, tinggal kabari aku ya, siap dibantu kapan saja."
)


# ---------- humanize (unit) ----------

def test_split_keeps_lists_with_their_intro_and_caps_bubbles():
    text = "Langkah-langkahnya begini ya kak, ikuti urutannya:\n\n1. Buka aplikasi\n2. Pilih menu\n\nSelesai, semoga membantu kakak!"
    bubbles = split_bubbles(text, 3)
    assert any("Langkah-langkahnya" in b and "1. Buka aplikasi" in b for b in bubbles)
    assert len(split_bubbles(LONG + "\n\n" + LONG, 2)) == 2
    assert split_bubbles("satu kalimat saja", 3) == ["satu kalimat saja"]


def test_short_fragments_are_merged():
    assert split_bubbles("Siap kak!\n\nOke.", 3) == ["Siap kak!\n\nOke."]


def test_typing_time_scales_with_length_and_is_capped():
    short, = humanize("Halo kak!", cps=20)
    long_, = humanize("kata " * 400, cps=20, max_seconds=6)
    assert short.typing_seconds < 1.5 and long_.typing_seconds <= 6 + 1.0
    assert humanize("Halo kak!", cps=20) == humanize("Halo kak!", cps=20)  # tanpa rng: deterministik


def test_jitter_stays_in_bounds():
    rng = random.Random(1)
    for _ in range(50):
        seg, = humanize("Halo kak!", cps=1000, rng=rng)
        assert 0.4 <= seg.typing_seconds <= 1.1


# ---------- pengiriman ----------

@pytest.fixture
def typing_env(app_factory, platforms):
    sleeps: list[float] = []
    app = app_factory({"typing_enabled": True}, sleeper=sleeps.append)
    with TestClient(app) as api:
        yield api, app.state.engine, create_client(api), sleeps


def test_telegram_shows_typing_before_each_bubble(typing_env, llm, platforms):
    api, engine, cid, sleeps = typing_env
    aid = connect_telegram(api, cid)["id"]
    consent(api, engine, aid)
    platforms.requests.clear()
    sleeps.clear()
    llm.script = [LONG]
    tg_say(api, engine, aid, "Kapan pesanan sampai?", 2)

    assert platforms.order() == ["typing", "typing", "send", "typing", "send", "typing", "send"]
    assert [t[:10] for t in platforms.texts("sendMessage")] == ["Halo kak, ", "Untuk pesa", "Kalau ada "]
    assert len(sleeps) == 3 and all(s > 0 for s in sleeps)


def test_typing_is_refreshed_for_long_waits(typing_env, llm, platforms):
    api, engine, cid, sleeps = typing_env
    aid = connect_telegram(api, cid)["id"]
    consent(api, engine, aid)
    platforms.requests.clear()
    sleeps.clear()
    llm.script = ["kata " * 140]  # ~700 karakter -> tertahan batas 6 dtk + jeda baca
    tg_say(api, engine, aid, "jelaskan", 2)
    assert max(sleeps) <= 4.0 and len(sleeps) >= 2
    assert platforms.order().count("typing") >= 3


def test_failing_typing_indicator_never_blocks_the_reply(typing_env, llm, platforms):
    api, engine, cid, sleeps = typing_env
    aid = connect_telegram(api, cid)["id"]
    consent(api, engine, aid)
    platforms.fail_typing = True
    llm.script = ["Tetap terkirim ya kak."]
    tg_say(api, engine, aid, "halo", 2)
    assert platforms.texts("sendMessage")[-1] == "Tetap terkirim ya kak."


def test_no_typing_when_disabled(api, client_id, engine, llm, platforms):
    aid = connect_telegram(api, client_id)["id"]
    consent(api, engine, aid)
    llm.script = [LONG]
    tg_say(api, engine, aid, "halo", 2)
    # fitur dimatikan: balasan utuh dalam satu pesan (+ satu pesan ucapan setelah consent)
    assert "typing" not in platforms.order() and len(platforms.texts("sendMessage")) == 2
    assert "sendChatAction" not in " ".join(str(r.url) for r in platforms.requests)


def test_escalated_conversation_shows_no_typing_and_no_reply(typing_env, llm, platforms):
    api, engine, cid, sleeps = typing_env
    aid = connect_telegram(api, cid)["id"]
    consent(api, engine, aid)
    tg_say(api, engine, aid, "mau bicara dengan CS", 2)
    platforms.requests.clear()
    sleeps.clear()
    tg_say(api, engine, aid, "halo?", 3)
    assert platforms.texts("sendMessage") == [] and sleeps == []


def test_instagram_uses_typing_on_sender_action(typing_env, platforms, llm):
    api, engine, cid, sleeps = typing_env
    res = api.post(f"/api/v1/clients/{cid}/channels", json={"channel": "instagram", "credentials": {"access_token": "IGT"}}, headers=ADMIN)
    assert res.status_code == 201

    def ig(text, mid):
        return {"object": "instagram", "entry": [{"id": "1784", "messaging": [{"sender": {"id": "u42"}, "message": {"mid": mid, "text": text}}]}]}

    post_meta(api, ig("SETUJU", "m1"))
    platforms.requests.clear()
    llm.script = ["Halo kak!"]
    post_meta(api, ig("halo", "m2"))
    bodies = platforms.sent("graph.instagram.com")
    assert bodies[0] == {"recipient": {"id": "u42"}, "sender_action": "typing_on"}
    assert any(b.get("message", {}).get("text") == "Halo kak!" for b in bodies)


def test_whatsapp_typing_indicator_uses_incoming_message_id(typing_env, platforms, llm):
    api, engine, cid, sleeps = typing_env
    api.post(f"/api/v1/clients/{cid}/channels", json={"channel": "whatsapp", "credentials": {"access_token": "WAT", "phone_number_id": "555"}}, headers=ADMIN)

    def wa(text, wid):
        return {"object": "whatsapp_business_account", "entry": [{"id": "W", "changes": [{"value": {
            "metadata": {"phone_number_id": "555"},
            "messages": [{"from": "62811", "id": wid, "type": "text", "text": {"body": text}}]}}]}]}

    post_meta(api, wa("SETUJU", "wamid.1"))
    platforms.requests.clear()
    llm.script = ["Siap kak!"]
    post_meta(api, wa("halo", "wamid.2"))
    first = platforms.sent("555/messages")[0]
    assert first == {"messaging_product": "whatsapp", "status": "read", "message_id": "wamid.2", "typing_indicator": {"type": "text"}}


def test_web_widget_gets_bubbles_and_typing_ms(typing_env, llm):
    api, engine, cid, sleeps = typing_env
    key = api.post(f"/api/v1/clients/{cid}/channels", json={"channel": "web"}, headers=ADMIN).json()["external_id"]
    user = "visitor-abcdef12"
    api.post(f"/api/v1/web/{key}/consent", json={"end_user_id": user, "agreed": True})
    llm.script = [LONG]
    res = api.post(f"/api/v1/web/{key}/chat", json={"end_user_id": user, "message": "halo"}).json()
    assert len(res["replies"]) == 3 and len(res["typing_ms"]) == 3
    assert all(ms > 0 for ms in res["typing_ms"]) and sleeps == []  # web tidak tidur di server


def test_markdown_is_stripped_for_chat_channels():
    from engine.humanize import plain_chat

    raw = "## Katalog\n- **AI Automation**: chatbot\n- Lihat [situs](https://x.id/a) dan `kode`\n2 * 3 = 6, file_name_ok"
    assert plain_chat(raw) == "Katalog\n• AI Automation: chatbot\n• Lihat situs (https://x.id/a) dan kode\n2 * 3 = 6, file_name_ok"
