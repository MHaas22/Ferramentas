"""Permissões por módulo no vínculo usuário-empresa (fiscal/consulta)

Revision ID: e1f2a3b4c5d6
Revises: d0e1f2a3b4c5
Create Date: 2026-12-01
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "e1f2a3b4c5d6"
down_revision = "d0e1f2a3b4c5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("memberships", sa.Column("permissoes", sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
                                           nullable=True))


def downgrade() -> None:
    op.drop_column("memberships", "permissoes")
