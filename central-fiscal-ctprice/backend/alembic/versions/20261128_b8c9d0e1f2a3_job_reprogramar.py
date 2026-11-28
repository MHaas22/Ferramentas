"""Reprogramar competência de emissão recorrente descartada

Revision ID: b8c9d0e1f2a3
Revises: a7b8c9d0e1f2
Create Date: 2026-11-28
"""
import sqlalchemy as sa
from alembic import op

revision = "b8c9d0e1f2a3"
down_revision = "a7b8c9d0e1f2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Descartar um job recorrente "queimava" a competência (o índice único não deixava gerar outro).
    # Agora o usuário pode reprogramar: o job descartado ganha liberado=true e sai do índice.
    op.add_column("emission_jobs", sa.Column("liberado", sa.Boolean(), server_default=sa.text("false"), nullable=False))
    op.drop_index("uq_job_recorrente", table_name="emission_jobs")
    op.create_index("uq_job_recorrente", "emission_jobs", ["tenant_id", "issuer_id", "ambiente", "rule_id", "competencia"],
                    unique=True, postgresql_where=sa.text("rule_id IS NOT NULL AND NOT liberado"))


def downgrade() -> None:
    op.drop_index("uq_job_recorrente", table_name="emission_jobs")
    op.create_index("uq_job_recorrente", "emission_jobs", ["tenant_id", "issuer_id", "ambiente", "rule_id", "competencia"],
                    unique=True, postgresql_where=sa.text("rule_id IS NOT NULL"))
    op.drop_column("emission_jobs", "liberado")
