"""Base de empresas do HUB do escritório: só empresa que está nela pode ser cadastrada para emitir.

A base é a lista de empresas do painel (coleção "empresas", alimentada pelo HubStrom), copiada para cá pelo comando
`python -m app.cli hub-empresas ARQ`. Enquanto nenhuma lista foi carregada, a regra não se aplica.
"""
from __future__ import annotations

import json
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import HubEmpresa
from ..security import cnpj_valido, limpar_documento

FORA = "Esta empresa não está na base do HUB do escritório. Inclua no HUB antes de cadastrar para emitir nota."


class ListaRecusada(Exception):
    pass


def na_base(db: Session, tenant_id, cnpj: str) -> bool:
    if db.scalar(select(HubEmpresa.cnpj).where(HubEmpresa.tenant_id == tenant_id).limit(1)) is None:
        return True
    return bool(db.scalar(select(HubEmpresa.ativa).where(HubEmpresa.tenant_id == tenant_id, HubEmpresa.cnpj == cnpj)))


def ler(texto: str) -> list[dict]:
    """Aceita {"empresas": [...]}, uma lista, ou um objeto por linha (o arquivo que o painel devolve)."""
    try:
        d = json.loads(texto)
        itens = d.get("empresas") if isinstance(d, dict) and "empresas" in d else d if isinstance(d, list) else [d]
    except ValueError:
        itens = []
        for linha in texto.splitlines():
            m = re.search(r'\{"', linha)
            try:
                itens.append(json.loads(linha[m.start():]) if m else None)
            except ValueError:
                raise ListaRecusada("linha ilegível no arquivo: a leitura do painel pode ter vindo cortada") from None
    return [i for i in itens or [] if isinstance(i, dict) and isinstance(i.get("data"), dict)]


def carregar(db: Session, tenant_id, itens: list[dict]) -> dict:
    """Troca a base pela lista lida. Lista com menos da metade da atual é recusada: indica leitura incompleta."""
    novas: dict[str, tuple[str, bool]] = {}
    ignoradas = 0
    for i in itens:
        d = i["data"]
        cnpj = limpar_documento(str(d.get("cnpj") or ""))
        if not cnpj_valido(cnpj) or d.get("origem") == "exemplo":
            ignoradas += 1
            continue
        ativa = not d.get("inativa")
        novas[cnpj] = (str(d.get("razao") or cnpj).strip()[:200], ativa or novas.get(cnpj, ("", False))[1])
    atuais = {h.cnpj: h for h in db.scalars(select(HubEmpresa).where(HubEmpresa.tenant_id == tenant_id))}
    ativas = sum(h.ativa for h in atuais.values())
    n = sum(a for _, a in novas.values())
    if not n or n * 2 < ativas:
        raise ListaRecusada(f"a lista lida tem {n} empresas ativas e a base atual tem {ativas}: nada foi alterado")
    criadas = 0
    for cnpj, (razao, ativa) in novas.items():
        h = atuais.pop(cnpj, None)
        if h is None:
            db.add(HubEmpresa(tenant_id=tenant_id, cnpj=cnpj, razao=razao, ativa=ativa))
            criadas += 1
        else:
            h.razao, h.ativa = razao, ativa
    sairam = 0
    for h in atuais.values():
        sairam += h.ativa
        h.ativa = False
    db.flush()
    return {"ativas": n, "novas": criadas, "sairam": sairam, "ignoradas": ignoradas}
