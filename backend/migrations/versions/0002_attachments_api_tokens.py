"""attachments + api tokens (with scopes, expiry, per-token rate limit)

Some databases already have these tables (made by the old create_all() at
startup, before migrations existed), so each step only adds what is missing.
Additive only: nothing is dropped or rewritten.

Revision ID: 0002
Revises: 0001
"""
from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columns(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def new_token_columns() -> list[sa.Column]:
    return [
        sa.Column("token_prefix", sa.String(24), nullable=False, server_default=""),
        sa.Column("scopes", sa.String(200), nullable=False, server_default="chat,files,usage"),
        sa.Column("rate_limit_per_minute", sa.Integer, nullable=False, server_default="60"),
        sa.Column("expires_at", sa.DateTime, nullable=True),
    ]


def upgrade() -> None:
    tables = _tables()

    if "attachments" not in tables:
        op.create_table(
            "attachments",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
            sa.Column("conversation_id", sa.Integer, sa.ForeignKey("conversations.id"), nullable=True),
            sa.Column("filename", sa.String(255), nullable=False),
            sa.Column("content_type", sa.String(100), nullable=False),
            sa.Column("size_bytes", sa.BigInteger, nullable=False),
            sa.Column("r2_key", sa.String(500), nullable=False),
            sa.Column("created_at", sa.DateTime, server_default=sa.func.now(), nullable=False),
            sa.Column("is_deleted", sa.Boolean, nullable=False),
        )
        op.create_index("ix_attachments_id", "attachments", ["id"])
        op.create_index("ix_attachments_user_id", "attachments", ["user_id"])
        op.create_index("ix_attachments_conversation_id", "attachments", ["conversation_id"])

    if "api_tokens" not in tables:
        op.create_table(
            "api_tokens",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
            sa.Column("name", sa.String(100), nullable=False),
            sa.Column("token_hash", sa.String(255), nullable=False),
            *new_token_columns(),
            sa.Column("last_used_at", sa.DateTime, nullable=True),
            sa.Column("created_at", sa.DateTime, server_default=sa.func.now(), nullable=False),
            sa.Column("is_active", sa.Boolean, nullable=False),
        )
        op.create_index("ix_api_tokens_id", "api_tokens", ["id"])
        op.create_index("ix_api_tokens_user_id", "api_tokens", ["user_id"])
        op.create_index("ix_api_tokens_token_hash", "api_tokens", ["token_hash"], unique=True)
    else:
        missing = [c for c in new_token_columns() if c.name not in _columns("api_tokens")]
        if missing:
            with op.batch_alter_table("api_tokens") as batch:
                for c in missing:
                    batch.add_column(c)


def downgrade() -> None:
    # Neither table exists at 0001. Destructive: only run deliberately.
    op.drop_table("api_tokens")
    op.drop_table("attachments")
