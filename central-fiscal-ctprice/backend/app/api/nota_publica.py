"""Página da nota sem login: /nota/<chave de acesso> abre o DANFSe (serviço) ou o DANFE (NF-e) na tela,
com o botão Baixar PDF (/nota/<chave>/pdf).

Decisão do Michael (22/12/2026): quem tem o link vê a nota, para o olhinho do painel servir também a quem é convidado.
A chave (50 dígitos na NFS-e, 44 na NF-e) é a mesma da consulta pública do governo. Não há lista nem
busca; só nota de produção; com limite de tentativas por IP (vale também para acerto, senão a tentativa e erro
continuaria), fora dos buscadores e na auditoria.
"""
from __future__ import annotations

import logging
import re
from base64 import b64encode
from html import escape

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import rate_limit
from ..fiscal import danfe, danfse
from ..fiscal.adapters.base import BloqueioFiscal
from ..models import FiscalDocument
from ..models_fiscal import DfeDocument
from ..services import audit, storage
from ..services.emission import DanfseIndisponivel, obter_danfse

router = APIRouter(tags=["nota"])
log = logging.getLogger(__name__)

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


_CSS = """*{box-sizing:border-box}body{margin:0;background:#eef2ef;color:#14241b;font:16px/1.4 "Segoe UI",system-ui,sans-serif}
header{position:sticky;top:0;display:flex;flex-wrap:wrap;gap:8px 16px;align-items:center;justify-content:space-between;
padding:12px 20px;background:#05471f;color:#fff}h1{margin:0;font-size:18px}
a{padding:10px 18px;border-radius:8px;background:#fff;color:#05471f;font-weight:700;text-decoration:none}
a:hover{background:#e5f2ea}a:focus-visible{outline:3px solid #2fbf5c;outline-offset:2px}
main{max-width:960px;margin:0 auto;padding:20px 12px}
img{display:block;width:100%;height:auto;margin:0 0 16px;background:#fff;box-shadow:0 2px 10px #0003}
@media print{header{display:none}main{max-width:none;padding:0}img{margin:0;box-shadow:none;break-after:page}}"""
_CSP = "default-src 'none'; img-src data:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"


def _abrir(chave: str, request: Request, db: Session, acao: str) -> tuple[FiscalDocument | DfeDocument, bytes] | HTMLResponse:
    """A nota e o PDF dela, ou o aviso a mostrar. Ver e baixar contam no mesmo limite e ficam na auditoria."""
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
    audit.registrar(db, acao, tenant_id=doc.tenant_id, entidade="dfe" if nfe else "fiscal_document",
                    entidade_id=doc.id, ip=ip)
    db.commit()
    return doc, pdf


def _pdf(doc: FiscalDocument | DfeDocument, chave: str, pdf: bytes, modo: str) -> Response:
    arquivo = f"{'DANFE' if isinstance(doc, DfeDocument) else 'DANFSe'}-{chave}.pdf"
    return Response(pdf, media_type="application/pdf",
                    headers=_CABECALHOS | {"Content-Disposition": f'{modo}; filename="{arquivo}"'})


@router.get("/nota/{chave}", include_in_schema=False)
def ver_nota(chave: str, request: Request, db: Session = Depends(get_db)):
    """A nota na tela, com o botão de baixar. As páginas vão como imagem: há navegador que baixa o PDF em vez de abrir."""
    r = _abrir(chave, request, db, "documento.visto_pelo_link")
    if isinstance(r, Response):
        return r
    doc, pdf = r
    try:
        paginas = danfse.imagens(pdf)
    except Exception:  # sem a imagem, ainda abre o PDF
        log.exception("Imagem da nota falhou (%s)", chave)
        return _pdf(doc, chave, pdf, "inline")
    numero = doc.numero if isinstance(doc, DfeDocument) else doc.numero_nfse
    titulo = escape(f"Nota fiscal nº {numero}" if numero else "Nota fiscal") + (" (cancelada)" if doc.status == "cancelado" else "")
    imgs = "".join(f'<img alt="{titulo}, página {i} de {len(paginas)}" src="data:image/png;base64,{b64encode(p).decode()}">'
                   for i, p in enumerate(paginas, 1))
    return HTMLResponse('<!doctype html><html lang="pt-BR"><meta charset="utf-8">'
                        '<meta name="viewport" content="width=device-width,initial-scale=1">'
                        f'<title>{titulo} | CT Price</title><style>{_CSS}</style><body><header><h1>{titulo}</h1>'
                        f'<a href="/nota/{chave}/pdf" download>Baixar PDF</a></header><main>{imgs}</main></body></html>',
                        headers=_CABECALHOS | {"Content-Security-Policy": _CSP})


@router.get("/nota/{chave}/pdf", include_in_schema=False)
def baixar_nota(chave: str, request: Request, db: Session = Depends(get_db)):
    r = _abrir(chave, request, db, "documento.baixado_pelo_link")
    return r if isinstance(r, Response) else _pdf(r[0], chave, r[1], "attachment")
