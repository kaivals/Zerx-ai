"""provider_connections.model_id: the model a user picked for their own key. Additive: one nullable column.

Revision ID: 0006
Revises: 0005
"""
from alembic import op
import sqlalchemy as sa

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("provider_connections") as b:
        b.add_column(sa.Column("model_id", sa.String(200), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("provider_connections") as b:
        b.drop_column("model_id")
