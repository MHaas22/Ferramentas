"""Painel de Notas Fiscais espelhado na Central (tela Automação › Painel de Notas Fiscais)."""
from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import Ctx, tenant_ctx
from ..models import Tenant
from ..services import audit, painel_notas, painel_notas_pdf

router = APIRouter(prefix="/api/painel-notas", tags=["painel-notas"])


@router.get("")
def listar(ctx: Ctx = Depends(tenant_ctx("admin")), db: Session = Depends(get_db)):
    return painel_notas.lista(db, ctx.tenant_id)


@router.get("/relatorio.pdf")
def relatorio_pdf(filtro: Literal["pendentes", "novidades", "painel", "todas"] = "pendentes",
                  ctx: Ctx = Depends(tenant_ctx("admin")), db: Session = Depends(get_db)):
    """O quadro da tela, com o filtro escolhido, em PDF."""
    pdf = painel_notas_pdf.gerar(painel_notas.lista(db, ctx.tenant_id), filtro, empresa=db.get(Tenant, ctx.tenant_id).nome)
    audit.registrar(db, "painel_notas.relatorio_pdf", tenant_id=ctx.tenant_id, user_id=ctx.user.id,
                    detalhes={"filtro": filtro}, ip=ctx.ip)
    db.commit()
    return Response(pdf, media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="painel-notas-{filtro}.pdf"', "Cache-Control": "no-store"})


@router.post("/{nid}/revisar")
def revisar(nid: uuid.UUID, ctx: Ctx = Depends(tenant_ctx("admin")), db: Session = Depends(get_db)):
    if painel_notas.revisar(db, ctx.tenant_id, nid, ctx.user.id) is None:
        raise HTTPException(404, "Nota do painel não encontrada")
    return {"ok": True}


class Correcao(BaseModel):
    tomador_cnpj: str | None = None
    valor: str | float | None = None


@router.post("/{nid}/corrigir")
def corrigir(nid: uuid.UUID, body: Correcao, ctx: Ctx = Depends(tenant_ctx("admin")), db: Session = Depends(get_db)):
    """Corrige na Central o que falta no painel (CNPJ do tomador, valor mensal); a revisão diária devolve ao painel."""
    try:
        r = painel_notas.corrigir(db, ctx, nid, tomador_cnpj=body.tomador_cnpj, valor=body.valor)
    except painel_notas.CorrecaoInvalida as e:
        raise HTTPException(422, str(e)) from e
    if r is None:
        raise HTTPException(404, "Nota do painel não encontrada")
    return r


@router.post("/{nid}/cadastrar-tomador")
def cadastrar_tomador(nid: uuid.UUID, ctx: Ctx = Depends(tenant_ctx("admin")), db: Session = Depends(get_db)):
    n = painel_notas._nota(db, ctx.tenant_id, nid)
    if n is None:
        raise HTTPException(404, "Nota do painel não encontrada")
    return painel_notas.cadastrar_tomador(db, ctx, n)
