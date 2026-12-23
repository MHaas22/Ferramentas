"""Código do serviço na prefeitura (web service de Guarulhos) no perfil de serviço.

Revision ID: c6d7e8f9a0b1
Revises: b5c6d7e8f9a0
Create Date: 2026-12-23
"""
import sqlalchemy as sa
from alembic import op

revision = "c6d7e8f9a0b1"
down_revision = "b5c6d7e8f9a0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("service_profiles", sa.Column("codigo_servico_prefeitura", sa.String(20)))


def downgrade() -> None:
    op.drop_column("service_profiles", "codigo_servico_prefeitura")
