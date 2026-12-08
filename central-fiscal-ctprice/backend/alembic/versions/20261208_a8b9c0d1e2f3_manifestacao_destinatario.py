"""Manifestação do destinatário (eventos 2102xx no Ambiente Nacional) sobre NF-e recebidas

Revision ID: a8b9c0d1e2f3
Revises: e1f2a3b4c5d6
Create Date: 2026-12-08
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "a8b9c0d1e2f3"
down_revision = "e1f2a3b4c5d6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "manifestacoes",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("received_document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tipo_evento", sa.String(6), nullable=False),
        sa.Column("justificativa", sa.String(255)),
        sa.Column("status", sa.String(20), nullable=False, server_default="pendente"),
        sa.Column("protocolo", sa.String(20)),
        sa.Column("cstat", sa.String(4)),
        sa.Column("xmotivo", sa.String(400)),
        sa.Column("xml_path", sa.String(400)),
        sa.Column("xml_ret_path", sa.String(400)),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "received_document_id"],
                                ["received_documents.tenant_id", "received_documents.id"], ondelete="RESTRICT"),
        sa.CheckConstraint("tipo_evento IN ('210200','210210','210220','210240')", name="ck_manif_tipo"),
        sa.CheckConstraint("status IN ('pendente','registrado','rejeitado','resultado_incerto')", name="ck_manif_status"),
    )
    op.create_index("ix_manif_status", "manifestacoes", ["status"])


def downgrade() -> None:
    op.drop_index("ix_manif_status", table_name="manifestacoes")
    op.drop_table("manifestacoes")
