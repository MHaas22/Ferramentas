"""Pedido de nota de empresa ainda não liberada, guardado até o administrador liberar, e base de empresas do HUB.

Revision ID: a0b1c2d3e4f5
Revises: f9a0b1c2d3e4
Create Date: 2026-12-30
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "a0b1c2d3e4f5"
down_revision = "f9a0b1c2d3e4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "hub_empresas",
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenants.id"), primary_key=True),
        sa.Column("cnpj", sa.String(14), primary_key=True),
        sa.Column("razao", sa.String(200), nullable=False),
        sa.Column("ativa", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.add_column("pedidos_nota", sa.Column("emissor_cnpj", sa.String(14)))
    op.add_column("pedidos_nota", sa.Column("emissor_nome", sa.String(200)))
    op.execute("update pedidos_nota p set emissor_cnpj = i.cnpj, emissor_nome = i.razao_social from issuers i where i.id = p.issuer_id")
    op.alter_column("pedidos_nota", "emissor_cnpj", nullable=False)
    op.alter_column("pedidos_nota", "emissor_nome", nullable=False)
    op.alter_column("pedidos_nota", "issuer_id", nullable=True)
    op.drop_constraint("ck_pedido_status", "pedidos_nota")
    op.create_check_constraint("ck_pedido_status", "pedidos_nota", "status in ('credenciar','recebido','autorizado','devolvido')")
    op.create_check_constraint("ck_pedido_emissor", "pedidos_nota", "issuer_id is not null or status in ('credenciar','devolvido')")


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("select count(*) from pedidos_nota where issuer_id is null or status = 'credenciar'")):
        raise RuntimeError("Há pedidos de empresas não liberadas: libere ou recuse cada um antes de voltar a versão")
    op.drop_constraint("ck_pedido_emissor", "pedidos_nota")
    op.drop_constraint("ck_pedido_status", "pedidos_nota")
    op.create_check_constraint("ck_pedido_status", "pedidos_nota", "status in ('recebido','autorizado','devolvido')")
    op.alter_column("pedidos_nota", "issuer_id", nullable=False)
    op.drop_column("pedidos_nota", "emissor_nome")
    op.drop_column("pedidos_nota", "emissor_cnpj")
    op.drop_table("hub_empresas")
