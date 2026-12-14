"""% aproximado dos tributos do Simples Nacional (pTotTribSN da NFS-e) preenchido pela atividade do emissor.

Pedido do escritório: preencher automaticamente conforme a operação. Usa a alíquota nominal da 1ª faixa do anexo
da LC 123/2006 em que a atividade (CNAE principal) se enquadra — é o valor aproximado; o responsável fiscal pode
trocar na tela do emissor a qualquer momento (o preenchimento só acontece quando o campo está vazio).
"""
from __future__ import annotations

from decimal import Decimal

ALIQUOTA_1A_FAIXA = {"I": Decimal("4.00"), "II": Decimal("4.50"), "III": Decimal("6.00"), "IV": Decimal("4.50"),
                     "V": Decimal("15.50")}
# Atividades de serviço do Anexo IV (LC 123, art. 18, § 5º-C): construção, vigilância, limpeza, advocacia
_ANEXO_IV = ("41", "42", "43", "8011", "8012", "8020", "8121", "8122", "8129", "6911")


def anexo_simples(cnae: str | None) -> str:
    c = "".join(ch for ch in str(cnae or "") if ch.isdigit())
    if not c:
        return "III"
    div = int(c[:2])
    if c.startswith(_ANEXO_IV):
        return "IV"
    if 45 <= div <= 47:
        return "I"    # comércio
    if 5 <= div <= 33:
        return "II"   # indústria
    return "III"      # demais serviços (fator r ≥ 28% presumido; Anexo V fica para ajuste manual)


def percentual_simples(cnae: str | None) -> Decimal:
    return ALIQUOTA_1A_FAIXA[anexo_simples(cnae)]
