"""Pedido de nota pelo link: código de acesso por emissor e pedidos recebidos.

Revision ID: e8f9a0b1c2d3
Revises: d7e8f9a0b1c2
Create Date: 2026-12-30
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "e8f9a0b1c2d3"
down_revision = "d7e8f9a0b1c2"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)
TS = sa.DateTime(timezone=True)


def _datas():
    return (sa.Column("created_at", TS, server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", TS, server_default=sa.func.now(), nullable=False))


def _do_emissor():
    return sa.ForeignKeyConstraint(["tenant_id", "issuer_id"], ["issuers.tenant_id", "issuers.id"], ondelete="RESTRICT")


def upgrade() -> None:
    op.create_table(
        "pedido_acessos",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("tenant_id", UUID, sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("issuer_id", UUID, nullable=False),
        sa.Column("codigo_cifrado", sa.LargeBinary(), nullable=False),
        sa.Column("ativo", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("criado_por", UUID, sa.ForeignKey("users.id")),
        sa.Column("ultimo_uso_em", TS),
        *_datas(), _do_emissor(),
        sa.UniqueConstraint("tenant_id", "issuer_id", name="uq_pedido_acesso_emissor"),
    )
    op.create_table(
        "pedidos_nota",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("tenant_id", UUID, sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("issuer_id", UUID, nullable=False),
        sa.Column("protocolo", sa.Integer(), sa.Identity(), nullable=False, unique=True),
        sa.Column("chave_envio", UUID, nullable=False, unique=True),
        sa.Column("status", sa.String(12), server_default="recebido", nullable=False),
        sa.Column("sem_tomador", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("tomador", postgresql.JSONB(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("service_profile_id", UUID),
        sa.Column("servico_nome", sa.String(120)),
        sa.Column("competencia", sa.Date(), nullable=False),
        sa.Column("valor", sa.Numeric(15, 2), nullable=False),
        sa.Column("descricao", sa.String(1000), nullable=False),
        sa.Column("solicitante", sa.String(120), nullable=False),
        sa.Column("contato", sa.String(160), nullable=False),
        sa.Column("ip", sa.String(64)),
        sa.Column("motivo_devolucao", sa.String(500)),
        sa.Column("decidido_por", UUID, sa.ForeignKey("users.id")),
        sa.Column("decidido_em", TS),
        sa.Column("job_id", UUID, sa.ForeignKey("emission_jobs.id")),
        *_datas(), _do_emissor(),
        sa.CheckConstraint("status IN ('recebido', 'autorizado', 'devolvido')", name="ck_pedido_status"),
        sa.CheckConstraint("extract(day from competencia) = 1", name="ck_pedido_competencia"),
    )
    op.create_index("ix_pedidos_fila", "pedidos_nota", ["tenant_id", "status", "created_at"])


def downgrade() -> None:
    op.drop_table("pedidos_nota")
    op.drop_table("pedido_acessos")
