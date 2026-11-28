"""Fila de emissão, emissão avulsa/lote, simulação, aprovação, eventos e downloads."""
from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import Ctx, tenant_ctx
from ..models import Customer, EmailJob, EmissionJob, FiscalDocument, FiscalEvent, Issuer, ServiceProfile, utcnow
from ..services import audit, storage
from ..services.dps import DpsInvalida, leiaute, montar_dps, serializar, validar_snapshot
from ..services.emission import (
    AcaoInvalida, aprovar, conferir, descartar, enfileirar_email, montar_snapshot, reenviar_mesma_dps, reprocessar, tz,
)
from .common import owned, to_dict

router = APIRouter(prefix="/api", tags=["emissoes"])


def _job_out(db: Session, j: EmissionJob, completo: bool = False) -> dict:
    d = to_dict(j, exclude=("snapshot",) if not completo else ())
    sn = j.snapshot or {}
    d["tomador"] = sn.get("customer", {}).get("razao_social")
    d["tomador_documento"] = sn.get("customer", {}).get("documento") or sn.get("customer", {}).get("nif")
    d["emissor"] = sn.get("issuer", {}).get("razao_social")
    d["descricao"] = sn.get("descricao")
    if j.document_id:
        doc = db.get(FiscalDocument, j.document_id)
        d["documento"] = to_dict(doc, exclude=("xml_dps_path", "xml_nfse_path", "danfse_path")) | {
            "tem_xml_nfse": bool(doc.xml_nfse_path), "tem_danfse": bool(doc.danfse_path)}
        if completo:
            d["eventos"] = [to_dict(e, exclude=("xml_pedido_path", "xml_evento_path"))
                            for e in db.scalars(select(FiscalEvent).where(FiscalEvent.document_id == doc.id))]
            d["emails"] = [to_dict(e) for e in db.scalars(select(EmailJob).where(EmailJob.document_id == doc.id))]
    return d


@router.get("/emissoes")
def listar(status: str | None = None, issuer_id: uuid.UUID | None = None, competencia: dt.date | None = None,
           q: str | None = None, limit: int = Query(200, le=1000), offset: int = 0,
           ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    st = select(EmissionJob).where(EmissionJob.tenant_id == ctx.tenant_id)
    if status:
        st = st.where(EmissionJob.status.in_(status.split(",")))
    if issuer_id:
        st = st.where(EmissionJob.issuer_id == issuer_id)
    if competencia:
        st = st.where(EmissionJob.competencia == competencia.replace(day=1))
    if q:
        st = st.where(EmissionJob.snapshot["customer"]["razao_social"].astext.ilike(f"%{q}%"))
    total = db.scalar(select(func.count()).select_from(st.subquery()))
    return {"total": total, "itens": [_job_out(db, j) for j in
                                      db.scalars(st.order_by(EmissionJob.agendado_para.desc()).limit(limit).offset(offset))]}


@router.get("/emissoes/{jid}")
def detalhe(jid: uuid.UUID, ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    j = owned(db, EmissionJob, jid, ctx.tenant_id)
    d = _job_out(db, j, completo=True)
    if j.status in ("bloqueado", "rejeitado") and not (j.status == "bloqueado" and j.document_id):
        try:
            d["pendencias"] = conferir(db, j)  # cadastro atual: o que ainda falta antes de reprocessar
        except Exception:  # cadastro apagado/inconsistente: o detalhe continua abrindo
            d["pendencias"] = None
    return d


def _acao(db: Session, ctx: Ctx, jid: uuid.UUID, fn, nome: str):
    j = db.scalar(select(EmissionJob).where(EmissionJob.id == jid, EmissionJob.tenant_id == ctx.tenant_id).with_for_update())
    if not j:
        raise HTTPException(404, "Não encontrado")
    try:
        fn(j)
    except AcaoInvalida as e:
        db.rollback()
        raise HTTPException(409, str(e)) from None
    audit.registrar(db, f"job.{nome}", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="emission_job", entidade_id=j.id,
                    ip=ctx.ip)
    db.commit()
    return _job_out(db, j)


@router.post("/emissoes/{jid}/aprovar")
def ac_aprovar(jid: uuid.UUID, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    return _acao(db, ctx, jid, lambda j: aprovar(db, j, ctx.user.id, ctx.role), "aprovado")


class LoteIds(BaseModel):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=500)


@router.post("/emissoes/situacao")
def situacao(body: LoteIds, ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    """Acompanhamento das notas encaminhadas (barra de processamento): só a situação atual de cada job."""
    jobs = db.scalars(select(EmissionJob).where(EmissionJob.tenant_id == ctx.tenant_id, EmissionJob.id.in_(body.ids)))
    out = []
    for j in jobs:
        sn = j.snapshot or {}
        out.append({"id": str(j.id), "status": j.status, "status_motivo": j.status_motivo,
                    "tomador": sn.get("customer", {}).get("razao_social"), "valor": str(j.valor),
                    "agendado_para": j.agendado_para.isoformat() if j.agendado_para else None})
    return {"itens": out}


@router.post("/emissoes/aprovar-lote")
def ac_aprovar_lote(body: LoteIds, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    ok, erros = 0, []
    for jid in body.ids:
        try:
            _acao(db, ctx, jid, lambda j: aprovar(db, j, ctx.user.id, ctx.role), "aprovado")
            ok += 1
        except HTTPException as e:
            erros.append({"id": str(jid), "erro": e.detail})
    return {"aprovados": ok, "erros": erros}


@router.post("/emissoes/{jid}/descartar")
def ac_descartar(jid: uuid.UUID, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    return _acao(db, ctx, jid, lambda j: descartar(db, j), "descartado")


@router.post("/emissoes/{jid}/reprocessar")
def ac_reprocessar(jid: uuid.UUID, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    res: dict = {}
    out = _acao(db, ctx, jid, lambda j: res.update(reprocessar(db, j)), "reprocessado")
    return out | res


@router.post("/emissoes/{jid}/reenviar-mesma-dps")
def ac_reenviar(jid: uuid.UUID, ctx: Ctx = Depends(tenant_ctx("admin")), db: Session = Depends(get_db)):
    return _acao(db, ctx, jid, lambda j: reenviar_mesma_dps(db, j, ctx.role), "reenvio_manual")


@router.post("/emissoes/{jid}/reenviar-email")
def ac_email(jid: uuid.UUID, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    j = owned(db, EmissionJob, jid, ctx.tenant_id)
    doc = db.get(FiscalDocument, j.document_id) if j.document_id else None
    if not doc or doc.status != "autorizado":
        raise HTTPException(409, "E-mail só é enviado para documento autorizado")
    ej = db.scalar(select(EmailJob).where(EmailJob.document_id == doc.id))
    if ej and ej.status == "enviado":
        raise HTTPException(409, "E-mail já enviado — evitando duplicidade")
    if ej:
        ej.status, ej.next_attempt_at, ej.tentativas = "pendente", utcnow(), 0
    else:
        enfileirar_email(db, doc, j.snapshot["customer"])
    db.commit()
    return {"ok": True}


# ------------------------------------------------------------------ avulsa / lote / simulação
class AvulsaIn(BaseModel):
    issuer_id: uuid.UUID
    customer_id: uuid.UUID
    service_profile_id: uuid.UUID
    valor: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    competencia: dt.date
    descricao_complementar: str | None = Field(None, max_length=1000)


def _snapshot_avulsa(db: Session, ctx: Ctx, b: AvulsaIn):
    issuer = owned(db, Issuer, b.issuer_id, ctx.tenant_id)
    cust = owned(db, Customer, b.customer_id, ctx.tenant_id)
    serv = owned(db, ServiceProfile, b.service_profile_id, ctx.tenant_id)
    if cust.issuer_id != issuer.id or serv.issuer_id != issuer.id:
        raise HTTPException(422, "Tomador e serviço devem pertencer ao emissor")
    if not serv.ativo:
        raise HTTPException(422, "Serviço não está entre os serviços prestados por este emissor (inativo)")
    hoje = utcnow().astimezone(tz()).date()
    comp = b.competencia.replace(day=1)
    if comp > hoje.replace(day=1):
        raise HTTPException(422, "Competência futura não permitida")
    return issuer, cust, montar_snapshot(issuer, cust, serv, b.valor, comp, hoje, b.descricao_complementar)


@router.post("/emissoes/simular")
def simular(b: AvulsaIn, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    """Gera a DPS de PRÉ-VISUALIZAÇÃO (número 0, sem assinatura, sem gravar, sem transmitir)."""
    issuer, _, snap = _snapshot_avulsa(db, ctx, b)
    erros = validar_snapshot(snap, leiaute_dps=leiaute(issuer.ambiente))
    xml = None
    if not erros:
        try:
            el, _ = montar_dps(snap, ambiente=issuer.ambiente, serie=issuer.serie_dps, numero=0,
                               dh_emissao=utcnow().astimezone(tz()).replace(microsecond=0))
            xml = serializar(el).decode()
        except DpsInvalida as e:
            erros = e.erros
    return {"valido": not erros, "erros": erros, "xml_previa": xml, "ambiente": issuer.ambiente}


def _criar_avulsa(db: Session, ctx: Ctx, b: AvulsaIn, origem: str) -> EmissionJob:
    issuer, cust, snap = _snapshot_avulsa(db, ctx, b)
    erros = validar_snapshot(snap, leiaute_dps=leiaute(issuer.ambiente))
    j = EmissionJob(tenant_id=ctx.tenant_id, issuer_id=issuer.id, customer_id=cust.id, origem=origem,
                    competencia=b.competencia.replace(day=1), ambiente=issuer.ambiente,
                    status="bloqueado" if erros else "rascunho",
                    status_motivo=("Cadastro incompleto: " + "; ".join(erros)) if erros else None,
                    agendado_para=utcnow(), snapshot=snap, valor=b.valor, criado_por=ctx.user.id)
    db.add(j)
    db.flush()
    audit.registrar(db, f"job.{origem}", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="emission_job", entidade_id=j.id)
    return j


@router.post("/emissoes/avulsa")
def criar_avulsa(b: AvulsaIn, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    j = _criar_avulsa(db, ctx, b, "avulsa")
    db.commit()
    return _job_out(db, j)


class LoteIn(BaseModel):
    itens: list[AvulsaIn] = Field(min_length=1, max_length=500)


@router.post("/emissoes/lote")
def criar_lote(b: LoteIn, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    jobs = [_criar_avulsa(db, ctx, it, "lote") for it in b.itens]
    db.commit()
    return {"criados": len(jobs), "ids": [str(j.id) for j in jobs]}


@router.post("/emissoes/{jid}/enviar-para-aprovacao")
def enviar_aprovacao(jid: uuid.UUID, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    def fn(j):
        if j.status != "rascunho":
            raise AcaoInvalida("Somente rascunhos")
        j.status = "aguardando_aprovacao"
    return _acao(db, ctx, jid, fn, "revisao")


# ------------------------------------------------------------------ cancelamento (evento fiscal)
class CancelIn(BaseModel):
    codigo_motivo: str = Field(pattern=r"^\d{1,2}$")
    motivo: str = Field(min_length=15, max_length=255)


@router.post("/emissoes/{jid}/cancelar-nfse")
def cancelar_nfse(jid: uuid.UUID, body: CancelIn, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    """Registra PEDIDO de evento de cancelamento. O worker assina e transmite.
    Não confundir com descarte local (que não tem efeito fiscal)."""
    j = owned(db, EmissionJob, jid, ctx.tenant_id)
    doc = db.get(FiscalDocument, j.document_id) if j.document_id else None
    if not doc or doc.status != "autorizado":
        raise HTTPException(409, "Somente NFS-e autorizada pode ser cancelada por evento")
    if j.ambiente == "producao" and ctx.role != "admin":
        raise HTTPException(403, "Cancelamento em produção exige administrador")
    if db.scalar(select(FiscalEvent.id).where(FiscalEvent.document_id == doc.id, FiscalEvent.tipo == "cancelamento",
                                              FiscalEvent.status.in_(("pendente", "registrado", "resultado_incerto")))):
        raise HTTPException(409, "Já existe pedido de cancelamento para esta NFS-e")
    ev = FiscalEvent(tenant_id=ctx.tenant_id, document_id=doc.id, tipo="cancelamento", codigo_evento="101101",
                     codigo_motivo=body.codigo_motivo, motivo=body.motivo, created_by=ctx.user.id)
    db.add(ev)
    audit.registrar(db, "nfse.cancelamento_solicitado", tenant_id=ctx.tenant_id, user_id=ctx.user.id,
                    entidade="fiscal_document", entidade_id=doc.id)
    db.commit()
    return to_dict(ev)


# ------------------------------------------------------------------ downloads (com autorização)
def _obter_danfse(db: Session, doc: FiscalDocument) -> str:
    """Busca o DANFSe oficial no ADN sob demanda e guarda (nunca gera PDF próprio)."""
    from ..services.emission import CertificadoInvalido, cliente_padrao, material_certificado
    if doc.status != "autorizado" or not doc.chave_acesso:
        raise HTTPException(409, "DANFSe só existe para NFS-e autorizada")
    if doc.ambiente == "simulado":
        raise HTTPException(404, "Ambiente simulado não tem DANFSe oficial")
    issuer = db.get(Issuer, doc.issuer_id)
    try:
        pdf = cliente_padrao(db, doc.ambiente, material_certificado(db, issuer, doc.ambiente)).baixar_danfse(doc.chave_acesso)
    except CertificadoInvalido as e:
        raise HTTPException(409, f"Certificado do emissor: {e}") from None
    except Exception as e:
        raise HTTPException(502, f"O ADN não entregou o DANFSe agora ({str(e)[:200]}). Tente de novo em alguns "
                                 "minutos.") from None
    if not pdf:
        raise HTTPException(502, "O ADN não entregou o DANFSe agora. Tente de novo em alguns minutos.")
    base = doc.xml_dps_path.rsplit("/", 1)[0]
    doc.danfse_path = storage.write_new_version(f"{base}/{doc.chave_acesso}-danfse.pdf", pdf)
    audit.registrar(db, "documento.danfse_obtido", tenant_id=doc.tenant_id, entidade="fiscal_document", entidade_id=doc.id)
    db.commit()
    return doc.danfse_path



@router.get("/documentos/{did}/{tipo}")
def baixar(did: uuid.UUID, tipo: str, ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    doc = owned(db, FiscalDocument, did, ctx.tenant_id)
    caminho, mime, nome = {
        "dps": (doc.xml_dps_path, "application/xml", f"DPS-{doc.id_dps}.xml"),
        "nfse": (doc.xml_nfse_path, "application/xml", f"NFSe-{doc.chave_acesso}.xml"),
        "danfse": (doc.danfse_path, "application/pdf", f"DANFSe-{doc.chave_acesso}.pdf"),
    }.get(tipo, (None, None, None))
    if tipo == "danfse" and not (caminho and storage.exists(caminho)):
        caminho = _obter_danfse(db, doc)  # não veio na autorização: busca no ADN agora
    if not caminho or not storage.exists(caminho):
        raise HTTPException(404, "Arquivo indisponível")
    audit.registrar(db, "documento.download", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="fiscal_document",
                    entidade_id=doc.id, detalhes={"tipo": tipo}, ip=ctx.ip)
    db.commit()
    return Response(storage.read(caminho), media_type=mime,
                    headers={"Content-Disposition": f'attachment; filename="{nome}"', "Cache-Control": "no-store"})
