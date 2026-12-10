import uuid

from engine.db import ChannelAccount
from tests.conftest import ADMIN


def connect_baileys(api, client_id) -> dict:
    res = api.post(f"/api/v1/clients/{client_id}/channels", json={"channel": "whatsapp_baileys"}, headers=ADMIN)
    assert res.status_code == 201, res.text
    return res.json()


def bridge_secret(engine, account_id: str) -> str:
    with engine.session() as db:
        return engine.box.decrypt(db.get(ChannelAccount, uuid.UUID(account_id)).credentials_enc)["webhook_secret"]


def wa_say(api, engine, account_id, text, mid="m1", sender="628111@s.whatsapp.net", media=None):
    payload = {"messages": [{"id": mid, "from": sender, "push_name": "Budi", "text": text, "media": media or []}]}
    return api.post(
        f"/webhooks/baileys/{account_id}",
        json=payload,
        headers={"x-bridge-secret": bridge_secret(engine, account_id)},
    )


def test_connect_starts_session_and_registers_webhook(api, client_id, platforms):
    acct = connect_baileys(api, client_id)
    assert acct["channel"] == "whatsapp_baileys"
    assert acct["whatsapp"]["status"] == "qr"
    assert acct["whatsapp"]["qr"].startswith("data:image/png;base64,")
    connect_call = next(
        body for body in platforms.sent("bridge.test") if "webhook_url" in body
    )
    assert connect_call["webhook_url"] == f"https://bot.example.com/webhooks/baileys/{acct['id']}"
    assert connect_call["webhook_secret"]


def test_webhook_requires_bridge_secret(api, client_id):
    acct = connect_baileys(api, client_id)
    res = api.post(f"/webhooks/baileys/{acct['id']}", json={"messages": []}, headers={"x-bridge-secret": "salah"})
    assert res.status_code == 403


def test_whatsapp_consent_then_chat(api, client_id, engine, llm, platforms):
    aid = connect_baileys(api, client_id)["id"]
    platforms.bridge_status = "connected"

    wa_say(api, engine, aid, "Halo", "m1")
    assert "Balas SETUJU" in platforms.texts("bridge.test")[-1]
    assert llm.calls == []

    wa_say(api, engine, aid, "SETUJU", "m2")
    llm.script = ["Siap kak!"]
    wa_say(api, engine, aid, "Ada kopi apa aja?", "m3")
    assert platforms.texts("bridge.test")[-1] == "Siap kak!"
    sent = platforms.sent("bridge.test")[-1]
    assert sent["to"] == "628111@s.whatsapp.net"


def test_media_is_downloaded_from_bridge(api, client_id, engine, llm, platforms):
    aid = connect_baileys(api, client_id)["id"]
    platforms.bridge_status = "connected"
    platforms.add_bridge_media("m4:abc", b"\x89PNG\r\n\x1a\n" + b"0" * 16, "image/png")

    wa_say(api, engine, aid, "SETUJU", "m1")
    wa_say(api, engine, aid, "", "m4", media=[{"id": "m4:abc", "kind": "image", "mime": "image/png", "filename": ""}])
    assert any("/media/m4:abc" in str(r.url) for r in platforms.requests)
    assert platforms.texts("bridge.test")[-1] == "Ini jawaban dari bot."


def test_status_reconnects_and_disconnect_logs_out(api, client_id, platforms):
    aid = connect_baileys(api, client_id)["id"]
    platforms.bridge_status = "disconnected"
    state = api.get(f"/api/v1/clients/{client_id}/channels/{aid}/whatsapp", headers=ADMIN).json()
    assert state["status"] == "qr"

    platforms.bridge_status = "connected"
    state = api.get(f"/api/v1/clients/{client_id}/channels/{aid}/whatsapp", headers=ADMIN).json()
    assert state["status"] == "connected" and state["phone"] == "628111"

    assert api.delete(f"/api/v1/clients/{client_id}/channels/{aid}", headers=ADMIN).status_code == 200
    assert platforms.bridge_status == "logged_out"
