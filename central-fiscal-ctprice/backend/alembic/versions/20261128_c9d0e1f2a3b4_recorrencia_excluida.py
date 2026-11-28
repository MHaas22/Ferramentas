"""Excluir programação (oculta e encerrada quando já tem notas)

Revision ID: c9d0e1f2a3b4
Revises: b8c9d0e1f2a3
Create Date: 2026-11-28
"""
import sqlalchemy as sa
from alembic import op

revision = "c9d0e1f2a3b4"
down_revision = "b8c9d0e1f2a3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("recurrence_rules", sa.Column("excluida_em", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("recurrence_rules", "excluida_em")
