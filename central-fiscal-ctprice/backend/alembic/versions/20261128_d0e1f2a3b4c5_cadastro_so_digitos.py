"""Telefone, CEP e CPF/CNPJ dos cadastros já gravados ficam só com dígitos

Revision ID: d0e1f2a3b4c5
Revises: c9d0e1f2a3b4
Create Date: 2026-11-28
"""
from alembic import op

revision = "d0e1f2a3b4c5"
down_revision = "c9d0e1f2a3b4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 28/11/2026: fone '(67) 3313-7300' recusado pelo XSD da DPS ([0-9]{6,20}). Michael pediu que a
    # correção valha também para os cadastros já feitos. Só tira pontuação; o valor não muda.
    for tabela in ("issuers", "customers"):
        op.execute(f"UPDATE {tabela} SET telefone = NULLIF(regexp_replace(telefone, '[^0-9]', '', 'g'), '') "
                   "WHERE telefone ~ '[^0-9]'")
    op.execute("UPDATE issuers SET cep = NULLIF(regexp_replace(cep, '[^0-9]', '', 'g'), '') WHERE cep ~ '[^0-9]'")
    op.execute("UPDATE customers SET cep = NULLIF(regexp_replace(cep, '[^0-9]', '', 'g'), '') "
               "WHERE cep ~ '[^0-9]' AND tipo_documento <> 'EXTERIOR'")
    # CPF/CNPJ: mantém letras (CNPJ alfanumérico), tira só pontuação
    op.execute("UPDATE customers SET documento = upper(regexp_replace(documento, '[^0-9A-Za-z]', '', 'g')) "
               "WHERE tipo_documento IN ('CPF','CNPJ') AND documento ~ '[^0-9A-Za-z]'")
    op.execute("UPDATE issuers SET cnpj = upper(regexp_replace(cnpj, '[^0-9A-Za-z]', '', 'g')) "
               "WHERE cnpj ~ '[^0-9A-Za-z]'")


def downgrade() -> None:
    pass  # a pontuação removida não é recolocada
