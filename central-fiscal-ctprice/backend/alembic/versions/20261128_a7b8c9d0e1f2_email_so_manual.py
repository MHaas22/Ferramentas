"""E-mail da NFS-e só por clique: cancela os envios automáticos que ficaram na fila

Revision ID: a7b8c9d0e1f2
Revises: f6a7b8c9d0e1
Create Date: 2026-11-28
"""
from alembic import op

revision = "a7b8c9d0e1f2"
down_revision = "f6a7b8c9d0e1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Michael (28/11/2026): o e-mail ao tomador só sai quando ele clicar em "Enviar por e-mail".
    op.execute("UPDATE email_jobs SET status = 'cancelado', "
               "ultimo_erro = 'Envio automático desligado: use Enviar por e-mail na nota' "
               "WHERE status = 'pendente' AND idempotency_key LIKE '%\\:autorizacao'")


def downgrade() -> None:
    pass  # não reativa envios cancelados
