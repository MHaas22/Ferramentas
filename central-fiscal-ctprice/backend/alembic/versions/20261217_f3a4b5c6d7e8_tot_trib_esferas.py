"""Emissor: % aproximado dos tributos por esfera (pTotTrib da NFS-e de não optante do Simples, E0713)

Revision ID: f3a4b5c6d7e8
Revises: e2f3a4b5c6d7
Create Date: 2026-12-17
"""
import sqlalchemy as sa
from alembic import op

revision = "f3a4b5c6d7e8"
down_revision = "e2f3a4b5c6d7"
branch_labels = None
depends_on = None

CAMPOS = ("p_tot_trib_fed", "p_tot_trib_est", "p_tot_trib_mun")


def upgrade() -> None:
    for c in CAMPOS:
        op.add_column("issuers", sa.Column(c, sa.Numeric(5, 2)))


def downgrade() -> None:
    for c in CAMPOS:
        op.drop_column("issuers", c)
