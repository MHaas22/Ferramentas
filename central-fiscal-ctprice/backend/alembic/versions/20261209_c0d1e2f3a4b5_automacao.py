"""Automação: chaves de acesso e registro dos comandos recebidos

Revision ID: c0d1e2f3a4b5
Revises: b9c0d1e2f3a4
Create Date: 2026-12-09
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "c0d1e2f3a4b5"
down_revision = "b9c0d1e2f3a4"
branch_labels = None
depends_on = None

JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "automation_keys",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("nome", sa.String(80), nullable=False),
        sa.Column("prefixo", sa.String(20), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("perfil", sa.String(10), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("criado_por", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id")),
        sa.Column("ativa", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("ultimo_uso_em", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("perfil IN ('admin', 'fiscal')", name="ck_automation_perfil"),
    )
    op.create_table(
        "automation_logs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("key_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("automation_keys.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("lote", sa.String(36), nullable=False),
        sa.Column("acao", sa.String(40), nullable=False),
        sa.Column("referencia", sa.String(160)),
        sa.Column("simulado", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("ok", sa.Boolean, nullable=False),
        sa.Column("resultado", JSON, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_automation_logs_tenant_data", "automation_logs", ["tenant_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_automation_logs_tenant_data", table_name="automation_logs")
    op.drop_table("automation_logs")
    op.drop_table("automation_keys")
