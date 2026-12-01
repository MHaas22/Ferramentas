"""Adaptadores CT-e (57), CT-e OS (67) e MDF-e (58) — autorizador de Mato Grosso do Sul (MDF-e: SVRS).

Operações reais em app/fiscal/dfe.py (fila/eventos) e app/fiscal/transporte (build, simulador, SOAP).
Não há inutilização nesses modelos: a operação fica fora da lista e é bloqueada.
"""
from .base import FiscalAdapter, registrar

_COMUM = {"validate", "build", "sign", "submit", "reconcile", "query", "event:110111", "qrcode"}


class CTeAdapter(FiscalAdapter):
    nome, modelo = "cte_ms", "57"
    operacoes = frozenset(_COMUM)


class CTeOSAdapter(FiscalAdapter):
    nome, modelo = "cteos_ms", "67"
    operacoes = frozenset(_COMUM)


class MDFeAdapter(FiscalAdapter):
    nome, modelo = "mdfe_ms", "58"
    operacoes = frozenset(_COMUM | {"event:110112", "event:110114"})


registrar(CTeAdapter())
registrar(CTeOSAdapter())
registrar(MDFeAdapter())
