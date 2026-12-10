import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from engine.llm import LLMError
from tests.conftest import ADMIN, create_client
from tests.test_engine import connect_telegram, consent, tg_say


def chat(api, engine, aid, text, update_id, user=555):
    return tg_say(api, engine, aid, text, update_id, chat=user)


@pytest.fixture
def busy(api, client_id, engine, llm):
    """Dua pengguna Telegram: satu dilayani bot, satu menunggu agen."""
    aid = connect_telegram(api, client_id)["id"]
    for user, base in ((555, 1), (777, 100)):
        chat(api, engine, aid, "SETUJU", base, user)
    llm.script = ["Halo kak, ada yang bisa dibantu?", "Ada tiga varian ya kak."]
    chat(api, engine, aid, "Halo", 2, 555)
    chat(api, engine, aid, "Ada kopi apa?", 3, 555)
    chat(api, engine, aid, "Saya mau bicara dengan agen manusia", 101, 777)
    return aid


def convs(api, **params):
    params.setdefault("status", "all")
    return api.get("/api/v1/conversations", params=params, headers=ADMIN).json()


# ---------- daftar percakapan ----------

def test_conversation_list_has_context_for_the_queue(api, busy):
    rows = {c["end_user_id"]: c for c in convs(api)}
    waiting, served = rows["telegram:777"], rows["telegram:555"]
    assert waiting["status"] == "escalated" and waiting["awaiting_human"] is True and waiting["waiting_since"]
    assert waiting["client_name"] == "PT Kopi Nusantara" and waiting["handover_reason"] == "user_request"
    assert waiting["last_message"]["role"] == "assistant" and "Aku hubungkan" in waiting["last_message"]["content"]
    assert served["awaiting_human"] is False and served["message_count"] == 4
    assert served["last_message"]["content"] == "Ada tiga varian ya kak."


def test_status_all_and_empty_both_mean_no_filter(api, busy):
    assert len(convs(api, status="all")) == len(convs(api, status="")) == 2
    assert len(api.get("/api/v1/conversations", headers=ADMIN).json()) == 1  # default tetap hanya eskalasi


def test_filters_status_channel_and_search(api, busy):
    assert [c["end_user_id"] for c in convs(api, status="escalated")] == ["telegram:777"]
    assert [c["end_user_id"] for c in convs(api, status="active_bot")] == ["telegram:555"]
    assert len(convs(api, channel="telegram")) == 2 and convs(api, channel="instagram") == []
    assert [c["end_user_id"] for c in convs(api, q="777")] == ["telegram:777"]
    assert convs(api, q="%") == [] and convs(api, q="_") == []  # wildcard SQL tidak bocor


def test_awaiting_human_clears_after_agent_replies(api, busy):
    cid = convs(api, status="escalated")[0]["id"]
    api.post(f"/api/v1/conversations/{cid}/reply", json={"text": "Halo, saya Dina."}, headers=ADMIN)
    row = convs(api, status="escalated")[0]
    assert row["awaiting_human"] is False and row["waiting_since"] is None and row["last_message"]["source"] == "human"


def test_messages_include_provider_and_support_incremental_fetch(api, busy):
    cid = next(c["id"] for c in convs(api) if c["end_user_id"] == "telegram:555")
    msgs = api.get(f"/api/v1/conversations/{cid}/messages", headers=ADMIN).json()
    assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant"]
    assert msgs[1]["provider"] == "gemini" and msgs[0]["provider"] == "" and msgs[1]["tokens"] == 10
    after = msgs[1]["created_at"]
    newer = api.get(f"/api/v1/conversations/{cid}/messages", params={"after": after}, headers=ADMIN).json()
    assert [m["content"] for m in newer] == ["Ada kopi apa?", "Ada tiga varian ya kak."]
    assert api.get(f"/api/v1/conversations/{uuid.uuid4()}/messages", headers=ADMIN).status_code == 404


# ---------- ambil alih ----------

def test_takeover_silences_the_bot_until_resumed(api, busy, engine, llm):
    served = next(c["id"] for c in convs(api) if c["end_user_id"] == "telegram:555")
    assert api.post(f"/api/v1/conversations/{served}/takeover", headers=ADMIN).json() == {"status": "escalated"}
    row = next(c for c in convs(api) if c["id"] == served)
    assert row["handover_reason"] == "agent_takeover" and row["awaiting_human"] is True

    calls = len(llm.calls)
    chat(api, engine, busy, "halo?", 10, 555)
    assert len(llm.calls) == calls  # bot diam
    assert api.post(f"/api/v1/conversations/{served}/resolve", json={"action": "resume_bot"}, headers=ADMIN).json() == {"status": "active_bot"}
    chat(api, engine, busy, "lanjut", 11, 555)
    assert len(llm.calls) == calls + 1


def test_takeover_errors(api, busy):
    assert api.post(f"/api/v1/conversations/{uuid.uuid4()}/takeover", headers=ADMIN).status_code == 404
    cid = convs(api)[0]["id"]
    api.post(f"/api/v1/conversations/{cid}/resolve", json={"action": "close"}, headers=ADMIN)
    assert api.post(f"/api/v1/conversations/{cid}/takeover", headers=ADMIN).status_code == 409


# ---------- ringkasan ----------

def test_summary_counts_match_what_happened(api, busy):
    data = api.get("/api/v1/dashboard/summary", headers=ADMIN).json()
    assert data["conversations"] == {"active_bot": 1, "escalated": 1, "closed": 0}
    assert data["messages"]["incoming"] == 3 and data["messages"]["bot"] == 3 and data["messages"]["human"] == 0
    assert data["messages"]["tokens"] == 20  # dua balasan LLM x 10; balasan statis tidak memakai token
    assert data["providers"] == [{"name": "gemini", "replies": 2}]
    assert data["channels"] == [{"channel": "telegram", "conversations": 2, "incoming": 3, "replies": 3}]
    assert data["handover_reasons"] == [{"reason": "user_request", "count": 1}]
    assert data["consent"] == {"granted": 2, "declined": 0} and data["oldest_waiting_since"]
    assert len(data["series"]) == 24 and data["bucket_hours"] == 1
    assert sum(b["user"] for b in data["series"]) == 3 and sum(b["bot"] for b in data["series"]) == 3
    assert data["series"][-1]["user"] == 3  # semuanya terjadi di jam terakhir


def test_summary_windows_and_empty_state(api, client_id):
    empty = api.get("/api/v1/dashboard/summary", headers=ADMIN).json()
    assert empty["messages"] == {"incoming": 0, "bot": 0, "human": 0, "tokens": 0}
    assert empty["channels"] == [] and empty["providers"] == [] and empty["oldest_waiting_since"] is None
    week = api.get("/api/v1/dashboard/summary", params={"hours": 168}, headers=ADMIN).json()
    assert len(week["series"]) == 7 and week["bucket_hours"] == 24
    assert api.get("/api/v1/dashboard/summary", params={"hours": 0}, headers=ADMIN).status_code == 422


def test_human_replies_are_counted_separately(api, busy):
    cid = convs(api, status="escalated")[0]["id"]
    api.post(f"/api/v1/conversations/{cid}/reply", json={"text": "Halo"}, headers=ADMIN)
    data = api.get("/api/v1/dashboard/summary", headers=ADMIN).json()
    assert data["messages"]["human"] == 1 and sum(b["human"] for b in data["series"]) == 1


# ---------- klien dan kanal ----------

def test_client_list_and_detail(api, client_id, busy):
    rows = api.get("/api/v1/clients", headers=ADMIN).json()
    assert len(rows) == 1 and rows[0]["persona_name"] == "Sabrina"
    assert rows[0]["channels"][0]["channel"] == "telegram" and rows[0]["conversations"] == {"active_bot": 1, "escalated": 1, "closed": 0}
    detail = api.get(f"/api/v1/clients/{client_id}", headers=ADMIN).json()
    intake = detail["intake"]
    assert intake["persona_name"] == "Sabrina" and intake["tone_style"] == "Ramah & Kasual, Empatis & Edukatif"
    assert intake["off_limit_topics"][0] == "Politik" and intake["handover_triggers"]["on_repeat_failure_count"] == 2
    assert api.get(f"/api/v1/clients/{uuid.uuid4()}", headers=ADMIN).status_code == 404


def test_client_without_persona_has_null_intake(api):
    cid = api.post("/api/v1/clients", json={"company_name": "PT Baru", "contact_person": "Ani", "contact_email": "ani@baru.id"}, headers=ADMIN).json()["client_id"]
    assert api.get(f"/api/v1/clients/{cid}", headers=ADMIN).json()["intake"] is None


def test_pausing_a_channel_stops_the_bot(api, client_id, engine, llm, platforms):
    acct = connect_telegram(api, client_id)
    aid = acct["id"]
    consent(api, engine, aid)
    assert api.patch(f"/api/v1/clients/{client_id}/channels/{aid}", json={"is_active": False}, headers=ADMIN).json() == {"id": aid, "is_active": False}
    res = tg_say(api, engine, aid, "Halo", 5)
    assert res.status_code == 404 and llm.calls == []
    api.patch(f"/api/v1/clients/{client_id}/channels/{aid}", json={"is_active": True}, headers=ADMIN)
    assert tg_say(api, engine, aid, "Halo", 6).status_code == 200 and len(llm.calls) == 1
    assert api.patch(f"/api/v1/clients/{client_id}/channels/{uuid.uuid4()}", json={"is_active": True}, headers=ADMIN).status_code == 404


# ---------- sistem ----------

def test_system_status_never_leaks_secrets(app_factory):
    from engine.llm import build_llm

    settings_overrides = {
        "gemini_api_key": "GEM-SECRET-123", "groq_api_key": "GROQ-SECRET-456", "nvidia_api_key": "NV-SECRET-789",
        "tavily_api_key": "TAV-SECRET", "encryption_key": "", "database_url": "sqlite://",
    }
    app = app_factory(settings_overrides)
    app.state.engine.llm = build_llm(app.state.engine.settings)
    with TestClient(app) as api:
        res = api.get("/api/v1/system/status", headers=ADMIN)
        body = res.text
        for secret in ("GEM-SECRET-123", "GROQ-SECRET-456", "NV-SECRET-789", "TAV-SECRET", "appsecret", "adm"):
            assert secret not in body
        data = res.json()
        assert [p["name"] for p in data["llm"]["providers"]] == ["gemini", "groq", "nvidia"]
        assert data["web_search"]["backend"] == "tavily" and data["storage"]["database"] == "sqlite"
        assert any("ENCRYPTION_KEY" in w for w in data["warnings"]) and any("SQLite" in w for w in data["warnings"])


def test_system_status_warns_when_no_llm_keys(api):
    data = api.get("/api/v1/system/status", headers=ADMIN).json()  # FakeLLM tidak punya daftar provider
    assert data["llm"]["providers"] == [] and any("Belum ada kunci LLM" in w for w in data["warnings"])
    assert data["embeddings"]["configured"] is True and data["typing"]["enabled"] is False


def test_llm_connection_test_reports_each_provider(app_factory):
    from engine.llm import FallbackProvider, LLMResult

    class Ok:
        name, model, vision, reasoning_effort = "gemini", "m", True, ""

        def complete(self, system, messages, tools=None):
            return LLMResult("ok", provider="gemini")

    class Down(Ok):
        name = "groq"

        def complete(self, system, messages, tools=None):
            raise LLMError("429 quota habis")

    app = app_factory()
    app.state.engine.llm = FallbackProvider([Ok(), Down()])
    with TestClient(app) as api:
        results = api.post("/api/v1/system/test-llm", headers=ADMIN).json()["results"]
    assert [(r["name"], r["ok"]) for r in results] == [("gemini", True), ("groq", False)]
    assert "quota" in results[1]["error"] and results[0]["error"] is None


# ---------- hosting dashboard ----------

def test_dashboard_is_served_with_strict_security_headers(api):
    res = api.get("/dashboard/")
    assert res.status_code == 200 and "text/html" in res.headers["content-type"]
    csp = res.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "'unsafe-inline'" not in csp and "frame-ancestors 'none'" in csp
    assert res.headers["x-content-type-options"] == "nosniff"
    assert api.get("/", follow_redirects=False).headers["location"] == "/dashboard/"
    assert "content-security-policy" not in api.get("/healthz").headers


def test_dashboard_assets_have_correct_mime_types(api):
    assert api.get("/dashboard/app.js").headers["content-type"].startswith("text/javascript")
    assert api.get("/dashboard/app.css").headers["content-type"].startswith("text/css")


@pytest.mark.parametrize("path", [
    "/api/v1/dashboard/summary", "/api/v1/clients", "/api/v1/system/status",
    "/api/v1/conversations", f"/api/v1/clients/{uuid.uuid4()}",
])
def test_dashboard_api_requires_the_admin_key(api, path):
    assert api.get(path).status_code == 401
    assert api.post("/api/v1/system/test-llm").status_code == 401
