"""Busca na Lista de Serviços Nacional (cTribNac) e na NBS oficiais da NFS-e."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import Ctx, tenant_ctx
from ..fiscal import amarracao, lista_servicos
from ..models import Issuer, ServiceProfile
from ..services import audit
from .common import owned

router = APIRouter(prefix="/api/lista-nacional", tags=["cadastros"])


@router.get("/servicos")
def servicos(q: str | None = None, limite: int = Query(50, ge=1, le=400), ctx: Ctx = Depends(tenant_ctx())):
    return {"itens": lista_servicos.buscar_servicos(q, limite), **lista_servicos.fonte()}


@router.get("/nbs")
def nbs(q: str | None = None, limite: int = Query(50, ge=1, le=1000), ctx: Ctx = Depends(tenant_ctx())):
    return {"itens": lista_servicos.buscar_nbs(q, limite), **lista_servicos.fonte()}


@router.get("/servicos/{codigo}/sugestao")
def sugestao(codigo: str, issuer_id: uuid.UUID | None = None, ctx: Ctx = Depends(tenant_ctx()),
             db: Session = Depends(get_db)):
    """Valores para preencher o cadastro de serviço ao escolher o cTribNac.

    - NBS: correlação do Anexo VIII (preenche sozinha quando há uma só; com várias, o usuário escolhe).
    - Município de incidência: o do emissor (regra geral do art. 3º da LC 116), com aviso nas exceções.
    - Código municipal: reaproveita o último usado pela empresa para o mesmo cTribNac (não há tabela nacional).
    """
    s = lista_servicos.servico(codigo)
    if not s:
        raise HTTPException(404, "Código não consta na Lista de Serviços Nacional")
    nbs = lista_servicos.nbs_correlatas(codigo)
    out = {"servico": s, "nbs_opcoes": nbs, "nbs": nbs[0]["codigo"] if len(nbs) == 1 else None,
           "local_incidencia_excecao": lista_servicos.local_incidencia_excecao(codigo),
           "municipio_incidencia_ibge": None, "codigo_trib_municipal": None, "codigo_trib_municipal_origem": None}
    out["codigos_municipais"] = None
    if issuer_id:
        em = owned(db, Issuer, issuer_id, ctx.tenant_id)
        out["municipio_incidencia_ibge"] = em.municipio_ibge
        out["mei"] = em.op_simples_nacional == "2"
        if out["mei"]:  # MEI não informa código municipal (E0313)
            return out
        mun = amarracao.codigos_municipais(db, em.municipio_ibge, codigo)
        out["codigos_municipais"] = mun
        if mun is not None:  # lista oficial consultada: ela manda
            validos = [c["codigo"] for c in mun if c["codigo"] != amarracao.SEM_DESDOBRO]
            out["codigo_trib_municipal"] = validos[0] if len(validos) == 1 else None
            out["codigo_trib_municipal_origem"] = "ADN (Parâmetros Municipais)" if len(validos) == 1 else None
            return out
        anterior = db.scalar(select(ServiceProfile).where(
            ServiceProfile.tenant_id == ctx.tenant_id, ServiceProfile.codigo_trib_nacional == codigo,
            ServiceProfile.codigo_trib_municipal.is_not(None),
        ).order_by((ServiceProfile.issuer_id == issuer_id).desc(), ServiceProfile.updated_at.desc()).limit(1))
        if anterior:
            out["codigo_trib_municipal"] = anterior.codigo_trib_municipal
            out["codigo_trib_municipal_origem"] = anterior.nome
    return out


class CargaIn(BaseModel):
    issuer_id: uuid.UUID
    codigos: list[str] | None = None  # só estes cTribNac (serviços que a empresa presta); vazio = lista inteira


def nome_servico(s: dict) -> str:
    c = s["codigo"]
    return f"{c[:2]}.{c[2:4]}.{c[4:]} {s['descricao'].rstrip('.')}"[:120]


def atribuir_servicos(db: Session, tenant_id, em: Issuer, codigos: list[str] | None) -> dict:
    """Cria (ou reativa) perfis de serviço da lista nacional para o emissor. Não remove nem altera os demais.

    Usado pela tela de serviços, pelo cadastro do emissor e pela importação de planilha.
    """
    perfis = list(db.scalars(select(ServiceProfile).where(
        ServiceProfile.tenant_id == tenant_id, ServiceProfile.issuer_id == em.id,
        ServiceProfile.codigo_trib_nacional.is_not(None))))
    existentes = {p.codigo_trib_nacional for p in perfis}
    alvo = lista_servicos.buscar_servicos(limite=10_000)
    reativados = 0
    if codigos is not None:
        pedidos = {c.replace(".", "").strip() for c in codigos}
        invalidos = sorted(c for c in pedidos if not lista_servicos.servico(c))
        if invalidos:
            raise HTTPException(422, f"Códigos fora da Lista de Serviços Nacional: {', '.join(invalidos)}")
        alvo = [s for s in alvo if s["codigo"] in pedidos]
        for p in perfis:  # serviço removido antes e escolhido de novo: volta a ficar ativo
            if p.codigo_trib_nacional in pedidos and not p.ativo:
                p.ativo = True
                reativados += 1
    criados = 0
    for s in alvo:
        if s["codigo"] in existentes:
            continue
        nbs = lista_servicos.nbs_correlatas(s["codigo"])
        db.add(ServiceProfile(tenant_id=tenant_id, issuer_id=em.id, nome=nome_servico(s), descricao=s["descricao"],
                              codigo_trib_nacional=s["codigo"], nbs=nbs[0]["codigo"] if len(nbs) == 1 else None,
                              municipio_incidencia_ibge=em.municipio_ibge, trib_issqn="1", iss_retido=False,
                              retencoes={}, deducoes={}, ibs_cbs={}, ativo=True))
        existentes.add(s["codigo"])
        criados += 1
    return {"criados": criados, "reativados": reativados, "ja_existiam": len(existentes) - criados}


@router.post("/servicos/carregar")
def carregar_lista(body: CargaIn, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    """Cria, para o emissor, um perfil de serviço para cada cTribNac da lista nacional que ainda não tenha.

    Já vem com NBS (quando o Anexo VIII traz uma só) e município de incidência do emissor. Alíquota e
    código municipal ficam para o fiscal; todos nascem com revisão fiscal pendente. Não altera os existentes.
    """
    em = owned(db, Issuer, body.issuer_id, ctx.tenant_id)
    r = atribuir_servicos(db, ctx.tenant_id, em, body.codigos)
    criados, reativados = r["criados"], r["reativados"]
    audit.registrar(db, "servico.lista_nacional_carregada", tenant_id=ctx.tenant_id, user_id=ctx.user.id,
                    entidade="issuer", entidade_id=em.id, detalhes={"criados": criados, "reativados": reativados,
                                                                    "codigos": body.codigos})
    db.commit()
    return {"criados": criados, "reativados": reativados, "ja_existiam": r["ja_existiam"],
            "total_lista": lista_servicos.fonte()["servicos"]}


@router.post("/servicos/{codigo}/municipais")
def consultar_municipais(codigo: str, issuer_id: uuid.UUID, ctx: Ctx = Depends(tenant_ctx("fiscal")),
                         db: Session = Depends(get_db)):
    """Consulta no ADN (API oficial de Parâmetros Municipais, com o certificado do emissor) os códigos municipais
    que o município do emissor administra sob o cTribNac, e grava a lista para amarrar cadastro e emissão."""
    from ..services.emission import CertificadoInvalido, cliente_padrao, material_certificado
    if not lista_servicos.servico(codigo):
        raise HTTPException(404, "Código não consta na Lista de Serviços Nacional")
    em = owned(db, Issuer, issuer_id, ctx.tenant_id)
    if em.op_simples_nacional == "2":
        raise HTTPException(409, "Emissor MEI não informa código de tributação municipal (E0313): não há o que consultar")
    try:
        mat = material_certificado(db, em, em.ambiente)
        lista = amarracao.consultar_no_adn(db, cliente_padrao(db, em.ambiente, mat), em.municipio_ibge, codigo,
                                           em.ambiente)
    except CertificadoInvalido as e:
        raise HTTPException(409, f"Consulta ao ADN exige o certificado A1 do emissor: {e}")
    except Exception as e:  # noqa: BLE001 — falha de rede/serviço: não grava nada
        db.rollback()
        raise HTTPException(502, f"Não foi possível consultar o ADN agora: {str(e)[:200]}")
    audit.registrar(db, "lista_nacional.municipais_consultados", tenant_id=ctx.tenant_id, user_id=ctx.user.id,
                    detalhes={"municipio": em.municipio_ibge, "cTribNac": codigo,
                              "codigos": [c["codigo"] for c in lista], "ambiente": em.ambiente})
    db.commit()
    validos = [c["codigo"] for c in lista if c["codigo"] != amarracao.SEM_DESDOBRO]
    return {"municipio_ibge": em.municipio_ibge, "codigo": codigo, "codigos_municipais": lista,
            "sem_desdobro": any(c["codigo"] == amarracao.SEM_DESDOBRO for c in lista),
            "sugerido": validos[0] if len(validos) == 1 else None,
            "fonte": "ADN — Parâmetros Municipais (API oficial)", "ambiente": em.ambiente}
