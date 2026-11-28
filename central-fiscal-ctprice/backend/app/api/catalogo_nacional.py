"""Busca na Lista de Serviços Nacional (cTribNac) e na NBS oficiais da NFS-e."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import Ctx, tenant_ctx
from ..fiscal import lista_servicos
from ..models import Issuer, ServiceProfile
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
