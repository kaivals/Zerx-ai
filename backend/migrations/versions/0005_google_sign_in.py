"""users.google_sub for Sign in with Google. Additive: one nullable column, existing rows untouched.

Revision ID: 0005
Revises: 0004
"""
from alembic import op
import sqlalchemy as sa

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("users") as b:  # batch: SQLite can't ALTER constraints in place
        b.add_column(sa.Column("google_sub", sa.String(64), nullable=True))
    op.create_index("ix_users_google_sub", "users", ["google_sub"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_users_google_sub", "users")
    with op.batch_alter_table("users") as b:
        b.drop_column("google_sub")
