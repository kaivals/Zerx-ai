"""generated_images.uploaded: the table also keeps users' image uploads for 24 hours when R2 is off.
Additive: one column with a default.

Revision ID: 0010
Revises: 0009
"""
from alembic import op
import sqlalchemy as sa

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("generated_images", sa.Column("uploaded", sa.Boolean(), server_default=sa.false(), nullable=False))


def downgrade() -> None:
    op.drop_column("generated_images", "uploaded")
