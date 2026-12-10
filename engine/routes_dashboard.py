"""API untuk dashboard: ringkasan pemantauan, daftar percakapan, klien, status sistem."""

import time
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func, select, tuple_
from sqlalchemy.engine import make_url

from .core import Engine
from .db import (
    ChannelAccount,
    Client,
    ConsentLog,
    Conversation,
    KnowledgeDocument,
    Message,
    as_utc,
    utcnow,
)
from .deps import get_engine, require_admin
from .llm import LLMError
from .services import active_intake

router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_admin)])

MAX_WINDOW_ROWS = 100_000


def _iso(dt: datetime | None) -> str | None:
    dt = as_utc(dt)
    return dt.isoformat() if dt else None


# ---------- percakapan ----------

def _last_messages(db, ids: list[uuid.UUID]) -> dict[uuid.UUID, Message]:
    if not ids:
        return {}
    newest = (
        select(Message.conversation_id, func.max(Message.created_at))
        .where(Message.conversation_id.in_(ids))
        .group_by(Message.conversation_id)
    )
    rows = db.scalars(
        select(Message).where(tuple_(Message.conversation_id, Message.created_at).in_(newest))
    )
    return {m.conversation_id: m for m in rows}


def _last_user_message_time(db, ids: list[uuid.UUID]) -> dict[uuid.UUID, datetime]:
    if not ids:
        return {}
    rows = db.execute(
        select(Message.conversation_id, func.max(Message.created_at))
        .where(Message.conversation_id.in_(ids), Message.role == "user")
        .group_by(Message.conversation_id)
    )
    return {cid: ts for cid, ts in rows}


def _message_counts(db, ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    if not ids:
        return {}
    rows = db.execute(
        select(Message.conversation_id, func.count()).where(Message.conversation_id.in_(ids)).group_by(Message.conversation_id)
    )
    return {cid: n for cid, n in rows}


@router.get("/conversations")
def list_conversations(
    status: str | None = "escalated",
    channel: str | None = None,
    client_id: uuid.UUID | None = None,
    q: str | None = None,
    limit: int = Query(60, ge=1, le=200),
    engine: Engine = Depends(get_engine),
):
    """Daftar percakapan, terbaru dulu. status 'all' (atau kosong) = semua status."""
    query = (
        select(Conversation, Client.company_name)
        .join(Client, Client.id == Conversation.client_id)
        .order_by(Conversation.updated_at.desc())
        .limit(limit)
    )
    if status and status != "all":
        query = query.where(Conversation.status == status)
    if channel:
        query = query.where(Conversation.channel == channel)
    if client_id:
        query = query.where(Conversation.client_id == client_id)
    if q:
        query = query.where(Conversation.end_user_id.contains(q.strip(), autoescape=True))

    with engine.session() as db:
        rows = db.execute(query).all()
        ids = [c.id for c, _ in rows]
        last, counts, last_user = _last_messages(db, ids), _message_counts(db, ids), _last_user_message_time(db, ids)
        out = []
        for conv, company in rows:
            msg = last.get(conv.id)
            waiting = conv.status == "escalated" and (msg is None or msg.source != "human")
            out.append(
                {
                    "id": str(conv.id),
                    "client_id": str(conv.client_id),
                    "client_name": company,
                    "channel": conv.channel,
                    "end_user_id": conv.end_user_id,
                    "status": conv.status,
                    "handover_reason": conv.handover_reason,
                    "updated_at": _iso(conv.updated_at),
                    "session_summary": conv.session_summary,
                    "message_count": counts.get(conv.id, 0),
                    "awaiting_human": waiting,
                    "waiting_since": _iso(last_user.get(conv.id)) if waiting else None,
                    "last_message": (
                        {"role": msg.role, "source": msg.source, "content": msg.content[:160], "at": _iso(msg.created_at)}
                        if msg else None
                    ),
                }
            )
        return out


@router.get("/conversations/{conversation_id}/messages")
def conversation_messages(
    conversation_id: uuid.UUID,
    after: datetime | None = None,
    limit: int = Query(300, ge=1, le=1000),
    engine: Engine = Depends(get_engine),
):
    with engine.session() as db:
        conv = db.get(Conversation, conversation_id)
        if conv is None:
            raise HTTPException(404, "Percakapan tidak ditemukan")
        q = select(Message).where(Message.conversation_id == conversation_id)
        if after:
            after = after.astimezone(timezone.utc) if after.tzinfo else after.replace(tzinfo=timezone.utc)
            q = q.where(Message.created_at > after)
        rows = list(db.scalars(q.order_by(Message.created_at.desc()).limit(limit)))[::-1]
        return [
            {
                "id": str(m.id), "role": m.role, "source": m.source, "provider": m.provider,
                "content": m.content, "tokens": m.tokens_used, "created_at": _iso(m.created_at),
            }
            for m in rows
        ]


@router.post("/conversations/{conversation_id}/takeover")
def takeover(conversation_id: uuid.UUID, engine: Engine = Depends(get_engine)):
    """Agen mengambil alih; bot berhenti membalas sampai percakapan dikembalikan atau ditutup."""
    try:
        conv = engine.takeover(conversation_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    return {"status": conv.status}


# ---------- ringkasan pemantauan ----------

@router.get("/dashboard/summary")
def summary(hours: int = Query(24, ge=1, le=168), engine: Engine = Depends(get_engine)):
    now = utcnow()
    since = now - timedelta(hours=hours)
    bucket = timedelta(hours=1 if hours <= 48 else 24)
    n_buckets = int((timedelta(hours=hours) + bucket - timedelta(seconds=1)) // bucket)
    start = now.replace(minute=0, second=0, microsecond=0)
    if bucket.days:
        start = start.replace(hour=0)
    start -= bucket * (n_buckets - 1)

    with engine.session() as db:
        by_status = dict(db.execute(select(Conversation.status, func.count()).group_by(Conversation.status)).all())

        rows = db.execute(
            select(Message.created_at, Message.role, Message.source, Message.provider, Message.tokens_used,
                   Conversation.channel, Conversation.id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(Message.created_at >= since)
            .limit(MAX_WINDOW_ROWS)
        ).all()

        series = [{"t": _iso(start + bucket * i), "user": 0, "bot": 0, "human": 0} for i in range(n_buckets)]
        channels: dict[str, dict] = {}
        providers: dict[str, int] = {}
        tokens = users = bots = humans = 0
        for created, role, source, provider, used, channel, conv_id in rows:
            created = as_utc(created)
            kind = "user" if role == "user" else ("human" if source == "human" else "bot")
            idx = int((created - start) // bucket)
            if 0 <= idx < n_buckets:
                series[idx][kind] += 1
            ch = channels.setdefault(channel, {"channel": channel, "conversations": set(), "incoming": 0, "replies": 0})
            ch["conversations"].add(conv_id)
            ch["incoming" if kind == "user" else "replies"] += 1
            tokens += used or 0
            users += kind == "user"
            bots += kind == "bot"
            humans += kind == "human"
            if kind == "bot" and provider:
                providers[provider] = providers.get(provider, 0) + 1

        waiting = db.execute(
            select(Conversation).where(Conversation.status == "escalated").order_by(Conversation.updated_at)
        ).scalars().all()
        reasons = dict(
            db.execute(
                select(Conversation.handover_reason, func.count())
                .where(Conversation.handover_reason.is_not(None), Conversation.updated_at >= since)
                .group_by(Conversation.handover_reason)
            ).all()
        )
        consent = dict(
            db.execute(
                select(ConsentLog.consent_given, func.count()).where(ConsentLog.timestamp >= since).group_by(ConsentLog.consent_given)
            ).all()
        )
        docs = db.scalar(select(func.count()).select_from(KnowledgeDocument)) or 0
        active_clients = db.scalar(select(func.count()).select_from(Client)) or 0

    return {
        "window_hours": hours,
        "generated_at": _iso(now),
        "truncated": len(rows) >= MAX_WINDOW_ROWS,
        "conversations": {
            "active_bot": by_status.get("active_bot", 0),
            "escalated": by_status.get("escalated", 0),
            "closed": by_status.get("closed", 0),
        },
        "messages": {"incoming": users, "bot": bots, "human": humans, "tokens": tokens},
        "series": series,
        "bucket_hours": int(bucket.total_seconds() // 3600),
        "channels": sorted(
            ({**c, "conversations": len(c["conversations"])} for c in channels.values()),
            key=lambda c: c["incoming"], reverse=True,
        ),
        "providers": sorted(({"name": k, "replies": v} for k, v in providers.items()), key=lambda p: p["replies"], reverse=True),
        "handover_reasons": sorted(({"reason": k, "count": v} for k, v in reasons.items()), key=lambda r: r["count"], reverse=True),
        "oldest_waiting_since": _iso(waiting[0].updated_at) if waiting else None,
        "consent": {"granted": consent.get(True, 0), "declined": consent.get(False, 0)},
        "knowledge_documents": docs,
        "clients": active_clients,
    }


# ---------- klien ----------

def _client_row(db, client: Client) -> dict:
    intake = active_intake(db, client.id)
    accounts = list(db.scalars(select(ChannelAccount).where(ChannelAccount.client_id == client.id).order_by(ChannelAccount.created_at)))
    status_counts = dict(
        db.execute(
            select(Conversation.status, func.count()).where(Conversation.client_id == client.id).group_by(Conversation.status)
        ).all()
    )
    return {
        "id": str(client.id),
        "company_name": client.company_name,
        "contact_person": client.contact_person,
        "contact_email": client.contact_email,
        "industry": client.industry,
        "persona_name": intake.persona_name if intake else None,
        "channels": [
            {"id": str(a.id), "channel": a.channel, "label": a.label, "external_id": a.external_id, "is_active": a.is_active}
            for a in accounts
        ],
        "knowledge_documents": db.scalar(
            select(func.count()).select_from(KnowledgeDocument).where(KnowledgeDocument.client_id == client.id)
        ) or 0,
        "conversations": {k: status_counts.get(k, 0) for k in ("active_bot", "escalated", "closed")},
    }


@router.get("/clients")
def list_clients(engine: Engine = Depends(get_engine)):
    with engine.session() as db:
        return [_client_row(db, c) for c in db.scalars(select(Client).order_by(Client.company_name))]


@router.get("/clients/{client_id}")
def get_client(client_id: uuid.UUID, engine: Engine = Depends(get_engine)):
    with engine.session() as db:
        client = db.get(Client, client_id)
        if client is None:
            raise HTTPException(404, "Klien tidak ditemukan")
        view = _client_row(db, client)
        row = active_intake(db, client_id)
        view["intake"] = (
            {
                "persona_name": row.persona_name,
                "primary_goal": row.primary_goal,
                "tone_style": row.tone_style,
                "keywords": row.keywords or [],
                "dos_and_donts": {"dos": [], "donts": [], **(row.dos_and_donts or {})},
                "off_limit_topics": row.off_limit_topics or [],
                "handover_triggers": row.handover_triggers or {},
                "channels": row.channels or [],
                "clone_profile": row.clone_profile or None,
            }
            if row else None
        )
        return view


class ChannelPatch(BaseModel):
    is_active: bool


@router.patch("/clients/{client_id}/channels/{account_id}")
def patch_channel(client_id: uuid.UUID, account_id: uuid.UUID, body: ChannelPatch, engine: Engine = Depends(get_engine)):
    """Jeda atau aktifkan satu kanal. Kanal nonaktif tidak membalas dan webhook-nya ditolak."""
    with engine.session() as db:
        acct = db.get(ChannelAccount, account_id)
        if acct is None or acct.client_id != client_id:
            raise HTTPException(404, "Akun kanal tidak ditemukan")
        acct.is_active = body.is_active
        return {"id": str(acct.id), "is_active": acct.is_active}


# ---------- sistem ----------

def _provider_view(p) -> dict:
    return {
        "name": p.name, "model": p.model, "vision": p.vision,
        "reasoning_effort": p.reasoning_effort or None,
    }


@router.get("/system/status")
def system_status(engine: Engine = Depends(get_engine)):
    """Konfigurasi efektif. Tidak pernah memuat nilai kunci, hanya apakah kunci terisi."""
    s = engine.settings
    providers = [_provider_view(p) for p in getattr(engine.llm, "providers", [])]
    backend = make_url(s.database_url).get_backend_name()
    warnings: list[str] = []
    if not providers:
        warnings.append("Belum ada kunci LLM. Isi GEMINI_API_KEY, GROQ_API_KEY, atau NVIDIA_API_KEY di .env, lalu mulai ulang server.")
    elif len(providers) == 1:
        warnings.append("Hanya satu penyedia LLM. Tanpa cadangan, kuota habis berarti bot berhenti menjawab.")
    if not s.encryption_key:
        warnings.append("ENCRYPTION_KEY kosong: token kanal tersimpan tanpa enkripsi di database.")
    if not s.public_base_url.startswith("https://"):
        warnings.append("PUBLIC_BASE_URL belum https: webhook Telegram tidak bisa didaftarkan otomatis, Meta tidak bisa memanggil server.")
    if not s.redis_url:
        warnings.append("REDIS_URL kosong: memori percakapan di dalam proses. Jalankan satu proses saja.")
    if backend == "sqlite":
        warnings.append("Database SQLite cocok untuk uji coba. Pakai PostgreSQL untuk produksi.")
    if not (s.meta_verify_token and s.meta_app_secret):
        warnings.append("META_VERIFY_TOKEN atau META_APP_SECRET kosong: webhook Instagram, Messenger, dan WhatsApp akan ditolak.")
    if not s.baileys_bridge_url:
        warnings.append("BAILEYS_BRIDGE_URL kosong: kanal WhatsApp (Baileys) tidak bisa dipakai.")
    return {
        "llm": {"providers": providers, "max_tokens": s.llm_max_tokens, "timeout_seconds": s.llm_timeout},
        "web_search": {"enabled": engine.tools is not None, "backend": "tavily" if s.tavily_api_key else "duckduckgo", "max_rounds": s.max_tool_rounds},
        "embeddings": {"configured": engine.kb.embedder is not None, "model": s.embedding_model, "dimensions": s.embedding_dimensions},
        "rag": {"top_k": s.rag_top_k, "min_score": s.rag_min_score},
        "media": {"enabled": s.media_enabled, "max_mb": s.max_attachment_mb},
        "typing": {"enabled": s.typing_enabled, "chars_per_second": s.typing_cps, "max_seconds": s.typing_max_seconds, "max_bubbles": s.max_bubbles},
        "limits": {"messages_per_minute": s.rate_limit_per_minute, "window_size": s.window_size, "idle_minutes": s.idle_minutes},
        "storage": {"database": backend, "redis": bool(s.redis_url)},
        "public_base_url": s.public_base_url or None,
        "meta": {"verify_token_set": bool(s.meta_verify_token), "app_secret_set": bool(s.meta_app_secret), "graph_version": s.meta_graph_version},
        "whatsapp_baileys": {"bridge_url": s.baileys_bridge_url or None, "token_set": bool(s.baileys_bridge_token)},
        "handover_webhook": bool(s.handover_webhook_url),
        "warnings": warnings,
    }


@router.post("/system/test-llm")
def test_llm(engine: Engine = Depends(get_engine)):
    """Uji tiap penyedia LLM dengan satu permintaan kecil (memakai kuota)."""
    providers = getattr(engine.llm, "providers", None) or [engine.llm]
    results = []
    for p in providers:
        started = time.monotonic()
        try:
            out = p.complete("Balas dengan satu kata: ok", [{"role": "user", "content": "tes koneksi"}])
            ok, error = bool(out.text or out.refused), None if (out.text or out.refused) else "respons kosong"
        except LLMError as exc:
            ok, error = False, str(exc)[:300]
        results.append(
            {"name": getattr(p, "name", "llm"), "ok": ok, "error": error, "latency_ms": int((time.monotonic() - started) * 1000)}
        )
    return {"results": results}
