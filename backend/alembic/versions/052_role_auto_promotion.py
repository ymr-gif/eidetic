"""Add model check columns to model_catalog, and model_role_override: at most one row per
role that is routed away from its .env model.

Revision ID: 052
Revises: 051
"""
from alembic import op
import sqlalchemy as sa

revision      = "052"
down_revision = "051"
branch_labels = None
depends_on    = None


def upgrade():
    op.add_column("model_catalog", sa.Column("ttfb_ms",        sa.Integer(),               nullable=True))
    op.add_column("model_catalog", sa.Column("tool_ok",        sa.Boolean(),               nullable=True))
    op.add_column("model_catalog", sa.Column("verified_at",    sa.DateTime(timezone=True), nullable=True))
    op.add_column("model_catalog", sa.Column("reasoning_leak", sa.Boolean(),               nullable=True))

    op.create_table(
        "model_role_override",
        sa.Column("role",          sa.String(20),  primary_key=True),
        sa.Column("model_id",      sa.String(200), nullable=False),
        sa.Column("pinned",        sa.Boolean(),   nullable=False, server_default="false"),
        sa.Column("promoted_at",   sa.DateTime(timezone=True), nullable=True),
        sa.Column("reason",        sa.String(500), nullable=True),
        sa.Column("base_model_id", sa.String(200), nullable=False),
    )


def downgrade():
    op.drop_table("model_role_override")
    op.drop_column("model_catalog", "reasoning_leak")
    op.drop_column("model_catalog", "verified_at")
    op.drop_column("model_catalog", "tool_ok")
    op.drop_column("model_catalog", "ttfb_ms")
