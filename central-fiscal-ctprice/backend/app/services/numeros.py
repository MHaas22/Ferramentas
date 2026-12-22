"""Leitura de números digitados em português ('R$ 1.500,00', '1500.00'), sem adivinhar o que é ambíguo."""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

# '1.500' tanto pode ser mil e quinhentos (Brasil) como 1,5 (formato de sistema): ninguém deve chutar
_UM_GRUPO = re.compile(r"-?[1-9]\d{0,2}\.\d{3}")
_MILHARES = re.compile(r"-?[1-9]\d{0,2}(\.\d{3})+")


class NumeroAmbiguo(ValueError):
    def __init__(self, texto: str):
        inteiro = texto.replace("R$", "").strip().replace(".", "")
        super().__init__(f"'{texto}' pode ser lido de dois jeitos (milhar ou decimal): envie {inteiro}.00 ou {inteiro},00 se for milhar, "
                         "ou com vírgula se for decimal")


def ler_numero(v) -> Decimal | None:
    """Decimal do valor; None se vazio ou inválido; NumeroAmbiguo se o texto puder ser lido de dois jeitos."""
    if v in (None, "") or isinstance(v, bool):
        return None
    s = str(v).strip()
    if isinstance(v, str):
        real = "R$" in s
        s = re.sub(r"\s", "", s.replace("R$", ""))
        if "," in s:
            s = s.replace(".", "").replace(",", ".")
        elif _UM_GRUPO.fullmatch(s) and not real:
            raise NumeroAmbiguo(v)
        elif _MILHARES.fullmatch(s):  # com R$ ou com mais de um grupo só pode ser milhar
            s = s.replace(".", "")
    try:
        d = Decimal(s)
    except InvalidOperation:
        return None
    return d if d.is_finite() else None


def texto_numero(d: Decimal) -> str:
    """Texto com ponto decimal que ler_numero lê sempre do mesmo jeito (1.125 vira '1.1250')."""
    s = format(d, "f")
    return s + "0" if _UM_GRUPO.fullmatch(s) else s
