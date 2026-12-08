"""Adaptadores NF-e (55) e NFC-e (65) — Mato Grosso do Sul.

As operações reais estão em app/fiscal/dfe.py (fila, eventos, inutilização), nfe_xml.py (build),
dsig.py (sign), sefaz.py (submit/reconcile/query/event) e render.py (documento auxiliar).
Este módulo declara as capacidades: qualquer operação fora da lista é bloqueada.
"""
from .base import FiscalAdapter, registrar


class NFeAdapter(FiscalAdapter):
    nome = "nfe_ms"
    modelo = "55"
    operacoes = frozenset({"validate", "build", "sign", "submit", "reconcile", "query", "event:110111",
                           "event:110110", "event:210200", "event:210210", "event:210220", "event:210240",
                           "inutilizar", "render", "distribuir", "devolucao", "contingencia", "manifestacao"})


class NFCeAdapter(FiscalAdapter):
    nome = "nfce_ms"
    modelo = "65"
    # NFC-e: sem CC-e; contingência offline conforme regra da UF; QR Code obrigatório
    operacoes = frozenset({"validate", "build", "sign", "submit", "reconcile", "query", "event:110111",
                           "inutilizar", "render", "qrcode", "contingencia"})


registrar(NFeAdapter())
registrar(NFCeAdapter())
