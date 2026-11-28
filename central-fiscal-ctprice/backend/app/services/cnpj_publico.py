"""Consulta pública do cartão CNPJ (dados cadastrais da Receita Federal) para pré-preencher cadastros.

Fontes gratuitas e sem chave, tentadas em ordem:
  1. BrasilAPI  — https://brasilapi.com.br/api/cnpj/v1/{cnpj}
  2. CNPJá      — https://open.cnpja.com/office/{cnpj}  (pública, ~5 consultas/min por IP)

O resultado é só uma SUGESTÃO para o formulário: nada é gravado aqui e todos os campos continuam
editáveis. Regime tributário e enquadramento seguem sendo informados pelo responsável fiscal.
"""
from __future__ import annotations

import re
import threading
import time
from typing import Any, Callable

URL_BRASILAPI = "https://brasilapi.com.br/api/cnpj/v1/{cnpj}"
URL_CNPJA = "https://open.cnpja.com/office/{cnpj}"

_CACHE_TTL_S = 6 * 3600
_cache: dict[str, tuple[float, dict]] = {}
_lock = threading.Lock()


class CnpjNaoEncontrado(Exception):
    """Nenhuma fonte encontrou o CNPJ (404 em todas as que responderam)."""


class ConsultaIndisponivel(Exception):
    """Nenhuma fonte respondeu (rede, limite de consultas ou erro do serviço)."""


def _txt(v: Any) -> str | None:
    if v is None:
        return None
    s = re.sub(r"\s+", " ", str(v)).strip()
    return s or None


def _digitos(v: Any) -> str:
    return re.sub(r"\D", "", str(v or ""))


def _cnae(v: Any) -> str | None:
    d = _digitos(v)
    return d.zfill(7) if d and len(d) <= 7 and int(d) else None


def _ibge(v: Any) -> str | None:
    d = _digitos(v)
    return d if len(d) == 7 else None


def _cep(v: Any) -> str | None:
    d = _digitos(v)
    return d if len(d) == 8 else None


def _telefone(v: Any) -> str | None:
    d = _digitos(v)
    if len(d) == 10:
        return f"({d[:2]}) {d[2:6]}-{d[6:]}"
    if len(d) == 11:
        return f"({d[:2]}) {d[2:7]}-{d[7:]}"
    return None


def _juntar_logradouro(tipo: str | None, nome: str | None) -> str | None:
    if not nome:
        return None
    if tipo and not nome.upper().startswith(tipo.upper() + " "):
        return f"{tipo} {nome}"
    return nome


def _op_simples(simples: bool | None, mei: bool | None) -> str | None:
    """Sugestão de opSimpNac a partir da situação pública (1 não optante, 2 MEI, 3 ME/EPP)."""
    if mei:
        return "2"
    if simples:
        return "3"
    if simples is False:
        return "1"
    return None


def normalizar_brasilapi(d: dict) -> dict:
    simples, mei = d.get("opcao_pelo_simples"), d.get("opcao_pelo_mei")
    secundarios = [{"codigo": _cnae(c.get("codigo")), "descricao": _txt(c.get("descricao"))}
                   for c in d.get("cnaes_secundarios") or [] if _cnae(c.get("codigo"))]
    return {
        "cnpj": _digitos(d.get("cnpj")),
        "razao_social": _txt(d.get("razao_social")),
        "nome_fantasia": _txt(d.get("nome_fantasia")),
        "cep": _cep(d.get("cep")),
        "logradouro": _juntar_logradouro(_txt(d.get("descricao_tipo_de_logradouro")), _txt(d.get("logradouro"))),
        "numero": _txt(d.get("numero")),
        "complemento": _txt(d.get("complemento")),
        "bairro": _txt(d.get("bairro")),
        "municipio_ibge": _ibge(d.get("codigo_municipio_ibge")),
        "municipio_nome": (_txt(d.get("municipio")) or "").upper() or None,
        "uf": (_txt(d.get("uf")) or "").upper() or None,
        "cnae": _cnae(d.get("cnae_fiscal")),
        "cnae_descricao": _txt(d.get("cnae_fiscal_descricao")),
        "cnaes_secundarios": secundarios,
        "telefone": _telefone(d.get("ddd_telefone_1")),
        "email": (_txt(d.get("email")) or "").lower() or None,
        "situacao_cadastral": (_txt(d.get("descricao_situacao_cadastral")) or "").upper() or None,
        "data_situacao_cadastral": _txt(d.get("data_situacao_cadastral")),
        "data_abertura": _txt(d.get("data_inicio_atividade")),
        "natureza_juridica": _txt(d.get("natureza_juridica")),
        "porte": _txt(d.get("porte")),
        "matriz_filial": _txt(d.get("descricao_identificador_matriz_filial")),
        "optante_simples": simples if isinstance(simples, bool) else None,
        "optante_mei": mei if isinstance(mei, bool) else None,
        "op_simples_nacional_sugerido": _op_simples(simples if isinstance(simples, bool) else None,
                                                    mei if isinstance(mei, bool) else None),
        "fonte": "BrasilAPI (Receita Federal)",
    }


def normalizar_cnpja(d: dict) -> dict:
    end = d.get("address") or {}
    emp = d.get("company") or {}
    simples = (emp.get("simples") or {}).get("optant")
    mei = (emp.get("simei") or {}).get("optant")
    fones = d.get("phones") or []
    emails = d.get("emails") or []
    atividade = d.get("mainActivity") or {}
    secundarios = [{"codigo": _cnae(c.get("id")), "descricao": _txt(c.get("text"))}
                   for c in d.get("sideActivities") or [] if _cnae(c.get("id"))]
    return {
        "cnpj": _digitos(d.get("taxId")),
        "razao_social": _txt(emp.get("name")),
        "nome_fantasia": _txt(d.get("alias")),
        "cep": _cep(end.get("zip")),
        "logradouro": _txt(end.get("street")),
        "numero": _txt(end.get("number")),
        "complemento": _txt(end.get("details")),
        "bairro": _txt(end.get("district")),
        "municipio_ibge": _ibge(end.get("municipality")),
        "municipio_nome": (_txt(end.get("city")) or "").upper() or None,
        "uf": (_txt(end.get("state")) or "").upper() or None,
        "cnae": _cnae(atividade.get("id")),
        "cnae_descricao": _txt(atividade.get("text")),
        "cnaes_secundarios": secundarios,
        "telefone": _telefone(f"{fones[0].get('area', '')}{fones[0].get('number', '')}") if fones else None,
        "email": (_txt(emails[0].get("address")) or "").lower() or None if emails else None,
        "situacao_cadastral": (_txt((d.get("status") or {}).get("text")) or "").upper() or None,
        "data_situacao_cadastral": _txt(d.get("statusDate")),
        "data_abertura": _txt(d.get("founded")),
        "natureza_juridica": _txt((emp.get("nature") or {}).get("text")),
        "porte": _txt((emp.get("size") or {}).get("acronym")),
        "matriz_filial": None if d.get("head") is None else ("MATRIZ" if d.get("head") else "FILIAL"),
        "optante_simples": simples if isinstance(simples, bool) else None,
        "optante_mei": mei if isinstance(mei, bool) else None,
        "op_simples_nacional_sugerido": _op_simples(simples if isinstance(simples, bool) else None,
                                                    mei if isinstance(mei, bool) else None),
        "fonte": "CNPJá (Receita Federal)",
    }


FONTES: list[tuple[str, Callable[[dict], dict]]] = [
    (URL_BRASILAPI, normalizar_brasilapi),
    (URL_CNPJA, normalizar_cnpja),
]


def _http_get(url: str, timeout: float):
    import requests  # import tardio: só esta rota usa

    return requests.get(url, timeout=timeout, headers={"Accept": "application/json",
                                                        "User-Agent": "CTPrice-CentralFiscal/1.0"})


def consultar(cnpj: str, timeout: float = 10.0, http_get: Callable | None = None) -> dict:
    """Consulta o CNPJ nas fontes públicas. `cnpj` já deve estar limpo e validado."""
    http_get = http_get or _http_get
    agora = time.monotonic()
    with _lock:
        hit = _cache.get(cnpj)
        if hit and agora - hit[0] < _CACHE_TTL_S:
            return dict(hit[1])

    nao_encontrado = 0
    for url, normalizar in FONTES:
        try:
            r = http_get(url.format(cnpj=cnpj), timeout)
        except Exception:  # rede/timeout: tenta a próxima fonte
            continue
        if r.status_code == 404:
            nao_encontrado += 1
            continue
        if r.status_code != 200:
            continue
        try:
            dados = normalizar(r.json())
        except Exception:
            continue
        if not dados.get("razao_social"):
            continue
        dados["cnpj"] = cnpj
        with _lock:
            _cache[cnpj] = (agora, dados)
        return dict(dados)

    if nao_encontrado:
        raise CnpjNaoEncontrado(cnpj)
    raise ConsultaIndisponivel(cnpj)


def limpar_cache() -> None:
    with _lock:
        _cache.clear()


# ------------------------------------------------------------------ CEP (ViaCEP traz o código IBGE)
URL_VIACEP = "https://viacep.com.br/ws/{cep}/json/"


def normalizar_viacep(d: dict) -> dict:
    return {
        "cep": _cep(d.get("cep")),
        "logradouro": _txt(d.get("logradouro")),
        "complemento": _txt(d.get("complemento")),
        "bairro": _txt(d.get("bairro")),
        "municipio_ibge": _ibge(d.get("ibge")),
        "municipio_nome": (_txt(d.get("localidade")) or "").upper() or None,
        "uf": (_txt(d.get("uf")) or "").upper() or None,
        "fonte": "ViaCEP",
    }


def consultar_cep(cep: str, timeout: float = 10.0, http_get: Callable | None = None) -> dict:
    http_get = http_get or _http_get
    chave = "cep:" + cep
    agora = time.monotonic()
    with _lock:
        hit = _cache.get(chave)
        if hit and agora - hit[0] < _CACHE_TTL_S:
            return dict(hit[1])
    try:
        r = http_get(URL_VIACEP.format(cep=cep), timeout)
    except Exception:
        raise ConsultaIndisponivel(cep) from None
    if r.status_code == 400:
        raise CnpjNaoEncontrado(cep)
    if r.status_code != 200:
        raise ConsultaIndisponivel(cep)
    try:
        d = r.json()
    except Exception:
        raise ConsultaIndisponivel(cep) from None
    if d.get("erro"):
        raise CnpjNaoEncontrado(cep)
    dados = normalizar_viacep(d)
    with _lock:
        _cache[chave] = (agora, dados)
    return dict(dados)
