"""DPS rejeitada pela SEFIN fica como histórico quando o job é reprocessado

Revision ID: e5f6a7b8c9d0
Revises: d4e5f6a7b8c9
Create Date: 2026-11-28
"""
from alembic import op

revision = "e5f6a7b8c9d0"
down_revision = "d4e5f6a7b8c9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("uq_doc_job", "fiscal_documents", type_="unique")
    op.create_index("uq_doc_job", "fiscal_documents", ["job_id"], unique=True,
                    postgresql_where="status <> 'rejeitado'")


def downgrade() -> None:
    op.drop_index("uq_doc_job", table_name="fiscal_documents")
    op.create_unique_constraint("uq_doc_job", "fiscal_documents", ["job_id"])
