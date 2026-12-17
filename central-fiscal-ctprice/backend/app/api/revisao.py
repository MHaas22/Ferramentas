"""Administração › Revisão de produção: confere cada empresa e a habilita em produção com um clique.

A revisão olha o que a SEFIN/SEFAZ recusaria: certificado, confirmação de emissão via API, regime do Simples,
IE e credenciamento (DF-e), e monta uma NFS-e de teste por serviço para achar pendências de cadastro.
Habilitar faz, em nome do administrador que clicou (auditado): emissor em produção, modelos DF-e já habilitados
autorizados em produção (se a matriz e o servidor permitirem), credenciamento e IE conferidos na SEFAZ com o
certificado da empresa, e programações ativas autorizadas.
"""
from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..deps import Ctx, tenant_ctx
from ..fiscal import catalogo
from ..models import Certificate, Customer, Issuer, RecurrenceRule, ServiceProfile, utcnow
from ..models_fiscal import IssuerEnablement
from ..services import audit
from .cadastros import _buscar_ie, producao_liberada_no_servidor
from .common import owned

router = APIRouter(prefix="/api/revisao-producao", tags=["administracao"])

ONDE_EMISSOR, ONDE_SERVICOS = "Cadastros › Emissores", "Cadastros › Serviços"


def _pend(msg: str, onde: str, bloqueia: bool = True) -> dict:
    return {"mensagem": msg, "onde": onde, "bloqueia": bloqueia}


def _servicos(db: Session, i: Issuer) -> tuple[list[dict], int]:
    """NFS-e de teste (tomador fictício, sem gravar) por serviço ativo."""
    from ..services.dps import leiaute, validar_snapshot
    from ..services.emission import montar_snapshot
    tomador = Customer(tipo_documento="CPF", documento="01234567890", razao_social="CONFERENCIA",
                       municipio_ibge=i.municipio_ibge, uf=i.uf, cep="79002000", logradouro="RUA", numero="1", bairro="CENTRO")
    out, ok = [], 0
    hoje = utcnow().date()
    for s in db.scalars(select(ServiceProfile).where(ServiceProfile.issuer_id == i.id, ServiceProfile.ativo.is_(True))):
        sn = montar_snapshot(i, tomador, s, Decimal("100.00"), hoje.replace(day=1), hoje, None)
        erros = [e for e in validar_snapshot(sn, leiaute_dps=leiaute("producao")) if "regApTribSN" not in e]
        if erros:
            rot = f"{s.codigo_trib_nacional[:2]}.{s.codigo_trib_nacional[2:4]}" if s.codigo_trib_nacional else s.nome
            out += [_pend(f"Serviço {rot}: {e}", ONDE_SERVICOS, bloqueia=False) for e in erros]
        else:
            ok += 1
    return out, ok


def revisar(db: Session, i: Issuer) -> dict:
    s = get_settings()
    p: list[dict] = []
    if not producao_liberada_no_servidor():
        p.append(_pend("Produção bloqueada no servidor (APP_ENV/NFSE_PRODUCAO_HABILITADA)", "servidor"))
    cert = db.scalar(select(Certificate).where(Certificate.issuer_id == i.id, Certificate.ativo.is_(True))
                     .order_by(Certificate.not_after.desc()))
    if not cert:
        p.append(_pend("Sem certificado A1", ONDE_EMISSOR))
    elif cert.not_after < utcnow():
        p.append(_pend(f"Certificado vencido em {cert.not_after:%d/%m/%Y}", ONDE_EMISSOR))
    elif cert.not_after < utcnow() + dt.timedelta(days=30):
        p.append(_pend(f"Certificado vence em {cert.not_after:%d/%m/%Y}", ONDE_EMISSOR, bloqueia=False))
    if not i.emissao_api_confirmada:
        p.append(_pend("Falta confirmar a emissão via API do Emissor Nacional no município (pode confirmar ao habilitar)",
                       ONDE_EMISSOR, bloqueia=False))
    if i.op_simples_nacional == "3":
        if not i.reg_ap_trib_sn:
            p.append(_pend("ME/EPP do Simples: falta o regime de apuração (regApTribSN)", ONDE_EMISSOR))
        if i.p_tot_trib_sn is None:
            p.append(_pend("ME/EPP do Simples: falta o % aproximado dos tributos (pTotTribSN)", ONDE_EMISSOR))
    if i.op_simples_nacional == "1" and None in (i.p_tot_trib_fed, i.p_tot_trib_est, i.p_tot_trib_mun):
        p.append(_pend("Não optante do Simples: falta o % aproximado dos tributos por esfera (federal, estadual e "
                       "municipal)", ONDE_EMISSOR))
    habs = list(db.scalars(select(IssuerEnablement).where(IssuerEnablement.issuer_id == i.id)))
    modelos_dfe = sorted({h.modelo for h in habs})
    if modelos_dfe and not i.inscricao_estadual:
        p.append(_pend("Emite NF-e/CT-e mas está sem inscrição estadual (é buscada na SEFAZ ao habilitar)", ONDE_EMISSOR,
                       bloqueia=False))
    serv_p, serv_ok = _servicos(db, i)
    if not serv_ok and not modelos_dfe:
        p.append(_pend("Nenhum serviço pronto para emitir NFS-e", ONDE_SERVICOS))
    p += serv_p
    prod_dfe = {h.modelo: h for h in habs if h.ambiente == "producao"}
    regras = list(db.scalars(select(RecurrenceRule).where(RecurrenceRule.issuer_id == i.id, RecurrenceRule.status == "ativa",
                                                          RecurrenceRule.excluida_em.is_(None))))
    em_producao = i.ambiente == "producao" and i.producao_autorizada
    dfe = []
    for m in modelos_dfe:
        h = prod_dfe.get(m)
        cap = catalogo.capacidade(db, m, i.uf)
        dfe.append({"modelo": m, "autorizado": bool(h and h.autorizado), "credenciado": bool(h and h.credenciamento_confirmado),
                    "liberado_matriz": bool(cap and cap.producao_habilitada and s.dfe_producao_habilitada)})
    return {
        "id": str(i.id), "razao_social": i.razao_social, "cnpj": i.cnpj, "ambiente": i.ambiente,
        "em_producao": em_producao, "emissao_api_confirmada": i.emissao_api_confirmada,
        "certificado_validade": cert.not_after.isoformat() if cert else None,
        "servicos_prontos": serv_ok, "dfe": dfe,
        "programacoes_sem_autorizacao": sum(1 for r in regras if not r.producao_autorizada),
        "pendencias": p, "pode_habilitar": not any(x["bloqueia"] for x in p),
        "situacao": ("producao" if em_producao and not any(x["bloqueia"] for x in p)
                     and all(d["autorizado"] and d["credenciado"] for d in dfe if d["liberado_matriz"])
                     and not any(not r.producao_autorizada for r in regras)
                     else "pronta" if not any(x["bloqueia"] for x in p) else "pendente"),
    }


@router.get("")
def listar(ctx: Ctx = Depends(tenant_ctx("admin")), db: Session = Depends(get_db)):
    emissores = db.scalars(select(Issuer).where(Issuer.tenant_id == ctx.tenant_id, Issuer.ativo.is_(True))
                           .order_by(Issuer.razao_social)).all()
    out = [revisar(db, i) for i in emissores]
    db.rollback()  # a revisão monta notas de teste sem gravar nada
    return out


class HabilitarIn(BaseModel):
    confirmar_emissao_api: bool = False


@router.post("/{iid}/habilitar")
def habilitar(iid: uuid.UUID, body: HabilitarIn, ctx: Ctx = Depends(tenant_ctx("admin")), db: Session = Depends(get_db)):
    i = owned(db, Issuer, iid, ctx.tenant_id)
    if body.confirmar_emissao_api and not i.emissao_api_confirmada:
        i.emissao_api_confirmada = True
    r = revisar(db, i)
    db.rollback()
    i = owned(db, Issuer, iid, ctx.tenant_id)
    if body.confirmar_emissao_api:
        i.emissao_api_confirmada = True
    bloqueios = [x["mensagem"] for x in r["pendencias"] if x["bloqueia"]]
    if bloqueios:
        raise HTTPException(409, "Corrija antes: " + "; ".join(bloqueios))
    if not i.emissao_api_confirmada:
        raise HTTPException(409, "Confirme a emissão via API do Emissor Nacional no município")
    feito: list[str] = []
    if not (i.ambiente == "producao" and i.producao_autorizada):
        i.producao_autorizada, i.producao_autorizada_por, i.producao_autorizada_em = True, ctx.user.id, utcnow()
        i.ambiente = "producao"
        feito.append("NFS-e em produção")
    s = get_settings()
    for m in sorted({h.modelo for h in db.scalars(select(IssuerEnablement).where(IssuerEnablement.issuer_id == i.id))}):
        cap = catalogo.capacidade(db, m, i.uf)
        if not (cap and cap.producao_habilitada and s.dfe_producao_habilitada and s.app_env == "producao"):
            continue
        h = db.scalar(select(IssuerEnablement).where(IssuerEnablement.issuer_id == i.id, IssuerEnablement.modelo == m,
                                                     IssuerEnablement.ambiente == "producao"))
        if h is None:
            h = IssuerEnablement(tenant_id=ctx.tenant_id, issuer_id=i.id, modelo=m, ambiente="producao", serie="1")
            db.add(h)
        if not h.autorizado:
            h.autorizado, h.autorizado_por, h.autorizado_em = True, ctx.user.id, utcnow()
            feito.append(f"modelo {m} em produção")
    n = 0
    for rg in db.scalars(select(RecurrenceRule).where(RecurrenceRule.issuer_id == i.id, RecurrenceRule.status == "ativa",
                                                      RecurrenceRule.excluida_em.is_(None),
                                                      RecurrenceRule.producao_autorizada.is_(False))):
        rg.producao_autorizada, rg.producao_autorizada_por, rg.producao_autorizada_em = True, ctx.user.id, utcnow()
        n += 1
    if n:
        feito.append(f"{n} programação(ões) autorizada(s)")
    audit.registrar(db, "revisao.producao_habilitada", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="issuer",
                    entidade_id=i.id, detalhes={"feito": feito})
    db.commit()
    sefaz = _buscar_ie(db, ctx, i) if i.uf in catalogo.NFE_UFS and r["dfe"] else {}
    if sefaz.get("credenciamento_confirmado"):
        feito.append("credenciamento SEFAZ confirmado: " + ", ".join(sefaz["credenciamento_confirmado"]))
    db.refresh(i)
    out = revisar(db, i)
    db.rollback()
    return {"feito": feito, "sefaz_erro": sefaz.get("ie_erro"), "revisao": out}
