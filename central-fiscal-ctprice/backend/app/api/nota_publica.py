"""Página da nota sem login: /nota/<chave de acesso> abre o DANFSe (serviço) ou o DANFE (NF-e) direto no navegador.

Decisão do Michael (22/12/2026): quem tem o link vê a nota, para o olhinho do painel servir também a quem é convidado.
A chave (50 dígitos na NFS-e, 44 na NF-e) é a mesma da consulta pública do governo. Não há lista nem
busca; só nota de produção; com limite de tentativas por IP (vale também para acerto, senão a tentativa e erro
continuaria), fora dos buscadores e na auditoria.
"""
from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import rate_limit
from ..fiscal import danfe
from ..fiscal.adapters.base import BloqueioFiscal
from ..models import FiscalDocument
from ..models_fiscal import DfeDocument
from ..services import audit, storage
from ..services.emission import DanfseIndisponivel, obter_danfse

router = APIRouter(tags=["nota"])

LIMITE, JANELA_S = 40, 300
_CABECALHOS = {"Cache-Control": "no-store", "X-Robots-Tag": "noindex, nofollow, noarchive", "Referrer-Policy": "no-referrer"}


def _aviso(texto: str, status: int) -> HTMLResponse:
    return HTMLResponse('<!doctype html><html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
                        '<title>Nota fiscal | CT Price</title><body style="font:16px sans-serif;margin:15vh auto;max-width:32em;'
                        f'padding:0 1em;text-align:center"><p>{texto}</p></body></html>', status_code=status, headers=_CABECALHOS)


def _nota(db: Session, chave: str) -> FiscalDocument | DfeDocument | None:
    """Só nota de produção já emitida (a cancelada abre com a marca no documento)."""
    if re.fullmatch(r"[0-9]{50}", chave):
        return db.scalar(select(FiscalDocument).where(
            FiscalDocument.chave_acesso == chave, FiscalDocument.ambiente == "producao",
            FiscalDocument.status.in_(("autorizado", "cancelado"))))
    if re.fullmatch(r"[0-9]{44}", chave):
        return db.scalar(select(DfeDocument).where(
            DfeDocument.chave == chave, DfeDocument.modelo == "55", DfeDocument.ambiente == "producao",
            DfeDocument.status.in_(("autorizado", "cancelado"))))
    return None


@router.get("/nota/{chave}", include_in_schema=False)
def ver_nota(chave: str, request: Request, db: Session = Depends(get_db)):
    ip = request.client.host if request.client else None
    try:
        rate_limit(f"nota-publica:{ip or '?'}", LIMITE, JANELA_S)
    except HTTPException:
        return _aviso("Muitas consultas seguidas. Aguarde alguns minutos e abra o link de novo.", 429)
    doc = _nota(db, chave)
    if doc is None:
        return _aviso("Nota não encontrada. Confira se o link está completo.", 404)
    nfe = isinstance(doc, DfeDocument)
    try:
        pdf = danfe.gerar(doc) if nfe else storage.read(obter_danfse(db, doc))
    except (DanfseIndisponivel, BloqueioFiscal, OSError):  # OSError: XML da NF-e fora do armazenamento
        return _aviso("O documento desta nota não está disponível no momento.", 404)
    audit.registrar(db, "documento.visto_pelo_link", tenant_id=doc.tenant_id, entidade="dfe" if nfe else "fiscal_document",
                    entidade_id=doc.id, ip=ip)
    db.commit()
    arquivo = f"{'DANFE' if nfe else 'DANFSe'}-{chave}.pdf"
    return Response(pdf, media_type="application/pdf",
                    headers=_CABECALHOS | {"Content-Disposition": f'inline; filename="{arquivo}"'})
