"""Permissões por módulo, escolhidas pelo administrador para cada usuário fiscal ou consulta.

O perfil (admin/fiscal/consulta) continua sendo o teto: consulta nunca altera nada. As permissões só
restringem o que o perfil já permite. Administrador tem tudo. Vínculo sem lista (NULL) = todos os módulos,
o que mantém o comportamento dos usuários criados antes desta opção.
"""
from __future__ import annotations

import re

# chave -> (rótulo, perfis em que a opção faz sentido)
MODULOS: dict[str, tuple[str, tuple[str, ...]]] = {
    "cadastros": ("Cadastros: emissores, tomadores, serviços e importação de cadastros", ("fiscal", "consulta")),
    "emissoes": ("NFS-e: fila de emissão, avulsa e lote", ("fiscal", "consulta")),
    "aprovar": ("Aprovar, transmitir e reprocessar notas", ("fiscal",)),
    "cancelar": ("Cancelar NFS-e autorizada", ("fiscal",)),
    "recorrencias": ("Programações recorrentes e prévia do mês", ("fiscal", "consulta")),
    "relatorios": ("Relatórios e downloads de XML/PDF", ("fiscal", "consulta")),
    "dfe": ("NF-e, NFC-e, CT-e e MDF-e", ("fiscal", "consulta")),
}

_LEITURA_CADASTRO = ("cadastros", "emissoes", "recorrencias")
_CADASTROS = (r"emissores|tomadores|servicos|feriados|lista-nacional|consulta-cnpj|consulta-cep"
              r"|importacoes/cadastros")
_DFE = r"dfe|dfe-inutilizacoes|transporte|recebidos|produtos|transportadores|veiculos|regras-fiscais|capacidades"

# (regex sobre o caminho sem "/api/", métodos ou None = todos, módulos aceitos: basta um)
_REGRAS: list[tuple[re.Pattern, tuple[str, ...] | None, tuple[str, ...]]] = [
    (re.compile(r"^emissoes/([^/]+/(aprovar|reprocessar)|aprovar-lote)$"), None, ("aprovar",)),
    (re.compile(r"^emissoes/[^/]+/cancelar-nfse$"), None, ("cancelar",)),
    (re.compile(r"^pedidos/[^/]+/autorizar$"), None, ("aprovar",)),
    (re.compile(r"^pedidos(/|$)"), None, ("emissoes",)),
    (re.compile(r"^emissores/[^/]+/habilitacoes"), None, ("dfe",)),
    (re.compile(rf"^({_CADASTROS})(/|\.|$)"), ("GET", "HEAD"), _LEITURA_CADASTRO),
    (re.compile(rf"^({_CADASTROS})(/|\.|$)"), None, ("cadastros",)),
    (re.compile(r"^documentos(/|$)"), None, ("emissoes", "relatorios")),
    (re.compile(r"^(emissoes|importacoes)(/|$)"), None, ("emissoes",)),
    (re.compile(r"^recorrencias(/|$)"), None, ("recorrencias",)),
    (re.compile(r"^relatorios/(dfe|contabil)"), None, ("dfe",)),
    (re.compile(r"^relatorios(/|$)"), None, ("relatorios",)),
    (re.compile(rf"^({_DFE})(/|\.|-|$)"), None, ("dfe",)),
]


def normalizar(role: str, permissoes: list[str] | None) -> list[str] | None:
    """Admin não guarda lista; para os demais, mantém só chaves válidas para o perfil."""
    if role == "admin" or permissoes is None:
        return None
    return [k for k in MODULOS if k in set(permissoes) and role in MODULOS[k][1]]


def modulos_exigidos(metodo: str, caminho: str) -> tuple[str, ...] | None:
    """Módulos aceitos para a rota (basta um); None = rota livre (painel, conta, status)."""
    p = caminho.split("/api/", 1)[-1].strip("/")
    for rx, metodos, mods in _REGRAS:
        if (metodos is None or metodo in metodos) and rx.match(p):
            return mods
    return None


def permitido(role: str, permissoes: list[str] | None, metodo: str, caminho: str) -> bool:
    if role == "admin" or permissoes is None:
        return True
    mods = modulos_exigidos(metodo, caminho)
    return mods is None or any(m in permissoes for m in mods)
