"""Núcleo de emissão: agendamento idempotente, fila com lease, máquina de estados.

Estados do job: rascunho, aguardando_aprovacao, pendente, transmitindo, resultado_incerto,
autorizado, rejeitado, bloqueado, cancelado.

Garantias:
- Um job por (tenant, emissor, ambiente, recorrência, competência) — índice único + ON CONFLICT.
- Número da DPS alocado com SELECT ... FOR UPDATE na sequência; uma vez alocado e gravado
  com o XML assinado (hash SHA-256), o MESMO documento é usado em qualquer reenvio.
- Timeout/queda após POST → resultado_incerto → consulta pelo Id da DPS antes de qualquer
  reenvio; sem certeza → bloqueado para revisão manual. Nunca gera outro número.
- Rejeição fiscal não é reenviada automaticamente. Única exceção: E0014 (número da DPS já usado por nota emitida fora
  da Central), em que a numeração é ajustada pelo que a SEFIN informa e a mesma nota segue com o próximo número livre.
"""
from __future__ import annotations

import datetime as dt
import logging
import random
import socket
import time
import uuid
from collections.abc import Callable
from decimal import Decimal
from zoneinfo import ZoneInfo

from lxml import etree
from sqlalchemy import String, and_, cast, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import (
    Certificate, Customer, DpsSequence, EmailJob, EmissionJob, FiscalDocument, FiscalEvent, Holiday,
    Issuer, RecurrenceAdjustment, RecurrenceOverride, RecurrenceRule, ServiceProfile, utcnow,
)
from ..security import decrypt
from . import audit, guarulhos, prefeitura_cg, storage
from .certs import CertificadoInvalido, CertMaterial, assinar, carregar_pfx, material_simulacao, verificar_assinatura, verificar_uso
from .dps import NS, SEM_TOMADOR, DpsInvalida, id_dps, montar_dps, pela_prefeitura, por_guarulhos, serializar, validar_para, validar_xsd, xsd_dir_nfse, xsd_disponivel
from .scheduling import data_competencia_dps, mes_anterior, ocorrencia_no_mes

log = logging.getLogger("ctprice.emissao")
WORKER_ID = f"{socket.gethostname()}-{uuid.uuid4().hex[:6]}"

ClientFactory = Callable[[Session, str, CertMaterial], "object"]


def tz() -> ZoneInfo:
    return ZoneInfo(get_settings().timezone)


# ============================================================================ snapshot
def _dict_issuer(i: Issuer) -> dict:
    return {k: getattr(i, k) for k in (
        "cnpj", "razao_social", "inscricao_municipal", "municipio_ibge", "uf", "telefone", "email",
        "op_simples_nacional", "reg_ap_trib_sn", "reg_especial_trib", "enviar_im_prestador")} | {
        "p_tot_trib_sn": str(i.p_tot_trib_sn) if i.p_tot_trib_sn is not None else None} | {
        k: str(getattr(i, k)) if getattr(i, k) is not None else None
        for k in ("p_tot_trib_fed", "p_tot_trib_est", "p_tot_trib_mun")}


def _dict_customer(c: Customer | None) -> dict:
    if c is None:  # nota avulsa sem tomador informado
        return {"tipo_documento": SEM_TOMADOR, "razao_social": "Tomador não informado"}
    return {k: getattr(c, k) for k in (
        "external_id", "tipo_documento", "documento", "nif", "cod_pais", "razao_social", "email", "emails_copia",
        "telefone", "cep", "logradouro", "numero", "complemento", "bairro", "municipio_ibge", "uf", "cidade_exterior")}


def _dict_service(s: ServiceProfile) -> dict:
    return {
        "id": str(s.id), "versao": s.versao, "nome": s.nome, "descricao": s.descricao,
        "codigo_trib_nacional": s.codigo_trib_nacional, "codigo_trib_municipal": s.codigo_trib_municipal,
        "codigo_servico_prefeitura": s.codigo_servico_prefeitura, "nbs": s.nbs, "municipio_incidencia_ibge": s.municipio_incidencia_ibge, "trib_issqn": s.trib_issqn,
        "aliquota_iss": str(s.aliquota_iss) if s.aliquota_iss is not None else None, "iss_retido": s.iss_retido,
        "retencoes": s.retencoes, "deducoes": s.deducoes, "ibs_cbs": s.ibs_cbs, "obra": s.obra or {},
        # lista de cTribMun que o município de incidência administra sob o cTribNac (consulta ADN), ou None
        "codigos_municipais": _codigos_municipais(s),
    }


def _codigos_municipais(s: ServiceProfile) -> list[dict] | None:
    from sqlalchemy.orm import object_session
    from ..fiscal import amarracao
    db = object_session(s)
    return amarracao.codigos_municipais(db, s.municipio_incidencia_ibge, s.codigo_trib_nacional) if db else None


def montar_snapshot(issuer: Issuer, customer: Customer | None, service: ServiceProfile, valor: Decimal,
                    competencia: dt.date, data_emissao: dt.date, descricao_extra: str | None) -> dict:
    desc = service.descricao
    if descricao_extra:
        desc = f"{desc} - {descricao_extra}"
    return {
        "issuer": _dict_issuer(issuer), "customer": _dict_customer(customer), "service": _dict_service(service),
        "valor": str(Decimal(valor).quantize(Decimal("0.01"))), "competencia": competencia.isoformat(),
        "data_emissao": data_emissao.isoformat(),
        "dcompet": data_competencia_dps(data_emissao, competencia).isoformat(),
        "descricao": desc, "descricao_extra": descricao_extra,
    }


# ============================================================================ travas de ambiente
def travas(job: EmissionJob, issuer: Issuer, rule: RecurrenceRule | None) -> str | None:
    """Retorna o motivo do bloqueio ou None se pode transmitir."""
    s = get_settings()
    if not issuer.ativo:
        return "Emissor inativo"
    if job.ambiente != issuer.ambiente:
        return f"Ambiente do job ({job.ambiente}) difere do ambiente atual do emissor ({issuer.ambiente})"
    if job.ambiente == "simulado":
        return None
    if not issuer.emissao_api_confirmada:
        return "Disponibilidade de emissão via API para o município/contribuinte não confirmada no cadastro"
    if not xsd_disponivel(job.ambiente):
        return f"XSD oficial ausente no servidor ({xsd_dir_nfse(job.ambiente)}) — transmissão bloqueada"
    if job.ambiente == "homologacao":
        return None if s.nfse_homologacao_habilitada else "Homologação desabilitada no servidor (NFSE_HOMOLOGACAO_HABILITADA)"
    # produção: todas as travas
    if s.app_env != "producao":
        return "Servidor não está em APP_ENV=producao"
    if not s.nfse_producao_habilitada:
        return "Produção bloqueada no servidor (NFSE_PRODUCAO_HABILITADA=false)"
    if not issuer.producao_autorizada:
        return "Emissor sem autorização administrativa para produção"
    if rule is not None and not rule.producao_autorizada:
        return "Programação sem autorização administrativa para produção"
    if rule is None and not job.aprovado_por:
        return "Emissão avulsa em produção exige aprovação"
    return None


CANAL_NAO_LIBERADO = "E0039"  # o município não liberou o Emissor Nacional para este contribuinte
RECUSA_VALE_DIAS = 30


def recusa_do_municipio(db: Session, issuer: Issuer, ambiente: str) -> str | None:
    """Motivo para nem enviar: a SEFIN já recusou com E0039 uma nota do mesmo município e regime tributário.
    Não há lista oficial por regime, então vale o que a SEFIN respondeu: a recusa conta por 30 dias (depois a próxima
    nota tenta de novo) e deixa de valer assim que uma nota do mesmo município e regime for autorizada.
    Emissor atendido pelo canal da prefeitura não depende da SEFIN Nacional."""
    if pela_prefeitura(_dict_issuer(issuer), ambiente) or por_guarulhos(_dict_issuer(issuer), ambiente):
        return None
    iguais = (FiscalDocument.tenant_id == issuer.tenant_id, FiscalDocument.ambiente == ambiente,
              Issuer.municipio_ibge == issuer.municipio_ibge, Issuer.op_simples_nacional == issuer.op_simples_nacional)
    recusa = db.scalar(select(func.max(FiscalDocument.transmitido_em)).join(Issuer, Issuer.id == FiscalDocument.issuer_id)
                       .where(*iguais, FiscalDocument.status == "rejeitado",
                              FiscalDocument.transmitido_em > utcnow() - dt.timedelta(days=RECUSA_VALE_DIAS),
                              cast(FiscalDocument.ultima_resposta, String).contains(f'"{CANAL_NAO_LIBERADO}"')))
    if recusa is None or db.scalar(select(FiscalDocument.id).join(Issuer, Issuer.id == FiscalDocument.issuer_id)
                                   .where(*iguais, FiscalDocument.autorizado_em > recusa).limit(1)):
        return None
    regime = "fora do Simples Nacional" if issuer.op_simples_nacional == "1" else "deste regime tributário"
    return (f"{CANAL_NAO_LIBERADO}: em {recusa.astimezone(tz()):%d/%m/%Y} a SEFIN recusou empresa {regime} neste município, que "
            "não a liberou no Emissor Nacional. Emita no sistema da prefeitura e descarte esta nota aqui")


# ============================================================================ agendador
def _feriados_extras(db: Session, tenant_id, municipio: str) -> set[dt.date]:
    rows = db.scalars(select(Holiday.data).where(Holiday.tenant_id == tenant_id,
                                                 or_(Holiday.municipio_ibge.is_(None), Holiday.municipio_ibge == municipio)))
    return set(rows)


def ocorrencias_regra(db: Session, rule: RecurrenceRule, issuer: Issuer, ano: int, mes: int):
    """Ocorrência de um mês de referência (aplica reajustes, exceção e política de dia não útil)."""
    reaj = [(a.vigente_desde, a.valor) for a in db.scalars(
        select(RecurrenceAdjustment).where(RecurrenceAdjustment.rule_id == rule.id))]
    ov = db.scalar(select(RecurrenceOverride).where(RecurrenceOverride.rule_id == rule.id,
                                                    RecurrenceOverride.competencia == _comp(rule, ano, mes)))
    ovd = {"pular": ov.pular, "valor": ov.valor, "descricao": ov.descricao, "dia": ov.dia} if ov else None
    return ocorrencia_no_mes(
        ano=ano, mes=mes, dia=rule.dia, hora=rule.hora, competencia_ref=rule.competencia_ref,
        politica=rule.politica_dia_nao_util, tz=get_settings().timezone, valor_base=rule.valor,
        reajustes=reaj, override=ovd, extras=_feriados_extras(db, rule.tenant_id, issuer.municipio_ibge),
        data_inicio=rule.data_inicio, data_fim=rule.data_fim)


def _comp(rule: RecurrenceRule, ano: int, mes: int) -> dt.date:
    if rule.competencia_ref == "anterior":
        ano, mes = mes_anterior(ano, mes)
    return dt.date(ano, mes, 1)


def agendar(db: Session, agora: dt.datetime | None = None, tenant_id=None) -> list[uuid.UUID]:
    """Executado a cada minuto. Cria jobs vencidos do MÊS CORRENTE (fuso local) de forma idempotente.

    Meses anteriores nunca são criados automaticamente (somente via ação manual autorizada).
    """
    s = get_settings()
    agora = agora or utcnow()
    local = agora.astimezone(tz())
    hoje = local.date()
    q = (select(RecurrenceRule, Issuer).join(Issuer, and_(Issuer.id == RecurrenceRule.issuer_id,
                                                         Issuer.tenant_id == RecurrenceRule.tenant_id))
         .where(RecurrenceRule.status == "ativa", Issuer.ativo.is_(True), RecurrenceRule.data_inicio <= hoje,
                or_(RecurrenceRule.data_fim.is_(None), RecurrenceRule.data_fim >= hoje.replace(day=1) - dt.timedelta(days=31))))
    if tenant_id:
        q = q.where(RecurrenceRule.tenant_id == tenant_id)
    criados: list[uuid.UUID] = []
    for rule, issuer in db.execute(q).unique().all():
        rid = rule.id
        try:
            with db.begin_nested():  # erro numa programação não impede as outras
                novos = _agendar_regra(db, rule, issuer, local, agora, s.tolerancia_atraso_min)
        except Exception:  # noqa: BLE001
            log.exception("Programação %s não foi agendada neste ciclo", rid)
            continue
        criados += novos
    db.commit()
    return criados


def _agendar_regra(db: Session, rule: RecurrenceRule, issuer: Issuer, local: dt.datetime, agora: dt.datetime,
                   tolerancia_min: int) -> list[uuid.UUID]:
    candidatos = [ocorrencias_regra(db, rule, issuer, local.year, local.month)]
    # 'postergar' pode empurrar a emissão do mês anterior para o mês atual ('antecipar' nunca sai do mês)
    if rule.politica_dia_nao_util == "postergar":
        pa, pm = mes_anterior(local.year, local.month)
        o = ocorrencias_regra(db, rule, issuer, pa, pm)
        if o and (o.data.year, o.data.month) == (local.year, local.month):
            candidatos.append(o)
    criados = []
    for oc in candidatos:
        if oc is None or oc.pulada or oc.quando_utc > agora:
            continue
        jid = _criar_job_recorrente(db, rule, issuer, oc, agora, tolerancia_min)
        if jid:
            criados.append(jid)
    return criados


def travar_competencia(db: Session, issuer_id, customer_id, competencia: dt.date) -> None:
    """Um de cada vez para criar nota do mesmo emissor, tomador e competência (painel e programação).
    A trava vale até o commit/rollback; quem chama consulta de novo depois de obtê-la."""
    db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(
        f"nfse:{issuer_id}:{customer_id}:{competencia:%Y-%m}", 0))))


def _nota_do_painel(db: Session, issuer: Issuer, cust: Customer, comp: dt.date,
                    modelo: str = "NFSE") -> EmissionJob | None:
    """Nota do painel #9_0 do mesmo emissor e tomador na competência (menos a descartada, que nunca saiu)."""
    return db.scalar(select(EmissionJob).where(
        EmissionJob.tenant_id == issuer.tenant_id, EmissionJob.issuer_id == issuer.id,
        EmissionJob.customer_id == cust.id, EmissionJob.modelo == modelo, EmissionJob.origem == "painel",
        EmissionJob.competencia == comp, EmissionJob.ambiente == issuer.ambiente,
        or_(EmissionJob.status != "cancelado", EmissionJob.status_motivo.is_distinct_from(DESCARTADO)))
        .order_by((EmissionJob.status == "autorizado").desc(), EmissionJob.created_at.desc()).limit(1))


def _aviso_nota_do_painel(db: Session, job: EmissionJob) -> str:
    from .execucao_painel import _numero_chave
    numero, _ = _numero_chave(db, job)
    nota, onde = ("NFS-e", "prefeitura") if job.modelo == "NFSE" else ("NF-e", "SEFAZ")
    num = f" ({nota} nº {numero})" if numero else ""
    if job.status == "cancelado":
        return f"ATENÇÃO: a nota deste tomador nesta competência{num} saiu pelo painel e foi cancelada na {onde}"
    return (f"ATENÇÃO: o painel já {'emitiu' if job.status == 'autorizado' else 'pediu'} nota deste tomador nesta "
            f"competência{num}; aprovar gera uma SEGUNDA nota")


def _criar_job_recorrente(db: Session, rule: RecurrenceRule, issuer: Issuer, oc, agora: dt.datetime,
                          tolerancia_min: int) -> uuid.UUID | None:
    customer, service = rule.customer, rule.service
    modelo = rule.modelo or "NFSE"
    atrasado = (agora - oc.quando_utc) > dt.timedelta(minutes=tolerancia_min) or oc.quando_utc < rule.created_at
    ja_no_painel = None
    if modelo == "NFSE":
        if db.scalar(select(EmissionJob.id).where(
                EmissionJob.tenant_id == rule.tenant_id, EmissionJob.issuer_id == issuer.id,
                EmissionJob.ambiente == issuer.ambiente, EmissionJob.rule_id == rule.id,
                EmissionJob.competencia == oc.competencia, EmissionJob.liberado.is_(False)).limit(1)):
            return None
        travar_competencia(db, issuer.id, customer.id, oc.competencia)
        ja_no_painel = _nota_do_painel(db, issuer, customer, oc.competencia)
        snap = montar_snapshot(issuer, customer, service, oc.valor, oc.competencia, oc.data,
                               oc.descricao_extra or rule.descricao_complementar)
        erros = validar_para(snap, issuer.ambiente)
    else:
        from . import programacao_dfe
        from ..fiscal.adapters.base import BloqueioFiscal
        snap = programacao_dfe.snapshot(rule, issuer, customer, oc)
        if modelo == "55" and customer is not None:
            travar_competencia(db, issuer.id, customer.id, oc.competencia)
            ja_no_painel = _nota_do_painel(db, issuer, customer, oc.competencia, modelo)
        try:
            programacao_dfe.checar_modelo(db, issuer, modelo)
            erros = []
        except BloqueioFiscal as e:
            erros = [str(e)]
    motivo = None
    if erros:
        status, motivo = "bloqueado", "Cadastro incompleto: " + "; ".join(erros)
    elif atrasado:
        status = "aguardando_aprovacao" if rule.politica_atraso == "aprovacao" else "bloqueado"
        motivo = f"Emissão atrasada (prevista para {oc.quando_local:%d/%m/%Y %H:%M}) — requer aprovação"
    elif issuer.ambiente == "producao" and not (rule.producao_autorizada and issuer.producao_autorizada):
        status, motivo = "bloqueado", "Produção não autorizada para este emissor/programação"
    elif rule.modo == "aprovacao":
        status = "aguardando_aprovacao"
    else:
        status = "pendente"
    if ja_no_painel is not None:  # o painel já pediu a nota do mês: a segunda só sai se alguém conferir e aprovar
        aviso = _aviso_nota_do_painel(db, ja_no_painel)
        motivo = "; ".join(x for x in (aviso, motivo) if x)[:600]
        if status == "pendente":
            status = "aguardando_aprovacao"
    jid = uuid.uuid4()
    stmt = pg_insert(EmissionJob).values(
        id=jid, tenant_id=rule.tenant_id, issuer_id=issuer.id, rule_id=rule.id, customer_id=customer.id if customer else None,
        modelo=modelo, origem="recorrente", competencia=oc.competencia, ambiente=issuer.ambiente, status=status,
        status_motivo=motivo[:600] if motivo else None, agendado_para=oc.quando_utc, atrasado=atrasado, snapshot=snap, valor=oc.valor,
        next_attempt_at=oc.quando_utc,
    ).on_conflict_do_nothing(
        index_elements=["tenant_id", "issuer_id", "ambiente", "rule_id", "competencia"],
        index_where=text("rule_id IS NOT NULL AND NOT liberado"),
    ).returning(EmissionJob.id)
    res = db.execute(stmt).scalar()
    if res:
        audit.registrar(db, "job.criado", tenant_id=rule.tenant_id, entidade="emission_job", entidade_id=res,
                        detalhes={"competencia": oc.competencia.isoformat(), "status": status, "atrasado": atrasado})
    return res


# ============================================================================ fila / lease
def recuperar_leases(db: Session, agora: dt.datetime | None = None) -> int:
    """Após queda do worker: jobs 'transmitindo' com lease vencido.
    Se já houve tentativa de transmissão → resultado_incerto (consulta antes de reenviar)."""
    agora = agora or utcnow()
    db.expire_all()
    n = 0
    for job in db.scalars(select(EmissionJob).where(EmissionJob.status == "transmitindo",
                                                     or_(EmissionJob.modelo == "NFSE", EmissionJob.document_id.is_(None)),
                                                     EmissionJob.lease_until < agora).with_for_update(skip_locked=True)):
        doc = db.get(FiscalDocument, job.document_id) if job.document_id else None
        if doc and doc.transmitido_em:
            job.status, job.status_motivo = "resultado_incerto", "Worker interrompido após envio — consultar situação"
            doc.status = "resultado_incerto"
        else:
            job.status, job.status_motivo = "pendente", "Worker interrompido antes do envio — retomado"
        job.lease_owner = job.lease_until = None
        job.next_attempt_at = agora
        n += 1
        audit.registrar(db, "job.lease_recuperado", tenant_id=job.tenant_id, entidade="emission_job", entidade_id=job.id,
                        detalhes={"novo_status": job.status})
    db.commit()
    return n


def _claim(db: Session, status: str, agora: dt.datetime, worker: str) -> EmissionJob | None:
    s = get_settings()
    # DF-e programado só passa pelo claim "pendente" (cria o documento); daí em diante quem transmite é a fila DF-e
    filtro_modelo = [] if status == "pendente" else [EmissionJob.modelo == "NFSE"]
    sub = (select(EmissionJob.id).where(EmissionJob.status == status, *filtro_modelo,
                                        or_(EmissionJob.next_attempt_at.is_(None), EmissionJob.next_attempt_at <= agora),
                                        or_(EmissionJob.lease_until.is_(None), EmissionJob.lease_until < agora),
                                        EmissionJob.agendado_para <= agora)
           .order_by(EmissionJob.agendado_para).limit(1).with_for_update(skip_locked=True)).scalar_subquery()
    novo = "transmitindo" if status == "pendente" else status
    jid = db.execute(update(EmissionJob).where(EmissionJob.id == sub).values(
        status=novo, lease_owner=worker, lease_until=agora + dt.timedelta(seconds=s.worker_lease_s),
        tentativas=EmissionJob.tentativas + (1 if status == "pendente" else 0),
        updated_at=agora).returning(EmissionJob.id)).scalar()
    db.commit()
    db.expire_all()  # sessão de worker é longa: sempre reler o estado atual do banco
    return db.get(EmissionJob, jid) if jid else None


def _backoff(tentativa: int) -> dt.timedelta:
    base = min(60 * (2 ** max(tentativa - 1, 0)), 3600)
    return dt.timedelta(seconds=base + random.uniform(0, base * 0.3))


# ============================================================================ certificados
def material_certificado(db: Session, issuer: Issuer, ambiente: str) -> CertMaterial:
    if ambiente == "simulado":
        return material_simulacao(storage.root())
    cert = db.scalar(select(Certificate).where(Certificate.issuer_id == issuer.id, Certificate.tenant_id == issuer.tenant_id,
                                               Certificate.ativo.is_(True)).order_by(Certificate.not_after.desc()))
    if not cert:
        raise CertificadoInvalido("Emissor sem certificado A1 ativo")
    mat = carregar_pfx(decrypt(cert.pfx_enc), decrypt(cert.senha_enc).decode())
    verificar_uso(mat.info, issuer.cnpj)
    return mat


def cliente_padrao(db: Session, ambiente: str, mat: CertMaterial):
    from .sefin import SefinHttp, SimuladorSefin
    if ambiente == "simulado":
        return SimuladorSefin(db)
    return SefinHttp(ambiente, mat.cert_pem, mat.key_pem, mat.chain_pem)


def _canal(doc: FiscalDocument) -> str | None:
    """Por onde esta DPS saiu: a consulta e o cancelamento têm de ir para o mesmo lugar, mesmo que o cadastro mude."""
    return (doc.ultima_resposta or {}).get("canal")


def _cliente(db: Session, doc: FiscalDocument, mat: CertMaterial, client_factory: ClientFactory | None):
    if client_factory is None and doc.ambiente != "simulado" and _canal(doc) == prefeitura_cg.CANAL:
        return prefeitura_cg.PrefeituraCgHttp(doc.ambiente, mat.cert_pem, mat.key_pem, mat.chain_pem)
    if client_factory is None and doc.ambiente != "simulado" and _canal(doc) == guarulhos.CANAL:
        return guarulhos.GuarulhosHttp(doc.ambiente, mat.cert_pem, mat.key_pem, mat.chain_pem,
                                       prestador=_dict_issuer(db.get(Issuer, doc.issuer_id)))
    return (client_factory or cliente_padrao)(db, doc.ambiente, mat)


# ============================================================================ processamento
def _bloquear(db: Session, job: EmissionJob, motivo: str, doc: FiscalDocument | None = None):
    job.status, job.status_motivo = "bloqueado", motivo[:600]
    job.lease_owner = job.lease_until = None
    if doc:
        doc.status = "bloqueado"
    audit.registrar(db, "job.bloqueado", tenant_id=job.tenant_id, entidade="emission_job", entidade_id=job.id,
                    detalhes={"motivo": motivo})
    db.commit()


def _alocar_numero(db: Session, issuer: Issuer, ambiente: str, serie: str) -> int:
    db.execute(pg_insert(DpsSequence).values(id=uuid.uuid4(), tenant_id=issuer.tenant_id, issuer_id=issuer.id,
                                             ambiente=ambiente, serie=serie, ultimo_numero=0)
               .on_conflict_do_nothing(constraint="uq_dps_sequence"))
    seq = db.scalar(select(DpsSequence).where(DpsSequence.issuer_id == issuer.id, DpsSequence.ambiente == ambiente,
                                              DpsSequence.serie == serie).with_for_update())
    seq.ultimo_numero = int(seq.ultimo_numero) + 1
    return int(seq.ultimo_numero)


def preparar_documento(db: Session, job: EmissionJob, issuer: Issuer, mat: CertMaterial) -> FiscalDocument:
    """Aloca número, monta, valida, assina e grava XML imutável — tudo numa transação."""
    if por_guarulhos(job.snapshot.get("issuer") or {}, job.ambiente):
        return _preparar_guarulhos(db, job, issuer, mat)
    pref = pela_prefeitura(job.snapshot.get("issuer") or {}, job.ambiente)
    serie = get_settings().prefeitura_cg_serie if pref else issuer.serie_dps
    xsd_amb = "producao" if pref else job.ambiente  # a prefeitura usa o pacote v1.01 de produção nos dois ambientes
    numero = _alocar_numero(db, issuer, job.ambiente, serie)
    agora_local = utcnow().astimezone(tz()).replace(microsecond=0)
    xml, ident = montar_dps(job.snapshot, ambiente=job.ambiente, serie=serie, numero=numero, dh_emissao=agora_local,
                            prefeitura=pref)
    obrigatorio = job.ambiente != "simulado"
    if obrigatorio or xsd_disponivel(xsd_amb):
        erros = validar_xsd(xml, assinado=False, ambiente=xsd_amb)
        if erros:
            raise DpsInvalida(["XSD (antes da assinatura): " + e for e in erros[:10]])
    assinado = assinar(xml, ident, mat, prefeitura=pref)
    verificar_assinatura(assinado, mat.cert_pem)
    if obrigatorio or xsd_disponivel(xsd_amb):
        erros = validar_xsd(assinado, assinado=True, ambiente=xsd_amb)
        if erros:
            raise DpsInvalida(["XSD (após assinatura): " + e for e in erros[:10]])
    return _guardar_documento(db, job, issuer, serializar(assinado), serie=serie, numero=numero, ident=ident,
                              canal=prefeitura_cg.CANAL if pref else None)


def _preparar_guarulhos(db: Session, job: EmissionJob, issuer: Issuer, mat: CertMaterial) -> FiscalDocument:
    """Em Guarulhos o que se assina e envia é o RPS do web service da prefeitura, conferido no XSD dela."""
    erros = validar_para(job.snapshot, job.ambiente)
    if erros:
        raise DpsInvalida(erros)
    serie = get_settings().guarulhos_serie
    numero = _alocar_numero(db, issuer, job.ambiente, serie)
    xml, ref = guarulhos.montar_rps(job.snapshot, serie=serie, numero=numero, emissao=utcnow().astimezone(tz()).date())
    assinado = assinar(xml, ref, mat, prefeitura=True)
    verificar_assinatura(assinado, mat.cert_pem)
    erros = guarulhos.validar_xsd(assinado)
    if erros:
        raise DpsInvalida(["XSD da prefeitura de Guarulhos: " + e for e in erros[:10]])
    ident = id_dps(issuer.municipio_ibge, "CNPJ", issuer.cnpj, serie, numero)
    return _guardar_documento(db, job, issuer, serializar(assinado), serie=serie, numero=numero, ident=ident,
                              canal=guarulhos.CANAL)


def _guardar_documento(db: Session, job: EmissionJob, issuer: Issuer, data: bytes, *, serie: str, numero: int, ident: str,
                       canal: str | None) -> FiscalDocument:
    rel = f"{job.tenant_id}/{issuer.id}/{job.ambiente}/{job.competencia:%Y-%m}/{ident}-dps.xml"
    # o mesmo número pode ter ficado gravado numa preparação interrompida antes do commit: guarda ao lado, sem sobrescrever
    rel = storage.write_new_version(rel, data)
    sn = job.snapshot
    doc = FiscalDocument(
        tenant_id=job.tenant_id, issuer_id=issuer.id, job_id=job.id, customer_id=job.customer_id,
        ambiente=job.ambiente, serie=serie, numero_dps=numero, id_dps=ident, competencia=job.competencia,
        valor_servico=Decimal(sn["valor"]), tomador_nome=sn["customer"]["razao_social"],
        tomador_documento=sn["customer"].get("documento") or sn["customer"].get("nif"),
        status="transmitindo", xml_dps_path=rel, xml_dps_sha256=storage.sha256(data),
        ultima_resposta={"canal": canal} if canal else None)
    db.add(doc)
    db.flush()
    job.document_id = doc.id
    return doc


def processar_um(db: Session, client_factory: ClientFactory | None = None, worker: str = WORKER_ID,
                 agora: dt.datetime | None = None) -> EmissionJob | None:
    agora = agora or utcnow()
    from ..fiscal.dfe import pausa_geral
    if pausa_geral(db):
        return None
    job = _claim(db, "pendente", agora, worker)
    if not job:
        return None
    jid = job.id
    try:
        return _transmitir(db, job, client_factory, agora)
    except Exception as e:  # noqa: BLE001 — uma nota com erro inesperado não pode parar a fila das outras
        return _erro_inesperado(db, jid, e, agora)


def _erro_inesperado(db: Session, jid, erro: Exception, agora: dt.datetime) -> EmissionJob:
    db.rollback()
    db.expire_all()
    log.error("Erro inesperado na emissão %s", jid, exc_info=erro)
    job = db.get(EmissionJob, jid)
    doc = db.get(FiscalDocument, job.document_id) if job.document_id and job.modelo == "NFSE" else None
    texto = f"Erro inesperado: {type(erro).__name__}: {str(erro)[:200]}"
    if job.status == "transmitindo":
        if doc is not None and doc.transmitido_em:
            _marcar_incerto(db, job, doc, texto, agora)
            return job
        if job.tentativas >= 3:
            _bloquear(db, job, texto, doc)
            return job
        job.status, job.next_attempt_at = "pendente", agora + _backoff(job.tentativas)
    else:  # consulta de resultado incerto: continua incerta e tenta mais tarde, sem travar as outras
        job.next_attempt_at = agora + dt.timedelta(minutes=10)
    job.status_motivo = texto[:600]
    job.lease_owner = job.lease_until = None
    db.commit()
    return job


def _transmitir(db: Session, job: EmissionJob, client_factory: ClientFactory | None, agora: dt.datetime) -> EmissionJob:
    from .sefin import FalhaTransitoria
    s = get_settings()
    issuer = db.get(Issuer, job.issuer_id)
    rule = db.get(RecurrenceRule, job.rule_id) if job.rule_id else None
    if job.modelo != "NFSE":
        from . import programacao_dfe
        return programacao_dfe.processar_job(db, job, issuer, rule)
    doc = db.get(FiscalDocument, job.document_id) if job.document_id else None

    motivo = travas(job, issuer, rule)
    if not motivo and (doc is None or doc.transmitido_em is None):
        motivo = recusa_do_municipio(db, issuer, job.ambiente)
    if motivo:
        _bloquear(db, job, motivo, doc)
        return job
    try:
        mat = material_certificado(db, issuer, job.ambiente)
    except Exception as e:  # certificado vencido / inexistente / chave mestra
        _bloquear(db, job, f"Certificado: {e}", doc)
        return job

    if doc is None and _cep_segura_a_nota(db, job):
        return job
    if doc is None:
        try:
            doc = preparar_documento(db, job, issuer, mat)
            db.commit()
        except DpsInvalida as e:
            db.rollback()  # devolve o número
            job = db.get(EmissionJob, job.id)
            _bloquear(db, job, "DPS inválida: " + str(e))
            return job
    elif storage.sha256(storage.read(doc.xml_dps_path)) != doc.xml_dps_sha256:
        _bloquear(db, job, "Hash do XML assinado não confere — arquivo alterado", doc)
        return job

    # Marca o envio ANTES do POST: se o processo cair daqui em diante, o estado vira incerto.
    doc.transmitido_em = utcnow()
    doc.status = "transmitindo"
    db.commit()

    client = _cliente(db, doc, mat, client_factory)
    xml = storage.read(doc.xml_dps_path)
    try:
        res = client.enviar_dps(xml)
    except FalhaTransitoria as e:
        db.rollback()
        doc.transmitido_em = None  # requisição comprovadamente não entregue
        if job.tentativas >= s.max_tentativas_transitorias:
            _bloquear(db, job, f"Falhas transitórias repetidas: {e}", doc)
            return job
        job.status, job.status_motivo = "pendente", f"Falha transitória: {str(e)[:200]}"
        job.next_attempt_at = agora + _backoff(job.tentativas)
        job.lease_owner = job.lease_until = None
        doc.status = "pendente"
        db.commit()
        return job
    except Exception as e:  # qualquer erro inesperado após possível envio → incerto
        db.rollback()
        res = None
        _marcar_incerto(db, job, doc, f"Erro após envio: {type(e).__name__}", agora)
        return job
    aplicar_resultado(db, job, doc, res, client, agora)
    return job


def _cep_segura_a_nota(db: Session, job: EmissionJob) -> bool:
    """Confere o CEP do tomador antes de montar a DPS. True: a nota ficou bloqueada com o aviso (uma vez só por
    CEP: reprocessada e aprovada sem corrigir, segue como está e a SEFIN decide)."""
    from . import cep_tomador
    cliente = job.snapshot.get("customer") or {}
    cust = db.get(Customer, job.customer_id) if job.customer_id else None
    if (not cep_tomador.deve_conferir(job.ambiente) or cust is None or job.snapshot.get("cep_avisado") == cliente.get("cep")
            or any(cliente.get(k) != getattr(cust, k) for k in ("cep", "municipio_ibge", "logradouro", "bairro"))):
        return False  # endereço da nota diferente do cadastro: não mistura os dois
    novo, aviso = cep_tomador.conferir(db, cust)
    if novo:
        job.snapshot = job.snapshot | {"customer": cliente | {"cep": novo}}
        db.commit()
    if not aviso:
        return False
    job.snapshot = job.snapshot | {"cep_avisado": cliente["cep"]}
    _bloquear(db, job, aviso)
    return True


def _marcar_incerto(db: Session, job: EmissionJob, doc: FiscalDocument, motivo: str, agora: dt.datetime | None = None):
    job.status, job.status_motivo = "resultado_incerto", motivo[:600]
    job.next_attempt_at = (agora or utcnow()) + dt.timedelta(minutes=2)
    job.lease_owner = job.lease_until = None
    doc.status = "resultado_incerto"
    audit.registrar(db, "job.resultado_incerto", tenant_id=job.tenant_id, entidade="emission_job", entidade_id=job.id,
                    detalhes={"motivo": motivo, "id_dps": doc.id_dps})
    db.commit()


def _codigos_duplicidade() -> set[str]:
    import os
    extra = {c.strip() for c in os.getenv("SEFIN_CODIGOS_DUPLICIDADE", "").split(",") if c.strip()}
    return {"SIM-DUP"} | extra


def aplicar_resultado(db: Session, job: EmissionJob, doc: FiscalDocument, res, client,
                      agora: dt.datetime | None = None) -> None:
    doc.ultima_resposta = {"tipo": res.tipo, "http": res.http_status, "mensagens": res.mensagens[:20],
                           "bruto": res.bruto} | ({"canal": _canal(doc)} if _canal(doc) else {})
    if res.tipo == "autorizado":
        _autorizar(db, job, doc, res.chave_acesso, res.xml_nfse, res.numero_nfse, client)
        return
    if res.tipo == "incerto":
        _marcar_incerto(db, job, doc, "Resposta ambígua (timeout/erro de servidor) após o envio", agora)
        return
    codigos = {str(m.get("codigo") or m.get("Codigo") or "") for m in res.mensagens if isinstance(m, dict)}
    if codigos & _codigos_duplicidade():
        _marcar_incerto(db, job, doc, "Servidor informou DPS já recebida — consultando situação", agora)
        return
    if NUMERO_JA_USADO in codigos and _ajustar_numeracao(db, job, doc, client):
        return
    job.status = doc.status = "rejeitado"
    job.status_motivo = "; ".join(f"{m.get('codigo') or m.get('Codigo')}: {m.get('descricao') or m.get('Descricao')}"
                                  for m in res.mensagens if isinstance(m, dict))[:600] or "Rejeitada"
    job.lease_owner = job.lease_until = None
    audit.registrar(db, "job.rejeitado", tenant_id=job.tenant_id, entidade="emission_job", entidade_id=job.id,
                    detalhes={"codigos": ",".join(sorted(codigos))})
    db.commit()
    if job.origem == "painel":
        _rejeitada_volta_para_aprovacao(db, job)


# ---- E0014: série e número da DPS já usados (a empresa emitiu fora da Central com a mesma série)
NUMERO_JA_USADO = "E0014"
MAX_AJUSTES_NUMERO = 5   # por nota: evita repetir para sempre
NOTAS_CONFERIDAS = 12    # últimas notas de fora olhadas, para não emitir em duplicidade
PRAZO_AJUSTE_S = 150     # bem abaixo do lease do worker


class _SemCerteza(Exception):
    """A SEFIN não respondeu o necessário: a rejeição segue o caminho normal (alguém confere)."""


def _nota_da_sefin(client, id_dps: str) -> dict | None:
    """Dados da NFS-e gerada por essa DPS, ou None se o número está livre."""
    cons = client.consultar_dps(id_dps)
    if cons.situacao == "nao_encontrada":
        return None
    xml = client.obter_nfse(cons.chave_acesso) if cons.situacao == "encontrada" and cons.chave_acesso else None
    if not xml:
        raise _SemCerteza(cons.detalhe or "nota não disponível para consulta")
    dps = etree.fromstring(xml).find(f".//{{{NS}}}infDPS")
    if dps is None:
        raise _SemCerteza("NFS-e sem a DPS de origem")
    return _resumo_dps(dps) | {"chave": cons.chave_acesso, "xml": xml,
                               "numero": etree.fromstring(xml).findtext(f".//{{{NS}}}nNFSe")}


def _resumo_dps(dps) -> dict:
    toma = dps.find(f"{{{NS}}}toma")
    doc = next((toma.findtext(f"{{{NS}}}{t}") for t in ("CNPJ", "CPF", "NIF") if toma.findtext(f"{{{NS}}}{t}")),
               None) if toma is not None else None
    return {"emissao": dps.findtext(f"{{{NS}}}dhEmi"), "competencia": (dps.findtext(f"{{{NS}}}dCompet") or "")[:7],
            "valor": Decimal(dps.findtext(f".//{{{NS}}}vServPrest/{{{NS}}}vServ") or "0"), "tomador": doc}


def _ultimo_numero_usado(client, prefixo: str, usado: int, prazo: float) -> int:
    """Último número já usado na série, a partir de um que se sabe usado (saltos crescentes e depois bisseção)."""
    def livre(n: int) -> bool:
        if time.monotonic() > prazo:
            raise _SemCerteza("tempo esgotado procurando o próximo número livre")
        c = client.consultar_dps(f"{prefixo}{n:015d}")
        if c.situacao not in ("encontrada", "nao_encontrada"):
            raise _SemCerteza(c.detalhe or "consulta indisponível")
        return c.situacao == "nao_encontrada"

    while True:
        salto = 1
        while not livre(usado + salto):
            usado, salto = usado + salto, salto * 2
        alto = usado + salto
        while alto - usado > 1:
            meio = (usado + alto) // 2
            if livre(meio):
                alto = meio
            else:
                usado = meio
        # buraco na numeração (número pulado lá fora): se algum dos seguintes já saiu, continua depois dele
        depois = next((n for n in (usado + 4, usado + 3, usado + 2) if not livre(n)), None)
        if depois is None:
            return usado
        usado = depois


def _ajustar_numeracao(db: Session, job: EmissionJob, doc: FiscalDocument, client) -> bool:
    """O número desta DPS já virou NFS-e. True quando resolvido:
    - é esta mesma nota (a resposta do envio anterior se perdeu) → autorizada com a chave que a SEFIN tem;
    - é outra nota → a sequência passa do último número usado e a nota volta para a fila com o número seguinte, já
      aprovada como estava; se uma das notas de fora é do mesmo tomador e competência, espera a aprovação manual."""
    ajustes = [d for d in db.scalars(select(FiscalDocument).where(FiscalDocument.job_id == job.id,
                                                                  FiscalDocument.status == "rejeitado"))
               if NUMERO_JA_USADO in str((d.ultima_resposta or {}).get("mensagens"))]
    if len(ajustes) >= MAX_AJUSTES_NUMERO:
        return False
    prazo = time.monotonic() + PRAZO_AJUSTE_S
    prefixo, numero = doc.id_dps[:-15], int(doc.numero_dps)
    try:
        nota = _nota_da_sefin(client, doc.id_dps)
        if nota is None:
            return False
        minha = _resumo_dps(etree.fromstring(storage.read(doc.xml_dps_path)).find(f".//{{{NS}}}infDPS"))
        if all(nota[k] == minha[k] for k in minha):
            _autorizar(db, job, doc, nota["chave"], nota["xml"], nota["numero"], client)
            return True
        ultimo = _ultimo_numero_usado(client, prefixo, numero, prazo)
        repetida = None
        for n in range(ultimo, max(0, ultimo - NOTAS_CONFERIDAS), -1):
            if time.monotonic() > prazo:
                raise _SemCerteza("tempo esgotado conferindo as notas anteriores")
            x = nota if n == numero else _nota_da_sefin(client, f"{prefixo}{n:015d}")
            if x and x["tomador"] == minha["tomador"] and x["competencia"] == minha["competencia"]:
                repetida = x
                break
    except Exception as e:  # noqa: BLE001 — sem certeza, não mexe em nada: a rejeição segue o caminho normal
        log.warning("Numeração da DPS não ajustada (%s): %s", doc.id_dps, e)
        return False
    seq = db.scalar(select(DpsSequence).where(DpsSequence.issuer_id == doc.issuer_id, DpsSequence.ambiente == doc.ambiente,
                                              DpsSequence.serie == doc.serie).with_for_update()
                    .execution_options(populate_existing=True))
    seq.ultimo_numero = max(int(seq.ultimo_numero), ultimo)
    doc.status, job.document_id = "rejeitado", None  # a DPS recusada fica no histórico
    job.lease_owner = job.lease_until = None
    if repetida:
        valor = f"{repetida['valor']:,.2f}".translate(str.maketrans(",.", ".,"))
        aviso = (f"ATENÇÃO: já existe NFS-e nº {repetida['numero']} emitida fora da Central para este tomador nesta "
                 f"competência (R$ {valor}); aprovar gera uma SEGUNDA nota")
        job.status, job.status_motivo = "aguardando_aprovacao", aviso[:600]
        job.aprovado_por = job.aprovado_em = None
        if (job.snapshot or {}).get("painel"):
            job.snapshot = {**job.snapshot, "painel": {**job.snapshot["painel"], "aviso": aviso}}
    else:
        job.status, job.next_attempt_at, job.tentativas = "pendente", utcnow(), 0
        job.status_motivo = (f"O número {numero} da DPS já tinha sido usado fora da Central; numeração ajustada para "
                             f"continuar do {int(seq.ultimo_numero) + 1}")
    audit.registrar(db, "dps.numeracao_ajustada", tenant_id=job.tenant_id, entidade="emission_job", entidade_id=job.id,
                    detalhes={"serie": doc.serie, "numero_recusado": numero, "ultimo_usado": int(seq.ultimo_numero),
                              "possivel_repetida": repetida["chave"] if repetida else None})
    db.commit()
    return True


def _rejeitada_volta_para_aprovacao(db: Session, job: EmissionJob) -> None:
    """Nota executada no painel #9_0 e rejeitada pela Prefeitura/SEFIN: volta para a aprovação de vocês com o
    motivo da rejeição (a DPS rejeitada fica no histórico; ao aprovar, a nova DPS recebe o próximo número)."""
    rejeicao = job.status_motivo or "Rejeitada"
    try:
        reprocessar(db, job)
    except Exception:  # noqa: BLE001 — se não der para refazer, a nota continua rejeitada (Reprocessar na tela)
        db.rollback()
        return
    job.status_motivo = (f"Rejeitada pela Prefeitura/SEFIN: {rejeicao}. " + (job.status_motivo or ""))[:600]
    db.commit()


SEM_CHAVE = "Nota nº {} emitida. A chave nacional e o PDF aparecem aqui assim que o Sistema Nacional os receber"


def _autorizar(db: Session, job: EmissionJob, doc: FiscalDocument, chave: str | None, xml_nfse: bytes | None,
               numero: str | None, client) -> None:
    if xml_nfse is None and chave:
        xml_nfse = _baixar_xml(client, chave)  # sem o XML a nota fica autorizada, e `buscar_xml_pendente` tenta depois
    base = doc.xml_dps_path.rsplit("/", 1)[0]
    if xml_nfse:
        doc.xml_nfse_path = storage.write_new_version(f"{base}/{chave}-nfse.xml", xml_nfse)
        if not numero:
            try:
                numero = etree.fromstring(xml_nfse).findtext(f".//{{{NS}}}nNFSe")
            except Exception:
                numero = None
    doc.chave_acesso, doc.numero_nfse = chave, numero
    doc.status = job.status = "autorizado"
    doc.autorizado_em = utcnow()
    job.status_motivo = None if chave else SEM_CHAVE.format(numero)
    job.lease_owner = job.lease_until = None
    audit.registrar(db, "job.autorizado", tenant_id=job.tenant_id, entidade="emission_job", entidade_id=job.id,
                    detalhes={"chave": chave, "ambiente": job.ambiente})
    # e-mail ao tomador só quando o usuário clica em "Enviar por e-mail" (Michael, 28/11/2026)
    db.commit()
    _guardar_danfse(db, doc)


def _baixar_xml(client, chave: str) -> bytes | None:
    try:
        return client.obter_nfse(chave)
    except Exception as e:  # noqa: BLE001
        log.warning("XML da NFS-e %s não disponível agora: %s", chave, type(e).__name__)
        return None


def buscar_xml_pendente(db: Session, client_factory: ClientFactory | None = None,
                        agora: dt.datetime | None = None) -> int:
    """NFS-e autorizada cujo XML não veio na hora: busca de novo (10 min depois, e cada vez mais espaçado, por 30 dias)
    para completar número, XML e PDF."""
    agora = agora or utcnow()
    from ..fiscal.dfe import pausa_geral
    if pausa_geral(db):
        return 0
    faltam = [d.id for d in db.scalars(select(FiscalDocument).where(
        FiscalDocument.status.in_(("autorizado", "cancelado")), FiscalDocument.xml_nfse_path.is_(None),
        or_(FiscalDocument.chave_acesso.is_not(None), FiscalDocument.numero_nfse.is_not(None)),
        FiscalDocument.autorizado_em > agora - dt.timedelta(days=30))
        .order_by(FiscalDocument.updated_at).limit(100))
        if d.updated_at <= agora - max(dt.timedelta(minutes=10), (agora - d.autorizado_em) / 4)][:5]
    n = 0
    for did in faltam:
        doc = db.get(FiscalDocument, did)
        xml = None
        try:
            mat = material_certificado(db, db.get(Issuer, doc.issuer_id), doc.ambiente)
            client = _cliente(db, doc, mat, client_factory)
            if doc.chave_acesso is None:  # Guarulhos: a nota sai com número e a chave nacional chega depois
                chave, xml = client.nota_nacional(doc.numero_nfse, doc.valor_servico, doc.tomador_documento)
                if xml:
                    doc.chave_acesso = chave
                    db.get(EmissionJob, doc.job_id).status_motivo = None
            else:
                xml = _baixar_xml(client, doc.chave_acesso)
            if xml:
                numero = etree.fromstring(xml).findtext(f".//{{{NS}}}nNFSe")
                base = doc.xml_dps_path.rsplit("/", 1)[0]
                doc.xml_nfse_path = storage.write_new_version(f"{base}/{doc.chave_acesso}-nfse.xml", xml)
                doc.numero_nfse = doc.numero_nfse or numero
                audit.registrar(db, "documento.xml_recuperado", tenant_id=doc.tenant_id, entidade="fiscal_document",
                                entidade_id=doc.id)
        except Exception as e:  # noqa: BLE001 — certificado vencido, XML ilegível: tenta mais tarde
            db.rollback()
            xml = None
            log.warning("XML do documento %s não recuperado: %s", did, type(e).__name__)
        doc.updated_at = agora
        db.commit()
        if xml:
            n += 1
            _guardar_danfse(db, doc)
    return n


class DanfseIndisponivel(Exception):
    """O ADN não entregou o DANFSe oficial agora (ainda não gerado, fora do ar etc.)."""


def _guardar_danfse(db: Session, doc: FiscalDocument) -> None:
    """Deixa o PDF da nota guardado no servidor junto do XML. A situação da nota já está gravada: se o PDF não sair,
    nada muda na nota, e ele é gerado quando alguém abrir."""
    did = doc.id
    try:
        obter_danfse(db, doc)
        db.commit()
    except Exception as e:  # noqa: BLE001
        db.rollback()
        log.warning("DANFSe do documento %s não foi guardado agora: %s", did, type(e).__name__)


def obter_danfse(db: Session, doc: FiscalDocument) -> str:
    """DANFSe v2.0 gerado pela Central a partir do XML da NFS-e autorizada, conforme a NT SE/CGNFS-e 008/2026
    (a API nacional que gerava o PDF foi suspensa em 03/08/2026). Guarda e devolve o caminho no storage.
    Levanta DanfseIndisponivel quando falta o XML da NFS-e; não faz commit."""
    from ..fiscal import danfse
    if doc.danfse_path and storage.exists(doc.danfse_path):
        return doc.danfse_path
    if not (doc.xml_nfse_path and storage.exists(doc.xml_nfse_path)):
        raise DanfseIndisponivel("XML da NFS-e não está guardado")
    nomes = {}
    for m in (db.get(Issuer, doc.issuer_id), db.get(Customer, doc.customer_id) if doc.customer_id else None):
        if m is not None and m.municipio_ibge and m.municipio_nome:
            nomes[m.municipio_ibge] = m.municipio_nome
    try:
        pdf = danfse.gerar(storage.read(doc.xml_nfse_path), municipios=nomes, cancelada=doc.status == "cancelado",
                           simulado=doc.ambiente == "simulado")
    except danfse.DanfseErro as e:
        raise DanfseIndisponivel(str(e)) from None
    base = doc.xml_dps_path.rsplit("/", 1)[0]
    doc.danfse_path = storage.write_new_version(f"{base}/{doc.chave_acesso}-danfse.pdf", pdf)
    audit.registrar(db, "documento.danfse_gerado", tenant_id=doc.tenant_id, entidade="fiscal_document", entidade_id=doc.id,
                    detalhes={"padrao": "NT 008/2026 v1.02"})
    return doc.danfse_path


def enfileirar_email(db: Session, doc: FiscalDocument, cust: dict, envio: str = "1") -> bool:
    """Somente para nota autorizada, a pedido do usuário. Idempotente pela chave (documento, envio):
    o mesmo clique repetido não duplica; um novo envio explícito usa outro número."""
    if doc.status != "autorizado":
        return False
    dest = [e.strip() for e in ([cust.get("email")] + (cust.get("emails_copia") or "").split(",")) if e and e.strip()]
    if not dest:
        return False
    db.execute(pg_insert(EmailJob).values(
        id=uuid.uuid4(), tenant_id=doc.tenant_id, document_id=doc.id, destinatarios=",".join(dest)[:800],
        idempotency_key=f"{doc.id}:envio:{envio}", status="pendente", next_attempt_at=utcnow(),
    ).on_conflict_do_nothing(index_elements=["idempotency_key"]))
    return True


def resolver_incerto(db: Session, client_factory: ClientFactory | None = None, worker: str = WORKER_ID,
                     agora: dt.datetime | None = None) -> EmissionJob | None:
    agora = agora or utcnow()
    from ..fiscal.dfe import pausa_geral
    if pausa_geral(db):
        return None
    job = _claim(db, "resultado_incerto", agora, worker)
    if not job:
        return None
    jid = job.id
    try:
        return _consultar_incerto(db, job, client_factory, agora)
    except Exception as e:  # noqa: BLE001
        return _erro_inesperado(db, jid, e, agora)


def _consultar_incerto(db: Session, job: EmissionJob, client_factory: ClientFactory | None,
                       agora: dt.datetime) -> EmissionJob:
    s = get_settings()
    issuer = db.get(Issuer, job.issuer_id)
    doc = db.get(FiscalDocument, job.document_id)
    try:
        mat = material_certificado(db, issuer, job.ambiente)
    except Exception as e:
        _bloquear(db, job, f"Certificado (consulta): {e}", doc)
        return job
    client = _cliente(db, doc, mat, client_factory)
    cons = client.consultar_dps(doc.id_dps)
    job.consultas_incerto += 1
    if cons.situacao == "encontrada" and cons.numero_nfse:
        if (cons.valor, cons.tomador) != (doc.valor_servico, doc.tomador_documento):
            _bloquear(db, job, f"O RPS {doc.numero_dps} da série {doc.serie} é de outra nota na prefeitura (nº "
                               f"{cons.numero_nfse}). Revisão manual: confira no portal antes de emitir de novo.", doc)
            return job
        _autorizar(db, job, doc, cons.chave_acesso, cons.xml_nfse, cons.numero_nfse, client)
        return job
    if cons.situacao == "encontrada" and cons.chave_acesso:
        _autorizar(db, job, doc, cons.chave_acesso, None, None, client)
        return job
    if job.consultas_incerto >= s.max_consultas_incerto:
        detalhe = "não localizada" if cons.situacao == "nao_encontrada" else (cons.detalhe or "erro")
        _bloquear(db, job, f"Situação da DPS sem certeza após {job.consultas_incerto} consultas ({detalhe}). "
                           "Revisão manual: consulte no portal antes de reenviar a MESMA DPS.", doc)
        return job
    job.lease_owner = job.lease_until = None
    job.next_attempt_at = agora + dt.timedelta(minutes=2 * job.consultas_incerto)
    db.commit()
    return job


# ============================================================================ eventos (cancelamento)
COD_EVENTO_CANCELAMENTO = "101101"  # e101101 — conferido no XSD pedRegEvento v1.01 (28/11/2026)


def montar_pedido_cancelamento(doc: FiscalDocument, issuer: Issuer, cod_motivo: str, motivo: str, n_ped: int = 1):
    from .dps import tp_amb
    root = etree.Element(f"{{{NS}}}pedRegEvento", nsmap={None: NS})
    root.set("versao", "1.01")
    # Leiaute 1.01 (TSIdPedRegEvt, 59 posições): "PRE" + chave da NFS-e (50) + tipo do evento (6).
    # O XSD não admite mais nPedRegEvento no Id nem como elemento; n_ped mantido só por compatibilidade.
    ident = f"PRE{doc.chave_acesso}{COD_EVENTO_CANCELAMENTO}"
    inf = etree.SubElement(root, f"{{{NS}}}infPedReg")
    inf.set("Id", ident)
    for tag, val in (("tpAmb", tp_amb(doc.ambiente)), ("verAplic", get_settings().ver_aplic),
                     ("dhEvento", utcnow().astimezone(tz()).isoformat(timespec="seconds")),
                     ("CNPJAutor", issuer.cnpj), ("chNFSe", doc.chave_acesso)):
        etree.SubElement(inf, f"{{{NS}}}{tag}").text = val
    ev = etree.SubElement(inf, f"{{{NS}}}e{COD_EVENTO_CANCELAMENTO}")
    etree.SubElement(ev, f"{{{NS}}}xDesc").text = "Cancelamento de NFS-e"
    etree.SubElement(ev, f"{{{NS}}}cMotivo").text = cod_motivo
    etree.SubElement(ev, f"{{{NS}}}xMotivo").text = motivo[:255]
    return root, ident


EVENTO_REENVIOS = 3  # resultado incerto: reenvia o MESMO pedido assinado (mesmo Id) até 3 vezes
EVENTO_ESPERA = dt.timedelta(minutes=5)


def evento_esgotado(ev: FiscalEvent) -> bool:
    """Pedido sem resposta depois de todos os reenvios: a Central parou de tentar e o usuário pode pedir de novo."""
    return ev.status == "resultado_incerto" and int((ev.resposta or {}).get("envios") or 1) >= EVENTO_REENVIOS


def processar_evento(db: Session, client_factory: ClientFactory | None = None,
                     agora: dt.datetime | None = None) -> FiscalEvent | None:
    agora = agora or utcnow()
    db.expire_all()
    ev = db.scalar(select(FiscalEvent).where(or_(
        FiscalEvent.status == "pendente",
        and_(FiscalEvent.status == "resultado_incerto", FiscalEvent.updated_at <= agora - EVENTO_ESPERA,
             func.coalesce(FiscalEvent.resposta["envios"].as_integer(), 1) < EVENTO_REENVIOS)))
                   .order_by(FiscalEvent.created_at).limit(1).with_for_update(skip_locked=True))
    if not ev:
        return None
    eid = ev.id
    try:
        return _enviar_evento(db, ev, client_factory)
    except Exception as e:  # noqa: BLE001 — não se sabe se o evento saiu: fica incerto e é reenviado, sem parar a fila
        db.rollback()
        db.expire_all()
        log.exception("Erro inesperado no evento %s", eid)
        ev = db.get(FiscalEvent, eid)
        ev.status = "resultado_incerto"
        ev.resposta = {**(ev.resposta or {}), "envios": int((ev.resposta or {}).get("envios") or 1),
                       "erro": f"{type(e).__name__}: {str(e)[:200]}"}
        db.commit()
        return ev


def _enviar_evento(db: Session, ev: FiscalEvent, client_factory: ClientFactory | None) -> FiscalEvent:
    doc = db.get(FiscalDocument, ev.document_id)
    issuer = db.get(Issuer, doc.issuer_id)
    job = db.get(EmissionJob, doc.job_id)
    if doc.status != "autorizado" or not doc.chave_acesso:
        ev.status, ev.resposta = "rejeitado", {"erro": "Documento não está autorizado"}
        db.commit()
        return ev
    if job.ambiente != issuer.ambiente:
        ev.status, ev.resposta = "rejeitado", {"erro": "Ambiente do documento difere do emissor"}
        db.commit()
        return ev
    base = doc.xml_dps_path.rsplit("/", 1)[0]
    envios = int((ev.resposta or {}).get("envios") or 0)
    try:
        mat = material_certificado(db, issuer, doc.ambiente)
        if ev.xml_pedido_path and storage.exists(ev.xml_pedido_path):
            assinado = storage.read(ev.xml_pedido_path)  # reenvio: o mesmo pedido, nunca um segundo pedido
        else:
            if _canal(doc) == guarulhos.CANAL:
                xml, ident = guarulhos.montar_cancelamento(doc.chave_acesso, _dict_issuer(issuer), ev.codigo_motivo or "9")
            else:
                xml, ident = montar_pedido_cancelamento(doc, issuer, ev.codigo_motivo or "9", ev.motivo)
            assinado = assinar(xml, ident, mat, prefeitura=_canal(doc) in (prefeitura_cg.CANAL, guarulhos.CANAL))
            erros = guarulhos.validar_xsd(assinado) if _canal(doc) == guarulhos.CANAL else []
            if erros:
                raise ValueError("XSD da prefeitura de Guarulhos: " + "; ".join(erros[:3]))
            assinado = serializar(assinado)
            ev.xml_pedido_path = storage.write_once(f"{base}/{doc.chave_acesso}-ped-canc-{ev.id.hex[:8]}.xml", assinado)
    except Exception as e:
        ev.status, ev.resposta = "rejeitado", {"erro": str(e)[:300]}
        db.commit()
        return ev
    reenvio = envios > 0 or bool((ev.resposta or {}).get("reaberto"))
    ev.resposta = {**(ev.resposta or {}), "envios": envios + 1}
    db.commit()
    client = _cliente(db, doc, mat, client_factory)
    try:
        res = client.registrar_evento(doc.chave_acesso, assinado)
    except Exception as e:  # noqa: BLE001 — rede: não se sabe se o Sistema Nacional recebeu
        from .sefin import Resultado
        res = Resultado("incerto", mensagens=[{"codigo": "REDE", "descricao": f"{type(e).__name__}: {str(e)[:200]}"}])
    if res.tipo != "autorizado" and (reenvio or envios + 1 >= EVENTO_REENVIOS):
        # um envio anterior pode ter sido registrado sem a resposta chegar: confere antes de dar como recusado
        try:
            xml_ev = client.consultar_evento(doc.chave_acesso, COD_EVENTO_CANCELAMENTO)
        except Exception:  # noqa: BLE001
            xml_ev = None
        if xml_ev:
            from .sefin import Resultado
            res = Resultado("autorizado", chave_acesso=doc.chave_acesso, xml_nfse=xml_ev, mensagens=[
                {"codigo": "CONSULTA", "descricao": "Cancelamento confirmado por consulta"}])
    ev.resposta = {"tipo": res.tipo, "mensagens": res.mensagens[:20], "bruto": res.bruto, "envios": envios + 1}
    if res.tipo == "autorizado":
        ev.status = "registrado"
        if res.xml_nfse:
            ev.xml_evento_path = storage.write_new_version(f"{base}/{doc.chave_acesso}-evento-canc-{ev.id.hex[:8]}.xml", res.xml_nfse)
        doc.status = job.status = "cancelado"
        doc.danfse_path = None  # o DANFSe é refeito com a marca d'água CANCELADA (NT 008, 2.5.1)
        doc.cancelado_em = utcnow()
        db.execute(update(EmailJob).where(EmailJob.document_id == doc.id, EmailJob.status == "pendente")
                   .values(status="cancelado"))
        audit.registrar(db, "nfse.cancelada", tenant_id=doc.tenant_id, entidade="fiscal_document", entidade_id=doc.id)
    elif res.tipo == "incerto":
        ev.status = "resultado_incerto"
    else:
        ev.status = "rejeitado"
    db.commit()
    if doc.status == "cancelado":
        _guardar_danfse(db, doc)
    return ev


# ============================================================================ ações manuais
class AcaoInvalida(ValueError):
    pass


def aprovar(db: Session, job: EmissionJob, user_id, role: str) -> None:
    if job.status not in ("aguardando_aprovacao", "rascunho"):
        raise AcaoInvalida("Somente jobs aguardando aprovação/rascunho podem ser aprovados")
    if job.ambiente == "producao" and role != "admin":
        raise AcaoInvalida("Aprovação em produção exige perfil administrador")
    erros = validar_para(job.snapshot, job.ambiente) if job.modelo == "NFSE" else []
    if erros:
        raise AcaoInvalida("Cadastro incompleto: " + "; ".join(erros))
    recusa = recusa_do_municipio(db, db.get(Issuer, job.issuer_id), job.ambiente) if job.modelo == "NFSE" else None
    if recusa:
        raise AcaoInvalida(recusa)
    job.status, job.status_motivo = "pendente", None
    job.aprovado_por, job.aprovado_em = user_id, utcnow()
    job.next_attempt_at = utcnow()
    if job.agendado_para > utcnow() and job.origem != "recorrente":
        job.agendado_para = utcnow()


def _so_nfse(job: EmissionJob) -> None:
    if job.modelo != "NFSE":
        raise AcaoInvalida("Ação disponível só para NFS-e; o documento DF-e desta emissão é tratado em Documentos")


def descartar(db: Session, job: EmissionJob) -> None:
    if job.modelo != "NFSE":
        from . import programacao_dfe, venda_painel
        # venda do painel recusada pela SEFAZ (ou parada antes do envio): nenhuma NF-e existe, dá para desistir daqui
        solta = (venda_painel.do_painel(job) and job.status in ("bloqueado", "rejeitado")
                 and job.document_id and programacao_dfe.liberar_documento(db, job))
        if job.document_id and not solta:
            raise AcaoInvalida("O documento DF-e já foi criado: trate-o em Documentos (descartar/cancelar lá)")
    elif job.document_id and job.status != "rejeitado":  # rejeição definitiva da SEFIN: nenhuma NFS-e foi gerada
        doc = db.get(FiscalDocument, job.document_id)
        if doc and doc.transmitido_em is not None:
            raise AcaoInvalida("Documento já transmitido: use consulta/cancelamento fiscal, não descarte local")
    if job.status not in ("rascunho", "aguardando_aprovacao", "bloqueado", "pendente", "rejeitado"):
        raise AcaoInvalida(f"Não é possível descartar job em '{job.status}'")
    job.status, job.status_motivo = "cancelado", DESCARTADO


DESCARTADO = "Descartado pelo usuário (sem efeito fiscal)"


def reprogramar(db: Session, job: EmissionJob) -> None:
    """Libera a competência de um job recorrente descartado para o agendador gerá-la de novo.

    Só vale para job descartado (cancelado sem efeito fiscal). O novo job usa a configuração atual da
    programação (dia, hora, valor); se o horário já passou, entra como atrasado e pede aprovação.
    """
    if not job.rule_id:
        raise AcaoInvalida("Só emissões de programação podem ser reprogramadas; para avulsa, faça nova emissão")
    from . import programacao_dfe
    dfe_descartado = programacao_dfe.descartado(db, job)
    if job.status != "cancelado" or not (dfe_descartado or job.status_motivo == DESCARTADO):
        raise AcaoInvalida("Só é possível reprogramar uma emissão descartada")
    if job.liberado:
        raise AcaoInvalida("Esta competência já foi reprogramada")
    if job.document_id and job.modelo != "NFSE" and not dfe_descartado:
        raise AcaoInvalida("Já existe documento DF-e para esta emissão: não é possível reprogramar")
    if job.document_id and job.modelo == "NFSE":
        doc = db.get(FiscalDocument, job.document_id)
        if doc and doc.status in ("autorizado", "cancelado", "resultado_incerto", "transmitindo"):
            raise AcaoInvalida("Já existe NFS-e para esta emissão: não é possível reprogramar")
    ativo = db.scalar(select(EmissionJob.id).where(
        EmissionJob.tenant_id == job.tenant_id, EmissionJob.issuer_id == job.issuer_id,
        EmissionJob.ambiente == job.ambiente, EmissionJob.rule_id == job.rule_id,
        EmissionJob.competencia == job.competencia, EmissionJob.liberado.is_(False), EmissionJob.id != job.id))
    if ativo:
        raise AcaoInvalida("Já existe outra emissão desta programação para a competência")
    rule = db.get(RecurrenceRule, job.rule_id)
    if rule is None or rule.status != "ativa":
        raise AcaoInvalida("A programação não está ativa")
    job.liberado = True
    job.status_motivo = DESCARTADO + " — competência reprogramada"


def _ocorrencia_do_job(db: Session, rule: RecurrenceRule, issuer: Issuer, job: EmissionJob):
    """Ocorrência da competência do job. A data agendada não serve: a nota adiada para o mês seguinte, ou gerada à
    mão, pegaria o valor e a exceção de outro mês."""
    ano, mes = job.competencia.year, job.competencia.month
    if rule.competencia_ref == "anterior":
        ano, mes = (ano + 1, 1) if mes == 12 else (ano, mes + 1)
    return ocorrencias_regra(db, rule, issuer, ano, mes)


def _dados_atuais(db: Session, job: EmissionJob):
    """Cadastro atual do job (emissor, tomador, serviço, valor) para refazer ou conferir a nota."""
    issuer = db.get(Issuer, job.issuer_id)
    if job.rule_id:
        rule = db.get(RecurrenceRule, job.rule_id)
        oc = _ocorrencia_do_job(db, rule, issuer, job)
        cust, serv = rule.customer, rule.service
        valor = oc.valor if oc else job.valor
        desc = (oc.descricao_extra if oc else None) or rule.descricao_complementar
        data_em = oc.data if oc else job.agendado_para.astimezone(tz()).date()
    else:
        cust = db.get(Customer, job.customer_id) if job.customer_id else None
        serv = db.get(ServiceProfile, uuid.UUID(job.snapshot["service"]["id"]))
        valor, desc, data_em = job.valor, job.snapshot.get("descricao_extra"), utcnow().astimezone(tz()).date()
    return issuer, cust, serv, valor, desc, data_em


ONDE = {
    "emissor": "Cadastros › Emissores",
    "tomador": "Cadastros › Tomadores",
    "servico": "Cadastros › Serviços (NFS-e)",
    "nota": "a própria nota: descarte e crie de novo com o valor certo",
    "prefeitura": "sistema da prefeitura, fora da Central",
}


def _onde(msg: str) -> str:
    m = msg.lower()
    if "perfil de serviço" in m:
        return "servico"
    if "tomador" in m:
        return "tomador"
    if "valor do serviço" in m:
        return "nota"
    if "emissor" in m or "simples nacional" in m or "me/epp" in m:
        return "emissor"
    return "servico"


def diagnosticar(db: Session, snapshot: dict, job: EmissionJob, ambiente: str) -> list[dict]:
    """Pendências da nota com o lugar onde corrigir (emissor, tomador, serviço, a própria nota ou a prefeitura)."""
    ids = {"emissor": str(job.issuer_id), "tomador": str(job.customer_id) if job.customer_id else None,
           "servico": (snapshot.get("service") or {}).get("id"), "nota": str(job.id)}
    out = []
    for e in validar_para(snapshot, ambiente):
        onde = _onde(e)
        out.append({"mensagem": e, "onde": onde, "onde_rotulo": ONDE[onde], "id": ids[onde]})
    recusa = recusa_do_municipio(db, db.get(Issuer, job.issuer_id), ambiente)
    if recusa:
        out.append({"mensagem": recusa, "onde": "prefeitura", "onde_rotulo": ONDE["prefeitura"], "id": None})
    return out


def corrigir_formatacao(db: Session, issuer: Issuer, cust: Customer | None) -> list[str]:
    """Tira máscara de telefone, CEP e CPF/CNPJ do emissor e do tomador (o XSD só aceita dígitos).
    Correção segura: o valor continua o mesmo, só sai a pontuação."""
    from ..security import limpar_documento, limpar_telefone
    feitas: list[str] = []

    def _ajustar(obj, campo, novo, rotulo, onde):
        velho = getattr(obj, campo)
        if velho and novo != velho:
            setattr(obj, campo, novo)
            feitas.append(f"{rotulo} do {onde} sem pontuação: {velho} → {novo}")

    for obj, onde in ((issuer, "emissor"), (cust, "tomador")):
        if obj is None:
            continue
        _ajustar(obj, "telefone", limpar_telefone(obj.telefone), "Telefone", onde)
        if onde == "emissor" or getattr(obj, "tipo_documento", None) != "EXTERIOR":
            _ajustar(obj, "cep", limpar_documento(obj.cep) or None, "CEP", onde)
    if cust is not None and cust.tipo_documento in ("CPF", "CNPJ") and cust.documento:
        _ajustar(cust, "documento", limpar_documento(cust.documento), cust.tipo_documento, "tomador")
    if feitas:
        audit.registrar(db, "cadastro.formatacao_corrigida", tenant_id=issuer.tenant_id, entidade="issuer",
                        entidade_id=issuer.id, detalhes={"correcoes": feitas})
    return feitas


def corrigir_cadastro(db: Session, issuer: Issuer, serv: ServiceProfile) -> list[str]:
    """Correções que têm uma única resposta certa a partir de dado oficial; o resto fica para o usuário.
    Nunca completa código com zero nem escolhe entre várias opções."""
    from ..fiscal import amarracao, lista_servicos
    feitas: list[str] = []
    ctn, ctm = serv.codigo_trib_nacional, serv.codigo_trib_municipal
    if ctm and issuer.op_simples_nacional == "2":
        serv.codigo_trib_municipal = None
        feitas.append(f"Código municipal {ctm} retirado do serviço: emissor MEI não informa código municipal (E0313)")
    elif ctm == amarracao.SEM_DESDOBRO:
        serv.codigo_trib_municipal = None
        feitas.append("Código municipal 000 (sem desdobro) retirado do serviço: ele não vai na nota")
    elif ctn and issuer.op_simples_nacional != "2":
        lista = amarracao.codigos_municipais(db, serv.municipio_incidencia_ibge or issuer.municipio_ibge, ctn)
        if lista is not None:
            validos = [c["codigo"] for c in lista if c["codigo"] != amarracao.SEM_DESDOBRO]
            if ctm not in validos and len(validos) == 1:
                serv.codigo_trib_municipal = validos[0]
                feitas.append(f"Código municipal {'trocado de ' + ctm + ' para' if ctm else 'preenchido com'} "
                              f"{validos[0]}, o único que o município administra para o cTribNac {ctn} (ADN)")
            elif ctm and not validos:
                serv.codigo_trib_municipal = None
                feitas.append(f"Código municipal {ctm} retirado: o município não tem desdobro para o cTribNac {ctn} (ADN)")
    if issuer.op_simples_nacional == "2":  # MEI: regras E0583, E0600 e E0676 têm uma única resposta
        if serv.iss_retido:
            serv.iss_retido = False
            feitas.append("Retenção do ISS desmarcada no serviço: emissor MEI não pode ter ISS retido (E0583)")
        if serv.retencoes:
            serv.retencoes = {}
            feitas.append("Retenções federais apagadas do serviço: emissor MEI não informa tributos federais (E0676)")
    if ctn and lista_servicos.servico(ctn):
        nbs = [n["codigo"] for n in lista_servicos.nbs_correlatas(ctn)]
        if len(nbs) == 1 and serv.nbs != nbs[0]:
            feitas.append(f"NBS {'trocada de ' + serv.nbs + ' para' if serv.nbs else 'preenchida com'} {nbs[0]}, "
                          f"a única ligada ao cTribNac {ctn} no Anexo VIII")
            serv.nbs = nbs[0]
    if feitas:
        serv.versao += 1
        serv.revisado_por = serv.revisado_em = None  # alteração exige nova revisão fiscal
        audit.registrar(db, "servico.corrigido_automaticamente", tenant_id=serv.tenant_id, entidade="service",
                        entidade_id=serv.id, detalhes={"correcoes": feitas})
    return feitas


def reprocessar(db: Session, job: EmissionJob) -> dict:
    """Bloqueado sem documento → aplica as correções seguras, refaz o snapshot com o cadastro atual e confere.
    Sem pendências volta para aprovação; com pendências fica bloqueado dizendo onde corrigir.
    Bloqueado com documento → volta para consulta (resultado_incerto), sem novo número.
    Rejeitado pela SEFIN (rejeição definitiva, nenhuma NFS-e gerada) → a DPS rejeitada fica guardada como
    histórico e o job segue como o bloqueado sem documento; a nova DPS recebe o próximo número."""
    if job.modelo != "NFSE":
        return _reprocessar_dfe(db, job)
    if job.status not in ("bloqueado", "rejeitado"):
        raise AcaoInvalida("Somente notas bloqueadas ou rejeitadas podem ser reprocessadas")
    correcao_emissor: list[str] = []
    if job.status == "rejeitado":
        issuer_rej = db.get(Issuer, job.issuer_id)
        if "E0120" in (job.status_motivo or "") and issuer_rej.enviar_im_prestador:
            issuer_rej.enviar_im_prestador = False
            correcao_emissor.append("Envio da IM do prestador desligado no emissor: a SEFIN rejeitou com E0120 "
                                    "(IM sem informações complementares no CNC NFS-e do município)")
            audit.registrar(db, "emissor.corrigido_automaticamente", tenant_id=issuer_rej.tenant_id, entidade="issuer",
                            entidade_id=issuer_rej.id, detalhes={"correcoes": correcao_emissor})
        job.document_id = None  # o documento rejeitado continua no banco (status rejeitado) para auditoria
    elif job.document_id:
        job.status, job.status_motivo = "resultado_incerto", "Reprocessamento manual: consultar situação"
        job.consultas_incerto = 0
        job.next_attempt_at = utcnow()
        return {"correcoes": [], "pendencias": []}
    issuer, cust, serv, valor, desc, data_em = _dados_atuais(db, job)
    correcoes = correcao_emissor + corrigir_formatacao(db, issuer, cust) + corrigir_cadastro(db, issuer, serv)
    db.flush()
    painel, cep_avisado = (job.snapshot or {}).get("painel"), (job.snapshot or {}).get("cep_avisado")
    job.snapshot = montar_snapshot(issuer, cust, serv, valor, job.competencia, data_em, desc)
    if cep_avisado:
        job.snapshot["cep_avisado"] = cep_avisado
    if painel:  # nota executada no painel #9_0: a marca é o que impede a rotina de criar a nota de novo
        job.snapshot["painel"] = painel
    job.valor = Decimal(valor)
    job.ambiente = issuer.ambiente
    job.tentativas = 0
    pend = diagnosticar(db, job.snapshot, job, job.ambiente)
    if pend:
        job.status = "bloqueado"
        job.status_motivo = ("Reprocessada com pendências. Corrija e reprocesse de novo: "
                             + "; ".join(f"{p['mensagem']} (em {p['onde_rotulo']})" for p in pend))[:600]
    else:
        job.status, job.status_motivo = "aguardando_aprovacao", "Reprocessado — confira e aprove"
    _manter_aviso(job)
    return {"correcoes": correcoes, "pendencias": pend}


def _manter_aviso(job: EmissionJob) -> None:
    """Segunda via pedida pelo painel: o aviso de nota já emitida/cancelada não some ao reprocessar ou trocar o serviço."""
    aviso = ((job.snapshot or {}).get("painel") or {}).get("aviso")
    if aviso:
        job.status_motivo = "; ".join(x for x in (aviso, job.status_motivo) if x)[:600]


def trocar_servico(db: Session, job: EmissionJob, service_id) -> None:
    """Troca o serviço de uma nota avulsa/do painel ainda não transmitida e devolve para aprovação."""
    _so_nfse(job)
    if job.rule_id:
        raise AcaoInvalida("Nota de programação: troque o serviço na programação e reprocesse")
    if job.status not in ("aguardando_aprovacao", "rascunho", "bloqueado", "rejeitado"):
        raise AcaoInvalida(f"Não é possível trocar o serviço de uma nota em '{job.status}'")
    if job.document_id and job.status != "rejeitado":
        raise AcaoInvalida("A DPS desta nota já foi gerada: o serviço não pode mais ser trocado")
    serv = db.get(ServiceProfile, service_id)
    if serv is None or serv.issuer_id != job.issuer_id or serv.tenant_id != job.tenant_id or not serv.ativo:
        raise AcaoInvalida("O serviço escolhido não está entre os serviços ativos do emissor")
    issuer, cust, _, valor, desc, data_em = _dados_atuais(db, job)
    painel = (job.snapshot or {}).get("painel")
    job.document_id = None  # rejeitada: a DPS rejeitada continua no banco como histórico
    job.snapshot = montar_snapshot(issuer, cust, serv, valor, job.competencia, data_em, desc)
    if painel:
        job.snapshot["painel"] = painel
    job.ambiente, job.tentativas = issuer.ambiente, 0
    job.aprovado_por = job.aprovado_em = None
    pend = diagnosticar(db, job.snapshot, job, job.ambiente)
    if pend:
        job.status = "bloqueado"
        job.status_motivo = (f"Serviço trocado para {serv.nome}, com pendências: "
                             + "; ".join(f"{p['mensagem']} (em {p['onde_rotulo']})" for p in pend))[:600]
    else:
        job.status, job.status_motivo = "aguardando_aprovacao", f"Serviço trocado para {serv.nome}: confira e aprove"[:600]
    _manter_aviso(job)


def _reprocessar_dfe(db: Session, job: EmissionJob) -> dict:
    """DF-e bloqueado antes de criar o documento: refaz o snapshot com a programação atual e pede aprovação."""
    from . import programacao_dfe
    from ..fiscal.adapters.base import BloqueioFiscal
    if job.status not in ("bloqueado", "rejeitado"):
        raise AcaoInvalida("Somente emissões bloqueadas ou rejeitadas podem ser reprocessadas")
    if job.document_id and not programacao_dfe.liberar_documento(db, job):
        raise AcaoInvalida("O documento desta emissão pode ter sido recebido pela SEFAZ: trate-o em Documentos")
    issuer = db.get(Issuer, job.issuer_id)
    rule = db.get(RecurrenceRule, job.rule_id) if job.rule_id else None
    if rule is None:
        from . import venda_painel
        if venda_painel.do_painel(job):
            return venda_painel.refazer(db, job)
        raise AcaoInvalida("Emissão sem programação")
    oc = _ocorrencia_do_job(db, rule, issuer, job)
    if oc is None:
        raise AcaoInvalida("A programação não tem mais ocorrência nesse mês")
    job.snapshot = programacao_dfe.snapshot(rule, issuer, rule.customer, oc)
    job.valor, job.ambiente, job.tentativas = Decimal(oc.valor), issuer.ambiente, 0
    job.aprovado_por = job.aprovado_em = None
    job.status = "bloqueado"
    try:
        programacao_dfe.checar_modelo(db, issuer, job.modelo)
    except BloqueioFiscal as e:
        job.status_motivo = str(e)[:600]
        return {"correcoes": [], "pendencias": [{"mensagem": str(e), "onde": "emissor",
                                                 "onde_rotulo": ONDE["emissor"]}]}
    job.status, job.status_motivo = "aguardando_aprovacao", "Reprocessado — confira e aprove"
    return {"correcoes": [], "pendencias": []}


def conferir(db: Session, job: EmissionJob) -> list[dict]:
    """Pendências que o cadastro atual ainda tem para esta nota (sem alterar nada)."""
    if job.modelo != "NFSE":
        from . import venda_painel
        return venda_painel.pendencias(db, job) if venda_painel.do_painel(job) else []
    issuer, cust, serv, valor, desc, data_em = _dados_atuais(db, job)
    return diagnosticar(db, montar_snapshot(issuer, cust, serv, valor, job.competencia, data_em, desc), job, issuer.ambiente)


def reenviar_mesma_dps(db: Session, job: EmissionJob, role: str) -> None:
    """Admin, após conferir no portal que a DPS NÃO foi registrada."""
    if role != "admin":
        raise AcaoInvalida("Somente administrador")
    _so_nfse(job)
    if job.status != "bloqueado" or not job.document_id:
        raise AcaoInvalida("Disponível apenas para jobs bloqueados que já possuem DPS assinada")
    job.status, job.status_motivo = "pendente", "Reenvio manual da MESMA DPS autorizado"
    job.next_attempt_at = utcnow()
    job.tentativas = 0


def gerar_competencia_manual(db: Session, rule: RecurrenceRule, ano: int, mes: int, user_id) -> EmissionJob:
    """Gera job de um mês de referência passado/futuro SOB DEMANDA (sempre exige aprovação)."""
    issuer = db.get(Issuer, rule.issuer_id)
    oc = ocorrencias_regra(db, rule, issuer, ano, mes)
    if oc is None:
        raise AcaoInvalida("A regra não possui ocorrência nesse mês (vigência)")
    if oc.pulada:
        raise AcaoInvalida("Competência marcada para não emitir (exceção)")
    jid = _criar_job_recorrente(db, rule, issuer, oc, utcnow(), get_settings().tolerancia_atraso_min)
    if not jid:
        raise AcaoInvalida("Já existe job para esta competência")
    job = db.get(EmissionJob, jid)
    if job.status == "pendente":
        job.status = "aguardando_aprovacao"
    job.criado_por = user_id
    job.agendado_para = min(job.agendado_para, utcnow())
    return job


def contar_fila(db: Session) -> dict[str, int]:
    return dict(db.execute(select(EmissionJob.status, func.count()).group_by(EmissionJob.status)).all())
