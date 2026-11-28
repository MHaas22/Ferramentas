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


# LC 116/2003, art. 3º (redação das LC 157/2016, 175/2020 e 218/2025): subitens em que o ISS NÃO é devido
# no estabelecimento do prestador. Chave: subitem ("0702") ou item inteiro ("12", "16", "20").
LOCAL_INCIDENCIA_EXCECOES = {
    "0305": "local da instalação dos andaimes, palcos e estruturas (inciso II)",
    "0702": "local da execução da obra (inciso III)", "0719": "local da execução da obra (inciso III)",
    "1414": "local da execução da obra (inciso III)",
    "0704": "local da demolição (inciso IV)", "0705": "local das edificações, estradas, pontes e portos (inciso V)",
    "0709": "local da execução da coleta/tratamento de resíduos (inciso VI)",
    "0710": "local da limpeza e conservação (inciso VII)", "0711": "local da decoração/jardinagem (inciso VIII)",
    "0712": "local do controle e tratamento de efluentes (inciso IX)", "0716": "local do florestamento (inciso XII)",
    "0717": "local do escoramento e contenção (inciso XIII)", "0718": "local da limpeza e dragagem (inciso XIV)",
    "1101": "local onde o bem estiver guardado ou estacionado (inciso XV)",
    "1102": "local dos bens ou do domicílio das pessoas vigiadas (inciso XVI)",
    "1104": "local do armazenamento ou guarda do bem (inciso XVII)",
    "12": "local da execução do evento de diversão ou lazer (inciso XVIII)",
    "16": "município onde o transporte é executado (inciso XIX)",
    "1705": "estabelecimento do tomador da mão de obra (inciso XX)",
    "1710": "local da feira, exposição ou congresso (inciso XXI)",
    "20": "porto, aeroporto ou terminal (inciso XXII)",
    "0422": "domicílio do tomador (inciso XXIII)", "0423": "domicílio do tomador (inciso XXIII)",
    "0509": "domicílio do tomador (inciso XXIII)", "1501": "domicílio do tomador (inciso XXIV)",
    "1509": "domicílio do tomador (inciso XXV)",
}


def local_incidencia_excecao(codigo: str) -> str | None:
    if codigo[:4] == "1213":  # item 12, exceto 12.13
        return None
    return LOCAL_INCIDENCIA_EXCECOES.get(codigo[:4]) or LOCAL_INCIDENCIA_EXCECOES.get(codigo[:2])


def nbs_correlatas(codigo: str) -> list[dict]:
    """NBS ligadas ao cTribNac pelo Anexo VIII (por subitem da LC 116; para o item 99, pelo código inteiro)."""
    por = dados().get("nbs_correlacao", {}).get("por_subitem", {})
    return [dict(n) for n in por.get(codigo) or por.get(codigo[:4]) or []]


def fonte() -> dict:
    d = dados()
    return {"fonte": d["fonte"], "url": d["url"], "servicos": len(d["servicos"]), "nbs": len(d["nbs"]),
            "fonte_correlacao_nbs": d.get("nbs_correlacao", {}).get("fonte")}
