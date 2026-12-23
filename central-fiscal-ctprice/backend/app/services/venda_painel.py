"""NF-e (modelo 55) das vendas do painel #9_0 (decisão de 23/12/2026).

O painel traz emissor, comprador, NCM (na descrição) e o valor aproximado da venda; o resto vem do cadastro:
  - produto: o que alguém escolheu; senão o da última NF-e autorizada do mesmo comprador ou o único com o NCM do painel;
  - quantidade = valor do painel ÷ preço unitário padrão do produto, com 4 casas;
  - forma de pagamento: a escolhida; senão a da última NF-e do mesmo comprador (o painel não informa, e não há chute);
  - tributos: só pelas regras fiscais aprovadas.
A venda NUNCA sai sozinha: completa, espera a aprovação; faltando algo, fica bloqueada com o motivo e onde corrigir.
Aprovada, segue o caminho das programações DF-e (programacao_dfe.processar_job).
"""
from __future__ import annotations

import datetime as dt
import re
import uuid
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..fiscal import dfe
from ..fiscal.adapters.base import BloqueioFiscal
from ..models import Customer, EmissionJob, Issuer
from ..models_fiscal import DfeDocument, DocumentItem, Payment, Product
from . import programacao_dfe

MODELO = "55"
MEIOS = {"01": "Dinheiro", "02": "Cheque", "03": "Cartão de crédito", "04": "Cartão de débito", "05": "Crédito loja",
         "15": "Boleto", "17": "PIX", "90": "Sem pagamento", "99": "Outros"}
FRACIONAVEIS = {"KG", "G", "GR", "T", "TON", "L", "LT", "ML", "M", "MT", "M2", "M3", "HA"}
ONDE = {"emissor": "Cadastros › Emissores", "tomador": "Cadastros › Tomadores", "produto": "Cadastros › Produtos",
        "regra": "Cadastros › Regras fiscais", "nota": "botão Produto e pagamento, nesta nota"}


def ncm_do_painel(n: dict) -> str | None:
    m = re.search(r"NCM\s*:?\s*([\d.]{8,11})", str(n.get("descricao") or ""), re.I)
    d = re.sub(r"\D", "", m.group(1)) if m else ""
    return d if len(d) == 8 else None


def _num(v: Decimal, casas: int = 2) -> str:
    """12345.6000 → 12.345,60 (casas = mínimo de decimais; os zeros que sobram saem)."""
    inteiro, _, dec = f"{v:,f}".partition(".")
    return inteiro.replace(",", ".") + ("," + d if (d := dec.rstrip("0").ljust(casas, "0")) else "")


def _pend(onde: str, mensagem: str) -> dict:
    return {"onde": onde, "onde_rotulo": ONDE[onde], "mensagem": mensagem}


def _ultima(db: Session, issuer: Issuer, cust: Customer) -> tuple[uuid.UUID | None, str | None]:
    """(produto, forma de pagamento) da última venda autorizada do mesmo comprador."""
    doc = db.scalar(select(DfeDocument).where(
        DfeDocument.tenant_id == issuer.tenant_id, DfeDocument.issuer_id == issuer.id, DfeDocument.customer_id == cust.id,
        DfeDocument.modelo == MODELO, DfeDocument.ambiente == issuer.ambiente, DfeDocument.status == "autorizado",
        DfeDocument.operacao == "venda", DfeDocument.finalidade == "1")
        .order_by(DfeDocument.autorizado_em.desc()).limit(1))
    if doc is None:
        return None, None
    itens = list(db.scalars(select(DocumentItem.product_id).where(DocumentItem.document_id == doc.id)))
    meios = list(db.scalars(select(Payment.meio).where(Payment.document_id == doc.id)))
    return itens[0] if len(itens) == 1 else None, meios[0] if len(meios) == 1 else None


def _produto(db: Session, issuer: Issuer, escolhido: str | None, ultimo: uuid.UUID | None, ncm: str | None):
    """(produto, pendência, aviso). Sem chute: na dúvida, alguém escolhe."""
    ativos = list(db.scalars(select(Product).where(Product.issuer_id == issuer.id, Product.ativo.is_(True))
                             .order_by(Product.codigo)))
    if escolhido:
        p = next((x for x in ativos if str(x.id) == escolhido), None)
        if p is None:
            return None, _pend("nota", "o produto escolhido não está mais ativo no emissor: escolha outro"), None
        return p, None, (f"o NCM do produto ({p.ncm}) é diferente do NCM do painel ({ncm})" if ncm and ncm != p.ncm else None)
    if not ativos:
        return None, _pend("produto", "o emissor não tem produto cadastrado" + (f" (NCM {ncm} no painel)" if ncm else "")), None
    servem = [x for x in ativos if x.ncm == ncm] if ncm else ativos
    if not servem:
        return None, _pend("produto", f"nenhum produto do emissor tem o NCM {ncm} do painel"), None
    p = next((x for x in servem if x.id == ultimo), None) or (servem[0] if len(servem) == 1 else None)
    if p is None:
        return None, _pend("nota", f"escolha o produto da venda: há {len(servem)} possíveis no emissor"), None
    return p, None, (None if ncm else "o painel não traz o NCM: confira o produto")


def _montar(db: Session, issuer: Issuer, cust: Customer, dados: dict) -> tuple[Decimal | None, list[dict]]:
    """Monta a NF-e de verdade numa transação desfeita: (total da nota, o que impede a emissão)."""
    try:
        programacao_dfe.checar_modelo(db, issuer, MODELO)
    except BloqueioFiscal as e:
        return None, [_pend("emissor", str(e))]
    total, pend = None, []
    sp = db.begin_nested()
    try:
        doc = programacao_dfe._criar(db, issuer, MODELO, cust.id, dados, None, None)
        pend = [_pend("nota", e) for e in dfe.validar_negocio(db, doc)]
        trava = None if dfe.pausa_geral(db) else dfe.travas(db, doc, issuer)
        if trava:
            pend.append(_pend("emissor", trava))
        total = Decimal(doc.valor_total)
    except BloqueioFiscal as e:
        m = str(e)
        pend = [_pend("regra" if m.startswith("Item ") else "emissor", m)]
    finally:
        sp.rollback()
    return total, pend


def avaliar(db: Session, issuer: Issuer, cust: Customer, painel: dict, escolha: dict) -> dict:
    """O que a venda vira com o cadastro de agora. Não grava nada."""
    from .execucao_painel import _certificado_ok
    alvo, ncm = Decimal(painel["valor"]), painel.get("ncm")
    ultimo, ultimo_meio = _ultima(db, issuer, cust)
    pend, avisos = [], []
    p, falta, aviso = _produto(db, issuer, escolha.get("product_id"), ultimo, ncm)
    if falta:
        pend.append(falta)
    if aviso:
        avisos.append(aviso)
    meio = escolha.get("meio") or ultimo_meio
    if not meio:
        pend.append(_pend("nota", "informe a forma de pagamento, que o painel não traz"))
    if not cust.ind_ie_dest:
        pend.append(_pend("tomador", "comprador sem o indicador de inscrição estadual (contribuinte ou não do ICMS)"))
    cert = _certificado_ok(db, issuer)
    if cert:
        pend.append(_pend("emissor", cert))
    dados, resumo, valor = {}, None, alvo
    preco = Decimal(p.valor_unitario or 0) if p else Decimal("0")
    if p and preco <= 0:
        pend.append(_pend("produto", f"o produto {p.descricao.strip()} está sem preço unitário padrão, que dá a quantidade"))
    qtd = (alvo / preco).quantize(Decimal("0.0001"), ROUND_HALF_UP) if preco > 0 else Decimal("0")
    if p and preco > 0 and qtd <= 0:
        pend.append(_pend("produto", f"o preço de {p.descricao.strip()} é maior que o valor da venda"))
    if qtd > 0:
        dados = programacao_dfe.normalizar(MODELO, {
            "itens": [{"product_id": str(p.id), "quantidade": str(qtd), "valor_unitario": str(preco)}],
            "pagamento": {"meio": meio or "90"}, "natureza_operacao": "VENDA DE MERCADORIA", "operacao": "venda",
            "finalidade": "1", "ind_pres": "1", "ind_final": "1" if cust.ind_ie_dest == "9" else "0"})
        resumo = f"{_num(qtd, 0)} {p.unidade} de {p.descricao.strip()} a R$ {_num(preco)}"
        total, impede = _montar(db, issuer, cust, dados)
        pend += impede
        if qtd != qtd.to_integral_value() and p.unidade.strip().upper() not in FRACIONAVEIS:
            avisos.append(f"a quantidade calculada não é inteira ({_num(qtd, 0)} {p.unidade})")
        if total:
            valor = total
            if total != alvo:
                avisos.append(f"a nota fecha em R$ {_num(total)}, e o painel traz R$ {_num(alvo)}")
    if resumo and meio:
        resumo += f", pagamento: {MEIOS.get(meio, meio)}"
    return {"pendencias": pend, "avisos": avisos, "dados": dados, "valor": valor, "resumo": resumo, "meio": meio,
            "product_id": str(p.id) if p else None}


def outra_nota(db: Session, issuer: Issuer, cust: Customer, comp: dt.date) -> str | None:
    """Aviso de NF-e do mesmo comprador no mês, feita por outro caminho (tela de NF-e ou programação)."""
    from .emission import tz
    ini = dt.datetime(comp.year, comp.month, 1, tzinfo=tz())
    fim = (ini + dt.timedelta(days=32)).replace(day=1)
    do_painel = select(EmissionJob.document_id).where(EmissionJob.tenant_id == issuer.tenant_id, EmissionJob.origem == "painel",
                                                      EmissionJob.document_id.is_not(None))
    doc = db.scalar(select(DfeDocument).where(
        DfeDocument.tenant_id == issuer.tenant_id, DfeDocument.issuer_id == issuer.id, DfeDocument.customer_id == cust.id,
        DfeDocument.modelo == MODELO, DfeDocument.ambiente == issuer.ambiente, DfeDocument.tipo_nf == "1",
        DfeDocument.finalidade == "1", DfeDocument.created_at >= ini, DfeDocument.created_at < fim,
        DfeDocument.status.not_in(("descartado", "rejeitado", "denegado", "cancelado")), DfeDocument.id.not_in(do_painel))
        .order_by(DfeDocument.created_at.desc()).limit(1))
    if doc is not None:
        n = f" nº {doc.numero}" if doc.numero else ""
        return (f"ATENÇÃO: já existe NF-e{n} para este comprador neste mês, de R$ {_num(Decimal(doc.valor_total))}, "
                "feita por outro caminho; aprovar gera uma SEGUNDA nota")
    job = db.scalar(select(EmissionJob.id).where(
        EmissionJob.tenant_id == issuer.tenant_id, EmissionJob.issuer_id == issuer.id, EmissionJob.customer_id == cust.id,
        EmissionJob.modelo == MODELO, EmissionJob.ambiente == issuer.ambiente, EmissionJob.competencia == comp,
        EmissionJob.origem != "painel", EmissionJob.document_id.is_(None), EmissionJob.status != "cancelado").limit(1))
    return ("ATENÇÃO: há uma NF-e programada para este comprador nesta competência; aprovar gera uma SEGUNDA nota"
            if job else None)


def preparar(db: Session, job: EmissionJob, issuer: Issuer, cust: Customer, painel: dict, escolha: dict) -> dict:
    """Refaz a venda com o cadastro atual: aguardando aprovação ou bloqueada com o que falta."""
    from .emission import _dict_customer, _dict_issuer
    r = avaliar(db, issuer, cust, painel, escolha)
    job.snapshot = {"modelo": MODELO, "dados": r["dados"], "issuer": _dict_issuer(issuer), "customer": _dict_customer(cust),
                    "valor": str(r["valor"]), "competencia": job.competencia.isoformat(), "descricao_extra": None,
                    "descricao": "NF-e de venda: " + (r["resumo"] or f"R$ {_num(Decimal(painel['valor']))}, produto a definir"),
                    "painel": painel, "escolha": escolha,
                    "venda": {"product_id": r["product_id"], "meio": r["meio"]}}
    job.valor, job.ambiente, job.tentativas = r["valor"], issuer.ambiente, 0
    job.aprovado_por = job.aprovado_em = None
    avisos = [painel["aviso"]] if painel.get("aviso") else []
    faltas = [f"{p['mensagem']} ({p['onde_rotulo']})" for p in r["pendencias"]]
    job.status = "bloqueado" if faltas else "aguardando_aprovacao"
    textos = avisos + faltas + r["avisos"] if faltas else avisos + [f"venda para conferir e aprovar: {r['resumo']}"] + r["avisos"]
    job.status_motivo = ("Painel: " + "; ".join(textos))[:600]
    return r


def _contexto(db: Session, job: EmissionJob) -> tuple[Issuer, Customer, dict, dict]:
    sn = job.snapshot or {}
    return db.get(Issuer, job.issuer_id), db.get(Customer, job.customer_id), sn["painel"], sn.get("escolha") or {}


def do_painel(job: EmissionJob) -> bool:
    return job.modelo == MODELO and job.origem == "painel"


def pendencias(db: Session, job: EmissionJob) -> list[dict]:
    return avaliar(db, *_contexto(db, job))["pendencias"]


def refazer(db: Session, job: EmissionJob) -> dict:
    return {"correcoes": [], "pendencias": preparar(db, job, *_contexto(db, job))["pendencias"]}


def ajustar(db: Session, job: EmissionJob, product_id: uuid.UUID, meio: str) -> None:
    """Produto e forma de pagamento escolhidos por alguém; a venda volta para aprovação."""
    from .emission import AcaoInvalida
    if not do_painel(job):
        raise AcaoInvalida("Ação disponível só para as vendas (NF-e) do painel")
    if job.status not in ("aguardando_aprovacao", "bloqueado", "rejeitado"):
        raise AcaoInvalida(f"Não é possível mudar a venda em '{job.status}'")
    if meio not in MEIOS:
        raise AcaoInvalida("Forma de pagamento inválida")
    p = db.get(Product, product_id)
    if p is None or p.issuer_id != job.issuer_id or not p.ativo:
        raise AcaoInvalida("O produto escolhido não está entre os produtos ativos do emissor")
    if job.document_id and not programacao_dfe.liberar_documento(db, job):
        raise AcaoInvalida("A NF-e desta venda pode ter sido recebida pela SEFAZ: trate-a em NF-e · CT-e · MDF-e")
    issuer, cust, painel, _ = _contexto(db, job)
    preparar(db, job, issuer, cust, painel, {"product_id": str(p.id), "meio": meio})
