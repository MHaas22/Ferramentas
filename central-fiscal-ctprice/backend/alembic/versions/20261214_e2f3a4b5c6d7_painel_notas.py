"""Painel de Notas Fiscais espelhado na Central (revisão diária, alertas de inclusão e remoção)

Revision ID: e2f3a4b5c6d7
Revises: d1e2f3a4b5c6
Create Date: 2026-12-14
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "e2f3a4b5c6d7"
down_revision = "d1e2f3a4b5c6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "painel_notas",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("origem_id", sa.String(80), nullable=False),
        sa.Column("cnpj_emissor", sa.String(14), nullable=False),
        sa.Column("razao", sa.String(200)),
        sa.Column("grupo", sa.String(120)),
        sa.Column("uf", sa.String(2)),
        sa.Column("tipo", sa.String(20), nullable=False),
        sa.Column("tomador", sa.String(300)),
        sa.Column("tomador_cnpj", sa.String(14)),
        sa.Column("valor", sa.Numeric(15, 2)),
        sa.Column("frequencia", sa.String(40)),
        sa.Column("encerrado", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("dados", postgresql.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("incluida_em", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("visto_em", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("alterada_em", sa.DateTime(timezone=True)),
        sa.Column("removida_em", sa.DateTime(timezone=True)),
        sa.Column("revisada_em", sa.DateTime(timezone=True)),
        sa.Column("revisada_por", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("tenant_id", "origem_id", name="uq_painel_notas_origem"),
    )
    op.create_index("ix_painel_notas_tenant_cnpj", "painel_notas", ["tenant_id", "cnpj_emissor"])


def downgrade() -> None:
    op.drop_index("ix_painel_notas_tenant_cnpj", table_name="painel_notas")
    op.drop_table("painel_notas")
