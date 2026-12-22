"""Id da DPS único por ambiente; evento recusado libera a sequência; contagem de envios de eventos.

Revision ID: b5c6d7e8f9a0
Revises: a4b5c6d7e8f9
Create Date: 2026-12-22
"""
import sqlalchemy as sa
from alembic import op

revision = "b5c6d7e8f9a0"
down_revision = "a4b5c6d7e8f9"
branch_labels = None
depends_on = None

TABELAS = ("dfe_events", "inutilizacoes", "manifestacoes")


def upgrade() -> None:
    op.drop_constraint("fiscal_documents_id_dps_key", "fiscal_documents", type_="unique")
    op.create_unique_constraint("uq_docs_ambiente_id_dps", "fiscal_documents", ["ambiente", "id_dps"])
    op.drop_constraint("uq_dfe_evento", "dfe_events", type_="unique")
    op.create_index("uq_dfe_evento", "dfe_events", ["document_id", "tipo_evento", "n_seq"], unique=True,
                    postgresql_where=sa.text("status <> 'rejeitado'"))
    for t in TABELAS:
        op.add_column(t, sa.Column("envios", sa.Integer(), nullable=False, server_default="0"))


def downgrade() -> None:
    """Falha se já houver a mesma DPS em dois ambientes ou evento refeito depois de recusado."""
    for t in TABELAS:
        op.drop_column(t, "envios")
    op.drop_index("uq_dfe_evento", table_name="dfe_events")
    op.create_unique_constraint("uq_dfe_evento", "dfe_events", ["document_id", "tipo_evento", "n_seq"])
    op.drop_constraint("uq_docs_ambiente_id_dps", "fiscal_documents", type_="unique")
    op.create_unique_constraint("fiscal_documents_id_dps_key", "fiscal_documents", ["id_dps"])
