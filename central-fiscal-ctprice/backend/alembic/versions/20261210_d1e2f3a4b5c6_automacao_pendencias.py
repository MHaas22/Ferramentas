"""Automação: pendências resolvidas na tela (painel de saúde da integração)

Revision ID: d1e2f3a4b5c6
Revises: c0d1e2f3a4b5
Create Date: 2026-12-10
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "d1e2f3a4b5c6"
down_revision = "c0d1e2f3a4b5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("automation_logs", sa.Column("resolvido_em", sa.DateTime(timezone=True), nullable=True))
    op.add_column("automation_logs", sa.Column("resolvido_por", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key("fk_automation_logs_resolvido_por", "automation_logs", "users", ["resolvido_por"], ["id"],
                          ondelete="SET NULL")


def downgrade() -> None:
    op.drop_constraint("fk_automation_logs_resolvido_por", "automation_logs", type_="foreignkey")
    op.drop_column("automation_logs", "resolvido_por")
    op.drop_column("automation_logs", "resolvido_em")
