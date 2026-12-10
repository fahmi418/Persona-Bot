"""Operasi data: simpan intake, buat akun kanal, hapus data end-user."""

import secrets
import uuid

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from .db import ChannelAccount, Client, ClientIntakeForm, ConsentLog, Conversation
from .schemas import (
    ClientInfo,
    CloneProfile,
    DosAndDonts,
    HandoverTriggers,
    IntakeForm,
    PersonaConfig,
)


def upsert_client(db: Session, info: ClientInfo) -> Client:
    """Klien dikenali lewat email kontak (UNIQUE di schema PRD)."""
    client = db.scalar(select(Client).where(Client.contact_email == info.contact_email))
    if client is None:
        client = Client(contact_email=info.contact_email)
        db.add(client)
    client.company_name = info.company_name
    client.contact_person = info.contact_person
    client.position = info.position
    client.industry = info.industry
    client.phone = info.phone
    db.flush()
    return client


def save_intake(db: Session, client: Client, persona: PersonaConfig) -> ClientIntakeForm:
    """Simpan versi intake baru dan nonaktifkan versi sebelumnya."""
    db.execute(
        update(ClientIntakeForm)
        .where(ClientIntakeForm.client_id == client.id, ClientIntakeForm.is_active.is_(True))
        .values(is_active=False)
    )
    row = ClientIntakeForm(
        client_id=client.id,
        persona_name=persona.persona_name,
        primary_goal=", ".join(persona.primary_goal),
        tone_style=", ".join(persona.tone_style),
        keywords=persona.keywords,
        dos_and_donts=persona.dos_and_donts.model_dump(),
        off_limit_topics=persona.off_limit_topics,
        handover_triggers=persona.handover_triggers.model_dump(),
        channels=persona.channels,
        clone_profile=persona.clone_profile.model_dump() if persona.clone_profile else {},
        is_active=True,
    )
    db.add(row)
    db.flush()
    return row


def active_intake(db: Session, client_id: uuid.UUID) -> ClientIntakeForm | None:
    return db.scalar(
        select(ClientIntakeForm)
        .where(ClientIntakeForm.client_id == client_id, ClientIntakeForm.is_active.is_(True))
        .order_by(ClientIntakeForm.created_at.desc())
        .limit(1)
    )


def _load_clone(raw: dict | None) -> CloneProfile | None:
    if not raw:
        return None
    try:
        return CloneProfile.model_validate(raw)
    except ValueError:  # data lama yang tidak lagi memenuhi batas: pakai template bisnis saja
        return None


def form_from_row(client: Client, row: ClientIntakeForm) -> IntakeForm:
    return IntakeForm(
        client=ClientInfo(
            contact_person=client.contact_person,
            position=client.position,
            company_name=client.company_name,
            industry=client.industry,
            contact_email=client.contact_email,
            phone=client.phone,
        ),
        persona=PersonaConfig(
            persona_name=row.persona_name,
            primary_goal=[row.primary_goal] if row.primary_goal else [],
            tone_style=[row.tone_style] if row.tone_style else [],
            keywords=row.keywords or [],
            channels=row.channels or [],
            dos_and_donts=DosAndDonts.model_validate(row.dos_and_donts or {}),
            off_limit_topics=row.off_limit_topics or [],
            handover_triggers=HandoverTriggers.model_validate(row.handover_triggers or {}),
            clone_profile=_load_clone(row.clone_profile),
        ),
    )


def new_web_key() -> str:
    return "wk_" + secrets.token_urlsafe(18)


def erase_end_user(db: Session, client_id: uuid.UUID, end_user_id: str) -> dict:
    """Hapus seluruh jejak satu end-user: percakapan, pesan, dan consent log (hak penghapusan data)."""
    conv_ids = [
        str(c)
        for c in db.scalars(
            select(Conversation.id).where(
                Conversation.client_id == client_id, Conversation.end_user_id == end_user_id
            )
        )
    ]
    for conv in db.scalars(
        select(Conversation).where(Conversation.client_id == client_id, Conversation.end_user_id == end_user_id)
    ):
        db.delete(conv)
    consents = db.execute(
        delete(ConsentLog).where(ConsentLog.client_id == client_id, ConsentLog.end_user_id == end_user_id)
    ).rowcount
    return {"conversation_ids": conv_ids, "conversations": len(conv_ids), "consent_logs": consents}


def accounts_by_external_id(db: Session, channel: str, external_ids: list[str]) -> dict[str, ChannelAccount]:
    if not external_ids:
        return {}
    rows = db.scalars(
        select(ChannelAccount).where(
            ChannelAccount.channel == channel,
            ChannelAccount.external_id.in_(external_ids),
            ChannelAccount.is_active.is_(True),
        )
    )
    return {a.external_id: a for a in rows}
