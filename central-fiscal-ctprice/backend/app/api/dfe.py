"""NF-e (55) / NFC-e (65) / CT-e (57) / CT-e OS (67) / MDF-e (58): documentos, ações, eventos, inutilização, XML recebidos e devolução."""
from __future__ import annotations

import uuid
from decimal import Decimal

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import Ctx, tenant_ctx
from ..fiscal import danfe, dfe, render
from ..fiscal.adapters.base import BloqueioFiscal
from ..fiscal.devolucao import gerar_devolucao, importar_xml, saldo
from ..models import Issuer
from ..models_fiscal import (
    DfeDocument, DfeEvent, DocumentItem, DocumentReference, Inutilizacao, Payment, ReceivedDocument, ReceivedItem,
    TransmissionAttempt,
)
from ..services import audit, storage
from .common import owned, to_dict

router = APIRouter(prefix="/api", tags=["dfe"])
OCULTOS = ("xml_path", "xml_proc_path")


def _bloq(fn):
    try:
        return fn()
    except BloqueioFiscal as e:
        raise HTTPException(422, str(e)) from None


def _out(db: Session, d: DfeDocument, completo=False) -> dict:
    o = to_dict(d, exclude=OCULTOS) | {"tem_xml": bool(d.xml_path), "tem_proc": bool(d.xml_proc_path),
                                       "destinatario_nome": (d.destinatario or {}).get("razao_social")}
    if completo:
        o["itens"] = [to_dict(i) for i in dfe.itens_de(db, d)]
        o["pagamentos"] = [to_dict(p) for p in db.scalars(select(Payment).where(Payment.document_id == d.id))]
        o["referencias"] = [to_dict(r) for r in db.scalars(select(DocumentReference).where(DocumentReference.document_id == d.id))]
        o["eventos"] = [to_dict(e, exclude=("xml_path", "xml_ret_path")) | {"tem_xml": bool(e.xml_path)}
                        for e in db.scalars(select(DfeEvent).where(DfeEvent.document_id == d.id).order_by(DfeEvent.created_at))]
        o["tentativas_log"] = [to_dict(t) for t in db.scalars(select(TransmissionAttempt).where(
            TransmissionAttempt.document_id == d.id).order_by(TransmissionAttempt.iniciado_em))]
    return o


@router.get("/dfe")
def listar(modelo: str | None = None, status: str | None = None, issuer_id: uuid.UUID | None = None,
           q: str | None = None, limit: int = Query(300, le=1000), ctx: Ctx = Depends(tenant_ctx()),
           db: Session = Depends(get_db)):
    st = select(DfeDocument).where(DfeDocument.tenant_id == ctx.tenant_id)
    if modelo:
        st = st.where(DfeDocument.modelo == modelo)
    if status:
        st = st.where(DfeDocument.status.in_(status.split(",")))
    if issuer_id:
        st = st.where(DfeDocument.issuer_id == issuer_id)
    if q:
        st = st.where(DfeDocument.destinatario["razao_social"].as_string().ilike(f"%{q}%") | DfeDocument.chave.like(f"%{q}%"))
    total = db.scalar(select(func.count()).select_from(st.subquery()))
    return {"total": total, "itens": [_out(db, d) for d in db.scalars(st.order_by(DfeDocument.created_at.desc()).limit(limit))]}


class ItemIn(BaseModel):
    product_id: uuid.UUID
    quantidade: Decimal = Field(gt=0, max_digits=15, decimal_places=4)
    valor_unitario: Decimal | None = Field(None, gt=0)
    desconto: Decimal = Field(Decimal("0"), ge=0)


class PagIn(BaseModel):
    meio: str = Field(pattern=r"^\d{2}$")
    valor: Decimal = Field(ge=0)
    descricao: str | None = None


class DocIn(BaseModel):
    issuer_id: uuid.UUID
    modelo: str = Field(pattern=r"^\d{2}$|^[A-Z_]+$")
    customer_id: uuid.UUID | None = None
    operacao: str = "venda"
    natureza_operacao: str = Field("VENDA DE MERCADORIA", min_length=3, max_length=60)
    finalidade: str = Field("1", pattern=r"^[1-4]$")
    tipo_nf: str = Field("1", pattern=r"^[01]$")
    ind_final: str = Field("0", pattern=r"^[01]$")
    ind_pres: str = Field("1", pattern=r"^[0-59]$")
    info_adicional: str | None = Field(None, max_length=2000)
    itens: list[ItemIn] = Field(min_length=1, max_length=990)
    pagamentos: list[PagIn] = Field(min_length=1)
    referencias: list[str] = []


@router.post("/dfe")
def criar(body: DocIn, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    d = _bloq(lambda: dfe.criar_documento(db, ctx.tenant_id, ctx.user.id, body.model_dump(mode="python")))
    db.commit()
    return _out(db, d, True)


class TransporteIn(BaseModel):
    """CT-e, CT-e OS e MDF-e (modal rodoviário). O conteúdo de `transporte` é validado em fiscal/transporte/xml.py."""
    issuer_id: uuid.UUID
    modelo: str = Field(pattern=r"^(57|67|58)$")
    customer_id: uuid.UUID | None = None
    info_adicional: str | None = Field(None, max_length=2000)
    transporte: dict


@router.post("/transporte")
def criar_transporte(body: TransporteIn, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    d = _bloq(lambda: dfe.criar_documento(db, ctx.tenant_id, ctx.user.id, body.model_dump(mode="python")))
    db.commit()
    return _out(db, d, True)


@router.get("/dfe/{did}")
def detalhe(did: uuid.UUID, ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    return _out(db, owned(db, DfeDocument, did, ctx.tenant_id), True)


def _acao(db, ctx, did, fn, nome):
    d = db.scalar(select(DfeDocument).where(DfeDocument.id == did, DfeDocument.tenant_id == ctx.tenant_id).with_for_update())
    if not d:
        raise HTTPException(404, "Não encontrado")
    try:
        fn(d)
    except BloqueioFiscal as e:
        db.rollback()
        raise HTTPException(409, str(e)) from None
    audit.registrar(db, f"dfe.{nome}", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="dfe", entidade_id=d.id, ip=ctx.ip)
    db.commit()
    return _out(db, d, True)


@router.post("/dfe/{did}/recalcular")
def recalcular(did: uuid.UUID, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    def fn(d):
        if d.status != "rascunho":
            raise BloqueioFiscal("Somente rascunhos")
        dfe.calcular(db, d)
    return _acao(db, ctx, did, fn, "recalculado")


@router.post("/dfe/{did}/enviar-aprovacao")
def ac_env(did: uuid.UUID, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    return _acao(db, ctx, did, lambda d: dfe.enviar_aprovacao(db, d), "enviado_aprovacao")


@router.post("/dfe/{did}/revisao-fiscal")
def ac_rev(did: uuid.UUID, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    return _acao(db, ctx, did, lambda d: dfe.revisar(db, d, ctx.user.id), "revisado")


@router.post("/dfe/{did}/aprovar")
def ac_apr(did: uuid.UUID, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    return _acao(db, ctx, did, lambda d: dfe.aprovar(db, d, ctx.user.id, ctx.role), "aprovado")


@router.post("/dfe/{did}/descartar")
def ac_desc(did: uuid.UUID, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    return _acao(db, ctx, did, lambda d: dfe.descartar(db, d), "descartado")


class ContIn(BaseModel):
    justificativa: str = Field(min_length=15, max_length=256)


@router.post("/dfe/{did}/contingencia")
def ac_cont(did: uuid.UUID, body: ContIn, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    return _acao(db, ctx, did, lambda d: dfe.solicitar_contingencia(db, d, body.justificativa, ctx.user.id), "contingencia")


@router.post("/dfe/{did}/reenviar-mesmo-xml")
def ac_reenv(did: uuid.UUID, ctx: Ctx = Depends(tenant_ctx("admin")), db: Session = Depends(get_db)):
    return _acao(db, ctx, did, lambda d: dfe.reenviar_mesmo_xml(db, d, ctx.role), "reenvio_manual")


class EventoIn(BaseModel):
    tipo: str = Field(pattern=r"^(110111|110110|110112|110114)$")
    justificativa: str | None = None
    correcao: str | None = None
    data: str | None = None            # 110112 encerramento MDF-e (AAAA-MM-DD)
    uf: str | None = Field(None, pattern=r"^[A-Z]{2}$")
    municipio_ibge: str | None = Field(None, pattern=r"^\d{7}$")
    nome: str | None = Field(None, max_length=60)  # 110114 inclusão de condutor
    cpf: str | None = None


@router.post("/dfe/{did}/eventos")
def evento(did: uuid.UUID, body: EventoIn, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    d = owned(db, DfeDocument, did, ctx.tenant_id)
    if d.ambiente == "producao" and body.tipo == "110111" and ctx.role != "admin":
        raise HTTPException(403, "Cancelamento em produção exige administrador")
    ev = _bloq(lambda: dfe.solicitar_evento(db, d, body.tipo, body.model_dump(), ctx.user.id))
    db.commit()
    return to_dict(ev)


@router.get("/dfe/{did}/arquivo/{tipo}")
def arquivo(did: uuid.UUID, tipo: str, ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    d = owned(db, DfeDocument, did, ctx.tenant_id)
    if tipo == "danfe":
        if dfe.transporte(d.modelo):
            raise HTTPException(422, "DACTE/DAMDFE ainda não implementado: use o XML autorizado")
        if d.modelo == "55":
            pdf = _bloq(lambda: danfe.gerar(d))
            audit.registrar(db, "dfe.danfe", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="dfe", entidade_id=d.id)
            db.commit()
            return Response(pdf, media_type="application/pdf",
                            headers={"Content-Disposition": f'inline; filename="DANFE-{d.chave}.pdf"',
                                     "Cache-Control": "no-store"})
        h = _bloq(lambda: render.gerar(d))
        audit.registrar(db, "dfe.danfe", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="dfe", entidade_id=d.id)
        db.commit()
        return HTMLResponse(h, headers={"Cache-Control": "no-store"})
    caminho = {"xml": d.xml_path, "proc": d.xml_proc_path}.get(tipo)
    if not caminho or not storage.exists(caminho):
        raise HTTPException(404, "Arquivo indisponível")
    audit.registrar(db, "dfe.download", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="dfe", entidade_id=d.id,
                    detalhes={"tipo": tipo}, ip=ctx.ip)
    db.commit()
    nome = f"{d.chave}-{dfe.SUFIXO_PROC[d.modelo] if tipo == 'proc' else dfe.SUFIXO[d.modelo]}.xml"
    return Response(storage.read(caminho), media_type="application/xml",
                    headers={"Content-Disposition": f'attachment; filename="{nome}"', "Cache-Control": "no-store"})


@router.get("/dfe/eventos/{eid}/xml")
def xml_evento(eid: uuid.UUID, ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    e = owned(db, DfeEvent, eid, ctx.tenant_id)
    if not e.xml_path:
        raise HTTPException(404, "Arquivo indisponível")
    return Response(storage.read(e.xml_ret_path or e.xml_path), media_type="application/xml",
                    headers={"Content-Disposition": f'attachment; filename="evento-{e.tipo_evento}-{e.n_seq}.xml"'})


# ======================================================================== inutilização
class InutIn(BaseModel):
    issuer_id: uuid.UUID
    modelo: str = Field(pattern=r"^(55|65)$")
    serie: str = Field(pattern=r"^\d{1,3}$")
    numero_inicial: int = Field(ge=1, le=999_999_999)
    numero_final: int = Field(ge=1, le=999_999_999)
    justificativa: str = Field(min_length=15, max_length=255)


@router.get("/dfe-inutilizacoes")
def listar_inut(ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    return [to_dict(i, exclude=("xml_path",)) for i in db.scalars(select(Inutilizacao).where(
        Inutilizacao.tenant_id == ctx.tenant_id).order_by(Inutilizacao.created_at.desc()))]


@router.post("/dfe-inutilizacoes")
def inutilizar(body: InutIn, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    i = owned(db, Issuer, body.issuer_id, ctx.tenant_id)
    inut = _bloq(lambda: dfe.solicitar_inutilizacao(db, ctx.tenant_id, i, body.modelo, body.serie, body.numero_inicial,
                                                     body.numero_final, body.justificativa, ctx.user.id))
    db.commit()
    return to_dict(inut, exclude=("xml_path",))


# ======================================================================== recebidos / devolução
@router.get("/recebidos")
def listar_recebidos(issuer_id: uuid.UUID | None = None, ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    st = select(ReceivedDocument).where(ReceivedDocument.tenant_id == ctx.tenant_id)
    if issuer_id:
        st = st.where(ReceivedDocument.issuer_id == issuer_id)
    return [to_dict(r, exclude=("xml_path",)) for r in db.scalars(st.order_by(ReceivedDocument.created_at.desc()).limit(500))]


@router.post("/recebidos/importar")
async def importar(issuer_id: uuid.UUID, arquivo: UploadFile = File(...), ctx: Ctx = Depends(tenant_ctx("fiscal")),
                   db: Session = Depends(get_db)):
    i = owned(db, Issuer, issuer_id, ctx.tenant_id)
    data = await arquivo.read(5_000_001)
    if len(data) > 5_000_000:
        raise HTTPException(413, "XML muito grande")
    rd = _bloq(lambda: importar_xml(db, ctx.tenant_id, i, data))
    db.commit()
    return to_dict(rd, exclude=("xml_path",))


@router.get("/recebidos/{rid}")
def detalhe_recebido(rid: uuid.UUID, ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    r = owned(db, ReceivedDocument, rid, ctx.tenant_id)
    itens = db.scalars(select(ReceivedItem).where(ReceivedItem.received_document_id == r.id).order_by(ReceivedItem.n_item))
    from ..models_fiscal import Manifestacao
    manif = db.scalars(select(Manifestacao).where(Manifestacao.received_document_id == r.id).order_by(Manifestacao.created_at))
    return to_dict(r, exclude=("xml_path",)) | {
        "itens": [to_dict(i) | {"saldo": str(saldo(db, i))} for i in itens],
        "manifestacoes": [to_dict(m, exclude=("xml_path", "xml_ret_path")) | {"descricao": dfe.MANIFESTACOES[m.tipo_evento]}
                          for m in manif]}


class ManifIn(BaseModel):
    tipo: str = Field(pattern=r"^2102(00|10|20|40)$")
    justificativa: str | None = Field(None, max_length=255)


@router.post("/recebidos/{rid}/manifestacao")
def manifestar(rid: uuid.UUID, body: ManifIn, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    r = owned(db, ReceivedDocument, rid, ctx.tenant_id)
    m = _bloq(lambda: dfe.solicitar_manifestacao(db, r, body.tipo, body.justificativa, ctx.user.id))
    db.commit()
    return to_dict(m, exclude=("xml_path", "xml_ret_path"))


class DevItem(BaseModel):
    received_item_id: uuid.UUID
    quantidade: Decimal = Field(gt=0)


class DevIn(BaseModel):
    cfop: str = Field(pattern=r"^[5-7]\d{3}$")
    natureza: str = Field("DEVOLUCAO DE COMPRA", max_length=60)
    itens: list[DevItem] = Field(min_length=1)


@router.post("/recebidos/{rid}/devolucao")
def devolver(rid: uuid.UUID, body: DevIn, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    r = owned(db, ReceivedDocument, rid, ctx.tenant_id)
    d = _bloq(lambda: gerar_devolucao(db, ctx.tenant_id, ctx.user.id, r, [i.model_dump() for i in body.itens],
                                      body.cfop, body.natureza))
    db.commit()
    return _out(db, d, True)
