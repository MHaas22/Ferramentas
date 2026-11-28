"""Amarração cTribNac → NBS → código municipal (cTribMun).

Regra (Michael, 28/11/2026): os três códigos andam juntos e o cTribNac é a base.
- cTribNac: tem de existir na Lista de Serviços Nacional (Anexo B).
- NBS: tem de estar entre as NBS correlacionadas ao cTribNac no Anexo VIII. Se o anexo não traz correlação para
  o código, a NBS não é restringida (o próprio portal avisa que o anexo ainda está em desenvolvimento).
- cTribMun: exatamente 3 dígitos e, quando a lista do município já foi consultada no ADN (API oficial de Parâmetros
  Municipais), tem de ser um dos códigos que o município administra sob aquele cTribNac. "000" significa "sem
  desdobro municipal" e não vai na DPS.

Nada é completado nem inventado: o que não bate é recusado com a lista do que é aceito.
"""
from __future__ import annotations

import datetime as dt
import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import lista_servicos

log = logging.getLogger(__name__)
SEM_DESDOBRO = "000"


def codigos_municipais(db: Session, municipio_ibge: str | None, ctn: str | None) -> list[dict] | None:
    """Códigos já consultados no ADN; None quando a lista desse (município, cTribNac) ainda não foi consultada."""
    from ..models import MunicipalTaxCode, MunicipalTaxQuery
    if not (municipio_ibge and ctn):
        return None
    if not db.scalar(select(MunicipalTaxQuery.id).where(MunicipalTaxQuery.municipio_ibge == municipio_ibge,
                                                        MunicipalTaxQuery.codigo_trib_nacional == ctn)):
        return None
    linhas = db.scalars(select(MunicipalTaxCode).where(MunicipalTaxCode.municipio_ibge == municipio_ibge,
                                                       MunicipalTaxCode.codigo_trib_nacional == ctn)
                        .order_by(MunicipalTaxCode.codigo_trib_municipal))
    return [{"codigo": c.codigo_trib_municipal, "aliquota": str(c.aliquota) if c.aliquota is not None else None,
             "descricao": c.descricao} for c in linhas]


def verificar(ctn: str | None, ctm: str | None, nbs: str | None, municipais: list[dict] | None = None) -> list[str]:
    erros: list[str] = []
    if not ctn:
        if ctm or nbs:
            erros.append("Informe primeiro o código de tributação nacional (cTribNac): NBS e código municipal dependem dele")
        return erros
    if not lista_servicos.servico(ctn):
        return [f"cTribNac {ctn} não consta na Lista de Serviços Nacional"]
    if nbs:
        ok = [n["codigo"] for n in lista_servicos.nbs_correlatas(ctn)]
        if ok and nbs not in ok:
            erros.append(f"NBS {nbs} não corresponde ao cTribNac {ctn} (Anexo VIII). Use: {', '.join(ok)}")
    if ctm:
        if not (ctm.isdigit() and len(ctm) == 3):
            erros.append(f"Código municipal '{ctm}' deve ter exatamente 3 dígitos")
        elif ctm == SEM_DESDOBRO:
            erros.append("Código municipal 000 significa 'sem desdobro municipal': deixe o campo em branco")
        elif municipais is not None:
            validos = [c["codigo"] for c in municipais if c["codigo"] != SEM_DESDOBRO]
            if ctm not in validos:
                erros.append(f"Código municipal {ctm} não é administrado pelo município sob o cTribNac {ctn}"
                             + (f". Use: {', '.join(validos)}" if validos else ". O município não tem desdobro: deixe em branco"))
    elif municipais is not None:
        validos = [c["codigo"] for c in municipais if c["codigo"] != SEM_DESDOBRO]
        if validos and not any(c["codigo"] == SEM_DESDOBRO for c in municipais):
            erros.append(f"O município exige código municipal para o cTribNac {ctn}. Use: {', '.join(validos)}")
    return erros


def codigo_servico_adn(ctn: str, ctm: str) -> str:
    return f"{ctn[:2]}.{ctn[2:4]}.{ctn[4:6]}.{ctm}"


def consultar_no_adn(db: Session, cliente, municipio_ibge: str, ctn: str, ambiente: str,
                     competencia: dt.date | None = None, limite: int = 99, parar_apos: int = 10) -> list[dict]:
    """Descobre no ADN os cTribMun que o município administra sob o cTribNac e grava a lista.

    A API oficial não lista os códigos: responde 200 (com a alíquota) para um código administrado e 404 para os
    demais. Por isso consultamos 000 e depois 001, 002, … até `parar_apos` respostas 404 seguidas (ou `limite`).
    """
    from ..models import MunicipalTaxCode, MunicipalTaxQuery
    comp = (competencia or dt.date.today()).replace(day=1).isoformat()
    achados: dict[str, object] = {}
    r = cliente.consultar_aliquota(municipio_ibge, codigo_servico_adn(ctn, SEM_DESDOBRO), comp)
    if r.existe:
        achados[SEM_DESDOBRO] = r.aliquota
    seguidos = 0
    for n in range(1, limite + 1):
        ctm = f"{n:03d}"
        r = cliente.consultar_aliquota(municipio_ibge, codigo_servico_adn(ctn, ctm), comp)
        if r.existe:
            achados[ctm], seguidos = r.aliquota, 0
        else:
            seguidos += 1
            if seguidos >= parar_apos:
                break
    for c in db.scalars(select(MunicipalTaxCode).where(MunicipalTaxCode.municipio_ibge == municipio_ibge,
                                                       MunicipalTaxCode.codigo_trib_nacional == ctn)):
        if c.codigo_trib_municipal not in achados:
            db.delete(c)
    for ctm, aliq in achados.items():
        c = db.scalar(select(MunicipalTaxCode).where(MunicipalTaxCode.municipio_ibge == municipio_ibge,
                                                     MunicipalTaxCode.codigo_trib_nacional == ctn,
                                                     MunicipalTaxCode.codigo_trib_municipal == ctm))
        if c is None:
            db.add(MunicipalTaxCode(municipio_ibge=municipio_ibge, codigo_trib_nacional=ctn,
                                    codigo_trib_municipal=ctm, aliquota=aliq))
        else:
            c.aliquota = aliq
    q = db.scalar(select(MunicipalTaxQuery).where(MunicipalTaxQuery.municipio_ibge == municipio_ibge,
                                                  MunicipalTaxQuery.codigo_trib_nacional == ctn))
    if q is None:
        db.add(MunicipalTaxQuery(municipio_ibge=municipio_ibge, codigo_trib_nacional=ctn, ambiente=ambiente,
                                 competencia=dt.date.fromisoformat(comp)))
    else:
        q.ambiente, q.competencia = ambiente, dt.date.fromisoformat(comp)
        q.consultado_em = dt.datetime.now(dt.timezone.utc)
    db.flush()
    log.info("ADN: %s cTribMun para %s/%s: %s", len(achados), municipio_ibge, ctn, sorted(achados))
    return codigos_municipais(db, municipio_ibge, ctn) or []
