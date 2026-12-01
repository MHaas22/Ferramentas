from __future__ import annotations

import json
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..deps import Ctx, tenant_ctx
from ..models import ImportBatch
from ..services import audit
from ..services.importer import CAMPOS, ArquivoInvalido, confirmar, ler_arquivo, validar
from .common import owned, to_dict

router = APIRouter(prefix="/api/importacoes", tags=["importacao"])


@router.get("/campos")
def campos():
    return {"campos": CAMPOS}


@router.get("/modelo.csv")
def modelo_csv():
    linha = ("EXEMPLO-001;;12345678909;CLIENTE ILUSTRATIVO;cliente@exemplo.com.br;79002000;Rua Exemplo;100;Centro;"
             "5002704;MS;Honorarios contabeis;;;;1500,00;NAO;10;08:00;ATUAL;2026-12-01;;APROVACAO;NAO")
    corpo = ";".join(CAMPOS) + "\n" + linha + "\n"
    return Response(("﻿" + corpo).encode("utf-8"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="modelo_clientes.csv"'})


@router.post("/previa")
async def previa(arquivo: UploadFile = File(...), mapeamento: str = Form("{}"), issuer_id: str = Form(""),
                 ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    lim = get_settings().max_upload_mb * 1024 * 1024
    data = await arquivo.read(lim + 1)
    if len(data) > lim:
        raise HTTPException(413, "Arquivo excede o limite de upload")
    try:
        mapa = json.loads(mapeamento or "{}")
        headers, rows = ler_arquivo(arquivo.filename or "arquivo", data)
        res = validar(db, ctx.tenant_id, headers, rows, mapa, uuid.UUID(issuer_id) if issuer_id else None)
    except (ArquivoInvalido, json.JSONDecodeError) as e:
        raise HTTPException(422, str(e)) from None
    b = ImportBatch(tenant_id=ctx.tenant_id, arquivo_nome=(arquivo.filename or "")[:200], mapeamento=mapa,
                    linhas=res["linhas"], resumo=res["resumo"], created_by=ctx.user.id)
    db.add(b)
    db.commit()
    return {"id": str(b.id), "cabecalhos": headers, **res}


class ConfirmIn(BaseModel):
    ignorar_invalidas: bool = False


@router.post("/{bid}/confirmar")
def confirmar_lote(bid: uuid.UUID, body: ConfirmIn, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    b = owned(db, ImportBatch, bid, ctx.tenant_id)
    if (b.mapeamento or {}).get("tipo") in ("emissores", "tomadores"):
        raise HTTPException(409, "Esta prévia é de cadastros: confirme pela importação de emissores/tomadores")
    if b.status != "previa":
        raise HTTPException(409, "Importação já confirmada ou descartada")
    try:
        res = confirmar(db, ctx.tenant_id, b.linhas, ctx.user.id, body.ignorar_invalidas)
        b.status, b.resumo = "confirmado", {**b.resumo, "resultado": res}
        audit.registrar(db, "importacao.confirmada", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="import",
                        entidade_id=b.id, detalhes=res)
        db.commit()  # transação única
    except ArquivoInvalido as e:
        db.rollback()
        raise HTTPException(422, str(e)) from None
    except Exception:
        db.rollback()
        raise
    return {"ok": True, **res, "observacao": "Nenhuma nota foi emitida. As programações seguem o agendador."}


@router.get("/{bid}/erros.csv")
def relatorio_erros(bid: uuid.UUID, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    b = owned(db, ImportBatch, bid, ctx.tenant_id)
    linhas = ["linha;id_externo;erros;avisos"]
    for l in b.linhas:
        if l["erros"] or l["avisos"]:
            linhas.append(f'{l["linha"]};{l.get("id_externo","")};"{" | ".join(l["erros"])}";"{" | ".join(l["avisos"])}"')
    return Response(("﻿" + "\n".join(linhas)).encode(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="erros-importacao-{b.id.hex[:8]}.csv"'})


@router.get("")
def listar(ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    from sqlalchemy import select
    return [to_dict(b, exclude=("linhas",)) for b in db.scalars(
        select(ImportBatch).where(ImportBatch.tenant_id == ctx.tenant_id).order_by(ImportBatch.created_at.desc()).limit(50))]
