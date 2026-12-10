import uuid
from typing import Literal
from zipfile import BadZipFile

from docx.opc.exceptions import PackageNotFoundError
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from .channels import ChannelError
from .core import Engine
from .db import ChannelAccount, Client, Conversation, KnowledgeDocument, Message
from .deps import get_engine, require_admin
from .docs import UnreadableDocument, extract_text
from .docx_parser import parse_docx
from .knowledge import EmbeddingError
from .prompt_builder import build_system_prompt
from .schemas import ClientInfo, CloneProfile, DosAndDonts, HandoverTriggers, IntakeForm, PersonaConfig
from .services import active_intake, erase_end_user, form_from_row, new_web_key, save_intake, upsert_client

router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_admin)])


# ---------- intake ----------

def _read_docx(data: bytes):
    try:
        return parse_docx(data)
    except (BadZipFile, PackageNotFoundError, KeyError, ValueError):
        raise HTTPException(400, "File bukan dokumen .docx yang valid")


async def _docx_bytes(file: UploadFile) -> bytes:
    if not (file.filename or "").lower().endswith(".docx"):
        raise HTTPException(400, "File harus berformat .docx")
    return await file.read()


@router.post("/intake/parse-docx")
async def parse_intake_docx(file: UploadFile = File(...)):
    """Pratinjau: baca formulir .docx tanpa menyimpan apa pun."""
    result = _read_docx(await _docx_bytes(file))
    return {
        "ready": result.ready,
        "missing_fields": result.missing_fields,
        "consent_given": result.consent_given,
        "form": result.form.model_dump(),
        "system_prompt": build_system_prompt(result.form),
    }


@router.post("/intake/upload-docx", status_code=201)
async def upload_intake_docx(
    file: UploadFile = File(...),
    require_consent: bool = True,
    engine: Engine = Depends(get_engine),
):
    """Baca formulir .docx lalu simpan klien + persona aktif. Email yang sama = pembaruan intake."""
    result = _read_docx(await _docx_bytes(file))
    if result.missing_fields or (require_consent and not result.consent_given):
        raise HTTPException(
            422,
            {
                "missing_fields": result.missing_fields,
                "consent_given": result.consent_given,
                "message": "Formulir belum lengkap atau belum ditandatangani (Nama & Tanggal pihak klien).",
            },
        )
    with engine.session() as db:
        client = upsert_client(db, result.form.client)
        row = save_intake(db, client, result.form.persona)
        return {"client_id": str(client.id), "intake_form_id": str(row.id), "persona_name": row.persona_name}


class IntakeSubmit(BaseModel):
    """Payload PRD bagian 6. primary_goal/tone_style boleh string atau list."""

    client_id: uuid.UUID
    persona_name: str = Field(min_length=1, max_length=100)
    primary_goal: str | list[str]
    tone_style: str | list[str]
    keywords: list[str] = []
    dos_and_donts: DosAndDonts = DosAndDonts()
    off_limit_topics: list[str] = []
    handover_triggers: HandoverTriggers = HandoverTriggers()
    channels: list[str] = []
    clone_profile: CloneProfile | None = None


def _as_list(value: str | list[str]) -> list[str]:
    return value if isinstance(value, list) else [value]


@router.post("/intake/submit", status_code=201)
def submit_intake(body: IntakeSubmit, engine: Engine = Depends(get_engine)):
    with engine.session() as db:
        client = db.get(Client, body.client_id)
        if client is None:
            raise HTTPException(404, "Klien tidak ditemukan")
        persona = PersonaConfig(
            persona_name=body.persona_name,
            primary_goal=_as_list(body.primary_goal),
            tone_style=_as_list(body.tone_style),
            keywords=body.keywords,
            channels=body.channels,
            dos_and_donts=body.dos_and_donts,
            off_limit_topics=body.off_limit_topics,
            handover_triggers=body.handover_triggers,
            clone_profile=body.clone_profile,
        )
        row = save_intake(db, client, persona)
        return {"intake_form_id": str(row.id)}


class ClientCreate(BaseModel):
    """Profil baru. company_name adalah nama profil (orang atau merek); sisanya opsional."""

    company_name: str = Field(min_length=1, max_length=255)
    contact_person: str = ""
    contact_email: EmailStr | None = None


@router.post("/clients", status_code=201)
def create_client(body: ClientCreate, engine: Engine = Depends(get_engine)):
    with engine.session() as db:
        name = body.company_name.strip()
        client = upsert_client(
            db,
            ClientInfo(
                company_name=name,
                contact_person=body.contact_person.strip() or name,
                contact_email=body.contact_email or f"{uuid.uuid4().hex[:12]}@profil.lokal",
            ),
        )
        return {"client_id": str(client.id)}


@router.get("/clients/{client_id}/system-prompt")
def preview_prompt(client_id: uuid.UUID, engine: Engine = Depends(get_engine)):
    with engine.session() as db:
        client = db.get(Client, client_id)
        row = active_intake(db, client_id) if client else None
        if not row:
            raise HTTPException(404, "Klien atau intake aktif tidak ditemukan")
        return {"system_prompt": build_system_prompt(form_from_row(client, row))}


@router.delete("/clients/{client_id}")
def delete_client(client_id: uuid.UUID, engine: Engine = Depends(get_engine)):
    """Hapus klien beserta intake, akun kanal, percakapan, dan consent log."""
    with engine.session() as db:
        client = db.get(Client, client_id)
        if client is None:
            raise HTTPException(404, "Klien tidak ditemukan")
        conv_ids = [str(c) for c in db.scalars(select(Conversation.id).where(Conversation.client_id == client_id))]
        db.delete(client)
    for cid in conv_ids:
        engine.store.clear(cid)
    return {"deleted": True, "conversations": len(conv_ids)}


@router.delete("/clients/{client_id}/end-users/{end_user_id:path}")
def erase_user(client_id: uuid.UUID, end_user_id: str, engine: Engine = Depends(get_engine)):
    """API penghapusan data (PDP/GDPR). end_user_id berformat '<channel>:<id>', mis. 'telegram:12345'."""
    with engine.session() as db:
        report = erase_end_user(db, client_id, end_user_id)
    for cid in report.pop("conversation_ids"):
        engine.store.clear(cid)
    return report


# ---------- akun kanal ----------

class ChannelCreate(BaseModel):
    channel: Literal["telegram", "instagram", "messenger", "whatsapp", "whatsapp_baileys", "web"]
    credentials: dict[str, str] = {}
    label: str = ""
    verify: bool = True
    external_id: str | None = None  # wajib bila verify=false


def _account_view(acct: ChannelAccount) -> dict:
    return {
        "id": str(acct.id),
        "channel": acct.channel,
        "external_id": acct.external_id,
        "label": acct.label,
        "is_active": acct.is_active,
    }


def _baileys_webhook_target(settings, account_id: str) -> dict:
    path = f"/webhooks/baileys/{account_id}"
    if settings.public_base_url:
        return {"webhook_url": f"{settings.public_base_url}{path}"}
    return {"webhook_path": path}


def _baileys_connect(engine: Engine, creds: dict, account_id: str) -> dict:
    try:
        return engine.channels["whatsapp_baileys"].connect(creds, **_baileys_webhook_target(engine.settings, account_id))
    except ChannelError as exc:
        return {"status": "error", "error": str(exc)}


@router.post("/clients/{client_id}/channels", status_code=201)
def connect_channel(client_id: uuid.UUID, body: ChannelCreate, engine: Engine = Depends(get_engine)):
    """Hubungkan kanal ke profil. Kredensial dicek ke platform dulu (verify=true) sebelum disimpan."""
    s = engine.settings
    creds = dict(body.credentials)
    adapter = engine.channels[body.channel]
    account_id = uuid.uuid4()

    if body.channel == "web":
        external_id, label = new_web_key(), body.label or "Web widget"
    elif body.channel == "whatsapp_baileys":
        external_id, label = account_id.hex, body.label or "WhatsApp (Baileys)"
    elif body.verify:
        try:
            external_id, label = adapter.verify(creds)
        except ChannelError as exc:
            raise HTTPException(400, f"Kredensial ditolak platform: {exc}")
    elif body.external_id:
        external_id, label = body.external_id, ""
    else:
        raise HTTPException(400, "external_id wajib diisi bila verify=false")

    if body.channel == "telegram":
        creds["webhook_secret"] = uuid.uuid4().hex
    elif body.channel == "whatsapp_baileys":
        creds["webhook_secret"] = uuid.uuid4().hex
        creds["session_id"] = external_id

    with engine.session() as db:
        if db.get(Client, client_id) is None:
            raise HTTPException(404, "Klien tidak ditemukan")
        acct = ChannelAccount(
            id=account_id,
            client_id=client_id,
            channel=body.channel,
            external_id=external_id,
            label=body.label or label,
            credentials_enc=engine.box.encrypt(creds),
        )
        db.add(acct)
        try:
            db.flush()
        except IntegrityError:
            raise HTTPException(409, "Akun kanal ini sudah terhubung")
        view = _account_view(acct)

    notes: dict = {}
    if body.channel == "telegram":
        url = f"{s.public_base_url}/webhooks/telegram/{view['id']}"
        if s.public_base_url.startswith("https://"):
            try:
                adapter.set_webhook(creds, url)
                notes["webhook"] = {"url": url, "registered": True}
            except ChannelError as exc:
                notes["webhook"] = {"url": url, "registered": False, "error": str(exc)}
        else:
            notes["webhook"] = {
                "registered": False,
                "hint": "Set PUBLIC_BASE_URL (https) untuk webhook, atau jalankan: python -m engine.polling " + view["id"],
            }
    elif body.channel == "whatsapp_baileys":
        notes["whatsapp"] = _baileys_connect(engine, creds, view["id"])
        if not s.public_base_url:
            notes["whatsapp"]["hint"] = "PUBLIC_BASE_URL kosong: wa-bridge memakai ENGINE_BASE_URL untuk memanggil webhook."
    elif body.channel in ("instagram", "messenger", "whatsapp"):
        notes["meta_webhook"] = {
            "callback_url": f"{s.public_base_url}/webhooks/meta",
            "verify_token": "isi sama dengan META_VERIFY_TOKEN di server",
            "subscribe_fields": {
                "instagram": ["messages"],
                "messenger": ["messages"],
                "whatsapp": ["messages"],
            }[body.channel],
        }
    else:
        notes["web"] = {
            "config": f"/api/v1/web/{external_id}/config",
            "consent": f"/api/v1/web/{external_id}/consent",
            "chat": f"/api/v1/web/{external_id}/chat",
        }
    return {**view, **notes}


@router.get("/clients/{client_id}/channels")
def list_channels(client_id: uuid.UUID, engine: Engine = Depends(get_engine)):
    with engine.session() as db:
        rows = db.scalars(select(ChannelAccount).where(ChannelAccount.client_id == client_id))
        return [_account_view(a) for a in rows]


def _baileys_account(engine: Engine, client_id: uuid.UUID, account_id: uuid.UUID) -> tuple[dict, str]:
    with engine.session() as db:
        acct = db.get(ChannelAccount, account_id)
        if acct is None or acct.client_id != client_id or acct.channel != "whatsapp_baileys":
            raise HTTPException(404, "Akun WhatsApp tidak ditemukan")
        return engine.box.decrypt(acct.credentials_enc), str(acct.id)


@router.get("/clients/{client_id}/channels/{account_id}/whatsapp")
def baileys_status(client_id: uuid.UUID, account_id: uuid.UUID, engine: Engine = Depends(get_engine)):
    """Status sesi WhatsApp (qr/connecting/connected/logged_out) untuk polling dashboard."""
    creds, aid = _baileys_account(engine, client_id, account_id)
    adapter = engine.channels["whatsapp_baileys"]
    try:
        state = adapter.status(creds)
    except ChannelError as exc:
        raise HTTPException(502, f"wa-bridge tidak bisa dihubungi: {exc}")
    if state.get("status") == "disconnected":
        try:
            state = adapter.connect(creds, **_baileys_webhook_target(engine.settings, aid))
        except ChannelError as exc:
            state = {**state, "error": str(exc)}
    return state


@router.post("/clients/{client_id}/channels/{account_id}/whatsapp/connect")
def baileys_connect(client_id: uuid.UUID, account_id: uuid.UUID, engine: Engine = Depends(get_engine)):
    """Mulai ulang sesi WhatsApp (mis. setelah logout) dan tampilkan QR baru."""
    creds, aid = _baileys_account(engine, client_id, account_id)
    try:
        return engine.channels["whatsapp_baileys"].connect(creds, **_baileys_webhook_target(engine.settings, aid))
    except ChannelError as exc:
        raise HTTPException(502, f"wa-bridge tidak bisa dihubungi: {exc}")


@router.delete("/clients/{client_id}/channels/{account_id}")
def disconnect_channel(client_id: uuid.UUID, account_id: uuid.UUID, engine: Engine = Depends(get_engine)):
    with engine.session() as db:
        acct = db.get(ChannelAccount, account_id)
        if acct is None or acct.client_id != client_id:
            raise HTTPException(404, "Akun kanal tidak ditemukan")
        creds = engine.box.decrypt(acct.credentials_enc)
        channel = acct.channel
        db.delete(acct)
    if channel == "telegram":
        try:
            engine.channels["telegram"].delete_webhook(creds)
        except ChannelError:
            pass
    elif channel == "whatsapp_baileys":
        try:
            engine.channels["whatsapp_baileys"].logout(creds)
        except ChannelError:
            pass
    return {"deleted": True}


# ---------- dashboard agen manusia ----------

# Daftar percakapan dan pesan ada di routes_dashboard.py


class AgentReply(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


@router.post("/conversations/{conversation_id}/reply")
def agent_reply(conversation_id: uuid.UUID, body: AgentReply, engine: Engine = Depends(get_engine)):
    try:
        engine.agent_reply(conversation_id, body.text)
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    except ChannelError as exc:
        raise HTTPException(502, f"Gagal mengirim ke platform: {exc}")
    return {"sent": True}


class ResolveBody(BaseModel):
    action: Literal["resume_bot", "close"]


@router.post("/conversations/{conversation_id}/resolve")
def resolve_conversation(conversation_id: uuid.UUID, body: ResolveBody, engine: Engine = Depends(get_engine)):
    try:
        conv = engine.resolve(conversation_id, body.action)
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    return {"status": conv.status}


# ---------- basis pengetahuan (RAG) ----------

MAX_KNOWLEDGE_BYTES = 10 * 1024 * 1024
MAX_KNOWLEDGE_CHARS = 500_000


def _doc_view(doc: KnowledgeDocument) -> dict:
    return {
        "id": str(doc.id),
        "title": doc.title,
        "filename": doc.source_filename,
        "chunks": doc.chunk_count,
        "embedded": doc.embedded,
        "created_at": doc.created_at.isoformat(),
    }


def _require_client(db, client_id: uuid.UUID) -> None:
    if db.get(Client, client_id) is None:
        raise HTTPException(404, "Klien tidak ditemukan")


def _store_knowledge(engine: Engine, client_id: uuid.UUID, title: str, text: str, filename: str) -> dict:
    if len(text) > MAX_KNOWLEDGE_CHARS:
        raise HTTPException(413, f"Teks terlalu panjang (maks {MAX_KNOWLEDGE_CHARS} karakter)")
    with engine.session() as db:
        _require_client(db, client_id)
        try:
            doc = engine.kb.add_document(db, client_id, title, text, filename)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        return _doc_view(doc)


@router.post("/clients/{client_id}/knowledge", status_code=201)
def upload_knowledge(
    client_id: uuid.UUID, file: UploadFile = File(...), title: str = Form(""), engine: Engine = Depends(get_engine)
):
    """Unggah PDF, DOCX, atau file teks/markdown/CSV sebagai basis pengetahuan klien."""
    data = file.file.read(MAX_KNOWLEDGE_BYTES + 1)
    if len(data) > MAX_KNOWLEDGE_BYTES:
        raise HTTPException(413, "File terlalu besar (maks 10 MB)")
    try:
        text = extract_text(data, file.content_type or "", file.filename or "")
    except UnreadableDocument as exc:
        raise HTTPException(422, str(exc))
    return _store_knowledge(engine, client_id, title or file.filename or "Dokumen", text, file.filename or "")


class KnowledgeText(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    text: str = Field(min_length=1)


@router.post("/clients/{client_id}/knowledge/text", status_code=201)
def add_knowledge_text(client_id: uuid.UUID, body: KnowledgeText, engine: Engine = Depends(get_engine)):
    return _store_knowledge(engine, client_id, body.title, body.text, "")


@router.get("/clients/{client_id}/knowledge")
def list_knowledge(client_id: uuid.UUID, engine: Engine = Depends(get_engine)):
    with engine.session() as db:
        rows = db.scalars(
            select(KnowledgeDocument).where(KnowledgeDocument.client_id == client_id).order_by(KnowledgeDocument.created_at)
        )
        return [_doc_view(d) for d in rows]


@router.delete("/clients/{client_id}/knowledge/{doc_id}")
def delete_knowledge(client_id: uuid.UUID, doc_id: uuid.UUID, engine: Engine = Depends(get_engine)):
    with engine.session() as db:
        if not engine.kb.delete_document(db, client_id, doc_id):
            raise HTTPException(404, "Dokumen tidak ditemukan")
    return {"deleted": True}


@router.post("/clients/{client_id}/knowledge-reindex")
def reindex_knowledge(client_id: uuid.UUID, engine: Engine = Depends(get_engine)):
    """Embed ulang semua dokumen klien (setelah GEMINI_API_KEY diisi atau model embedding diganti)."""
    with engine.session() as db:
        try:
            return {"chunks": engine.kb.reindex(db, client_id)}
        except EmbeddingError as exc:
            raise HTTPException(502, f"Embedding gagal: {exc}")


class KnowledgeQuery(BaseModel):
    query: str = Field(min_length=1, max_length=600)


@router.post("/clients/{client_id}/knowledge/search")
def search_knowledge(client_id: uuid.UUID, body: KnowledgeQuery, engine: Engine = Depends(get_engine)):
    """Uji pencarian: apa yang akan ditemukan bot untuk pertanyaan ini."""
    with engine.session() as db:
        hits = engine.kb.search(db, client_id, body.query)
    return [{"title": h.title, "score": round(h.score, 3), "content": h.content} for h in hits]


class PromptPreview(BaseModel):
    """Draf persona (belum disimpan) untuk pratinjau System Prompt."""

    persona_name: str = Field("", max_length=100)
    primary_goal: str | list[str] = ""
    tone_style: str | list[str] = ""
    keywords: list[str] = []
    dos_and_donts: DosAndDonts = DosAndDonts()
    off_limit_topics: list[str] = []
    clone_profile: CloneProfile | None = None


@router.post("/clients/{client_id}/system-prompt/preview")
def preview_draft_prompt(client_id: uuid.UUID, body: PromptPreview, engine: Engine = Depends(get_engine)):
    """Susun prompt dari draf tanpa menyimpan. Sama persis dengan yang dipakai bot setelah disimpan."""
    with engine.session() as db:
        client = db.get(Client, client_id)
        if client is None:
            raise HTTPException(404, "Klien tidak ditemukan")
        info = ClientInfo(
            company_name=client.company_name, contact_person=client.contact_person, contact_email=client.contact_email
        )
    persona = PersonaConfig(
        persona_name=body.persona_name,
        primary_goal=_as_list(body.primary_goal) if body.primary_goal else [],
        tone_style=_as_list(body.tone_style) if body.tone_style else [],
        keywords=body.keywords,
        dos_and_donts=body.dos_and_donts,
        off_limit_topics=body.off_limit_topics,
        clone_profile=body.clone_profile,
    )
    prompt = build_system_prompt(IntakeForm(client=info, persona=persona))
    return {"system_prompt": prompt, "characters": len(prompt), "template": "clone" if body.clone_profile and body.clone_profile.active else "bisnis"}
