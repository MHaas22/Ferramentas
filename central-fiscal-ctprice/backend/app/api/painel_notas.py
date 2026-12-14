"""Painel de Notas Fiscais espelhado na Central (tela Automação › Painel de Notas Fiscais)."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import Ctx, tenant_ctx
from ..services import painel_notas

router = APIRouter(prefix="/api/painel-notas", tags=["painel-notas"])


@router.get("")
def listar(ctx: Ctx = Depends(tenant_ctx("admin")), db: Session = Depends(get_db)):
    return painel_notas.lista(db, ctx.tenant_id)


@router.post("/{nid}/revisar")
def revisar(nid: uuid.UUID, ctx: Ctx = Depends(tenant_ctx("admin")), db: Session = Depends(get_db)):
    if painel_notas.revisar(db, ctx.tenant_id, nid, ctx.user.id) is None:
        raise HTTPException(404, "Nota do painel não encontrada")
    return {"ok": True}
