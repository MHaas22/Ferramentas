"""Consulta pública do cartão CNPJ para pré-preencher o cadastro (emissores e tomadores)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from ..config import get_settings
from ..deps import Ctx, rate_limit, tenant_ctx
from ..security import cnpj_valido, limpar_documento
from ..services import cnpj_publico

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
        return cnpj_publico.consultar(doc, timeout=s.cnpj_consulta_timeout_s)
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
