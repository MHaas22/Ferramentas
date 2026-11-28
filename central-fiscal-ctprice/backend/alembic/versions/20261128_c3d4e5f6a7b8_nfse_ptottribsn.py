"""NFS-e: % aproximado dos tributos do Simples Nacional (pTotTribSN) no emissor

Revision ID: c3d4e5f6a7b8
Revises: b1c2d3e4f5a6
Create Date: 2026-11-28 15:10:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c3d4e5f6a7b8"
down_revision: Union[str, Sequence[str], None] = "b1c2d3e4f5a6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("issuers", sa.Column("p_tot_trib_sn", sa.Numeric(5, 2), nullable=True))
    op.create_check_constraint("ck_issuer_p_tot_trib_sn", "issuers",
                               "p_tot_trib_sn IS NULL OR (p_tot_trib_sn >= 0 AND p_tot_trib_sn <= 100)")


def downgrade() -> None:
    op.drop_constraint("ck_issuer_p_tot_trib_sn", "issuers", type_="check")
    op.drop_column("issuers", "p_tot_trib_sn")
