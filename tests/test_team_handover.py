from engine.channels.telegram import group_chatid_request
from engine.llm import LLMError
from tests.conftest import ADMIN
from tests.test_engine import connect_telegram, consent, tg_say, tg_secret


def setup(api, client_id, engine, team="-100999", **triggers):
    body = {"client_id": client_id, "persona_name": "Etha", "primary_goal": "g", "tone_style": "Santai",
            "handover_triggers": {"on_lead_complete": True, **triggers}}
    assert api.post("/api/v1/intake/submit", json=body, headers=ADMIN).status_code == 201
    object.__setattr__(engine.settings, "team_chat_id", team)
    aid = connect_telegram(api, client_id)["id"]
    consent(api, engine, aid)
    return aid


def to_team(platforms, team="-100999"):
    return [b for b in platforms.sent("sendMessage") if str(b.get("chat_id")) == team]


def test_complete_lead_is_handed_over_and_team_is_told(api, client_id, engine, llm, platforms):
    aid = setup(api, client_id, engine)
    llm.script = ["Oke kak, sudah aku catat. [[SIAP_DIPROSES]]", "Klinik gigi, landing page, booking, bulan depan."]
    tg_say(api, engine, aid, "udah itu aja kak", 2)
    assert "SIAP_DIPROSES" not in str(platforms.sent("sendMessage"))
    note, = to_team(platforms)
    assert "kebutuhan klien sudah lengkap" in note["text"] and "Klinik gigi" in note["text"] and "/dashboard/#/percakapan/" in note["text"]
    conv = api.get("/api/v1/conversations", headers=ADMIN).json()[0]
    assert conv["handover_reason"] == "lead_complete"
    assert "[[SIAP_DIPROSES]]" in llm.calls[0][0]


def test_marker_is_ignored_when_the_trigger_is_off(api, client_id, engine, llm, platforms):
    aid = setup(api, client_id, engine, on_lead_complete=False)
    llm.script = ["Oke. [[SIAP_DIPROSES]]"]
    tg_say(api, engine, aid, "udah", 2)
    assert to_team(platforms) == [] and api.get("/api/v1/conversations", headers=ADMIN).json() == []


def test_team_note_survives_llm_failure_and_stays_off_without_chat_id(api, client_id, engine, llm, platforms):
    aid = setup(api, client_id, engine, on_user_request=True)
    llm.script = [LLMError("mati")]
    tg_say(api, engine, aid, "mau ngobrol sama timnya", 2)
    assert "mau ngobrol sama timnya" in to_team(platforms)[0]["text"]
    object.__setattr__(engine.settings, "team_chat_id", "")
    api.post(f"/api/v1/conversations/{api.get('/api/v1/conversations', headers=ADMIN).json()[0]['id']}/resolve", json={"action": "resume_bot"}, headers=ADMIN)
    tg_say(api, engine, aid, "mau ngobrol sama timnya", 3)
    assert len(to_team(platforms)) == 1


def test_chatid_command_in_group_returns_the_group_id(api, client_id, engine, llm, platforms):
    aid = setup(api, client_id, engine)
    update = {"update_id": 50, "message": {"text": "/chatid@kopi_bot", "chat": {"id": -100999, "type": "supergroup"}, "from": {"id": 1}}}
    api.post(f"/webhooks/telegram/{aid}", json=update, headers={"x-telegram-bot-api-secret-token": tg_secret(engine, aid)})
    assert "-100999" in to_team(platforms)[0]["text"] and llm.calls == []
    assert group_chatid_request({"message": {"text": "/chatid", "chat": {"id": 5, "type": "private"}}}) is None
