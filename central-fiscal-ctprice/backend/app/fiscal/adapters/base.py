"""Contrato dos adaptadores fiscais (docs/ARQUITETURA.md).

Operações: validate, build, sign, submit, reconcile, query, event, render (+ inutilizar, distribuir,
contingencia, devolucao, qrcode). Capacidades são explícitas: chamar operação não suportada
lança BloqueioFiscal (nunca há "melhor esforço").
"""
from __future__ import annotations


class BloqueioFiscal(Exception):
    """Operação não permitida/suportada. A mensagem é exibida ao operador."""


class FiscalAdapter:
    nome = "base"
    modelo = ""
    operacoes: frozenset[str] = frozenset()

    def suporta(self, op: str) -> bool:
        return op in self.operacoes or any(o.startswith(op + ":") for o in self.operacoes)

    def exigir(self, op: str) -> None:
        if not self.suporta(op):
            raise BloqueioFiscal(f"Operação '{op}' não suportada pelo adaptador {self.nome} (modelo {self.modelo}).")


class AdaptadorNaoImplementado(FiscalAdapter):
    """Usado por todo modelo do catálogo sem adaptador: tudo bloqueado."""

    def __init__(self, modelo: str):
        self.modelo = modelo
        self.nome = "nao_implementado"

    def exigir(self, op: str) -> None:
        raise BloqueioFiscal(f"Modelo {self.modelo}: adaptador não implementado/validado. Emissão bloqueada.")


_REGISTRO: dict[str, FiscalAdapter] = {}


def registrar(adapter: FiscalAdapter) -> None:
    _REGISTRO[adapter.modelo] = adapter


def adaptador(modelo: str) -> FiscalAdapter:
    from . import nfe, nfse, transporte  # noqa: F401  (registra)
    return _REGISTRO.get(modelo) or AdaptadorNaoImplementado(modelo)
