"""Consulta pública do cartão CNPJ para pré-preencher o cadastro (emissores e tomadores)."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..deps import Ctx, rate_limit, tenant_ctx
from ..models import Issuer
from ..security import cnpj_valido, limpar_documento
from ..services import atividades, audit, cnpj_publico, inscricao_estadual
from .common import owned

router = APIRouter(prefix="/api", tags=["cadastros"])


@router.get("/consulta-cnpj/{cnpj}")
def consultar_cnpj(cnpj: str, ctx: Ctx = Depends(tenant_ctx("fiscal"))):
    s = get_settings()
    if not s.cnpj_consulta_habilitada:
        raise HTTPException(503, "Consulta pública de CNPJ desativada (CNPJ_CONSULTA_HABILITADA=false)")
    doc = limpar_documento(cnpj)
    if len(doc) != 14 or not cnpj_valido(doc):
        raise HTTPException(422, "CNPJ inválido")
    if not doc.isdigit():
        raise HTTPException(422, "As consultas públicas ainda não atendem CNPJ alfanumérico; preencha manualmente")
    rate_limit(f"consulta-cnpj:{ctx.tenant_id}", 20, 60)
    try:
        d = cnpj_publico.consultar(doc, timeout=s.cnpj_consulta_timeout_s)
        d["analise"] = atividades.analisar(d.get("cnae"), d.get("cnae_descricao"), d.get("cnaes_secundarios") or [])
        d["crt_sugerido"] = ("4" if d.get("optante_mei") else "1" if d.get("optante_simples")
                             else "3" if d.get("optante_simples") is False else None)
        return d
    except cnpj_publico.CnpjNaoEncontrado:
        raise HTTPException(404, "CNPJ não encontrado na base pública da Receita Federal") from None
    except cnpj_publico.ConsultaIndisponivel:
        raise HTTPException(502, "Consulta de CNPJ indisponível no momento (BrasilAPI e CNPJá sem resposta). "
                                 "Tente de novo em instantes ou preencha manualmente.") from None


@router.get("/consulta-cep/{cep}")
def consultar_cep(cep: str, ctx: Ctx = Depends(tenant_ctx("fiscal"))):
    s = get_settings()
    if not s.cnpj_consulta_habilitada:
        raise HTTPException(503, "Consulta pública desativada (CNPJ_CONSULTA_HABILITADA=false)")
    doc = "".join(c for c in cep if c.isdigit())
    if len(doc) != 8:
        raise HTTPException(422, "CEP deve ter 8 dígitos")
    rate_limit(f"consulta-cep:{ctx.tenant_id}", 30, 60)
    try:
        return cnpj_publico.consultar_cep(doc, timeout=s.cnpj_consulta_timeout_s)
    except cnpj_publico.CnpjNaoEncontrado:
        raise HTTPException(404, "CEP não encontrado") from None
    except cnpj_publico.ConsultaIndisponivel:
        raise HTTPException(502, "Consulta de CEP indisponível no momento (ViaCEP sem resposta). "
                                 "Preencha o código IBGE manualmente.") from None


@router.get("/consulta-ie/{cnpj}")
def consultar_ie(cnpj: str, uf: str = "MS", issuer_id: uuid.UUID | None = None, ctx: Ctx = Depends(tenant_ctx("fiscal")),
                 db: Session = Depends(get_db)):
    """IE do CNPJ na Consulta Cadastro da SEFAZ (com o certificado do emissor ou do consulente da empresa)."""
    doc = limpar_documento(cnpj)
    if len(doc) != 14 or not cnpj_valido(doc) or not doc.isdigit():
        raise HTTPException(422, "CNPJ inválido")
    em = owned(db, Issuer, issuer_id, ctx.tenant_id) if issuer_id else None
    rate_limit(f"consulta-ie:{ctx.tenant_id}", 10, 60)
    try:
        r = inscricao_estadual.consultar(db, ctx.tenant_id, doc, uf.upper(), em)
    except inscricao_estadual.ConsultaIEIndisponivel as e:
        raise HTTPException(409, str(e)) from None
    audit.registrar(db, "cadastro.consulta_ie", tenant_id=ctx.tenant_id, user_id=ctx.user.id,
                    detalhes={"cnpj": doc, "uf": uf, "cstat": r["cstat"], "consultado_com": r["consultado_com"]})
    db.commit()
    return r


class ConsulenteIn(BaseModel):
    issuer_id: uuid.UUID | None = None


@router.get("/consulta-ie-consulente")
def ver_consulente(ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    c = inscricao_estadual.consulente(db, ctx.tenant_id)
    return {"issuer_id": str(c.id) if c else None, "razao_social": c.razao_social if c else None}


@router.put("/consulta-ie-consulente")
def salvar_consulente(body: ConsulenteIn, ctx: Ctx = Depends(tenant_ctx("admin")), db: Session = Depends(get_db)):
    """Emissor cujo certificado consulta a IE de empresas novas (que ainda não enviaram certificado)."""
    if body.issuer_id:
        owned(db, Issuer, body.issuer_id, ctx.tenant_id)
    inscricao_estadual.definir_consulente(db, ctx.tenant_id, body.issuer_id, ctx.user.id)
    audit.registrar(db, "cadastro.consulente_ie", tenant_id=ctx.tenant_id, user_id=ctx.user.id,
                    detalhes={"issuer_id": str(body.issuer_id) if body.issuer_id else None})
    db.commit()
    return ver_consulente(ctx, db)
