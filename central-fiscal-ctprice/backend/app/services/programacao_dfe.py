"""Programação de emissão para os modelos DF-e (NF-e 55, NFC-e 65, CT-e 57, CT-e OS 67, MDF-e 58).

A programação (RecurrenceRule com modelo != NFSE) guarda em `dados_dfe` o mesmo conteúdo que a tela de
emissão DF-e envia (itens e pagamento, ou o bloco `transporte`). O agendador cria o EmissionJob na data,
como na NFS-e; quando o job é liberado, o worker cria o documento DF-e, envia para aprovação e o aprova em
nome da programação. Daí em diante a fila DF-e (numeração, assinatura, XSD, SEFAZ) segue igual à emissão
manual, e o job espelha o resultado do documento.

Travas: o modelo precisa ter adaptador e `recorrencia_permitida` na matriz; fora do simulador, o emissor
precisa da habilitação do modelo no ambiente; em produção valem as mesmas autorizações da NFS-e
(programação e emissor autorizados por administrador) mais todas as travas da fila DF-e.
"""
from __future__ import annotations

import copy
from decimal import Decimal

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from ..fiscal import dfe
from ..fiscal.adapters.base import BloqueioFiscal
from ..fiscal.catalogo import capacidade
from ..models import Customer, EmissionJob, Issuer, RecurrenceRule, utcnow
from ..models_fiscal import DfeDocument, Payment
from . import audit

MODELOS = {"55": "NF-e", "65": "NFC-e", "57": "CT-e", "67": "CT-e OS", "58": "MDF-e"}
MERCADORIA = ("55", "65")
CAMPOS_MERCADORIA = ("itens", "pagamento", "natureza_operacao", "operacao", "finalidade", "ind_pres", "ind_final",
                     "info_adicional", "referencias")


def nome(modelo: str) -> str:
    return "NFS-e" if modelo == "NFSE" else MODELOS.get(modelo, modelo)


def normalizar(modelo: str, dados: dict) -> dict:
    """Mantém só os campos que viram documento: nada de issuer/modelo/cliente (vêm da programação)."""
    if modelo in MERCADORIA:
        d = {k: copy.deepcopy(v) for k, v in dados.items() if k in CAMPOS_MERCADORIA and v not in (None, "", [])}
        itens = d.get("itens") or []
        if not itens:
            raise BloqueioFiscal("Informe ao menos um item (produto e quantidade)")
        d["itens"] = [{k: str(v) for k, v in it.items() if k in ("product_id", "quantidade", "valor_unitario", "desconto")
                       and v not in (None, "")} for it in itens]
        pg = d.get("pagamento") or {}
        if not pg.get("meio"):
            raise BloqueioFiscal("Informe a forma de pagamento (tPag; 90 = sem pagamento)")
        d["pagamento"] = {"meio": str(pg["meio"]), **({"descricao": pg["descricao"]} if pg.get("descricao") else {})}
        return d
    if not dados.get("transporte"):
        raise BloqueioFiscal(f"{nome(modelo)}: use um documento já emitido como modelo (bloco de transporte)")
    return {"transporte": copy.deepcopy(dados["transporte"]),
            **({"info_adicional": dados["info_adicional"]} if dados.get("info_adicional") else {})}


def _payload(issuer_id, modelo: str, customer_id, dados: dict, descricao_extra: str | None) -> dict:
    p = {k: v for k, v in copy.deepcopy(dados).items() if k != "pagamento"}
    p.update(issuer_id=issuer_id, modelo=modelo, customer_id=customer_id)
    if descricao_extra:
        p["info_adicional"] = " - ".join(x for x in (p.get("info_adicional"), descricao_extra) if x)[:5000]
    return p


def checar_modelo(db: Session, issuer: Issuer, modelo: str) -> None:
    if modelo not in MODELOS:
        raise BloqueioFiscal(f"Modelo {modelo} não pode ser programado")
    cap = capacidade(db, modelo, issuer.uf)
    if not cap or not cap.adaptador:
        raise BloqueioFiscal(f"{nome(modelo)}: modelo sem adaptador validado")
    if not cap.recorrencia_permitida:
        raise BloqueioFiscal(f"{nome(modelo)}: programação não permitida na matriz de capacidades")
    if issuer.ambiente != "simulado" and not dfe.habilitacao(db, issuer, modelo, issuer.ambiente):
        raise BloqueioFiscal(f"{nome(modelo)}: emissor sem habilitação em {issuer.ambiente}")


def _criar(db: Session, issuer: Issuer, modelo: str, customer_id, dados: dict, descricao_extra, user_id) -> DfeDocument:
    doc = dfe.criar_documento(db, issuer.tenant_id, user_id, _payload(issuer.id, modelo, customer_id, dados, descricao_extra))
    if doc.status_motivo and not doc.totais and modelo in MERCADORIA:
        raise BloqueioFiscal(doc.status_motivo)
    if modelo in MERCADORIA:
        pg = dados["pagamento"]
        valor = Decimal("0") if pg["meio"] == "90" else Decimal(doc.totais["v_nf"])
        db.add(Payment(tenant_id=doc.tenant_id, document_id=doc.id, meio=pg["meio"], valor=valor,
                       descricao=pg.get("descricao")))
        db.flush()
    return doc


def simular(db: Session, issuer: Issuer, modelo: str, customer_id, dados: dict) -> Decimal:
    """Valida a programação montando o documento de verdade numa transação desfeita. Devolve o valor da nota."""
    checar_modelo(db, issuer, modelo)
    sp = db.begin_nested()
    try:
        doc = _criar(db, issuer, modelo, customer_id, dados, None, None)
        erros = dfe.validar_negocio(db, doc)
        if erros:
            raise BloqueioFiscal("; ".join(erros))
        valor = Decimal(doc.valor_total or 0)
    finally:
        sp.rollback()
    if valor <= 0:
        raise BloqueioFiscal("O documento programado ficou com valor zero")
    return valor


def snapshot(rule: RecurrenceRule, issuer: Issuer, customer: Customer | None, oc) -> dict:
    from .emission import _dict_customer, _dict_issuer
    return {"modelo": rule.modelo, "dados": copy.deepcopy(rule.dados_dfe), "issuer": _dict_issuer(issuer),
            "customer": _dict_customer(customer) if customer else {"razao_social": "(sem destinatário)", "documento": ""},
            "valor": str(Decimal(oc.valor).quantize(Decimal("0.01"))), "competencia": oc.competencia.isoformat(),
            "data_emissao": oc.data.isoformat(), "descricao_extra": oc.descricao_extra or rule.descricao_complementar,
            "descricao": f"{nome(rule.modelo)} programada {rule.external_id}"}


def processar_job(db: Session, job: EmissionJob, issuer: Issuer, rule: RecurrenceRule | None) -> EmissionJob:
    """Job DF-e liberado: cria o documento na fila DF-e já aprovado. Erro de cadastro/regra → job bloqueado."""
    from .emission import _bloquear
    motivo = None
    if not issuer.ativo:
        motivo = "Emissor inativo"
    elif job.ambiente != issuer.ambiente:
        motivo = f"Ambiente do job ({job.ambiente}) difere do ambiente atual do emissor ({issuer.ambiente})"
    elif job.ambiente == "producao" and not issuer.producao_autorizada:
        motivo = "Emissor sem autorização administrativa para produção"
    elif job.ambiente == "producao" and rule is not None and not rule.producao_autorizada:
        motivo = "Programação sem autorização administrativa para produção"
    elif job.ambiente == "producao" and rule is None and not job.aprovado_por:
        motivo = "Emissão em produção exige aprovação"
    if motivo:
        _bloquear(db, job, motivo)
        return job
    sn = job.snapshot or {}
    sp = db.begin_nested()
    try:
        checar_modelo(db, issuer, job.modelo)
        doc = _criar(db, issuer, job.modelo, job.customer_id, sn.get("dados") or {}, sn.get("descricao_extra"),
                     job.aprovado_por)
        dfe.enviar_aprovacao(db, doc)
        # A aprovação é da programação: em produção ela só chega aqui autorizada por administrador
        # (programação + emissor) ou com o job aprovado por administrador.
        dfe.aprovar(db, doc, job.aprovado_por, "admin")
        sp.commit()
    except BloqueioFiscal as e:
        sp.rollback()
        _bloquear(db, job, f"{nome(job.modelo)}: {e}")
        return job
    job.document_id, job.status = doc.id, "transmitindo"
    job.status_motivo = f"{nome(job.modelo)} na fila de transmissão DF-e"
    job.lease_owner = job.lease_until = None
    audit.registrar(db, "job.dfe_criado", tenant_id=job.tenant_id, entidade="emission_job", entidade_id=job.id,
                    detalhes={"modelo": job.modelo, "dfe_id": str(doc.id)})
    db.commit()
    return job


ESPELHO = {"autorizado": "autorizado", "encerrado": "autorizado", "rejeitado": "rejeitado", "denegado": "rejeitado",
           "bloqueado": "bloqueado", "cancelado": "cancelado", "descartado": "cancelado"}


def sincronizar(db: Session) -> int:
    """Espelha no job o resultado do documento DF-e (a fila DF-e é quem transmite e consulta).

    Depois de autorizado, espelha também o cancelamento feito na tela da nota: sem isso a emissão da
    programação seguia "Autorizada" na fila de emissão com a nota já cancelada."""
    n = 0
    q = select(EmissionJob, DfeDocument).join(DfeDocument, DfeDocument.id == EmissionJob.document_id).where(
        EmissionJob.modelo != "NFSE",
        or_(EmissionJob.status == "transmitindo",
            # documento bloqueado que foi reenviado, ou descartado em Documentos, depois de o job parar
            and_(EmissionJob.status.in_(("bloqueado", "rejeitado")), DfeDocument.status != EmissionJob.status),
            and_(EmissionJob.status == "autorizado", DfeDocument.status == "cancelado")))
    for job, doc in db.execute(q).all():
        novo = ESPELHO.get(doc.status)
        if not novo or novo == job.status:
            continue
        if job.status == "autorizado":  # cancelamento posterior à autorização
            from .emission import tz
            quando = f" em {doc.cancelado_em.astimezone(tz()):%d/%m/%Y %H:%M}" if doc.cancelado_em else ""
            job.status_motivo = f"{nome(job.modelo)} cancelada{quando}"
        else:
            job.status_motivo = None if novo == "autorizado" else (doc.status_motivo or doc.status)[:600]
        job.status = novo
        n += 1
        audit.registrar(db, "job.dfe_resultado", tenant_id=job.tenant_id, entidade="emission_job", entidade_id=job.id,
                        detalhes={"status": novo, "chave": doc.chave})
    if n:
        db.commit()
    return n


def liberar_documento(db: Session, job: EmissionJob) -> bool:
    """Solta do job o documento que comprovadamente não virou nota, para a competência poder sair de novo.
    Recusado, denegado ou descartado fica no histórico; bloqueado que nunca foi enviado é descartado."""
    doc = db.scalar(select(DfeDocument).where(DfeDocument.id == job.document_id).with_for_update()
                    .execution_options(populate_existing=True))
    if doc is not None:
        if doc.status == "bloqueado" and not doc.transmitido_em:
            doc.status, doc.status_motivo = "descartado", "Substituído: a emissão da programação foi reprocessada"
        if doc.status not in ("rejeitado", "denegado", "descartado"):
            return False
    job.document_id = None
    return True


def descartado(db: Session, job: EmissionJob) -> bool:
    doc = documento(db, job)
    return doc is not None and doc.status == "descartado"


def documento(db: Session, job: EmissionJob) -> DfeDocument | None:
    return db.get(DfeDocument, job.document_id) if job.document_id and job.modelo != "NFSE" else None


def modelo_de_documento(doc: DfeDocument, db: Session) -> dict:
    """Monta `dados_dfe` a partir de um documento DF-e existente (usar como modelo da programação)."""
    from ..models_fiscal import DocumentItem
    if doc.modelo in MERCADORIA:
        itens = db.scalars(select(DocumentItem).where(DocumentItem.document_id == doc.id).order_by(DocumentItem.n_item))
        pg = db.scalar(select(Payment).where(Payment.document_id == doc.id).limit(1))
        return {"itens": [{"product_id": str(i.product_id), "quantidade": str(i.quantidade),
                           "valor_unitario": str(i.valor_unitario), "desconto": str(i.desconto or 0)} for i in itens
                          if i.product_id],
                "pagamento": {"meio": pg.meio if pg else "90", **({"descricao": pg.descricao} if pg and pg.descricao else {})},
                "natureza_operacao": doc.natureza_operacao, "operacao": doc.operacao, "finalidade": doc.finalidade,
                "ind_pres": doc.ind_pres, "ind_final": doc.ind_final, "info_adicional": doc.info_adicional}
    t = copy.deepcopy(doc.dados_transporte or {})
    t.pop("obs", None)
    return {"transporte": t, **({"info_adicional": doc.info_adicional} if doc.info_adicional else {})}
