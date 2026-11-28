"""NFS-e: códigos de tributação municipal (cTribMun) consultados no ADN

Revision ID: d4e5f6a7b8c9
Revises: c3d4e5f6a7b8
Create Date: 2026-11-28 17:30:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d4e5f6a7b8c9"
down_revision: Union[str, Sequence[str], None] = "c3d4e5f6a7b8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "municipal_tax_codes",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("municipio_ibge", sa.String(7), nullable=False),
        sa.Column("codigo_trib_nacional", sa.String(6), nullable=False),
        sa.Column("codigo_trib_municipal", sa.String(3), nullable=False),
        sa.Column("aliquota", sa.Numeric(7, 4)),
        sa.Column("descricao", sa.String(255)),
        sa.Column("consultado_em", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("municipio_ibge", "codigo_trib_nacional", "codigo_trib_municipal", name="uq_municipal_tax_code"),
    )
    op.create_table(
        "municipal_tax_queries",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("municipio_ibge", sa.String(7), nullable=False),
        sa.Column("codigo_trib_nacional", sa.String(6), nullable=False),
        sa.Column("ambiente", sa.String(20), nullable=False),
        sa.Column("competencia", sa.Date, nullable=False),
        sa.Column("consultado_em", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("municipio_ibge", "codigo_trib_nacional", name="uq_municipal_tax_query"),
    )


def downgrade() -> None:
    op.drop_table("municipal_tax_queries")
    op.drop_table("municipal_tax_codes")
