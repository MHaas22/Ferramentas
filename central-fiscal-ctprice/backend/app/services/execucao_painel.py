"""Execuções da tela Notas do painel #9_0: o analista marca as empresas e executa; a Central emite.

O painel grava o pedido na fila de execuções (config/automacoesExec, tela 'notas'); a rotina lê a fila, passa
o pedido para cá (python -m app.cli painel-execucao <arquivo.json>) e devolve ao painel o que voltar.

Regras (decididas com a CT Price em 17/12/2026):
  - sai NA HORA (sem esperar a programação do dia 19) quando não há nada a conferir: o serviço é certo (o da última
    nota autorizada do mesmo emissor e tomador, ou o único serviço do emissor quando o CNAE do painel o confirma) e o
    valor é o da última nota (se houver); a primeira nota do tomador também sai direto (decisão de 18/12/2026);
  - o único serviço do emissor que o CNAE do painel NÃO confirma espera aprovação, e a nota que saiu sozinha sem essa
    conferência não serve de referência para os meses seguintes (decisão de 22/12/2026);
  - QUALQUER diferença ou problema deixa a nota pendente da aprovação de vocês, com o motivo: valor diferente do da
    última nota, serviço a escolher (ou só sugerido pelo CNAE), cadastro incompleto, certificado, travas de
    produção. Rejeição da Prefeitura/SEFIN também volta para aprovação (ver emission.aplicar_resultado);
  - o mesmo pedido lido de novo nunca cria outra nota (a nota do painel fica gravada no snapshot do job), e nada é
    criado se já houver nota do mesmo emissor e tomador na competência (emitida por outro caminho): o pedido passa a
    acompanhar essa nota, que só se descarta na Central;
  - pedido novo com valor ou tomador corrigido substitui a nota que ainda não foi transmitida;
  - nota DESCARTADA na Central (nunca transmitida) volta a ser criada só quando o analista clica de novo, isto é, com
    um pedido novo pelo conector; reler um pedido antigo nunca a recria (decisão de 22/12/2026);
  - nota JÁ EMITIDA ou CANCELADA na prefeitura, pedida de novo por um clique novo, vira outra emissão que nunca sai
    sozinha: espera a aprovação manual, com o número da NFS-e anterior no motivo (decisão de 22/12/2026);
  - o analista pode DESISTIR, pelo painel, de nota ainda não transmitida: ela é descartada na Central e aquele pedido
    não a cria mais (decisão de 22/12/2026); a que já saiu só se cancela na Central, por evento fiscal;
  - VENDA vira NF-e (modelo 55) e NUNCA sai sozinha: espera a aprovação, ou fica bloqueada com o que falta no
    cadastro (ver venda_painel; decisão de 23/12/2026). Os outros tipos (rurais, máquinas, imóveis) ainda não saem.
"""
from __future__ import annotations

import datetime as dt
import re
import uuid
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import AuditLog, Certificate, Customer, EmissionJob, FiscalDocument, Issuer, ServiceProfile, utcnow
from ..models_fiscal import DfeDocument
from ..security import limpar_documento
from . import audit, venda_painel
from .dps import validar_para
from .emission import (
    DESCARTADO, AcaoInvalida, descartar, montar_snapshot, recusa_do_municipio, travar_competencia, travas, tz,
)
from .numeros import NumeroAmbiguo, ler_numero

ORIGEM = "painel"
DO_LINK = "pedido"  # nota pedida em /pedir-nota: é outra nota, nunca a mensal do painel
ACOMPANHA = "painel.acompanha"  # auditoria: pedido do painel que acompanha nota criada por outro caminho
EMITINDO = {"pendente", "transmitindo", "resultado_incerto", "processando"}
NA_APROVACAO = {"aguardando_aprovacao", "rascunho", "bloqueado", "rejeitado"}


class _Pendente(Exception):
    """A nota não pôde virar emissão: fica pendente com o motivo (a rotina tenta de novo na próxima leitura)."""


def _brl(v) -> str:
    try:
        d = ler_numero(v)
    except NumeroAmbiguo:
        d = None
    if d is None:  # valor ilegível no pedido: mostra como veio, sem derrubar a resposta das outras notas
        return str(v)[:40]
    s = f"{d:,.2f}"
    return "R$ " + s.replace(",", "X").replace(".", ",").replace("X", ".")


def _documento_tomador(n: dict) -> str | None:
    t = str(n.get("tomadores") or n.get("tomador") or "")
    m = re.search(r"(?:CNPJ|CPF)\s*:?\s*([\d./-]{11,18})", t, re.I)
    if m:
        return limpar_documento(m.group(1)) or None
    d = limpar_documento(str(n.get("tomador_cnpj") or ""))
    return d or None


def _cnae(n: dict) -> str | None:
    m = re.search(r"CNAE\s*:?\s*([\d./-]{7,12})", str(n.get("descricao") or ""), re.I)
    d = limpar_documento(m.group(1)) if m else ""
    return d if len(d) == 7 else None


def _competencia(comp: str) -> dt.date:
    try:
        a, m = str(comp).split("-")[:2]
        return dt.date(int(a), int(m), 1)
    except (ValueError, TypeError):
        raise _Pendente(f"competência inválida no pedido ({comp})") from None


def _valor(v) -> Decimal:
    try:
        d = Decimal(str(v)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        raise _Pendente(f"valor inválido no painel ({v})") from None
    if d <= 0:
        raise _Pendente("valor zerado no painel")
    return d


def _descartada(job: EmissionJob) -> bool:
    """Descarte local (nunca virou NFS-e); NFS-e cancelada por evento fiscal não entra aqui."""
    return job.status == "cancelado" and job.status_motivo == DESCARTADO


def _ordem(j: EmissionJob):
    return (not _descartada(j), j.created_at)


def _job_da_nota(db: Session, tenant_id, n: dict, comp: dt.date, pedido_id: str) -> tuple[EmissionJob | None, bool]:
    """(job da nota na competência, se é deste pedido): o criado por este pedido; senão o de outro caminho que ele
    acompanha; senão o mais recente, com os descartados por último (descartar a segunda via não pode esconder a
    NFS-e que já saiu); senão a nota viva do mesmo emissor e tomador, criada por outro caminho."""
    nota_id = str(n.get("id") or "")
    jobs = [j for j in db.scalars(select(EmissionJob).where(EmissionJob.tenant_id == tenant_id,
                                                            EmissionJob.origem == ORIGEM,
                                                            EmissionJob.competencia == comp))
            if ((j.snapshot or {}).get("painel") or {}).get("nota") == nota_id]
    deste = [j for j in jobs if j.snapshot["painel"].get("pedido") == pedido_id]
    if deste:
        return max(deste, key=_ordem), True
    regs = db.scalars(select(AuditLog).where(AuditLog.tenant_id == tenant_id, AuditLog.acao == ACOMPANHA,
                                             AuditLog.detalhes["nota"].as_string() == nota_id,
                                             AuditLog.detalhes["comp"].as_string() == f"{comp:%Y-%m}"))
    seguidos = [(r.detalhes["pedido"], db.get(EmissionJob, uuid.UUID(r.entidade_id))) for r in regs]
    meus = [j for p, j in seguidos if p == pedido_id and j is not None]
    if meus and not _descartada(max(meus, key=_ordem)):
        return max(meus, key=_ordem), True
    todos = jobs + [j for _, j in seguidos if j is not None]
    if meus or not todos:
        outro = _outro_do_cadastro(db, tenant_id, n, comp)
        if outro is not None:
            return outro, bool(meus)
    if meus:
        return max(meus, key=_ordem), True
    return max(todos, key=_ordem, default=None), False


def _outro_do_cadastro(db: Session, tenant_id, n: dict, comp: dt.date) -> EmissionJob | None:
    """_outro_job a partir do CNPJ do emissor e do documento do tomador que vieram do painel (não cadastra nada).
    Venda não acompanha nota de outro caminho: como sempre espera aprovação, basta o aviso (venda_painel.outra_nota)."""
    if n.get("tipo") == "vendas":
        return None
    cnpj, doc = limpar_documento(str(n.get("cnpj") or "")), _documento_tomador(n)
    issuer = db.scalar(select(Issuer).where(Issuer.tenant_id == tenant_id, Issuer.cnpj == cnpj)) if cnpj else None
    cust = db.scalar(select(Customer).where(Customer.tenant_id == tenant_id, Customer.issuer_id == issuer.id,
                                            Customer.documento == doc)) if issuer and doc else None
    return _outro_job(db, issuer, cust, comp) if cust else None


def _acompanhar_outro(db: Session, ctx, job: EmissionJob, nota_id: str, comp: dt.date, pedido_id: str) -> None:
    """Grava (uma vez) que o pedido acompanha a nota de outro caminho: se ela for descartada na Central, reler o
    pedido não pode criar outra."""
    det = {"pedido": pedido_id, "nota": nota_id, "comp": f"{comp:%Y-%m}"}
    ja = db.scalars(select(AuditLog).where(AuditLog.tenant_id == ctx.tenant_id, AuditLog.acao == ACOMPANHA,
                                           AuditLog.entidade_id == str(job.id)))
    if not any(r.detalhes == det for r in ja):
        audit.registrar(db, ACOMPANHA, tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="emission_job",
                        entidade_id=job.id, detalhes=det)


def _outro_job(db: Session, issuer: Issuer, cust: Customer, comp: dt.date) -> EmissionJob | None:
    """Nota do mesmo emissor e tomador na competência, criada por outro caminho (avulsa, programação; não a do link)."""
    return db.scalar(select(EmissionJob).where(EmissionJob.tenant_id == issuer.tenant_id,
                                               EmissionJob.issuer_id == issuer.id, EmissionJob.customer_id == cust.id,
                                               EmissionJob.modelo == "NFSE", EmissionJob.competencia == comp,
                                               EmissionJob.ambiente == issuer.ambiente,
                                               EmissionJob.origem.not_in((ORIGEM, DO_LINK)),
                                               EmissionJob.status != "cancelado")
                     .order_by(EmissionJob.created_at.desc()).limit(1))


def _cancelada_outro_caminho(db: Session, issuer: Issuer, cust: Customer, comp: dt.date) -> EmissionJob | None:
    """NFS-e do mesmo emissor e tomador na competência, emitida por outro caminho e cancelada na prefeitura."""
    jobs = db.scalars(select(EmissionJob).where(EmissionJob.tenant_id == issuer.tenant_id,
                                                EmissionJob.issuer_id == issuer.id, EmissionJob.customer_id == cust.id,
                                                EmissionJob.modelo == "NFSE", EmissionJob.competencia == comp,
                                                EmissionJob.ambiente == issuer.ambiente,
                                                EmissionJob.origem.not_in((ORIGEM, DO_LINK)),
                                                EmissionJob.status == "cancelado",
                                                EmissionJob.document_id.is_not(None))
                      .order_by(EmissionJob.created_at.desc()))
    return next((j for j in jobs if not _descartada(j)), None)


def _aviso_do_link(db: Session, issuer: Issuer, cust: Customer, comp: dt.date, valor: Decimal) -> str | None:
    """A nota do link não substitui a do painel; só a de mesmo valor pede conferência, para não sair em dobro."""
    job = db.scalar(select(EmissionJob).where(EmissionJob.tenant_id == issuer.tenant_id,
                                              EmissionJob.issuer_id == issuer.id, EmissionJob.customer_id == cust.id,
                                              EmissionJob.modelo == "NFSE", EmissionJob.competencia == comp,
                                              EmissionJob.ambiente == issuer.ambiente, EmissionJob.origem == DO_LINK,
                                              EmissionJob.valor == valor, EmissionJob.status != "cancelado")
                    .order_by(EmissionJob.created_at.desc()).limit(1))
    if job is None:
        return None
    numero, _ = _numero_chave(db, job)
    return ("ATENÇÃO: já existe nota pedida pelo link para este tomador, no mesmo mês e valor"
            + (f" (NFS-e nº {numero})" if numero else "") + "; aprovar gera uma SEGUNDA nota")


def _numero_chave(db: Session, job: EmissionJob) -> tuple[str | None, str | None]:
    if not job.document_id:
        return None, None
    if job.modelo == "NFSE":
        doc = db.get(FiscalDocument, job.document_id)
        return (doc.numero_nfse, doc.chave_acesso) if doc else (None, None)
    doc = db.get(DfeDocument, job.document_id)
    return (str(doc.numero) if doc.numero else None, doc.chave) if doc else (None, None)


def _aviso_repetida(db: Session, job: EmissionJob) -> str:
    numero, _ = _numero_chave(db, job)
    nota, onde = ("NFS-e", "prefeitura") if job.modelo == "NFSE" else ("NF-e", "SEFAZ")
    nota += f" nº {numero}" if numero else ""
    if job.status == "autorizado":
        return f"ATENÇÃO: esta nota já foi emitida nesta competência ({nota}); aprovar gera uma SEGUNDA nota"
    return f"ATENÇÃO: a {nota} desta competência foi cancelada na {onde}; aprove só se for para emitir outra"


def _ultima_autorizada(db: Session, issuer: Issuer, cust: Customer, comp: dt.date) -> EmissionJob | None:
    return db.scalar(select(EmissionJob).where(EmissionJob.tenant_id == issuer.tenant_id,
                                               EmissionJob.issuer_id == issuer.id, EmissionJob.customer_id == cust.id,
                                               EmissionJob.modelo == "NFSE", EmissionJob.status == "autorizado",
                                               EmissionJob.origem != DO_LINK, EmissionJob.competencia < comp)
                     .order_by(EmissionJob.competencia.desc(), EmissionJob.created_at.desc()).limit(1))


def _servico_conferido(db: Session, job: EmissionJob) -> bool:
    """O serviço da nota passou por alguém ou foi confirmado pelo CNAE? A do painel que saiu sozinha antes desta
    conferência existir não conta: repetiria todo mês um serviço que ninguém conferiu."""
    if job.origem != ORIGEM:
        return True
    regs = db.scalars(select(AuditLog).where(AuditLog.tenant_id == job.tenant_id, AuditLog.entidade_id == str(job.id),
                                             AuditLog.acao.in_(("job.aprovado", "job.painel"))))
    return any(r.acao == "job.aprovado" or (r.detalhes or {}).get("servico_conferido") for r in regs)


def _servico(db: Session, issuer: Issuer, ultima: EmissionJob | None, cnae: str | None):
    """(serviço, aviso para aprovação ou None, precisa_escolher). Sem chute: o que não é certo vai para vocês."""
    from .atividades import servicos_do_cnae
    ativos = list(db.scalars(select(ServiceProfile).where(ServiceProfile.issuer_id == issuer.id,
                                                          ServiceProfile.ativo.is_(True)).order_by(ServiceProfile.nome)))
    if not ativos:
        raise _Pendente("o emissor não tem serviço prestado cadastrado (Cadastros › Emissores › Serviços prestados)")
    if ultima is not None and _servico_conferido(db, ultima):
        sid = ((ultima.snapshot or {}).get("service") or {}).get("id")
        s = next((x for x in ativos if str(x.id) == sid), None)
        if s is not None:
            return s, None, False
    sugeridos = [x["codigo"] for x in servicos_do_cnae(cnae)[0]] if cnae else []
    if len(ativos) == 1:
        s = ativos[0]
        if (s.codigo_trib_nacional or "")[:4] in {c[:4] for c in sugeridos}:
            return s, None, False
        return s, ((f"o CNAE {cnae} do painel não confirma" if cnae else "o painel não traz um CNAE que confirme") +
                   f" o único serviço cadastrado no emissor ({s.nome}). Aprove só se for este; se não for, cadastre o "
                   "serviço certo no emissor e use Trocar serviço"), False
    achados = [x for x in ativos if x.codigo_trib_nacional in sugeridos]
    if len(achados) == 1:
        return achados[0], (f"primeira nota deste tomador: serviço sugerido pelo CNAE {cnae} ({achados[0].nome}). "
                            "Confira; se não for este, use Trocar serviço"), False
    escolha = achados[0] if achados else ativos[0]
    return escolha, (f"escolha o serviço da nota (o emissor tem {len(ativos)} serviços"
                     + (f" e o CNAE {cnae} não aponta um só" if cnae else "") + "): use Trocar serviço"), True


def _certificado_ok(db: Session, issuer: Issuer) -> str | None:
    if issuer.ambiente == "simulado":
        return None
    c = db.scalar(select(Certificate).where(Certificate.issuer_id == issuer.id, Certificate.ativo.is_(True))
                  .order_by(Certificate.not_after.desc()).limit(1))
    if c is None:
        return "Certificado: emissor sem certificado A1 ativo"
    if c.not_after <= utcnow():
        return f"Certificado: vencido em {c.not_after.astimezone(tz()):%d/%m/%Y}"
    return None


def _cadastros(db: Session, ctx, n: dict) -> tuple[Issuer, Customer]:
    """Emissor e tomador da nota; o tomador que falta é cadastrado pela Receita (com commit)."""
    cnpj = limpar_documento(str(n.get("cnpj") or ""))
    issuer = db.scalar(select(Issuer).where(Issuer.tenant_id == ctx.tenant_id, Issuer.cnpj == cnpj)) if cnpj else None
    if issuer is None:
        raise _Pendente(f"emissor {cnpj or '(sem CNPJ)'} não cadastrado na Central")
    if not issuer.ativo:
        raise _Pendente("emissor inativo na Central")
    doc = _documento_tomador(n)
    if not doc:
        raise _Pendente("o painel não traz o CNPJ/CPF do tomador")
    cust = db.scalar(select(Customer).where(Customer.tenant_id == ctx.tenant_id, Customer.issuer_id == issuer.id,
                                            Customer.documento == doc))
    if cust is None:
        from ..api.automacao import executar_um
        r = executar_um(db, ctx, "cliente.salvar", {"cnpj_emissor": issuer.cnpj, "cpf_cnpj": doc}, aplicar=True)
        if not r.get("ok"):
            db.rollback()
            raise _Pendente(f"tomador {doc} não cadastrado e o cadastro pela Receita falhou: {r.get('erro')}")
        cust = db.get(Customer, r.get("id")) if r.get("id") else db.scalar(
            select(Customer).where(Customer.issuer_id == issuer.id, Customer.documento == doc))
        if cust is None:
            raise _Pendente(f"tomador {doc} não cadastrado")
    return issuer, cust


def _criar(db: Session, ctx, pedido: dict, n: dict, comp: dt.date, issuer: Issuer, cust: Customer,
           anterior: EmissionJob | None = None) -> EmissionJob:
    """`anterior` = NFS-e já emitida ou cancelada desta mesma nota do painel: a nova só sai com aprovação manual."""
    hoje = utcnow().astimezone(tz()).date()
    if comp > hoje.replace(day=1):
        raise _Pendente(f"competência {comp:%m/%Y} ainda não começou")
    valor = _valor(n.get("valor"))
    outro = _outro_job(db, issuer, cust, comp)  # outro caminho (avulsa/programação), nunca outra nota do painel
    if outro is not None:
        return outro  # já existe nota deste emissor/tomador na competência: acompanha essa, não cria outra
    ultima = _ultima_autorizada(db, issuer, cust, comp)
    serv, aviso, escolher = _servico(db, issuer, ultima, _cnae(n))
    desc_extra = (ultima.snapshot or {}).get("descricao_extra") if ultima else None
    snap = montar_snapshot(issuer, cust, serv, valor, comp, hoje, desc_extra)
    snap["painel"] = {"pedido": str(pedido.get("id") or ""), "nota": str(n.get("id") or ""), "por": pedido.get("por")}
    motivos: list[str] = []
    anterior = anterior or _cancelada_outro_caminho(db, issuer, cust, comp)
    if anterior is not None:
        snap["painel"]["aviso"] = _aviso_repetida(db, anterior)  # no snapshot: continua à vista se o serviço for trocado
        motivos.append(snap["painel"]["aviso"])
    elif do_link := _aviso_do_link(db, issuer, cust, comp, valor):
        snap["painel"]["aviso"] = do_link
        motivos.append(do_link)
    if aviso:
        motivos.append(aviso)
    if ultima is not None and Decimal(ultima.valor) != valor:
        motivos.append(f"valor diferente da última nota ({_brl(ultima.valor)} em {ultima.competencia:%m/%Y} → "
                       f"{_brl(valor)})")
    job = EmissionJob(tenant_id=ctx.tenant_id, issuer_id=issuer.id, customer_id=cust.id, origem=ORIGEM,
                      competencia=comp, ambiente=issuer.ambiente, status="aguardando_aprovacao", agendado_para=utcnow(),
                      snapshot=snap, valor=valor, criado_por=ctx.user.id)
    db.add(job)
    db.flush()
    erros = validar_para(snap, issuer.ambiente)
    bloqueio = ("Cadastro incompleto: " + "; ".join(erros)) if erros else _certificado_ok(db, issuer)
    if not bloqueio:
        job.aprovado_por = ctx.user.id  # só para conferir as travas; se algo pedir aprovação, é desfeito abaixo
        bloqueio = travas(job, issuer, None) or recusa_do_municipio(db, issuer, job.ambiente)
    if bloqueio or escolher:
        job.status = "bloqueado"
        job.status_motivo = ("Painel: " + "; ".join([bloqueio] if bloqueio else []) +
                             ("; " if bloqueio and motivos else "") + "; ".join(motivos))[:600]
        job.aprovado_por = None
    elif motivos:
        job.status, job.status_motivo, job.aprovado_por = "aguardando_aprovacao", ("Painel: " + "; ".join(motivos))[:600], None
    else:  # mesma nota do mês anterior: sai na hora, aprovada pela execução do analista no painel
        job.status, job.status_motivo = "pendente", ("Painel: executada pelo analista; " + (
            "mesma nota da competência anterior" if ultima is not None else "primeira nota deste tomador"))
        job.aprovado_em = utcnow()
        job.next_attempt_at = utcnow()
    audit.registrar(db, "job.painel", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="emission_job",
                    entidade_id=job.id, detalhes={"pedido": snap["painel"]["pedido"], "nota": snap["painel"]["nota"],
                                                  "status": job.status, "motivo": job.status_motivo,
                                                  "servico_conferido": aviso is None})
    return job


def _criar_venda(db: Session, ctx, pedido: dict, n: dict, comp: dt.date, issuer: Issuer, cust: Customer,
                 anterior: EmissionJob | None = None) -> EmissionJob:
    """NF-e da venda: sempre espera a aprovação, ou fica bloqueada com o que falta no cadastro."""
    if comp > utcnow().astimezone(tz()).date().replace(day=1):
        raise _Pendente(f"competência {comp:%m/%Y} ainda não começou")
    painel = {"pedido": str(pedido.get("id") or ""), "nota": str(n.get("id") or ""), "por": pedido.get("por"),
              "valor": str(_valor(n.get("valor"))), "ncm": venda_painel.ncm_do_painel(n)}
    aviso = _aviso_repetida(db, anterior) if anterior is not None else venda_painel.outra_nota(db, issuer, cust, comp)
    if aviso:
        painel["aviso"] = aviso
    job = EmissionJob(tenant_id=ctx.tenant_id, issuer_id=issuer.id, customer_id=cust.id, origem=ORIGEM,
                      modelo=venda_painel.MODELO, competencia=comp, ambiente=issuer.ambiente, status="bloqueado",
                      agendado_para=utcnow(), criado_por=ctx.user.id)
    venda_painel.preparar(db, job, issuer, cust, painel, {})
    db.add(job)
    db.flush()
    audit.registrar(db, "job.painel", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="emission_job",
                    entidade_id=job.id, detalhes={"pedido": painel["pedido"], "nota": painel["nota"], "modelo": job.modelo,
                                                  "status": job.status, "motivo": job.status_motivo})
    return job


def _situacao(db: Session, job: EmissionJob) -> dict:
    out = {"job": str(job.id), "status_central": job.status, "valor": job.valor,  # o valor que vale é o da Central
           "documento": "NFS-e" if job.modelo == "NFSE" else "NF-e"}
    if job.status == "autorizado":
        numero, chave = _numero_chave(db, job)
        out.update(st="emitida", numero=numero, chave=chave)
    elif job.status in EMITINDO:
        out.update(st="emitindo")
    elif job.status == "cancelado":
        por = ((job.snapshot or {}).get("painel") or {}).get("desistencia")
        out.update(st="descartada", motivo=_motivo_desistencia(por) if por else job.status_motivo)
    else:
        out.update(st="aprovacao", motivo=job.status_motivo)
    return out


def _diferencas(job: EmissionJob, n: dict) -> list[str]:
    """O que mudou no painel (valor, tomador) em relação à nota que está na Central."""
    difs = []
    try:
        valor = _valor(n.get("valor"))
        # venda: a nota pode fechar em centavos a mais ou a menos; compara com o valor que o painel tinha mandado
        base = Decimal(((job.snapshot or {}).get("painel") or {}).get("valor") or job.valor)
        if valor != base:
            difs.append(f"valor no painel {_brl(valor)}, na Central {_brl(base)}")
    except _Pendente:
        pass
    doc, atual = _documento_tomador(n), ((job.snapshot or {}).get("customer") or {}).get("documento")
    if doc and atual and doc != atual and all(x.isdigit() and len(x) in (11, 14) for x in (doc, atual)):
        difs.append(f"tomador no painel {doc}, na Central {atual}")
    return difs


def _situacao_no_painel(db: Session, job: EmissionJob, n: dict) -> dict:
    """Situação do job, avisando quando a nota do painel ficou diferente da que está na Central."""
    out = _situacao(db, job)
    difs = _diferencas(job, n) if out["st"] != "descartada" else []
    if difs:
        out["motivo"] = "; ".join(x for x in (out.get("motivo"), "ATENÇÃO: " + "; ".join(difs)) if x)
    return out


def _motivo_desistencia(por: str) -> str:
    return f"desistência pelo painel ({por})"


def _desistencias(db: Session, tenant_id, pedido: dict) -> dict[str, str]:
    """{nota: quem desistiu} deste pedido: vale mesmo para a nota que ainda não tinha virado emissão."""
    regs = db.scalars(select(AuditLog).where(AuditLog.tenant_id == tenant_id, AuditLog.acao == "painel.desistencia",
                                             AuditLog.detalhes["pedido"].as_string() == str(pedido.get("id") or "")))
    return {r.detalhes["nota"]: r.detalhes["por"] for r in regs}


def desistir_notas(db: Session, ctx, pedido: dict, ids: list[str]) -> dict:
    """Desiste das notas indicadas que ainda não foram transmitidas; devolve a situação de todas as do pedido."""
    recusas: dict[str, str] = {}
    por = (ctx.user.nome or "").strip()
    notas = {str(n.get("id") or ""): n for n in pedido.get("notas") or []}
    for nid in ids:
        try:
            job, _ = _job_da_nota(db, ctx.tenant_id, notas.get(nid) or {"id": nid}, _competencia(pedido.get("comp")),
                                  str(pedido.get("id") or ""))
        except _Pendente:
            job = None
        if job is not None:
            db.refresh(job, with_for_update=True)  # o worker pode estar pegando a nota agora
            if job.origem != ORIGEM and job.status not in ("cancelado", "autorizado"):
                db.rollback()
                recusas[nid] = ("esta nota não foi criada pelo painel (avulsa ou programação) e continua valendo: "
                                "para desistir, descarte-a na Central")
                continue
            if job.status != "cancelado":
                try:
                    descartar(db, job)
                except AcaoInvalida:
                    db.rollback()
                    nfse = job.modelo == "NFSE"
                    recusas[nid] = (f"a nota já foi emitida: para desfazer, cancele a {'NFS-e' if nfse else 'NF-e'} na Central"
                                    if job.status == "autorizado" else
                                    f"a nota já foi enviada à {'Prefeitura' if nfse else 'SEFAZ'} e não dá mais para "
                                    "desistir; aguarde o resultado")
                    continue
                job.snapshot = {**job.snapshot, "painel": {**job.snapshot["painel"], "desistencia": por}}
        audit.registrar(db, "painel.desistencia", tenant_id=ctx.tenant_id, user_id=ctx.user.id, ip=ctx.ip,
                        entidade="emission_job" if job else None, entidade_id=job.id if job else None,
                        detalhes={"pedido": str(pedido.get("id") or ""), "nota": nid, "por": por})
        db.commit()
    res = consultar_pedido(db, ctx, pedido)
    for nid, motivo in recusas.items():
        res[nid]["motivo"] = motivo
    return res


def _substituivel(job: EmissionJob, n: dict) -> bool:
    """Nota do painel ainda não transmitida, com valor ou tomador já corrigido no painel."""
    return job.origem == ORIGEM and (job.status in NA_APROVACAO or job.status == "pendente") and bool(_diferencas(job, n))


def _precisa_criar(job: EmissionJob | None, deste: bool, n: dict, clique_novo: bool) -> bool:
    """Sem nota ainda; ou clique novo sobre nota de outro pedido, já encerrada (descartada, emitida ou cancelada na
    prefeitura) ou ainda não transmitida e com dados corrigidos."""
    if job is None:
        return True
    return clique_novo and not deste and (job.status in ("autorizado", "cancelado") or _substituivel(job, n))


def _nota_do_pedido(db: Session, ctx, pedido: dict, n: dict, comp: dt.date, clique_novo: bool) -> EmissionJob:
    """A emissão da nota: a que já existe ou uma nova, criada uma vez só mesmo com pedidos simultâneos."""
    pid, nid = str(pedido.get("id") or ""), str(n.get("id") or "")
    job, deste = _job_da_nota(db, ctx.tenant_id, n, comp, pid)
    if _precisa_criar(job, deste, n, clique_novo):
        issuer, cust = _cadastros(db, ctx, n)
        travar_competencia(db, issuer.id, cust.id, comp)
        db.expire_all()  # outro pedido pode ter criado a nota enquanto este esperava a trava
        job, deste = _job_da_nota(db, ctx.tenant_id, n, comp, pid)
        if _precisa_criar(job, deste, n, clique_novo):
            if job is not None and _substituivel(job, n):
                db.refresh(job, with_for_update=True)  # o worker pode estar pegando a nota agora
                difs = _diferencas(job, n)
                try:
                    descartar(db, job)
                except AcaoInvalida:  # já está sendo transmitida: fica a que está, com o aviso da diferença
                    return job
                audit.registrar(db, "painel.substituida", tenant_id=ctx.tenant_id, user_id=ctx.user.id, ip=ctx.ip,
                                entidade="emission_job", entidade_id=job.id,
                                detalhes={"pedido": pid, "nota": nid, "diferencas": difs})
                db.flush()
                job, _ = _job_da_nota(db, ctx.tenant_id, n, comp, pid)
            criar = _criar_venda if n.get("tipo") == "vendas" else _criar
            job = criar(db, ctx, pedido, n, comp, issuer, cust,
                        job if job is not None and not _descartada(job) else None)
    if job.origem != ORIGEM:
        _acompanhar_outro(db, ctx, job, nid, comp, pid)
    return job


def processar_pedido(db: Session, ctx, pedido: dict, *, clique_novo: bool = False) -> dict:
    """Cria (uma vez) a emissão de cada nota do pedido e devolve a situação de cada uma.

    Idempotente: ler o mesmo pedido de novo só atualiza a situação. `clique_novo` = pedido que a Central nunca viu,
    vindo do clique do analista: só ele cria de novo a nota
    descartada (sai normalmente) ou a já emitida/cancelada (só com aprovação manual), e só ele troca a que ainda não
    foi transmitida quando o valor ou o tomador foi corrigido."""
    res: dict[str, dict] = {}
    desistidas = _desistencias(db, ctx.tenant_id, pedido)
    for n in pedido.get("notas") or []:
        nid = str(n.get("id") or "")
        base = {"empresa": n.get("empresa") or n.get("prestador") or n.get("cnpj"), "valor": n.get("valor")}
        if nid in desistidas:
            res |= consultar_pedido(db, ctx, pedido | {"notas": [n]})
            continue
        try:
            if n.get("tipo") not in ("servicos", "vendas"):
                raise _Pendente("este tipo de nota ainda não sai pelo painel (só serviços e vendas): emita pela Central")
            comp = _competencia(pedido.get("comp"))
            job = _nota_do_pedido(db, ctx, pedido, n, comp, clique_novo)
            db.commit()
            res[nid] = base | _situacao_no_painel(db, job, n)
        except _Pendente as e:
            db.rollback()
            res[nid] = base | {"st": "pendente", "motivo": str(e)}
    return res


def consultar_pedido(db: Session, ctx, pedido: dict) -> dict:
    """Só consulta (não cria nada): a situação, na Central, de cada nota do pedido."""
    res: dict[str, dict] = {}
    desistidas = _desistencias(db, ctx.tenant_id, pedido)
    for n in pedido.get("notas") or []:
        nid = str(n.get("id") or "")
        base = {"empresa": n.get("empresa") or n.get("prestador") or n.get("cnpj"), "valor": n.get("valor")}
        try:
            job, _ = _job_da_nota(db, ctx.tenant_id, n, _competencia(pedido.get("comp")), str(pedido.get("id") or ""))
        except _Pendente as e:
            res[nid] = base | {"st": "pendente", "motivo": str(e)}
            continue
        if job is None and nid in desistidas:
            res[nid] = base | {"st": "descartada", "motivo": _motivo_desistencia(desistidas[nid])}
            continue
        res[nid] = base | (_situacao_no_painel(db, job, n) if job else
                           {"st": "pendente", "motivo": "a Central ainda não recebeu esta nota: execute de novo"})
    return res


# ------------------------------------------------------------------ devolução ao painel
ROTULO = {"emitida": "emitida", "emitindo": "em emissão", "aprovacao": "aguardando aprovação na Central",
          "pendente": "pendente", "descartada": "descartada na Central"}


def _texto(r: dict) -> str:
    v = f" ({_brl(r['valor'])})" if r.get("valor") not in (None, "") else ""
    if r["st"] == "emitida":
        return (f"{r['empresa']}: {r.get('documento') or 'NFS-e'} nº {r.get('numero') or '?'} emitida{v}"
                + (f" — {r['motivo']}" if r.get("motivo") else ""))
    if r["st"] == "emitindo":
        return f"{r['empresa']}: enviada para emissão{v}" + (f" — {r['motivo']}" if r.get("motivo") else "")
    return f"{r['empresa']}: {ROTULO[r['st']]}{v}" + (f" — {r['motivo']}" if r.get("motivo") else "")


def _agora_painel() -> str:
    return utcnow().astimezone(tz()).strftime("%d/%m/%Y, %H:%M")


def atualizar_pedido(pedido: dict, res: dict[str, dict]) -> dict:
    """O pedido como deve ficar no painel: situação, resultado, passos novos e o resultado de cada nota."""
    novo = dict(pedido)
    passos = list(pedido.get("passos") or [])
    ja = {p.get("txt") for p in passos}
    em = _agora_painel()
    if "Central recebeu o pedido" not in ja:
        passos.append({"em": em, "txt": "Central recebeu o pedido"})
    for r in res.values():
        t = _texto(r)
        if t not in ja:
            passos.append({"em": em, "txt": t})
            ja.add(t)
    sts = [r["st"] for r in res.values()]
    emitidas = sts.count("emitida")
    partes = [f"{emitidas} emitida(s)"] if emitidas else []
    for st in ("emitindo", "aprovacao", "pendente", "descartada"):
        if sts.count(st):
            partes.append(f"{sts.count(st)} {ROTULO[st]}")
    if not sts:
        status = "erro"
        partes = ["pedido sem notas"]
    elif all(s in ("emitida", "descartada") for s in sts):
        status = "executado"
    elif "emitindo" in sts:
        status = "executando"
    else:
        status = "erro"  # precisa de alguém: a rotina continua acompanhando até sair
    detalhes = [_texto(r) for r in res.values() if r["st"] in ("aprovacao", "pendente")]
    novo.update(status=status, passos=passos,
                resultado="; ".join(partes) + (". " + " | ".join(detalhes) if detalhes else ""),
                resultados={k: {c: v for c, v in r.items() if c in ("st", "numero", "chave", "motivo")} | {"em": em}
                            for k, r in res.items()})
    return novo


def acompanhar(db: Session, ctx, fila: list[dict], *, dias: int = 45) -> list[dict]:
    """Recebe a lista da fila do painel; devolve só os pedidos de notas que mudaram, já no formato do painel."""
    limite = (utcnow() - dt.timedelta(days=dias)).timestamp() * 1000
    mudados = []
    for p in fila or []:
        if p.get("tela") != "notas" or p.get("status") not in ("na-fila", "executando", "erro"):
            continue
        if not p.get("notas") or (p.get("t") or 0) < limite:
            continue
        novo = atualizar_pedido(p, processar_pedido(db, ctx, p))
        if (novo["status"], novo["resultado"], novo["passos"]) != (p.get("status"), p.get("resultado"), p.get("passos")) \
                or {k: {c: v for c, v in r.items() if c != "em"} for k, r in novo["resultados"].items()} != \
                {k: {c: v for c, v in r.items() if c != "em"} for k, r in (p.get("resultados") or {}).items()}:
            mudados.append(novo)
    return mudados
