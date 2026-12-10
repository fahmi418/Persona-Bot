"""Schema PostgreSQL dari PRD bagian 4, ditambah `channel_accounts`.

Tipe portabel: jalan di PostgreSQL (produksi) dan SQLite (dev/tes).
"""

import logging
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    LargeBinary,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    create_engine,
    inspect,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker
from sqlalchemy.pool import StaticPool

log = logging.getLogger(__name__)

Json = JSON().with_variant(JSONB(), "postgresql")


_clock_lock = threading.Lock()
_last_tick = datetime.min.replace(tzinfo=timezone.utc)


def utcnow() -> datetime:
    """Waktu UTC yang selalu naik: jam Windows kasar, dan urutan pesan bergantung pada created_at."""
    global _last_tick
    with _clock_lock:
        now = datetime.now(timezone.utc)
        if now <= _last_tick:
            now = _last_tick + timedelta(microseconds=1)
        _last_tick = now
        return now


def as_utc(dt: datetime | None) -> datetime | None:
    """SQLite mengembalikan datetime naif; semua waktu di sini UTC."""
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _pk() -> Mapped[uuid.UUID]:
    return mapped_column(Uuid, primary_key=True, default=uuid.uuid4)


def _fk(table: str) -> Mapped[uuid.UUID]:
    return mapped_column(Uuid, ForeignKey(f"{table}.id", ondelete="CASCADE"), nullable=False, index=True)


def _ts() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), default=utcnow)


class Base(DeclarativeBase):
    pass


class Client(Base):
    __tablename__ = "clients"

    id: Mapped[uuid.UUID] = _pk()
    company_name: Mapped[str] = mapped_column(String(255), nullable=False)
    contact_person: Mapped[str] = mapped_column(String(255), nullable=False)
    contact_email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    position: Mapped[str] = mapped_column(String(255), default="")
    industry: Mapped[str] = mapped_column(String(255), default="")
    phone: Mapped[str] = mapped_column(String(50), default="")
    created_at: Mapped[datetime] = _ts()

    intake_forms = relationship("ClientIntakeForm", cascade="all, delete-orphan")
    channel_accounts = relationship("ChannelAccount", cascade="all, delete-orphan")
    conversations = relationship("Conversation", cascade="all, delete-orphan")
    consent_logs = relationship("ConsentLog", cascade="all, delete-orphan")
    knowledge_documents = relationship("KnowledgeDocument", cascade="all, delete-orphan")


class ClientIntakeForm(Base):
    __tablename__ = "client_intake_forms"

    id: Mapped[uuid.UUID] = _pk()
    client_id: Mapped[uuid.UUID] = _fk("clients")
    persona_name: Mapped[str] = mapped_column(String(100), nullable=False)
    primary_goal: Mapped[str] = mapped_column(Text, nullable=False)
    tone_style: Mapped[str] = mapped_column(Text, nullable=False)
    keywords: Mapped[list] = mapped_column(Json, default=list)
    dos_and_donts: Mapped[dict] = mapped_column(Json, default=dict)
    off_limit_topics: Mapped[list] = mapped_column(Json, default=list)
    handover_triggers: Mapped[dict] = mapped_column(Json, default=dict)
    channels: Mapped[list] = mapped_column(Json, default=list)
    clone_profile: Mapped[dict] = mapped_column(Json, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = _ts()


class ChannelAccount(Base):
    """Satu akun kanal milik klien (bot Telegram, akun IG, nomor WhatsApp, widget web)."""

    __tablename__ = "channel_accounts"
    __table_args__ = (UniqueConstraint("channel", "external_id"),)

    id: Mapped[uuid.UUID] = _pk()
    client_id: Mapped[uuid.UUID] = _fk("clients")
    channel: Mapped[str] = mapped_column(String(50), nullable=False)
    external_id: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    label: Mapped[str] = mapped_column(String(255), default="")
    credentials_enc: Mapped[str] = mapped_column(Text, default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = _ts()


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[uuid.UUID] = _pk()
    client_id: Mapped[uuid.UUID] = _fk("clients")
    channel_account_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("channel_accounts.id", ondelete="SET NULL"), nullable=True
    )
    end_user_id: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    channel: Mapped[str] = mapped_column(String(50), nullable=False)
    status: Mapped[str] = mapped_column(String(50), default="active_bot", index=True)
    session_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    handover_reason: Mapped[str | None] = mapped_column(String(100), nullable=True)
    failure_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    messages = relationship("Message", cascade="all, delete-orphan", order_by="Message.created_at")


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[uuid.UUID] = _pk()
    conversation_id: Mapped[uuid.UUID] = _fk("conversations")
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(String(20), default="bot")
    provider: Mapped[str] = mapped_column(String(30), default="")
    tokens_used: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = _ts()


class ConsentLog(Base):
    __tablename__ = "consent_logs"

    id: Mapped[uuid.UUID] = _pk()
    client_id: Mapped[uuid.UUID] = _fk("clients")
    end_user_id: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    consent_given: Mapped[bool] = mapped_column(Boolean, nullable=False)
    consent_text: Mapped[str] = mapped_column(Text, nullable=False)
    ip_address: Mapped[str | None] = mapped_column(String(45), nullable=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


def normalize_url(url: str) -> str:
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


def postgres_options(url: str) -> dict:
    options: dict = {"pool_pre_ping": True}
    if make_url(url).port == 6543:  # transaction pooler (Supabase) tidak mendukung prepared statement
        options["connect_args"] = {"prepare_threshold": None}
    return options


def enable_row_level_security(engine) -> None:
    """Nyalakan RLS tanpa policy pada tabel kita (PostgreSQL).

    Di Supabase, tabel di schema public bisa diakses lewat Data API dengan kunci publik bila RLS mati.
    Engine tersambung sebagai pemilik tabel sehingga tidak terpengaruh.
    """
    if engine.dialect.name != "postgresql":
        return
    quote = engine.dialect.identifier_preparer.quote
    with engine.begin() as conn:
        enabled = set(
            conn.execute(
                text("select relname from pg_class where relrowsecurity and relnamespace = current_schema()::regnamespace")
            ).scalars()
        )
        for table in Base.metadata.sorted_tables:
            if table.name not in enabled:
                conn.execute(text(f"ALTER TABLE {quote(table.name)} ENABLE ROW LEVEL SECURITY"))


def make_session_factory(database_url: str) -> sessionmaker:
    url = normalize_url(database_url)
    kwargs: dict = {}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
        if ":memory:" in url or url.rstrip("/") == "sqlite:":
            kwargs["poolclass"] = StaticPool
    else:
        kwargs.update(postgres_options(url))
    engine = create_engine(url, **kwargs)
    Base.metadata.create_all(engine)
    add_missing_columns(engine)
    enable_row_level_security(engine)
    return sessionmaker(engine, expire_on_commit=False)


def add_missing_columns(engine) -> list[str]:
    """Migrasi ringan: tambahkan kolom yang ada di model tetapi belum ada di database lama.

    create_all hanya membuat tabel baru, tidak mengubah tabel yang sudah ada. Kolom ditambahkan
    sebagai nullable (aman untuk baris lama); kode membaca nilai kosong sebagai default.
    Tidak menghapus atau mengubah kolom. Untuk perubahan lebih besar, pakai Alembic.
    """
    added: list[str] = []
    inspector = inspect(engine)
    quote = engine.dialect.identifier_preparer.quote
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if not inspector.has_table(table.name):
                continue
            existing = {c["name"] for c in inspector.get_columns(table.name)}
            for column in table.columns:
                if column.name in existing:
                    continue
                ddl_type = column.type.compile(dialect=engine.dialect)
                conn.execute(text(f"ALTER TABLE {quote(table.name)} ADD COLUMN {quote(column.name)} {ddl_type}"))
                added.append(f"{table.name}.{column.name}")
    if added:
        log.warning("Database lama dimigrasi, kolom ditambahkan: %s", ", ".join(added))
    return added


@contextmanager
def session_scope(factory: sessionmaker):
    db = factory()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


class KnowledgeDocument(Base):
    """Dokumen basis pengetahuan (FAQ, katalog, SOP) milik satu klien untuk RAG."""

    __tablename__ = "knowledge_documents"

    id: Mapped[uuid.UUID] = _pk()
    client_id: Mapped[uuid.UUID] = _fk("clients")
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    source_filename: Mapped[str] = mapped_column(String(255), default="")
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    embedded: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = _ts()

    chunks = relationship("KnowledgeChunk", cascade="all, delete-orphan", order_by="KnowledgeChunk.ordinal")


class KnowledgeChunk(Base):
    """Potongan teks + embedding float32 (bytes). Pencarian cosine dilakukan di aplikasi."""

    __tablename__ = "knowledge_chunks"

    id: Mapped[uuid.UUID] = _pk()
    document_id: Mapped[uuid.UUID] = _fk("knowledge_documents")
    client_id: Mapped[uuid.UUID] = _fk("clients")
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
