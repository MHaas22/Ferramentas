"""Fila de emissão, emissão avulsa/lote, simulação, aprovação, eventos e downloads."""
from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import Ctx, tenant_ctx
from ..models import Customer, EmailJob, EmissionJob, FiscalDocument, FiscalEvent, Issuer, PedidoNota, ServiceProfile, Tenant, utcnow
from ..services import audit, fila_emissao_pdf, programacao_dfe, storage, venda_painel
from ..services.dps import DpsInvalida, montar_dps, serializar, validar_para
from ..services.emission import (
    AcaoInvalida, aprovar, conferir, descartar, enfileirar_email, montar_snapshot, reenviar_mesma_dps, reprocessar, reprogramar, tz,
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
    d["modelo_nome"] = programacao_dfe.nome(j.modelo)
    if j.document_id and j.modelo != "NFSE":
        from ..models_fiscal import DfeDocument
        dd = db.get(DfeDocument, j.document_id)
        d["dfe"] = {"id": str(dd.id), "status": dd.status, "chave": dd.chave, "numero": dd.numero,
                    "modelo": dd.modelo, "status_motivo": dd.status_motivo} if dd else None
    elif j.document_id:
        doc = db.get(FiscalDocument, j.document_id)
        d["documento"] = to_dict(doc, exclude=("xml_dps_path", "xml_nfse_path", "danfse_path")) | {
            "tem_xml_nfse": bool(doc.xml_nfse_path), "tem_danfse": bool(doc.danfse_path)}
        if completo:
            d["eventos"] = [to_dict(e, exclude=("xml_pedido_path", "xml_evento_path"))
                            for e in db.scalars(select(FiscalEvent).where(FiscalEvent.document_id == doc.id))]
            d["emails"] = [to_dict(e) for e in db.scalars(select(EmailJob).where(EmailJob.document_id == doc.id))]
    return d


PDF_MAX = 2000  # notas num relatório: acima disso, pede um filtro em vez de cortar a lista calado


def _filtrar(ctx: Ctx, status, issuer_id, competencia, q, email):
    """Os filtros da tela Fila de emissão, os mesmos na lista e no PDF."""
    st = select(EmissionJob).where(EmissionJob.tenant_id == ctx.tenant_id)
    if status:
        st = st.where(EmissionJob.status.in_(status.split(",")))
    if email == "falhou":  # alerta "e-mail(s) com falha de envio" do Painel
        st = st.where(EmissionJob.modelo == "NFSE", EmissionJob.document_id.in_(
            select(EmailJob.document_id).where(EmailJob.tenant_id == ctx.tenant_id, EmailJob.status == "falhou")))
    if issuer_id:
        st = st.where(EmissionJob.issuer_id == issuer_id)
    if competencia:
        st = st.where(EmissionJob.competencia == competencia.replace(day=1))
    if q:
        st = st.where(EmissionJob.snapshot["customer"]["razao_social"].as_string().ilike(f"%{q}%"))
    return st


@router.get("/emissoes")
def listar(status: str | None = None, issuer_id: uuid.UUID | None = None, competencia: dt.date | None = None,
           q: str | None = None, email: str | None = None, limit: int = Query(200, le=1000), offset: int = 0,
           ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    st = _filtrar(ctx, status, issuer_id, competencia, q, email)
    total = db.scalar(select(func.count()).select_from(st.subquery()))
    return {"total": total, "itens": [_job_out(db, j) for j in
                                      db.scalars(st.order_by(EmissionJob.agendado_para.desc()).limit(limit).offset(offset))]}


@router.get("/emissoes/relatorio.pdf")
def relatorio_pdf(status: str | None = None, issuer_id: uuid.UUID | None = None, competencia: dt.date | None = None,
                  q: str | None = None, email: str | None = None,
                  ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    """As notas dos filtros marcados na tela, em PDF."""
    from ..models_fiscal import DfeDocument
    emissor = owned(db, Issuer, issuer_id, ctx.tenant_id) if issuer_id else None
    jobs = list(db.scalars(_filtrar(ctx, status, issuer_id, competencia, q, email).limit(PDF_MAX + 1)))
    if len(jobs) > PDF_MAX:
        raise HTTPException(422, f"São mais de {PDF_MAX} notas neste filtro: escolha uma competência ou um emissor")
    ids = [j.document_id for j in jobs if j.document_id]
    numeros = dict(db.execute(select(FiscalDocument.id, FiscalDocument.numero_nfse).where(FiscalDocument.id.in_(ids))).all())
    numeros |= dict(db.execute(select(DfeDocument.id, DfeDocument.numero).where(DfeDocument.id.in_(ids))).all())
    filtros = [fila_emissao_pdf.nome_do_filtro(status)]
    if emissor:
        filtros.append(f"Emissor: {emissor.razao_social}")
    if competencia:
        filtros.append(f"Competência: {competencia:%m/%Y}")
    if q:
        filtros.append(f"Tomador: {q[:60]}")
    if email == "falhou":
        filtros.append("E-mail que falhou no envio")
    pdf = fila_emissao_pdf.gerar(jobs, numeros, filtros=filtros, empresa=db.get(Tenant, ctx.tenant_id).nome)
    audit.registrar(db, "emissoes.relatorio_pdf", tenant_id=ctx.tenant_id, user_id=ctx.user.id,
                    detalhes={"filtros": filtros, "notas": len(jobs)}, ip=ctx.ip)
    db.commit()
    return Response(pdf, media_type="application/pdf", headers={
        "Content-Disposition": 'attachment; filename="fila-de-emissao.pdf"', "Cache-Control": "no-store"})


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


@router.post("/emissoes/{jid}/reprogramar")
def ac_reprogramar(jid: uuid.UUID, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    """Emissão de programação descartada: libera a competência para o agendador gerar a nota de novo."""
    return _acao(db, ctx, jid, lambda j: reprogramar(db, j), "reprogramado")


@router.post("/emissoes/{jid}/reprocessar")
def ac_reprocessar(jid: uuid.UUID, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    res: dict = {}
    out = _acao(db, ctx, jid, lambda j: res.update(reprocessar(db, j)), "reprocessado")
    return out | res


class TrocarServicoIn(BaseModel):
    service_profile_id: uuid.UUID


@router.post("/emissoes/{jid}/trocar-servico")
def ac_trocar_servico(jid: uuid.UUID, body: TrocarServicoIn, ctx: Ctx = Depends(tenant_ctx("fiscal")),
                      db: Session = Depends(get_db)):
    from ..services.emission import trocar_servico
    return _acao(db, ctx, jid, lambda j: trocar_servico(db, j, body.service_profile_id), "servico_trocado")


class AjustarVendaIn(BaseModel):
    product_id: uuid.UUID
    meio: str = Field(pattern=r"^\d{2}$")


@router.post("/emissoes/{jid}/ajustar-venda")
def ac_ajustar_venda(jid: uuid.UUID, body: AjustarVendaIn, ctx: Ctx = Depends(tenant_ctx("fiscal")),
                     db: Session = Depends(get_db)):
    """Venda do painel: escolhe o produto e a forma de pagamento; a NF-e é refeita e volta para aprovação."""
    return _acao(db, ctx, jid, lambda j: venda_painel.ajustar(db, j, body.product_id, body.meio), "venda_ajustada")


@router.post("/emissoes/{jid}/reenviar-mesma-dps")
def ac_reenviar(jid: uuid.UUID, ctx: Ctx = Depends(tenant_ctx("admin")), db: Session = Depends(get_db)):
    return _acao(db, ctx, jid, lambda j: reenviar_mesma_dps(db, j, ctx.role), "reenvio_manual")


@router.post("/emissoes/{jid}/enviar-email")
@router.post("/emissoes/{jid}/reenviar-email")  # nome antigo, mantido para telas abertas
def ac_email(jid: uuid.UUID, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    """Envia a NFS-e autorizada por e-mail ao tomador (XML + DANFSe oficial). Só sai quando o usuário clica."""
    j = owned(db, EmissionJob, jid, ctx.tenant_id)
    doc = db.get(FiscalDocument, j.document_id) if j.document_id else None
    if not doc or doc.status != "autorizado":
        raise HTTPException(409, "E-mail só é enviado para documento autorizado")
    envios = list(db.scalars(select(EmailJob).where(EmailJob.document_id == doc.id)))
    if any(e.status in ("pendente", "enviando") for e in envios):
        raise HTTPException(409, "Já há um envio deste e-mail na fila")
    if not enfileirar_email(db, doc, j.snapshot["customer"], envio=str(len(envios) + 1)):
        raise HTTPException(422, "Tomador sem e-mail cadastrado: informe o e-mail no cadastro do tomador")
    audit.registrar(db, "documento.email_solicitado", tenant_id=ctx.tenant_id, user_id=ctx.user.id,
                    entidade="fiscal_document", entidade_id=doc.id, detalhes={"envio": len(envios) + 1})
    db.commit()
    return {"ok": True, "envio": len(envios) + 1}


# ------------------------------------------------------------------ avulsa / lote / simulação
class AvulsaIn(BaseModel):
    issuer_id: uuid.UUID
    customer_id: uuid.UUID | None = None
    sem_tomador: bool = False  # nota sem tomador informado: precisa ser pedida, não basta esquecer o tomador
    service_profile_id: uuid.UUID
    valor: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    competencia: dt.date
    descricao_complementar: str | None = Field(None, max_length=1000)

    @model_validator(mode="after")
    def _tomador_ou_sem(self):
        if self.sem_tomador == (self.customer_id is not None):
            raise ValueError("Escolha o tomador ou marque a nota como sem tomador informado")
        return self


def _snapshot_avulsa(db: Session, ctx: Ctx, b: AvulsaIn):
    issuer = owned(db, Issuer, b.issuer_id, ctx.tenant_id)
    cust = owned(db, Customer, b.customer_id, ctx.tenant_id) if b.customer_id else None
    serv = owned(db, ServiceProfile, b.service_profile_id, ctx.tenant_id)
    if (cust is not None and cust.issuer_id != issuer.id) or serv.issuer_id != issuer.id:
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
    erros = validar_para(snap, issuer.ambiente)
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
    erros = validar_para(snap, issuer.ambiente)
    j = EmissionJob(tenant_id=ctx.tenant_id, issuer_id=issuer.id, customer_id=cust.id if cust else None, origem=origem,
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
    codigo_motivo: str = Field(pattern=r"^[129]$")  # TSCodJustCanc: 1 erro na emissão, 2 serviço não prestado, 9 outros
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
    aberto = db.scalar(select(FiscalEvent).where(
        FiscalEvent.document_id == doc.id, FiscalEvent.tipo == "cancelamento",
        FiscalEvent.status.in_(("pendente", "registrado", "resultado_incerto"))).with_for_update())
    if aberto is not None:
        from ..services.emission import evento_esgotado
        if not evento_esgotado(aberto):
            raise HTTPException(409, "Já existe pedido de cancelamento para esta NFS-e")
        # ficou sem resposta: reenvia o MESMO pedido assinado (nunca um segundo pedido para a mesma nota)
        aberto.status, aberto.resposta = "pendente", {"reaberto": True}
        audit.registrar(db, "nfse.cancelamento_reenviado", tenant_id=ctx.tenant_id, user_id=ctx.user.id,
                        entidade="fiscal_document", entidade_id=doc.id)
        db.commit()
        return to_dict(aberto)
    ev = FiscalEvent(tenant_id=ctx.tenant_id, document_id=doc.id, tipo="cancelamento", codigo_evento="101101",
                     codigo_motivo=body.codigo_motivo, motivo=body.motivo, created_by=ctx.user.id)
    db.add(ev)
    audit.registrar(db, "nfse.cancelamento_solicitado", tenant_id=ctx.tenant_id, user_id=ctx.user.id,
                    entidade="fiscal_document", entidade_id=doc.id)
    db.commit()
    return to_dict(ev)


# ------------------------------------------------------------------ downloads (com autorização)
def _obter_danfse(db: Session, doc: FiscalDocument) -> str:
    """DANFSe gerado pela Central a partir do XML da NFS-e (NT 008/2026) e guardado."""
    from ..services import emission
    if doc.status not in ("autorizado", "cancelado") or not doc.chave_acesso:
        raise HTTPException(409, "DANFSe só existe para NFS-e autorizada")
    try:
        caminho = emission.obter_danfse(db, doc)
    except emission.DanfseIndisponivel as e:
        raise HTTPException(409, f"Não foi possível gerar o DANFSe: {e}. Use a Consulta Pública com a chave.") from None
    db.commit()
    return caminho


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


# ------------------------------------------------------------------ avisos na tela
@router.get("/notificacoes")
def notificacoes(desde: dt.datetime, ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    """O que aconteceu com as notas desde `desde` (autorizada, rejeitada, cancelamento homologado ou recusado),
    para a tela avisar em qualquer página. Mais antigo primeiro, até 30 itens."""
    if desde.tzinfo is None:
        desde = desde.replace(tzinfo=dt.timezone.utc)
    desde = max(desde, utcnow() - dt.timedelta(days=1))  # nunca despeja o histórico inteiro
    itens = []
    for d in db.scalars(select(FiscalDocument).where(FiscalDocument.tenant_id == ctx.tenant_id,
                                                     FiscalDocument.autorizado_em > desde).limit(30)):
        itens.append({"tipo": "autorizada", "quando": d.autorizado_em, "job_id": d.job_id, "numero": d.numero_nfse,
                      "tomador": d.tomador_nome, "valor": d.valor_servico, "ambiente": d.ambiente})
    for j in db.scalars(select(EmissionJob).where(EmissionJob.tenant_id == ctx.tenant_id, EmissionJob.status == "rejeitado",
                                                  EmissionJob.updated_at > desde).limit(30)):
        itens.append({"tipo": "rejeitada", "quando": j.updated_at, "job_id": j.id, "numero": None,
                      "tomador": (j.snapshot.get("customer") or {}).get("razao_social"),
                      "valor": j.snapshot.get("valor"), "ambiente": j.ambiente, "mensagem": j.status_motivo})
    for ev, d in db.execute(select(FiscalEvent, FiscalDocument).join(FiscalDocument, FiscalDocument.id == FiscalEvent.document_id)
                            .where(FiscalEvent.tenant_id == ctx.tenant_id, FiscalEvent.tipo == "cancelamento",
                                   FiscalEvent.status.in_(("registrado", "rejeitado")), FiscalEvent.updated_at > desde)
                            .limit(30)):
        msgs = (ev.resposta or {}).get("mensagens") or []
        texto = "; ".join(f"{m.get('Codigo') or m.get('codigo') or ''} {m.get('Descricao') or m.get('descricao') or ''}".strip()
                          for m in msgs if isinstance(m, dict)) or (ev.resposta or {}).get("erro")
        itens.append({"tipo": "cancelada" if ev.status == "registrado" else "cancelamento_recusado", "quando": ev.updated_at,
                      "job_id": d.job_id, "numero": d.numero_nfse, "tomador": d.tomador_nome, "valor": d.valor_servico,
                      "ambiente": d.ambiente, "mensagem": None if ev.status == "registrado" else (texto or "")[:300]})
    for p in db.scalars(select(PedidoNota).where(PedidoNota.tenant_id == ctx.tenant_id, PedidoNota.status.in_(("credenciar", "recebido")),
                                                 PedidoNota.created_at > desde).limit(30)):
        itens.append({"tipo": "pedido", "quando": p.created_at, "job_id": str(p.id), "numero": str(p.protocolo),
                      "tomador": p.emissor_nome, "valor": p.valor, "ambiente": "producao",
                      "mensagem": "Empresa aguardando liberação" if p.status == "credenciar" else None})
    itens.sort(key=lambda i: i["quando"])
    return {"agora": utcnow(), "itens": itens[-30:]}
