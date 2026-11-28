"""Busca na Lista de Serviços Nacional (cTribNac) e na NBS oficiais da NFS-e."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import Ctx, tenant_ctx
from ..fiscal import lista_servicos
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
    if issuer_id:
        em = owned(db, Issuer, issuer_id, ctx.tenant_id)
        out["municipio_incidencia_ibge"] = em.municipio_ibge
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


@router.post("/servicos/carregar")
def carregar_lista(body: CargaIn, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    """Cria, para o emissor, um perfil de serviço para cada cTribNac da lista nacional que ainda não tenha.

    Já vem com NBS (quando o Anexo VIII traz uma só) e município de incidência do emissor. Alíquota e
    código municipal ficam para o fiscal; todos nascem com revisão fiscal pendente. Não altera os existentes.
    """
    em = owned(db, Issuer, body.issuer_id, ctx.tenant_id)
    perfis = list(db.scalars(select(ServiceProfile).where(
        ServiceProfile.tenant_id == ctx.tenant_id, ServiceProfile.issuer_id == em.id,
        ServiceProfile.codigo_trib_nacional.is_not(None))))
    existentes = {p.codigo_trib_nacional for p in perfis}
    alvo = lista_servicos.buscar_servicos(limite=10_000)
    reativados = 0
    if body.codigos is not None:
        pedidos = {c.replace(".", "").strip() for c in body.codigos}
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
        db.add(ServiceProfile(tenant_id=ctx.tenant_id, issuer_id=em.id, nome=nome_servico(s), descricao=s["descricao"],
                              codigo_trib_nacional=s["codigo"], nbs=nbs[0]["codigo"] if len(nbs) == 1 else None,
                              municipio_incidencia_ibge=em.municipio_ibge, trib_issqn="1", iss_retido=False,
                              retencoes={}, deducoes={}, ibs_cbs={}, ativo=True))
        criados += 1
    audit.registrar(db, "servico.lista_nacional_carregada", tenant_id=ctx.tenant_id, user_id=ctx.user.id,
                    entidade="issuer", entidade_id=em.id, detalhes={"criados": criados, "reativados": reativados,
                                                                    "codigos": body.codigos})
    db.commit()
    return {"criados": criados, "reativados": reativados, "ja_existiam": len(existentes),
            "total_lista": lista_servicos.fonte()["servicos"]}
