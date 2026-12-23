"""Dashboard, relatórios, exportações, auditoria e status do sistema."""
from __future__ import annotations

import csv
import datetime as dt
import io
import uuid
import zipfile
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..deps import Ctx, tenant_ctx
from ..models import (
    AuditLog, Certificate, EmailJob, EmissionJob, FiscalDocument, Issuer, RecurrenceRule, User, WorkerHeartbeat, utcnow,
)
from ..services import audit, storage
from ..services.dps import xsd_disponivel
from ..services.emission import ocorrencias_regra, tz
from .common import to_dict

router = APIRouter(prefix="/api", tags=["relatorios"])


@router.get("/dashboard")
def dashboard(ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    s = get_settings()
    agora = utcnow()
    local = agora.astimezone(tz())
    comp = local.date().replace(day=1)
    t = ctx.tenant_id
    por_status = dict(db.execute(select(EmissionJob.status, func.count()).where(EmissionJob.tenant_id == t)
                                 .group_by(EmissionJob.status)).all())
    mes = dict(db.execute(select(FiscalDocument.status, func.coalesce(func.sum(FiscalDocument.valor_servico), 0))
                          .where(FiscalDocument.tenant_id == t, FiscalDocument.competencia == comp)
                          .group_by(FiscalDocument.status)).all())
    # Mês anterior (comparação no bloco de faturamento) e notas autorizadas por dia no mês (gráfico do Painel)
    comp_ant = (comp - dt.timedelta(days=1)).replace(day=1)
    fat_ant = db.scalar(select(func.coalesce(func.sum(FiscalDocument.valor_servico), 0)).where(
        FiscalDocument.tenant_id == t, FiscalDocument.competencia == comp_ant, FiscalDocument.status == "autorizado")) or 0
    inicio_mes = dt.datetime.combine(comp, dt.time.min, tzinfo=tz())
    # Vendas em NF-e e NFC-e entram na mesma conta das NFS-e (devolução, remessa e homologação não são faturamento)
    from ..models_fiscal import DfeDocument as _D
    vendas = (_D.tenant_id == t, _D.modelo.in_(("55", "65")), _D.ambiente != "homologacao", _D.tipo_nf == "1",
              _D.finalidade == "1", _D.operacao == "venda")
    vendas_mes = dict(db.execute(select(_D.status, func.coalesce(func.sum(_D.valor_total), 0)).where(
        *vendas, _D.dh_emi >= inicio_mes).group_by(_D.status)).all())
    vendas_ant = db.scalar(select(func.coalesce(func.sum(_D.valor_total), 0)).where(
        *vendas, _D.status == "autorizado", _D.dh_emi < inicio_mes,
        _D.dh_emi >= dt.datetime.combine(comp_ant, dt.time.min, tzinfo=tz()))) or 0
    por_dia: dict[int, list] = {}
    nfse_dia = db.execute(select(FiscalDocument.autorizado_em, FiscalDocument.valor_servico).where(
        FiscalDocument.tenant_id == t, FiscalDocument.status == "autorizado", FiscalDocument.autorizado_em >= inicio_mes)).all()
    vendas_dia = db.execute(select(_D.autorizado_em, _D.valor_total).where(
        *vendas, _D.status == "autorizado", _D.autorizado_em >= inicio_mes)).all()
    # por dia: [quantidade, valor] de cada tipo — NFS-e (serviços) e NF-e/NFC-e (vendas) aparecem separadas no Painel
    for tipo, linhas in (("nfse", nfse_dia), ("vendas", vendas_dia)):
        for quando, valor in linhas:
            x = por_dia.setdefault(quando.astimezone(tz()).day, {"nfse": [0, Decimal(0)], "vendas": [0, Decimal(0)]})[tipo]
            x[0] += 1
            x[1] += Decimal(valor)
    vazio = {"nfse": [0, Decimal(0)], "vendas": [0, Decimal(0)]}
    notas_por_dia = []
    for dia in range(1, local.day + 1):
        s_, v_ = (por_dia.get(dia, vazio)[k] for k in ("nfse", "vendas"))
        notas_por_dia.append({"dia": dia, "qtd": s_[0] + v_[0], "valor": str(s_[1] + v_[1]),
                              "nfse": {"qtd": s_[0], "valor": str(s_[1])}, "vendas": {"qtd": v_[0], "valor": str(v_[1])}})
    pend_vendas = sum((Decimal(vendas_mes.get(k, 0)) for k in ("pendente", "transmitindo", "aguardando_retorno",
                                                               "resultado_incerto", "contingencia_offline")), Decimal(0))
    pend_nfse = sum((Decimal(v) for k, v in mes.items() if k not in ("autorizado", "cancelado", "rejeitado")), Decimal(0))

    def _tipo(tipo, soma, anterior, pendente):
        return {"qtd": sum(x[tipo]["qtd"] for x in notas_por_dia), "hoje": notas_por_dia[-1][tipo]["qtd"],
                "autorizado": str(soma.get("autorizado", 0)), "cancelado": str(soma.get("cancelado", 0)),
                "pendente": str(pendente), "anterior": str(anterior)}
    certs = []
    for c, i in db.execute(select(Certificate, Issuer).join(Issuer, Issuer.id == Certificate.issuer_id)
                           .where(Certificate.tenant_id == t, Certificate.ativo.is_(True)).order_by(Certificate.not_after)):
        dias = (c.not_after - agora).days
        certs.append({"emissor": i.razao_social, "issuer_id": str(i.id), "validade": c.not_after.isoformat(), "dias": dias,
                      "alerta": dias <= s.alerta_certificado_dias})
    # próxima emissão programada
    proximas = []
    for r in db.scalars(select(RecurrenceRule).where(RecurrenceRule.tenant_id == t, RecurrenceRule.status == "ativa")).unique():
        issuer = db.get(Issuer, r.issuer_id)
        for ano, m in ((local.year, local.month), ((local.year + (local.month == 12)), local.month % 12 + 1)):
            oc = ocorrencias_regra(db, r, issuer, ano, m)
            if oc and not oc.pulada and oc.quando_utc > agora:
                proximas.append({"quando": oc.quando_local.isoformat(), "tomador": r.customer.razao_social if r.customer else "(sem destinatário)",
                                 "valor": str(oc.valor), "emissor": issuer.razao_social})
                break
    proximas.sort(key=lambda x: x["quando"])
    hb = db.scalars(select(WorkerHeartbeat)).all()
    worker_ok = any((agora - h.visto_em).total_seconds() < 3 * s.scheduler_interval_s for h in hb)
    fila_parada = db.scalar(select(func.count()).where(EmissionJob.tenant_id == t, EmissionJob.status == "pendente",
                                                       EmissionJob.next_attempt_at < agora - dt.timedelta(minutes=15))) or 0
    # Cada alerta leva o caminho da tela onde se resolve (botão no quadro de Alertas do Painel), já filtrada.
    alertas = []
    if not worker_ok:
        alertas.append({"nivel": "erro", "texto": "Worker de emissão sem sinal de vida — emissões automáticas paradas",
                        "link": "/administracao/sistema", "acao": "Ver o worker"})
    if fila_parada:
        alertas.append({"nivel": "erro", "texto": f"{fila_parada} emissão(ões) pendente(s) há mais de 15 minutos",
                        "link": "/emissoes?status=pendente,transmitindo", "acao": "Abrir a fila"})
    for k, txt in (("bloqueado", "bloqueada(s) — requer revisão"), ("resultado_incerto", "com resultado incerto"),
                   ("rejeitado", "rejeitada(s)"), ("aguardando_aprovacao", "aguardando aprovação")):
        if por_status.get(k):
            aprovar_ = k == "aguardando_aprovacao"
            alertas.append({"nivel": "aviso" if aprovar_ else "erro", "texto": f"{por_status[k]} emissão(ões) {txt}",
                            "link": "/emissoes?status=" + ("aguardando_aprovacao,rascunho" if aprovar_
                                                           else "bloqueado,resultado_incerto,rejeitado"),
                            "acao": "Aprovar" if aprovar_ else "Ver emissões"})
    # Certificados: um alerta só (a lista abre numa janela no Painel), para não encher o quadro de Alertas.
    certs_alerta = [c for c in certs if c["alerta"]]
    if certs_alerta:
        vencidos = sum(1 for c in certs_alerta if c["dias"] < 0)
        vencendo = len(certs_alerta) - vencidos
        partes = ([f"{vencendo} certificado(s) vencendo em até {s.alerta_certificado_dias} dias"] if vencendo else []) + \
                 ([f"{vencidos} certificado(s) VENCIDO(S)"] if vencidos else [])
        alertas.append({"nivel": "erro" if vencidos else "aviso", "texto": " · ".join(partes), "tipo": "certificados",
                        "link": "/cadastros/emissores", "acao": "Ver certificados"})
    falhas_email = db.scalar(select(func.count()).where(EmailJob.tenant_id == t, EmailJob.status == "falhou")) or 0
    if falhas_email:
        alertas.append({"nivel": "aviso", "texto": f"{falhas_email} e-mail(s) com falha de envio",
                        "link": "/emissoes?status=&email=falhou", "acao": "Ver as notas"})
    from ..fiscal.dfe import pausa_geral
    dfe_status = {f"{m}:{st}": n for m, st, n in db.execute(
        select(_D.modelo, _D.status, func.count()).where(_D.tenant_id == t).group_by(_D.modelo, _D.status)).all()}
    dfe_mes = db.scalar(select(func.coalesce(func.sum(_D.valor_total), 0)).where(
        _D.tenant_id == t, _D.status == "autorizado",
        _D.dh_emi >= dt.datetime.combine(comp, dt.time.min, tzinfo=tz()))) or 0
    nome_dfe = {"55": "NF-e", "65": "NFC-e", "57": "CT-e", "67": "CT-e OS", "58": "MDF-e"}
    problemas = db.execute(select(_D.modelo, _D.ambiente, _D.status, func.count()).where(
        _D.tenant_id == t, _D.status.in_(("bloqueado", "resultado_incerto", "rejeitado")))
        .group_by(_D.modelo, _D.ambiente, _D.status)).all()
    for modelo, amb, st_dfe, n in problemas:
        homolog = amb == "homologacao"  # sem validade jurídica: aviso, e some ao descartar
        alertas.append({"nivel": "aviso" if homolog else "erro",
                        "texto": f"{n} {nome_dfe.get(modelo, modelo)} em '{st_dfe}'" + (" (homologação)" if homolog else ""),
                        "link": f"/dfe/documentos?modelo={modelo}&status=bloqueado,resultado_incerto,rejeitado,denegado",
                        "acao": "Ver as notas"})
    if pausa_geral(db):
        alertas.insert(0, {"nivel": "erro", "texto": "PAUSA GERAL ATIVA — nenhuma transmissão está sendo feita",
                           "link": "/administracao/sistema", "acao": "Abrir a pausa geral"})
    from ..services import painel_notas
    alertas += painel_notas.alertas(db, t)
    return {
        "dfe_por_status": dfe_status, "dfe_autorizado_mes": str(dfe_mes), "pausa_geral": pausa_geral(db),
        "competencia": comp.isoformat(), "por_status": por_status,
        "faturamento_mes": {
            "autorizado": str(mes.get("autorizado", 0) + vendas_mes.get("autorizado", 0)),
            "nfse": str(mes.get("autorizado", 0)), "vendas": str(vendas_mes.get("autorizado", 0)),
            "cancelado": str(mes.get("cancelado", 0) + vendas_mes.get("cancelado", 0)),
            "pendente": str(pend_nfse + pend_vendas)},
        "por_tipo": {"nfse": _tipo("nfse", mes, fat_ant, pend_nfse), "vendas": _tipo("vendas", vendas_mes, vendas_ant, pend_vendas)},
        "faturamento_mes_anterior": str(fat_ant + vendas_ant), "notas_por_dia": notas_por_dia,
        "emitidas_hoje": notas_por_dia[-1]["qtd"],
        "certificados": certs, "proximas": proximas[:8], "worker_ativo": worker_ok, "alertas": alertas,
    }


def _docs_query(t, issuer_id, competencia_de, competencia_ate, customer, status, ambiente):
    st = select(FiscalDocument).where(FiscalDocument.tenant_id == t)
    if issuer_id:
        st = st.where(FiscalDocument.issuer_id == issuer_id)
    if competencia_de:
        st = st.where(FiscalDocument.competencia >= competencia_de.replace(day=1))
    if competencia_ate:
        st = st.where(FiscalDocument.competencia <= competencia_ate.replace(day=1))
    if customer:
        st = st.where(or_(FiscalDocument.tomador_nome.ilike(f"%{customer}%"), FiscalDocument.tomador_documento.ilike(f"%{customer}%")))
    if status:
        st = st.where(FiscalDocument.status.in_(status.split(",")))
    if ambiente:
        st = st.where(FiscalDocument.ambiente == ambiente)
    return st


def _filtros(issuer_id: uuid.UUID | None = None, competencia_de: dt.date | None = None,
             competencia_ate: dt.date | None = None, cliente: str | None = None, status: str | None = None,
             ambiente: str | None = None):
    return dict(issuer_id=issuer_id, competencia_de=competencia_de, competencia_ate=competencia_ate,
                customer=cliente, status=status, ambiente=ambiente)


@router.get("/relatorios/documentos")
def rel_documentos(f: dict = Depends(_filtros), ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    st = _docs_query(ctx.tenant_id, **f)
    docs = db.scalars(st.order_by(FiscalDocument.competencia.desc(), FiscalDocument.numero_dps.desc()).limit(5000)).all()
    totais = {"autorizado": Decimal("0"), "cancelado": Decimal("0"), "pendente": Decimal("0"), "rejeitado": Decimal("0")}
    for d in docs:
        k = d.status if d.status in totais else "pendente"
        totais[k] += d.valor_servico
    emissores = {i.id: i.razao_social for i in db.scalars(select(Issuer).where(Issuer.tenant_id == ctx.tenant_id))}
    itens = [to_dict(d, exclude=("xml_dps_path", "xml_nfse_path", "danfse_path", "ultima_resposta"))
             | {"emissor": emissores.get(d.issuer_id)} for d in docs]
    return {"totais": {k: str(v) for k, v in totais.items()}, "quantidade": len(itens), "itens": itens}


COLS = [("emissor", "Emissor"), ("competencia", "Competência"), ("serie", "Série"), ("numero_dps", "Nº DPS"),
        ("numero_nfse", "Nº NFS-e"), ("chave_acesso", "Chave de acesso"), ("tomador_nome", "Tomador"),
        ("tomador_documento", "CPF/CNPJ"), ("valor_servico", "Valor"), ("status", "Situação"), ("ambiente", "Ambiente"),
        ("autorizado_em", "Autorizado em")]


@router.get("/relatorios/documentos.{fmt}")
def exportar(fmt: str, f: dict = Depends(_filtros), ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    dados = rel_documentos(f, ctx, db)
    if fmt == "csv":
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=";")
        w.writerow([c[1] for c in COLS])
        for it in dados["itens"]:
            w.writerow([str(it.get(k) or "").replace(".", ",") if k == "valor_servico" else it.get(k) or "" for k, _ in COLS])
        return Response(("﻿" + buf.getvalue()).encode(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="relatorio-nfse.csv"'})
    if fmt == "xlsx":
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
        wb = Workbook()
        ws = wb.active
        ws.title = "NFS-e"
        ws.append([c[1] for c in COLS])
        for cell in ws[1]:
            cell.font, cell.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="05471F")
        for it in dados["itens"]:
            row = []
            for k, _ in COLS:
                v = it.get(k)
                if k == "valor_servico":
                    v = Decimal(v)
                elif k == "competencia" and v:
                    v = dt.date.fromisoformat(v).strftime("%m/%Y")
                row.append(v)
            ws.append(row)
            ws.cell(ws.max_row, 9).number_format = '"R$" #,##0.00'
            for col in (4, 6, 8):
                ws.cell(ws.max_row, col).number_format = "@"
        ws.append([])
        for k in ("autorizado", "cancelado", "pendente", "rejeitado"):
            ws.append([f"Total {k}", None, None, None, None, None, None, None, Decimal(dados["totais"][k])])
            ws.cell(ws.max_row, 9).number_format = '"R$" #,##0.00'
        for col, w in zip("ABCDEFGHIJKL", (34, 12, 7, 10, 10, 52, 34, 16, 14, 18, 12, 24)):
            ws.column_dimensions[col].width = w
        buf = io.BytesIO()
        wb.save(buf)
        return Response(buf.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": 'attachment; filename="relatorio-nfse.xlsx"'})
    raise HTTPException(404, "Formato não suportado")


@router.get("/relatorios/documentos-zip")
def zip_documentos(f: dict = Depends(_filtros), ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    docs = db.scalars(_docs_query(ctx.tenant_id, **f).limit(2000)).all()
    buf = io.BytesIO()
    n = 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for d in docs:
            pasta = f"{d.competencia:%Y-%m}/{d.status}"
            for caminho, nome in ((d.xml_nfse_path, f"NFSe-{d.chave_acesso}.xml"), (d.danfse_path, f"DANFSe-{d.chave_acesso}.pdf"),
                                  (d.xml_dps_path, f"DPS-{d.id_dps}.xml")):
                if caminho and storage.exists(caminho):
                    z.writestr(f"{pasta}/{nome}", storage.read(caminho))
                    n += 1
    audit.registrar(db, "documentos.zip", tenant_id=ctx.tenant_id, user_id=ctx.user.id, detalhes={"arquivos": n}, ip=ctx.ip)
    db.commit()
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="documentos-nfse.zip"'})


@router.get("/auditoria")
def auditoria(limit: int = Query(200, le=1000), acao: str | None = None, ctx: Ctx = Depends(tenant_ctx("admin")),
              db: Session = Depends(get_db)):
    st = select(AuditLog, User.email).outerjoin(User, User.id == AuditLog.user_id).where(AuditLog.tenant_id == ctx.tenant_id)
    if acao:
        st = st.where(AuditLog.acao.ilike(f"%{acao}%"))
    return [to_dict(a) | {"usuario": e} for a, e in db.execute(st.order_by(AuditLog.created_at.desc()).limit(limit)).all()]


@router.get("/sistema/status")
def status_sistema(ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    s = get_settings()
    hb = [to_dict(h) for h in db.scalars(select(WorkerHeartbeat))]
    return {
        "app_env": s.app_env, "fuso": s.timezone, "homologacao_habilitada": s.nfse_homologacao_habilitada,
        "producao_habilitada": s.nfse_producao_habilitada and s.app_env == "producao",
        "xsd_disponivel": xsd_disponivel("homologacao"), "xsd_producao_disponivel": xsd_disponivel("producao"), "smtp_configurado": bool(s.smtp_host), "workers": hb,
        "sefin_homologacao": s.sefin_url_homologacao,
    }


# ======================================================================== DF-e e integração contábil
from ..models_fiscal import DfeDocument  # noqa: E402

COLS_DFE = [("modelo", "Modelo"), ("emissor", "Emissor"), ("serie", "Série"), ("numero", "Número"), ("chave", "Chave"),
            ("dh_emi", "Emissão"), ("destinatario_nome", "Destinatário"), ("natureza_operacao", "Natureza"),
            ("valor_total", "Valor"), ("status", "Situação"), ("ambiente", "Ambiente"), ("protocolo", "Protocolo")]


def _dfe_query(t, modelo, issuer_id, de, ate, status, ambiente):
    st = select(DfeDocument).where(DfeDocument.tenant_id == t, DfeDocument.numero.is_not(None))
    if modelo:
        st = st.where(DfeDocument.modelo == modelo)
    if issuer_id:
        st = st.where(DfeDocument.issuer_id == issuer_id)
    if de:
        st = st.where(DfeDocument.dh_emi >= dt.datetime.combine(de, dt.time.min, tzinfo=tz()))
    if ate:
        st = st.where(DfeDocument.dh_emi < dt.datetime.combine(ate + dt.timedelta(days=1), dt.time.min, tzinfo=tz()))
    if status:
        st = st.where(DfeDocument.status.in_(status.split(",")))
    if ambiente:
        st = st.where(DfeDocument.ambiente == ambiente)
    return st


def _f_dfe(modelo: str | None = None, issuer_id: uuid.UUID | None = None, de: dt.date | None = None,
           ate: dt.date | None = None, status: str | None = None, ambiente: str | None = None):
    return dict(modelo=modelo, issuer_id=issuer_id, de=de, ate=ate, status=status, ambiente=ambiente)


@router.get("/relatorios/dfe")
def rel_dfe(f: dict = Depends(_f_dfe), ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    docs = db.scalars(_dfe_query(ctx.tenant_id, **f).order_by(DfeDocument.dh_emi.desc()).limit(5000)).all()
    tot = {"autorizado": Decimal("0"), "cancelado": Decimal("0"), "pendente": Decimal("0"), "rejeitado": Decimal("0"),
           "denegado": Decimal("0")}
    for d in docs:
        k = d.status if d.status in tot else "pendente"
        tot[k] += d.valor_total
    em = {i.id: i.razao_social for i in db.scalars(select(Issuer).where(Issuer.tenant_id == ctx.tenant_id))}
    itens = [to_dict(d, exclude=("xml_path", "xml_proc_path", "emitente", "totais", "qr_code"))
             | {"emissor": em.get(d.issuer_id), "destinatario_nome": (d.destinatario or {}).get("razao_social")} for d in docs]
    return {"totais": {k: str(v) for k, v in tot.items()}, "quantidade": len(itens), "itens": itens}


@router.get("/relatorios/dfe.{fmt}")
def exp_dfe(fmt: str, f: dict = Depends(_f_dfe), ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    dados = rel_dfe(f, ctx, db)
    if fmt == "csv":
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=";")
        w.writerow([c[1] for c in COLS_DFE])
        for it in dados["itens"]:
            w.writerow([str(it.get(k) or "").replace(".", ",") if k == "valor_total" else it.get(k) or "" for k, _ in COLS_DFE])
        return Response(("﻿" + buf.getvalue()).encode(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="relatorio-dfe.csv"'})
    if fmt == "xlsx":
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
        wb = Workbook()
        ws = wb.active
        ws.title = "DF-e"
        ws.append([c[1] for c in COLS_DFE])
        for cell in ws[1]:
            cell.font, cell.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="05471F")
        for it in dados["itens"]:
            ws.append([Decimal(it[k]) if k == "valor_total" else it.get(k) for k, _ in COLS_DFE])
            ws.cell(ws.max_row, 9).number_format = '"R$" #,##0.00'
            ws.cell(ws.max_row, 5).number_format = "@"
        buf = io.BytesIO()
        wb.save(buf)
        return Response(buf.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": 'attachment; filename="relatorio-dfe.xlsx"'})
    raise HTTPException(404, "Formato não suportado")


@router.get("/relatorios/dfe-zip")
def zip_dfe(f: dict = Depends(_f_dfe), ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    buf = io.BytesIO()
    n = 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for d in db.scalars(_dfe_query(ctx.tenant_id, **f).limit(3000)):
            p = d.xml_proc_path or d.xml_path
            if p and storage.exists(p):
                z.writestr(f"{d.modelo}/{d.dh_emi:%Y-%m}/{d.status}/{d.chave}.xml", storage.read(p))
                n += 1
    audit.registrar(db, "dfe.zip", tenant_id=ctx.tenant_id, user_id=ctx.user.id, detalhes={"arquivos": n}, ip=ctx.ip)
    db.commit()
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="documentos-dfe.zip"'})


CONTABIL = ["tipo", "modelo", "emitente_cnpj", "serie", "numero", "chave", "data_emissao", "competencia",
            "participante_documento", "participante_nome", "cfops", "valor_total", "v_bc_icms", "v_icms", "v_st", "v_ipi",
            "v_pis", "v_cofins", "situacao", "protocolo"]


@router.get("/relatorios/contabil.csv")
def contabil(de: dt.date, ate: dt.date, issuer_id: uuid.UUID | None = None, ctx: Ctx = Depends(tenant_ctx("fiscal")),
             db: Session = Depends(get_db)):
    """Layout documentado em docs/INTEGRACAO_CONTABIL.md. Somente documentos autorizados ou cancelados
    de ambiente de PRODUÇÃO por padrão (use ambiente=... para testes)."""
    from ..models_fiscal import DocumentItem
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(CONTABIL)
    em = {i.id: i.cnpj for i in db.scalars(select(Issuer).where(Issuer.tenant_id == ctx.tenant_id))}
    fd = select(FiscalDocument).where(FiscalDocument.tenant_id == ctx.tenant_id,
                                      FiscalDocument.status.in_(("autorizado", "cancelado")),
                                      FiscalDocument.competencia >= de.replace(day=1), FiscalDocument.competencia <= ate)
    if issuer_id:
        fd = fd.where(FiscalDocument.issuer_id == issuer_id)
    for d in db.scalars(fd):
        w.writerow(["NFSE", "NFSE", em.get(d.issuer_id), d.serie, d.numero_nfse or "", d.chave_acesso or "",
                    d.autorizado_em.astimezone(tz()).date().isoformat() if d.autorizado_em else "", f"{d.competencia:%Y-%m}",
                    d.tomador_documento or "", d.tomador_nome or "", "", str(d.valor_servico).replace(".", ","),
                    "", "", "", "", "", "", d.status, d.protocolo or ""])
    for d in db.scalars(_dfe_query(ctx.tenant_id, None, issuer_id, de, ate, "autorizado,cancelado", None)):
        t = d.totais or {}
        cf = sorted({i.cfop for i in db.scalars(select(DocumentItem).where(DocumentItem.document_id == d.id)) if i.cfop})
        de_ = d.destinatario or {}
        w.writerow(["DFE", d.modelo, em.get(d.issuer_id), d.serie, d.numero, d.chave,
                    d.dh_emi.astimezone(tz()).date().isoformat(), f"{d.dh_emi.astimezone(tz()):%Y-%m}",
                    de_.get("documento") or de_.get("nif") or "", de_.get("razao_social") or "", ",".join(cf),
                    *[str(t.get(k, "0")).replace(".", ",") for k in ("v_nf", "v_bc", "v_icms", "v_st", "v_ipi", "v_pis", "v_cofins")],
                    d.status, d.protocolo or ""])
    audit.registrar(db, "contabil.exportado", tenant_id=ctx.tenant_id, user_id=ctx.user.id,
                    detalhes={"de": de.isoformat(), "ate": ate.isoformat()})
    db.commit()
    return Response(("﻿" + buf.getvalue()).encode(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="contabil-{de}-{ate}.csv"'})
