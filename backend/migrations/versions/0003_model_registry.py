"""model registry table (Postgres is the source of truth; JSON file only seeds it)

Revision ID: 0003
Revises: 0002
"""
from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "models",
        sa.Column("id", sa.String(300), primary_key=True),
        sa.Column("provider", sa.String(50), nullable=False),
        sa.Column("model_id", sa.String(250), nullable=False),
        sa.Column("display_name", sa.String(250), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("free_status", sa.String(30), nullable=False),
        sa.Column("capabilities", sa.JSON, nullable=False),
        sa.Column("modalities", sa.JSON, nullable=False),
        sa.Column("context_window", sa.Integer, nullable=True),
        sa.Column("max_output_tokens", sa.Integer, nullable=True),
        sa.Column("routing_weight", sa.Float, nullable=False),
        sa.Column("priority", sa.Integer, nullable=False),
        sa.Column("quota_requests_per_day", sa.Integer, nullable=True),
        sa.Column("quota_note", sa.Text, nullable=True),
        sa.Column("benchmark_scores", sa.JSON, nullable=False),
        sa.Column("admin_notes", sa.Text, nullable=True),
        sa.Column("available", sa.Boolean, nullable=True),
        sa.Column("discovered", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("last_seen_at", sa.DateTime, nullable=True),
        sa.Column("updated_at", sa.DateTime, server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_models_provider", "models", ["provider"])


def downgrade() -> None:
    op.drop_table("models")
