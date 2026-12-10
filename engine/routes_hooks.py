"""Endpoint publik: webhook platform (diautentikasi per platform) dan API widget web."""

import json
import re
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from .channels import AttachmentRef, Incoming
from .channels.baileys import parse_baileys
from .channels.meta import (
    UNSUPPORTED_REPLY,
    meta_account_keys,
    parse_messaging,
    parse_whatsapp,
)
from .channels.telegram import UNSUPPORTED_REPLY as TG_UNSUPPORTED
from .channels.telegram import group_chatid_request, parse_update
from .core import Engine, consent_text
from .db import ChannelAccount, Client, Conversation, Message
from .deps import client_ip, get_engine
from .security import safe_equals, verify_meta_signature
from .services import accounts_by_external_id, active_intake

router = APIRouter()

META_OBJECTS = {"instagram": "instagram", "page": "messenger", "whatsapp_business_account": "whatsapp"}


# ---------- Telegram ----------

@router.post("/webhooks/telegram/{account_id}")
async def telegram_webhook(
    account_id: uuid.UUID,
    request: Request,
    background: BackgroundTasks,
    engine: Engine = Depends(get_engine),
):
    with engine.session() as db:
        acct = db.get(ChannelAccount, account_id)
        if acct is None or acct.channel != "telegram" or not acct.is_active:
            raise HTTPException(404)
        secret = engine.box.decrypt(acct.credentials_enc).get("webhook_secret", "")
    if not safe_equals(secret, request.headers.get("x-telegram-bot-api-secret-token", "")):
        raise HTTPException(403, "Secret token tidak valid")

    update = await request.json()
    group_id = group_chatid_request(update)
    if group_id:
        background.add_task(
            engine.notify_unsupported, str(account_id), group_id,
            f"ID grup ini: {group_id}\nIsikan ke TEAM_CHAT_ID supaya tim diberi tahu di sini.",
        )
        return {"ok": True}
    incoming, unsupported_chat = parse_update(str(account_id), update)
    if incoming:
        background.add_task(engine.handle_and_send, incoming)
    elif unsupported_chat:
        background.add_task(engine.notify_unsupported, str(account_id), unsupported_chat, TG_UNSUPPORTED)
    return {"ok": True}


# ---------- WhatsApp Baileys (wa-bridge) ----------

@router.post("/webhooks/baileys/{account_id}")
async def baileys_webhook(
    account_id: uuid.UUID,
    request: Request,
    background: BackgroundTasks,
    engine: Engine = Depends(get_engine),
):
    with engine.session() as db:
        acct = db.get(ChannelAccount, account_id)
        if acct is None or acct.channel != "whatsapp_baileys" or not acct.is_active:
            raise HTTPException(404)
        secret = engine.box.decrypt(acct.credentials_enc).get("webhook_secret", "")
    if not safe_equals(secret, request.headers.get("x-bridge-secret", "")):
        raise HTTPException(403, "Secret bridge tidak valid")

    try:
        payload = await request.json()
    except ValueError:
        raise HTTPException(400, "Body bukan JSON")
    for inc in parse_baileys(str(account_id), payload):
        background.add_task(engine.handle_and_send, inc)
    return {"ok": True}


# ---------- Meta: Instagram, Messenger, WhatsApp ----------

@router.get("/webhooks/meta")
def meta_verify(
    engine: Engine = Depends(get_engine),
    mode: str = Query("", alias="hub.mode"),
    token: str = Query("", alias="hub.verify_token"),
    challenge: str = Query("", alias="hub.challenge"),
):
    if mode == "subscribe" and safe_equals(engine.settings.meta_verify_token, token):
        return PlainTextResponse(challenge)
    raise HTTPException(403, "Verify token tidak cocok")


@router.post("/webhooks/meta")
async def meta_webhook(request: Request, background: BackgroundTasks, engine: Engine = Depends(get_engine)):
    raw = await request.body()
    try:
        payload = json.loads(raw)
    except ValueError:
        raise HTTPException(400, "Body bukan JSON")
    channel = META_OBJECTS.get(payload.get("object", ""))
    if channel is None:
        return {"ok": True}

    with engine.session() as db:
        found = accounts_by_external_id(db, channel, meta_account_keys(payload))
        accounts = {ext: str(a.id) for ext, a in found.items()}
        secrets = [engine.settings.meta_app_secret] + [
            engine.box.decrypt(a.credentials_enc).get("app_secret", "") for a in found.values()
        ]
    signature = request.headers.get("x-hub-signature-256")
    if not any(verify_meta_signature(s, raw, signature) for s in secrets if s):
        raise HTTPException(403, "Tanda tangan webhook tidak valid")

    parse = parse_whatsapp if channel == "whatsapp" else parse_messaging
    incoming, unsupported = parse(payload, accounts)
    for msg in incoming:
        background.add_task(engine.handle_and_send, msg)
    for account_id, user in unsupported:
        background.add_task(engine.notify_unsupported, account_id, user, UNSUPPORTED_REPLY)
    return {"ok": True}


# ---------- Widget web ----------

USER_ID = re.compile(r"^[A-Za-z0-9_-]{8,100}$")


def _web_account(db, key: str) -> ChannelAccount:
    acct = db.scalar(
        select(ChannelAccount).where(
            ChannelAccount.channel == "web", ChannelAccount.external_id == key, ChannelAccount.is_active.is_(True)
        )
    )
    if acct is None:
        raise HTTPException(404, "Widget tidak ditemukan")
    return acct


def _check_user(end_user_id: str) -> str:
    if not USER_ID.match(end_user_id):
        raise HTTPException(422, "end_user_id harus 8-100 karakter [A-Za-z0-9_-]")
    return end_user_id


@router.get("/api/v1/web/{key}/config")
def web_config(key: str, engine: Engine = Depends(get_engine)):
    with engine.session() as db:
        acct = _web_account(db, key)
        client = db.get(Client, acct.client_id)
        row = active_intake(db, client.id)
        if row is None:
            raise HTTPException(409, "Klien belum punya persona aktif")
        return {
            "persona_name": row.persona_name,
            "company_name": client.company_name,
            "consent_text": consent_text(client, row.persona_name, (row.clone_profile or {}).get("owner_name") or None),
        }


class WebConsent(BaseModel):
    end_user_id: str
    agreed: bool


@router.post("/api/v1/web/{key}/consent")
def web_consent(key: str, body: WebConsent, request: Request, engine: Engine = Depends(get_engine)):
    """Banner persetujuan privasi: mencatat consent beserta IP (PRD bagian 7)."""
    with engine.session() as db:
        account_id = str(_web_account(db, key).id)
    inc = Incoming(account_id, _check_user(body.end_user_id), "SETUJU" if body.agreed else "TIDAK", ip=client_ip(request))
    return _bubbles(engine, engine.process(inc))


class WebChat(BaseModel):
    end_user_id: str
    message: str = Field(min_length=1, max_length=4000)


@router.post("/api/v1/web/{key}/chat")
def web_chat(key: str, body: WebChat, request: Request, engine: Engine = Depends(get_engine)):
    with engine.session() as db:
        account_id = str(_web_account(db, key).id)
    user = _check_user(body.end_user_id)
    replies = engine.process(Incoming(account_id, user, body.message, ip=client_ip(request)))
    return _chat_response(engine, account_id, user, replies)


def _bubbles(engine: Engine, texts: list[str]) -> dict:
    """Balasan dipecah jadi gelembung; widget memakai typing_ms (ms) untuk animasi 'mengetik' sebelum tiap gelembung."""
    segments = engine.segments_for(texts)
    return {"replies": [s.text for s in segments], "typing_ms": [int(s.typing_seconds * 1000) for s in segments]}


def _chat_response(engine: Engine, account_id: str, user: str, replies: list[str]) -> dict:
    with engine.session() as db:
        escalated = db.scalar(
            select(Conversation.id).where(
                Conversation.end_user_id == f"web:{user}",
                Conversation.channel_account_id == uuid.UUID(account_id),
                Conversation.status == "escalated",
            )
        )
    return {**_bubbles(engine, replies), "escalated": escalated is not None}


@router.post("/api/v1/web/{key}/upload")
def web_upload(
    key: str,
    request: Request,
    end_user_id: str = Form(...),
    message: str = Form(""),
    file: UploadFile = File(...),
    engine: Engine = Depends(get_engine),
):
    """Kirim gambar/dokumen dari widget (opsional dengan keterangan). Batas ukuran: MAX_ATTACHMENT_MB."""
    with engine.session() as db:
        account_id = str(_web_account(db, key).id)
    user = _check_user(end_user_id)
    limit = engine.settings.max_attachment_mb * 1024 * 1024
    data = file.file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"File terlalu besar (maks {engine.settings.max_attachment_mb} MB)")
    ref = AttachmentRef("document", file.content_type or "", file.filename or "", data=data)
    inc = Incoming(account_id, user, message[:1000], ip=client_ip(request), attachments=[ref])
    return _chat_response(engine, account_id, user, engine.process(inc))


@router.get("/api/v1/web/{key}/messages")
def web_agent_messages(
    key: str, end_user_id: str, after: datetime | None = None, engine: Engine = Depends(get_engine)
):
    """Polling widget: ambil balasan agen manusia setelah waktu `after`."""
    user = _check_user(end_user_id)
    with engine.session() as db:
        acct = _web_account(db, key)
        q = (
            select(Message)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(
                Conversation.channel_account_id == acct.id,
                Conversation.end_user_id == f"web:{user}",
                Message.source == "human",
            )
            .order_by(Message.created_at)
        )
        if after:
            after = after.astimezone(timezone.utc) if after.tzinfo else after.replace(tzinfo=timezone.utc)
            q = q.where(Message.created_at > after)
        return [{"content": m.content, "created_at": m.created_at.isoformat()} for m in db.scalars(q)]
