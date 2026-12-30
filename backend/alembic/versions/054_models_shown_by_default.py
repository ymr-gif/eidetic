"""Models that answer are shown to people unless an admin hides them

`model_catalog.enabled` means "shown to people" and starts as yes. A model whose last admin
choice in the audit log was off stays off.

Downgrade: only what an admin last switched on, and the role models, stay on.

Revision ID: 054
Revises: 053
"""
from alembic import op
import sqlalchemy as sa

revision      = "054"
down_revision = "053"
branch_labels = None
depends_on    = None

# The newest on/off choice an admin made for each model
_LAST_CHOICE = """
    SELECT DISTINCT ON (detail->>'model_id')
           detail->>'model_id' AS model_id, detail->'changes'->>'enabled' AS choice
    FROM admin_audit_logs
    WHERE action = 'model_catalog.updated' AND detail->>'model_id' IS NOT NULL
      AND detail->'changes'->>'enabled' IS NOT NULL
    ORDER BY detail->>'model_id', created_at DESC
"""


def upgrade():
    op.execute(f"""
        UPDATE model_catalog SET enabled = true
        WHERE id NOT IN (SELECT model_id FROM ({_LAST_CHOICE}) c WHERE choice = 'false')
    """)
    op.alter_column("model_catalog", "enabled", server_default=sa.true())


def downgrade():
    import config
    op.get_bind().execute(sa.text(f"""
        UPDATE model_catalog SET enabled = false
        WHERE id NOT IN (SELECT model_id FROM ({_LAST_CHOICE}) c WHERE choice = 'true')
          AND id != ALL(:roles)
    """), {"roles": sorted(set(config.MODELS.values()))})
    op.alter_column("model_catalog", "enabled", server_default=sa.false())
