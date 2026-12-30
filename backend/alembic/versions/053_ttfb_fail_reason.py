"""Add model_catalog.ttfb_fail_reason, so a failed first-word check differs from one
never run.

Revision ID: 053
Revises: 052
"""
from alembic import op
import sqlalchemy as sa

revision      = "053"
down_revision = "052"
branch_labels = None
depends_on    = None


def upgrade():
    op.add_column("model_catalog", sa.Column("ttfb_fail_reason", sa.String(40), nullable=True))


def downgrade():
    op.drop_column("model_catalog", "ttfb_fail_reason")
