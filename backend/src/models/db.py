"""
SQLAlchemy ORM models and async database engine setup.
"""
from datetime import datetime
from sqlalchemy import (
    String, Integer, Boolean, DateTime, Text, Float, ForeignKey, BigInteger, JSON, UniqueConstraint, LargeBinary,
    false as sa_false, true as sa_true
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from sqlalchemy.sql import func

from src.config.settings import settings


# ─── Engine & Session ────────────────────────────────────────────────────────

_sqlite = settings.zerx_database_url.startswith("sqlite")
engine = create_async_engine(
    settings.zerx_database_url,
    echo=settings.zerx_env == "development",
    connect_args=(
        {"check_same_thread": False} if _sqlite
        # PgBouncer (Neon's "-pooler" host) can't keep asyncpg's prepared statements.
        else {"statement_cache_size": 0} if "-pooler." in settings.zerx_database_url
        else {}
    ),
    **({} if _sqlite else {
        "pool_pre_ping": True,   # Neon suspends after 5 idle minutes and drops connections
        "pool_recycle": 240,
        "pool_size": 5,          # Free Neon allows ~100 connections; one small instance needs few
        "max_overflow": 5,
        "pool_timeout": 15,
    }),
)

AsyncSessionLocal = async_sessionmaker(engine, expire_on_commit=False)


async def get_db() -> AsyncSession:
    async with AsyncSessionLocal() as session:
        yield session


# ─── Base ────────────────────────────────────────────────────────────────────

class Base(DeclarativeBase):
    pass


# ─── Tables ──────────────────────────────────────────────────────────────────

class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[str] = mapped_column(String(100), nullable=True)
    role: Mapped[str] = mapped_column(String(20), default="user", nullable=False)
    google_sub: Mapped[str | None] = mapped_column(String(64), unique=True, index=True, nullable=True)  # Google account id
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    conversations: Mapped[list["Conversation"]] = relationship("Conversation", back_populates="user")
    usage_records: Mapped[list["UsageRecord"]] = relationship("UsageRecord", back_populates="user")
    api_tokens: Mapped[list["APIToken"]] = relationship("APIToken", back_populates="user", cascade="all, delete-orphan")


class APIToken(Base):
    """Internal ZERX API tokens - auto-provisioned for each user."""
    __tablename__ = "api_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)  # e.g. "Default", "Mobile App"
    token_hash: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    token_prefix: Mapped[str] = mapped_column(String(24), nullable=False, server_default="")  # shown in UI
    scopes: Mapped[str] = mapped_column(String(200), nullable=False, server_default="chat,files,usage")
    rate_limit_per_minute: Mapped[int] = mapped_column(Integer, nullable=False, server_default="60")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    @property
    def scope_list(self) -> list[str]:
        return [s for s in self.scopes.split(",") if s]

    user: Mapped["User"] = relationship("User", back_populates="api_tokens")


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=True)
    agent_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # None = ZERX with every skill
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    user: Mapped["User"] = relationship("User", back_populates="conversations")
    messages: Mapped[list["Message"]] = relationship(
        "Message", back_populates="conversation", order_by="Message.created_at"
    )


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    conversation_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("conversations.id"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(20), nullable=False)  # user | assistant | system
    content: Mapped[str] = mapped_column(Text, nullable=False)
    model_id: Mapped[str] = mapped_column(String(200), nullable=True)  # which model generated this
    provider: Mapped[str] = mapped_column(String(50), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    conversation: Mapped["Conversation"] = relationship("Conversation", back_populates="messages")


class UsageRecord(Base):
    __tablename__ = "usage_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    request_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    model_id: Mapped[str] = mapped_column(String(200), nullable=False)
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    task_type: Mapped[str] = mapped_column(String(50), nullable=True)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    fallback_occurred: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[str] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)

    user: Mapped["User"] = relationship("User", back_populates="usage_records")


class ProviderConnection(Base):
    """A user's own provider account (e.g. OpenRouter via its official PKCE flow). The key is encrypted."""
    __tablename__ = "provider_connections"
    __table_args__ = (UniqueConstraint("user_id", "provider"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    encrypted_key: Mapped[str] = mapped_column(Text, nullable=False)
    key_hint: Mapped[str] = mapped_column(String(16), nullable=False)  # "…abcd", for display only
    model_id: Mapped[str | None] = mapped_column(String(200), nullable=True)  # the user's pick; None = automatic
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class Attachment(Base):
    """File attachments stored in Cloudflare R2."""
    __tablename__ = "attachments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    conversation_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("conversations.id"), nullable=True, index=True)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(100), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    r2_key: Mapped[str] = mapped_column(String(500), nullable=False)  # R2 object path
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False)


class ModelRecord(Base):
    """Model registry — source of truth. Seeded from registry_data.json, updated by discovery and admins."""
    __tablename__ = "models"

    id: Mapped[str] = mapped_column(String(300), primary_key=True)  # "provider::model_id"
    provider: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    model_id: Mapped[str] = mapped_column(String(250), nullable=False)
    display_name: Mapped[str] = mapped_column(String(250), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    free_status: Mapped[str] = mapped_column(String(30), nullable=False)
    capabilities: Mapped[list] = mapped_column(JSON, nullable=False)
    modalities: Mapped[list] = mapped_column(JSON, nullable=False)
    context_window: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    routing_weight: Mapped[float] = mapped_column(Float, nullable=False)
    priority: Mapped[int] = mapped_column(Integer, nullable=False)
    quota_requests_per_day: Mapped[int | None] = mapped_column(Integer, nullable=True)
    quota_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    benchmark_scores: Mapped[dict] = mapped_column(JSON, nullable=False)
    admin_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    available: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    discovered: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_false())
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class UserMemory(Base):
    """Something ZERX remembers about a user. They see, add and delete these on the Memory panel."""
    __tablename__ = "user_memories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    content: Mapped[str] = mapped_column(String(300), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)


class GeneratedImage(Base):
    """A picture ZERX created. Kept in Postgres so no paid object storage is needed; served by its random token."""
    __tablename__ = "generated_images"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    content_type: Mapped[str] = mapped_column(String(50), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    data: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    uploaded: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())  # a user's upload (no R2)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)


class ScheduledTask(Base):
    """Something ZERX does for a user on a schedule; each run's result is posted to the task's conversation."""
    __tablename__ = "scheduled_tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    interval_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)  # None = run once
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, server_default="UTC")
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime, index=True, nullable=True)  # UTC; None = done
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_true())
    conversation_id: Mapped[int | None] = mapped_column(ForeignKey("conversations.id", ondelete="SET NULL"), nullable=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_status: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)


class Skill(Base):
    """A reusable ability: instructions plus the tools it may use (src/skills.py). owner None = for everyone."""
    __tablename__ = "skills"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(60), unique=True, nullable=False)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=True)
    name: Mapped[str] = mapped_column(String(60), nullable=False)
    description: Mapped[str] = mapped_column(String(300), nullable=False)
    keywords: Mapped[str] = mapped_column(String(500), nullable=False, server_default="")  # when to load it
    instructions: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    tools: Mapped[list] = mapped_column(JSON, nullable=False)  # subset of skills.TOOLS
    builtin: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_false())
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)


class Agent(Base):
    """A named assistant made of skills, with its own personality. owner None = for everyone."""
    __tablename__ = "agents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=True)
    name: Mapped[str] = mapped_column(String(60), nullable=False)
    icon: Mapped[str] = mapped_column(String(16), nullable=False, server_default="🤖")
    description: Mapped[str] = mapped_column(String(300), nullable=False, server_default="")
    instructions: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    skills: Mapped[list] = mapped_column(JSON, nullable=False)  # skill slugs
    builtin: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_false())
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)


class AppSetting(Base):
    """A limit an admin changed in the app (src/api/limits.py); overrides the env/default value."""
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[int] = mapped_column(BigInteger, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)


class Trace(Base):
    """One chat turn, step by step, for the admin traces dashboard (src/tracing.py). Kept 14 days."""
    __tablename__ = "traces"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    conversation_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(10), nullable=False)  # ok | error
    input: Mapped[str] = mapped_column(Text, nullable=False)
    output: Mapped[str] = mapped_column(Text, nullable=False)
    error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    model_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    provider: Mapped[str | None] = mapped_column(String(50), nullable=True)
    task_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    ttft_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)  # time to the first word of the answer
    steps: Mapped[list] = mapped_column(JSON, nullable=False)
    meta: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)


class OwlSource(Base):
    """A feed, sitemap or page Owl crawls (src/api/owl_index.py)."""
    __tablename__ = "owl_sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    url: Mapped[str] = mapped_column(String(1000), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False, server_default="")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_true())
    last_crawled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_status: Mapped[str | None] = mapped_column(String(300), nullable=True)
    pages: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)


class OwlPage(Base):
    """A page Owl crawled and keeps for search. Kept zerx_owl_keep_days."""
    __tablename__ = "owl_pages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("owl_sources.id", ondelete="CASCADE"), index=True, nullable=False)
    url: Mapped[str] = mapped_column(String(1000), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False, server_default="")
    text: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    published_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True, nullable=False)


def _upgrade(sync_conn) -> None:
    from pathlib import Path
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import inspect

    cfg = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    cfg.attributes["connection"] = sync_conn
    tables = inspect(sync_conn).get_table_names()
    if "users" in tables and "alembic_version" not in tables:
        # DB created by the old create_all() — adopt it at the baseline, then upgrade.
        command.stamp(cfg, "0001")
    command.upgrade(cfg, "head")


async def create_tables():
    """Bring the schema to the latest migration (name kept for existing callers)."""
    # ponytail: migrates on startup; with many replicas run `alembic upgrade head` in deploy instead
    async with engine.begin() as conn:
        await conn.run_sync(_upgrade)
