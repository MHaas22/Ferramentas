"""Programação de emissão para todos os modelos ativos (NFS-e, NF-e, NFC-e, CT-e, CT-e OS, MDF-e)

Revision ID: b9c0d1e2f3a4
Revises: a8b9c0d1e2f3
Create Date: 2026-12-08
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "b9c0d1e2f3a4"
down_revision = "a8b9c0d1e2f3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("recurrence_rules", sa.Column("modelo", sa.String(5), nullable=False, server_default="NFSE"))
    op.add_column("recurrence_rules", sa.Column("dados_dfe", sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
                                                nullable=True))
    op.alter_column("recurrence_rules", "customer_id", nullable=True)
    op.alter_column("recurrence_rules", "service_profile_id", nullable=True)
    op.create_check_constraint(
        "ck_rule_modelo", "recurrence_rules",
        "(modelo = 'NFSE' AND service_profile_id IS NOT NULL AND customer_id IS NOT NULL) OR "
        "(modelo <> 'NFSE' AND dados_dfe IS NOT NULL)")
    op.add_column("emission_jobs", sa.Column("modelo", sa.String(5), nullable=False, server_default="NFSE"))


def downgrade() -> None:
    op.drop_column("emission_jobs", "modelo")
    op.drop_constraint("ck_rule_modelo", "recurrence_rules", type_="check")
    op.alter_column("recurrence_rules", "service_profile_id", nullable=False)
    op.alter_column("recurrence_rules", "customer_id", nullable=False)
    op.drop_column("recurrence_rules", "dados_dfe")
    op.drop_column("recurrence_rules", "modelo")
