"""Link de pedidos só com o CNPJ: sai o código por empresa, fica o bloqueio por emissor.

Revision ID: f9a0b1c2d3e4
Revises: e8f9a0b1c2d3
Create Date: 2026-12-30
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "f9a0b1c2d3e4"
down_revision = "e8f9a0b1c2d3"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)
TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.add_column("issuers", sa.Column("aceita_pedido_link", sa.Boolean(), server_default=sa.true(), nullable=False))
    op.drop_table("pedido_acessos")


def downgrade() -> None:
    op.create_table(
        "pedido_acessos",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("tenant_id", UUID, sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("issuer_id", UUID, nullable=False),
        sa.Column("codigo_cifrado", sa.LargeBinary(), nullable=False),
        sa.Column("ativo", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("criado_por", UUID, sa.ForeignKey("users.id")),
        sa.Column("ultimo_uso_em", TS),
        sa.Column("created_at", TS, server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", TS, server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "issuer_id"], ["issuers.tenant_id", "issuers.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("tenant_id", "issuer_id", name="uq_pedido_acesso_emissor"),
    )
    op.drop_column("issuers", "aceita_pedido_link")
