"""Importação de emissores e tomadores por planilha: modelo, prévia validada e confirmação."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..deps import HIERARQUIA, Ctx, tenant_ctx
from ..models import ImportBatch
from ..services import audit
from ..services import importer_cadastros as ic
from ..services.importer import ArquivoInvalido
from .common import owned

router = APIRouter(prefix="/api/importacoes/cadastros", tags=["importacao"])

# emissores exigem o mesmo perfil do cadastro manual (admin); tomadores, fiscal
_PERFIL = {"emissores": "admin", "tomadores": "fiscal"}


def _tipo(tipo: str, ctx: Ctx) -> str:
    if tipo not in ic.TIPOS:
        raise HTTPException(404, "Tipo de cadastro inválido (use emissores ou tomadores)")
    if HIERARQUIA[ctx.role] < HIERARQUIA[_PERFIL[tipo]]:
        raise HTTPException(403, f"Requer perfil {_PERFIL[tipo]}")
    return tipo


@router.get("/{tipo}/colunas")
def colunas(tipo: str, ctx: Ctx = Depends(tenant_ctx())):
    if tipo not in ic.TIPOS:
        raise HTTPException(404, "Tipo de cadastro inválido")
    return [{"campo": c, "obrigatorio": o, "descricao": d, "exemplo": e} for c, o, d, e in ic.COLUNAS[tipo]]


@router.get("/{tipo}/modelo.xlsx")
def modelo(tipo: str, ctx: Ctx = Depends(tenant_ctx())):
    if tipo not in ic.TIPOS:
        raise HTTPException(404, "Tipo de cadastro inválido")
    return Response(ic.modelo_xlsx(tipo),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="modelo_{tipo}.xlsx"'})


@router.post("/{tipo}/previa")
async def previa(tipo: str, arquivo: UploadFile = File(...), issuer_id: str = Form(""),
                 consultar_receita: bool = Form(True), ctx: Ctx = Depends(tenant_ctx("fiscal")),
                 db: Session = Depends(get_db)):
    _tipo(tipo, ctx)
    s = get_settings()
    lim = s.max_upload_mb * 1024 * 1024
    data = await arquivo.read(lim + 1)
    if len(data) > lim:
        raise HTTPException(413, "Arquivo excede o limite de upload")
    try:
        registros, ignoradas = ic.ler_planilha(tipo, arquivo.filename or "arquivo", data)
    except ArquivoInvalido as e:
        raise HTTPException(422, str(e)) from None
    opcoes = {"consultar_receita": consultar_receita and s.cnpj_consulta_habilitada,
              "timeout": s.cnpj_consulta_timeout_s}
    if tipo == "tomadores":
        opcoes["issuer_padrao"] = issuer_id or None
    res = ic.VALIDAR[tipo](db, ctx.tenant_id, registros, **opcoes)
    res["resumo"].update(tipo=tipo, colunas_ignoradas=ignoradas)
    b = ImportBatch(tenant_id=ctx.tenant_id, arquivo_nome=(arquivo.filename or "")[:200], mapeamento={"tipo": tipo},
                    linhas=res["linhas"], resumo=res["resumo"], created_by=ctx.user.id)
    db.add(b)
    db.commit()
    return {"id": str(b.id), **res}


class ConfirmIn(BaseModel):
    ignorar_invalidas: bool = False


@router.post("/{bid}/confirmar")
def confirmar(bid: uuid.UUID, body: ConfirmIn, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    b = owned(db, ImportBatch, bid, ctx.tenant_id)
    tipo = (b.mapeamento or {}).get("tipo")
    if tipo not in ic.TIPOS:
        raise HTTPException(404, "Não encontrado")
    _tipo(tipo, ctx)
    if b.status != "previa":
        raise HTTPException(409, "Importação já confirmada ou descartada")
    try:
        res = ic.CONFIRMAR[tipo](db, ctx.tenant_id, b.linhas, body.ignorar_invalidas)
        b.status, b.resumo = "confirmado", {**b.resumo, "resultado": res}
        audit.registrar(db, f"importacao.{tipo}", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="import",
                        entidade_id=b.id, detalhes=res)
        db.commit()  # transação única: ou entra tudo, ou nada
    except ArquivoInvalido as e:
        db.rollback()
        raise HTTPException(422, str(e)) from None
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Conflito com cadastro existente (id externo ou documento repetido). "
                                 "Gere a prévia de novo.") from None
    return {"ok": True, **res}


@router.get("/{bid}/erros.csv")
def relatorio_erros(bid: uuid.UUID, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    b = owned(db, ImportBatch, bid, ctx.tenant_id)
    linhas = ["linha;chave;nome;erros;avisos"]
    for l in b.linhas:
        if l.get("erros") or l.get("avisos"):
            linhas.append(f'{l["linha"]};{l.get("chave", "")};"{l.get("nome", "")}";"{" | ".join(l["erros"])}";'
                          f'"{" | ".join(l["avisos"])}"')
    return Response(("﻿" + "\n".join(linhas)).encode(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="erros-cadastros-{b.id.hex[:8]}.csv"'})
