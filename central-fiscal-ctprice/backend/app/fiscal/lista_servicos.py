"""Lista de Serviços Nacional da NFS-e (cTribNac, LC 116/2003 com desdobros nacionais) e a NBS.

Fonte: Anexo B oficial do Sistema Nacional NFS-e (gov.br/nfse, documentação atual), copiado em
app/fiscal/dados/lista_servicos_nacional.json. Para atualizar, gerar o JSON de novo a partir da
planilha vigente (mesmas colunas) e conferir os testes.
"""
from __future__ import annotations

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

ARQUIVO = Path(__file__).parent / "dados" / "lista_servicos_nacional.json"


def _sem_acento(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s.lower()) if not unicodedata.combining(c))


@lru_cache
def dados() -> dict:
    d = json.loads(ARQUIVO.read_text(encoding="utf-8"))
    for s in d["servicos"]:
        s["_busca"] = _sem_acento(" ".join(filter(None, (s["codigo"], s["descricao"], s.get("subitem"), s.get("item")))))
    for n in d["nbs"]:
        n["_busca"] = _sem_acento(n["codigo"] + " " + n["descricao"])
    return d


def _limpo(r: dict) -> dict:
    return {k: v for k, v in r.items() if not k.startswith("_")}


def _buscar(lista: list[dict], q: str | None, limite: int) -> list[dict]:
    q = (q or "").strip()
    if not q:
        return [_limpo(r) for r in lista[:limite]]
    digitos = re.sub(r"[.\-\s]", "", q)
    if digitos.isdigit():  # código: "01.07", "0107", "010701"
        return [_limpo(r) for r in lista if r["codigo"].startswith(digitos)][:limite]
    termos = _sem_acento(q).split()
    return [_limpo(r) for r in lista if all(t in r["_busca"] for t in termos)][:limite]


def buscar_servicos(q: str | None = None, limite: int = 50) -> list[dict]:
    return _buscar(dados()["servicos"], q, limite)


def buscar_nbs(q: str | None = None, limite: int = 50) -> list[dict]:
    return _buscar(dados()["nbs"], q, limite)


def servico(codigo: str) -> dict | None:
    return next((_limpo(s) for s in dados()["servicos"] if s["codigo"] == codigo), None)


def fonte() -> dict:
    d = dados()
    return {"fonte": d["fonte"], "url": d["url"], "servicos": len(d["servicos"]), "nbs": len(d["nbs"])}
