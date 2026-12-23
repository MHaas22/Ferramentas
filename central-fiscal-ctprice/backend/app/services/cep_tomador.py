"""Confere o CEP do tomador no ViaCEP antes do envio da NFS-e (a SEFIN recusa CEP inexistente ou de outro município, E0240).

- CEP existe e é do município do cadastro: nada muda.
- CEP errado e um único CEP para a mesma rua, bairro e município: corrige o cadastro e a nota, com registro.
- CEP errado sem resposta única: não altera nada; devolve o aviso, e a nota fica bloqueada até alguém conferir.
- ViaCEP fora do ar: não segura a emissão (e não insiste por alguns minutos).
"""
from __future__ import annotations

import re
import time
import unicodedata
from collections.abc import Callable
from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Customer, Issuer
from . import audit, cnpj_publico

URL_RUA = "https://viacep.com.br/ws/{uf}/{cidade}/{rua}/json/"
TIMEOUT_S = 4.0
PAUSA_FORA_DO_AR_S = 300
_fora_do_ar_ate = 0.0

_TIPOS = {"R": "RUA", "AV": "AVENIDA", "TV": "TRAVESSA", "ROD": "RODOVIA", "AL": "ALAMEDA", "PC": "PRACA", "PCA": "PRACA"}


def deve_conferir(ambiente: str) -> bool:
    return ambiente != "simulado"


def _norm(v: str | None) -> str:
    s = unicodedata.normalize("NFKD", v or "").encode("ascii", "ignore").decode().upper()
    p = re.sub(r"[^A-Z0-9]+", " ", s).split()
    if p and p[0] in _TIPOS:
        p[0] = _TIPOS[p[0]]
    return " ".join(p)


def _cidade(db: Session, cust: Customer) -> str | None:
    if cust.municipio_nome:
        return cust.municipio_nome
    for m in (Issuer, Customer):
        nome = db.scalar(select(m.municipio_nome).where(m.tenant_id == cust.tenant_id, m.municipio_ibge == cust.municipio_ibge,
                                                        m.municipio_nome.is_not(None)).limit(1))
        if nome:
            return nome
    return None


def _cep_da_rua(db: Session, cust: Customer, http_get: Callable) -> str | None:
    """CEP único da mesma rua, bairro e município; None quando não há resposta única."""
    rua, bairro, cidade = _norm(cust.logradouro), _norm(cust.bairro), _cidade(db, cust)
    if len(rua) < 3 or not bairro or not cidade or not cust.uf:
        return None
    r = http_get(URL_RUA.format(uf=quote(cust.uf, safe=""), cidade=quote(_norm(cidade)), rua=quote(rua)), TIMEOUT_S)
    if r.status_code == 400:
        return None
    if r.status_code != 200:
        raise cnpj_publico.ConsultaIndisponivel(cidade)
    lista = r.json()
    if not isinstance(lista, list):
        return None
    achados = [x for x in lista if str(x.get("ibge") or "") == cust.municipio_ibge
               and _norm(x.get("logradouro")) == rua and _norm(x.get("bairro")) == bairro]
    if len(achados) != 1 or (achados[0].get("complemento") or "").strip():  # trecho da rua: depende do número
        return None
    cep = re.sub(r"\D", "", str(achados[0].get("cep") or ""))
    return cep if len(cep) == 8 else None


def conferir(db: Session, cust: Customer | None, http_get: Callable | None = None) -> tuple[str | None, str | None]:
    """(CEP corrigido, aviso). Nunca levanta erro: sem resposta do ViaCEP a emissão segue como está."""
    global _fora_do_ar_ate
    if (cust is None or cust.tipo_documento == "EXTERIOR" or not cust.municipio_ibge
            or not re.fullmatch(r"\d{8}", cust.cep or "") or time.monotonic() < _fora_do_ar_ate):
        return None, None
    http_get = http_get or cnpj_publico._http_get
    velho = cust.cep
    try:
        try:
            achado = cnpj_publico.consultar_cep(velho, TIMEOUT_S, http_get)
            if not achado.get("municipio_ibge") or achado["municipio_ibge"] == cust.municipio_ibge:
                return None, None
            problema = f"é de {achado.get('municipio_nome')}/{achado.get('uf')}, não do município do cadastro"
        except cnpj_publico.CnpjNaoEncontrado:
            problema = "não existe"
        novo = _cep_da_rua(db, cust, http_get)
    except Exception:  # noqa: BLE001 — rede, limite de consultas ou resposta ilegível
        _fora_do_ar_ate = time.monotonic() + PAUSA_FORA_DO_AR_S
        return None, None
    if novo and novo != velho:
        cust.cep = novo
        audit.registrar(db, "tomador.cep_corrigido", tenant_id=cust.tenant_id, entidade="customer", entidade_id=cust.id,
                        detalhes={"antes": velho, "depois": novo, "fonte": "ViaCEP (rua, bairro e município iguais)"})
        return novo, None
    return None, (f"CEP {velho[:5]}-{velho[5:]} do tomador {problema}, segundo o ViaCEP. Corrija em Cadastros › Tomadores e "
                  "reprocesse; se reprocessar e aprovar sem corrigir, a nota vai com este CEP")
