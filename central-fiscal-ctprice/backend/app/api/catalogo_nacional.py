"""Busca na Lista de Serviços Nacional (cTribNac) e na NBS oficiais da NFS-e."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from ..deps import Ctx, tenant_ctx
from ..fiscal import lista_servicos

router = APIRouter(prefix="/api/lista-nacional", tags=["cadastros"])


@router.get("/servicos")
def servicos(q: str | None = None, limite: int = Query(50, ge=1, le=400), ctx: Ctx = Depends(tenant_ctx())):
    return {"itens": lista_servicos.buscar_servicos(q, limite), **lista_servicos.fonte()}


@router.get("/nbs")
def nbs(q: str | None = None, limite: int = Query(50, ge=1, le=1000), ctx: Ctx = Depends(tenant_ctx())):
    return {"itens": lista_servicos.buscar_nbs(q, limite), **lista_servicos.fonte()}
