from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..deps import Ctx, tenant_ctx
from ..models import (
    Customer, EmissionJob, Issuer, RecurrenceAdjustment, RecurrenceOverride, RecurrenceRule, ServiceProfile, utcnow,
)
from ..services import audit
from ..services.emission import AcaoInvalida, gerar_competencia_manual, ocorrencias_regra
from .common import apply, owned, to_dict

router = APIRouter(prefix="/api/recorrencias", tags=["recorrencias"])


class RuleIn(BaseModel):
    issuer_id: uuid.UUID
    customer_id: uuid.UUID
    service_profile_id: uuid.UUID
    external_id: str = Field(min_length=1, max_length=60)
    descricao_complementar: str | None = Field(None, max_length=1000)
    valor: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    dia: int = Field(ge=1, le=31)
    hora: dt.time = dt.time(8, 0)
    competencia_ref: str = Field("atual", pattern="^(atual|anterior)$")
    data_inicio: dt.date
    data_fim: dt.date | None = None
    status: str = Field("ativa", pattern="^(ativa|pausada|encerrada)$")
    modo: str = Field("aprovacao", pattern="^(automatico|aprovacao)$")
    politica_dia_nao_util: str = Field("emitir", pattern="^(emitir|antecipar|postergar)$")
    politica_atraso: str = Field("aprovacao", pattern="^(aprovacao|bloquear)$")
    enviar_email: bool = True


CAMPOS = tuple(f for f in RuleIn.model_fields if f not in ("issuer_id",))


def _validar_refs(db: Session, ctx: Ctx, body: RuleIn):
    owned(db, Issuer, body.issuer_id, ctx.tenant_id)
    c = owned(db, Customer, body.customer_id, ctx.tenant_id)
    s = owned(db, ServiceProfile, body.service_profile_id, ctx.tenant_id)
    if c.issuer_id != body.issuer_id or s.issuer_id != body.issuer_id:
        raise HTTPException(422, "Tomador e serviço devem pertencer ao mesmo emissor")
    if not s.ativo:
        raise HTTPException(422, "Serviço não está entre os serviços prestados por este emissor (inativo)")
    if body.data_fim and body.data_fim < body.data_inicio:
        raise HTTPException(422, "Data fim anterior ao início")


def _regra(db: Session, rid: uuid.UUID, ctx: Ctx) -> RecurrenceRule:
    r = owned(db, RecurrenceRule, rid, ctx.tenant_id)
    if r.excluida_em:
        raise HTTPException(404, "Programação excluída")
    return r


def _out(db: Session, r: RecurrenceRule) -> dict:
    d = to_dict(r)
    d["tomador"] = r.customer.razao_social if r.customer else None
    d["tomador_documento"] = r.customer.documento if r.customer else None
    d["servico"] = r.service.nome if r.service else None
    d["reajustes"] = [to_dict(a) for a in db.scalars(select(RecurrenceAdjustment)
                                                     .where(RecurrenceAdjustment.rule_id == r.id)
                                                     .order_by(RecurrenceAdjustment.vigente_desde))]
    return d


@router.get("")
def listar(issuer_id: uuid.UUID | None = None, customer_id: uuid.UUID | None = None, status: str | None = None,
           ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    st = select(RecurrenceRule).where(RecurrenceRule.tenant_id == ctx.tenant_id, RecurrenceRule.excluida_em.is_(None))
    if issuer_id:
        st = st.where(RecurrenceRule.issuer_id == issuer_id)
    if customer_id:
        st = st.where(RecurrenceRule.customer_id == customer_id)
    if status:
        st = st.where(RecurrenceRule.status == status)
    return [_out(db, r) for r in db.scalars(st.order_by(RecurrenceRule.dia, RecurrenceRule.external_id)).unique()]


@router.post("")
def criar(body: RuleIn, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    _validar_refs(db, ctx, body)
    r = RecurrenceRule(tenant_id=ctx.tenant_id, **body.model_dump())
    db.add(r)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Já existe programação com este id externo no emissor") from None
    audit.registrar(db, "recorrencia.criada", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="rule", entidade_id=r.id)
    db.commit()
    db.refresh(r)
    return _out(db, r)


@router.put("/{rid}")
def editar(rid: uuid.UUID, body: RuleIn, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    r = _regra(db, rid, ctx)
    if body.issuer_id != r.issuer_id:
        raise HTTPException(400, "Não é possível trocar o emissor de uma programação")
    _validar_refs(db, ctx, body)
    if body.valor != r.valor:
        raise HTTPException(409, "Para alterar o valor use 'Reajuste' (versionado por competência)")
    apply(r, body.model_dump(), CAMPOS)
    audit.registrar(db, "recorrencia.alterada", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="rule",
                    entidade_id=r.id, detalhes={"status": r.status, "modo": r.modo})
    db.commit()
    return _out(db, r)


EM_ANDAMENTO = ("aguardando_aprovacao", "rascunho", "pendente", "transmitindo", "resultado_incerto", "bloqueado")


@router.delete("/{rid}")
def excluir(rid: uuid.UUID, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    """Exclui a programação. Sem nenhuma nota gerada, apaga de vez; com notas, encerra e esconde (histórico mantido)."""
    r = _regra(db, rid, ctx)
    jobs = db.scalars(select(EmissionJob).where(EmissionJob.tenant_id == ctx.tenant_id, EmissionJob.rule_id == r.id)).all()
    andamento = [j for j in jobs if j.status in EM_ANDAMENTO]
    if andamento:
        raise HTTPException(409, f"Há {len(andamento)} nota(s) desta programação em andamento (aprovação, fila ou com problema). "
                                 "Aprove, descarte ou resolva essas notas em Emissões e depois exclua.")
    detalhes = {"external_id": r.external_id, "tomador": r.customer.razao_social if r.customer else None,
                "notas": len(jobs)}
    if not jobs:
        db.delete(r)  # reajustes e exceções saem junto (ON DELETE CASCADE)
        modo = "apagada"
    else:
        r.status, r.excluida_em = "encerrada", utcnow()
        r.external_id = f"{r.external_id[:40]}~excluida-{str(r.id)[:8]}"  # libera o id externo para nova programação
        modo = "encerrada_oculta"
    audit.registrar(db, "recorrencia.excluida", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="rule",
                    entidade_id=rid, detalhes={**detalhes, "modo": modo})
    db.commit()
    return {"ok": True, "modo": modo}


class StatusIn(BaseModel):
    status: str = Field(pattern="^(ativa|pausada|encerrada)$")


@router.post("/{rid}/status")
def mudar_status(rid: uuid.UUID, body: StatusIn, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    r = _regra(db, rid, ctx)
    r.status = body.status
    audit.registrar(db, "recorrencia.status", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="rule",
                    entidade_id=r.id, detalhes={"status": body.status})
    db.commit()
    return _out(db, r)


class AjusteIn(BaseModel):
    vigente_desde: dt.date
    valor: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    motivo: str | None = None


@router.post("/{rid}/reajustes")
def reajustar(rid: uuid.UUID, body: AjusteIn, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    r = _regra(db, rid, ctx)
    a = RecurrenceAdjustment(tenant_id=ctx.tenant_id, rule_id=r.id, vigente_desde=body.vigente_desde.replace(day=1),
                             valor=body.valor, motivo=body.motivo, created_by=ctx.user.id)
    db.add(a)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Já existe reajuste para esta competência") from None
    audit.registrar(db, "recorrencia.reajuste", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="rule",
                    entidade_id=r.id, detalhes={"desde": a.vigente_desde.isoformat(), "valor": str(a.valor)})
    db.commit()
    return _out(db, r)


class OverrideIn(BaseModel):
    competencia: dt.date
    pular: bool = False
    valor: Decimal | None = Field(None, gt=0, max_digits=15, decimal_places=2)
    descricao: str | None = Field(None, max_length=1000)
    dia: int | None = Field(None, ge=1, le=31)
    motivo: str | None = None


@router.get("/{rid}/excecoes")
def listar_excecoes(rid: uuid.UUID, ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    r = _regra(db, rid, ctx)
    return [to_dict(o) for o in db.scalars(select(RecurrenceOverride).where(RecurrenceOverride.rule_id == r.id)
                                           .order_by(RecurrenceOverride.competencia))]


@router.put("/{rid}/excecoes")
def salvar_excecao(rid: uuid.UUID, body: OverrideIn, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    """Edição de UMA competência sem alterar o contrato."""
    r = _regra(db, rid, ctx)
    comp = body.competencia.replace(day=1)
    if db.scalar(select(EmissionJob.id).where(EmissionJob.rule_id == r.id, EmissionJob.competencia == comp,
                                              EmissionJob.status.notin_(("cancelado",)))):
        raise HTTPException(409, "Já existe emissão gerada para esta competência — ajuste o job na fila")
    o = db.scalar(select(RecurrenceOverride).where(RecurrenceOverride.rule_id == r.id, RecurrenceOverride.competencia == comp))
    if o is None:
        o = RecurrenceOverride(tenant_id=ctx.tenant_id, rule_id=r.id, competencia=comp, created_by=ctx.user.id)
        db.add(o)
    o.pular, o.valor, o.descricao, o.dia, o.motivo = body.pular, body.valor, body.descricao, body.dia, body.motivo
    audit.registrar(db, "recorrencia.excecao", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="rule",
                    entidade_id=r.id, detalhes={"competencia": comp.isoformat(), "pular": body.pular})
    db.commit()
    return to_dict(o)


@router.delete("/{rid}/excecoes/{oid}")
def remover_excecao(rid: uuid.UUID, oid: uuid.UUID, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    o = owned(db, RecurrenceOverride, oid, ctx.tenant_id)
    if o.rule_id != rid:
        raise HTTPException(404, "Não encontrado")
    db.delete(o)
    db.commit()
    return {"ok": True}


class ProdIn(BaseModel):
    autorizar: bool


@router.post("/{rid}/producao")
def autorizar_producao(rid: uuid.UUID, body: ProdIn, ctx: Ctx = Depends(tenant_ctx("admin")), db: Session = Depends(get_db)):
    r = _regra(db, rid, ctx)
    r.producao_autorizada = body.autorizar
    r.producao_autorizada_por = ctx.user.id if body.autorizar else None
    r.producao_autorizada_em = utcnow() if body.autorizar else None
    audit.registrar(db, "recorrencia.producao", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="rule",
                    entidade_id=r.id, detalhes={"autorizada": body.autorizar})
    db.commit()
    return _out(db, r)


class ManualIn(BaseModel):
    ano: int = Field(ge=2020, le=2100)
    mes: int = Field(ge=1, le=12)


@router.post("/{rid}/gerar")
def gerar_manual(rid: uuid.UUID, body: ManualIn, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    """Gera job de um mês específico (ex.: competência passada). Sempre aguarda aprovação."""
    r = _regra(db, rid, ctx)
    try:
        job = gerar_competencia_manual(db, r, body.ano, body.mes, ctx.user.id)
    except AcaoInvalida as e:
        db.rollback()
        raise HTTPException(409, str(e)) from None
    audit.registrar(db, "job.gerado_manual", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="emission_job",
                    entidade_id=job.id, detalhes={"ano": body.ano, "mes": body.mes})
    db.commit()
    return to_dict(job)


@router.get("/previa/mensal")
def previa(ano: int = Query(ge=2020, le=2100), mes: int = Query(ge=1, le=12), issuer_id: uuid.UUID | None = None,
           ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    """Prévia das emissões programadas do mês (não cria nada)."""
    st = select(RecurrenceRule).where(RecurrenceRule.tenant_id == ctx.tenant_id, RecurrenceRule.status == "ativa")
    if issuer_id:
        st = st.where(RecurrenceRule.issuer_id == issuer_id)
    itens, total = [], Decimal("0")
    for r in db.scalars(st).unique():
        issuer = db.get(Issuer, r.issuer_id)
        oc = ocorrencias_regra(db, r, issuer, ano, mes)
        if oc is None:
            continue
        job = db.scalar(select(EmissionJob).where(EmissionJob.rule_id == r.id, EmissionJob.competencia == oc.competencia,
                                                  EmissionJob.ambiente == issuer.ambiente)
                        .order_by(EmissionJob.liberado, EmissionJob.created_at.desc()).limit(1))
        itens.append({
            "rule_id": str(r.id), "external_id": r.external_id, "emissor": issuer.razao_social,
            "ambiente": issuer.ambiente, "tomador": r.customer.razao_social, "servico": r.service.nome,
            "data": oc.data.isoformat(), "hora": oc.quando_local.strftime("%H:%M"),
            "competencia": oc.competencia.isoformat(), "valor": str(oc.valor), "pulada": oc.pulada,
            "modo": r.modo, "excecao": bool(oc.descricao_extra) or oc.pulada,
            "job_status": (None if job and job.liberado else job.status) if job else None,
            "job_id": str(job.id) if job and not job.liberado else None,
            "descartada": bool(job and not job.liberado and job.status == "cancelado"
                               and (job.status_motivo or "").startswith("Descartado")),
        })
        if not oc.pulada:
            total += oc.valor
    itens.sort(key=lambda x: (x["data"], x["hora"], x["tomador"]))
    return {"ano": ano, "mes": mes, "fuso": get_settings().timezone, "total": str(total), "itens": itens}
