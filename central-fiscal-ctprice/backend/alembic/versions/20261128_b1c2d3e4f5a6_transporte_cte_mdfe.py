"""CT-e (57), CT-e OS (67) e MDF-e (58) na fila de DF-e

Revision ID: b1c2d3e4f5a6
Revises: 6a859f9b5cea
Create Date: 2026-11-28
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "b1c2d3e4f5a6"
down_revision: Union[str, Sequence[str], None] = "6a859f9b5cea"
branch_labels = None
depends_on = None

STATUS_ANT = ("rascunho", "aguardando_aprovacao", "pendente", "transmitindo", "aguardando_retorno", "resultado_incerto",
              "contingencia_offline", "autorizado", "rejeitado", "denegado", "bloqueado", "cancelado", "descartado")
STATUS = STATUS_ANT + ("encerrado",)


def _in(col, vals):
    return f"{col} IN ({', '.join(repr(v) for v in vals)})"


def upgrade() -> None:
    op.add_column("dfe_documents", sa.Column(
        "dados_transporte", sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"), nullable=True))
    op.add_column("dfe_documents", sa.Column("encerrado_em", sa.DateTime(timezone=True), nullable=True))
    op.drop_constraint("ck_dfe_modelo", "dfe_documents", type_="check")
    op.create_check_constraint("ck_dfe_modelo", "dfe_documents", _in("modelo", ("55", "65", "57", "67", "58")))
    op.drop_constraint("ck_dfe_status", "dfe_documents", type_="check")
    op.create_check_constraint("ck_dfe_status", "dfe_documents", _in("status", STATUS))


def downgrade() -> None:
    op.drop_constraint("ck_dfe_status", "dfe_documents", type_="check")
    op.create_check_constraint("ck_dfe_status", "dfe_documents", _in("status", STATUS_ANT))
    op.drop_constraint("ck_dfe_modelo", "dfe_documents", type_="check")
    op.create_check_constraint("ck_dfe_modelo", "dfe_documents", _in("modelo", ("55", "65")))
    op.drop_column("dfe_documents", "encerrado_em")
    op.drop_column("dfe_documents", "dados_transporte")
