"""Serviço DF-e (NF-e 55, NFC-e 65, CT-e 57, CT-e OS 67, MDF-e 58): rascunho → cálculo → aprovação → fila → autorização.

Mesmas garantias do núcleo NFS-e:
- Numeração por emissor/modelo/ambiente/série com SELECT … FOR UPDATE; números inutilizados são pulados.
- XML assinado + SHA-256 gravados (imutáveis) ANTES da transmissão; reenvios usam o MESMO XML.
- Timeout/queda após envio → resultado_incerto → consulta pela chave antes de qualquer reenvio.
- Duplicidade (204/539) → consulta; rejeição fiscal → não reenvia.
- Retorno assíncrono (103/105) → aguardando_retorno → consulta de recibo.
- Contingência somente onde o modelo/UF permitem e nunca para documento já preparado/transmitido.
"""
from __future__ import annotations

import copy
import datetime as dt
import logging
import uuid
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from lxml import etree
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Customer, Issuer, utcnow
from ..models_fiscal import (
    DfeDocument, DfeEvent, DocumentItem, DocumentReference, FiscalCapability, Inutilizacao, IssuerEnablement,
    NumberingSequence, Payment, Product, SystemSetting, TransmissionAttempt,
)
from ..security import decrypt
from ..services import audit, storage
from ..services.dps import SAFE_PARSER, serializar
from ..services.emission import WORKER_ID, _backoff, material_certificado, tz
from . import chave as chv
from . import dsig, motor, nfe_xml, qrcode_nfce
from .transporte import xml as tx
from .adapters.base import BloqueioFiscal, adaptador
from .catalogo import capacidade
from .xsd_carga import carregar_schema

log = logging.getLogger("ctprice.dfe")
FINAIS = ("autorizado", "rejeitado", "denegado", "cancelado", "descartado", "encerrado")
_WS = None


def _ws(modelo: str, ambiente: str, uf: str = "MS") -> dict:
    global _WS
    if _WS is None:
        import json
        _WS = json.loads((Path(__file__).parent / "webservices.json").read_text(encoding="utf-8"))
    amb = "producao" if ambiente == "producao" else "homologacao"
    return _WS.get(modelo, {}).get(uf or "MS", {}).get(amb, {})


# =========================================================================== configurações
def pausa_geral(db: Session) -> bool:
    s = db.get(SystemSetting, "pausa_geral")
    return bool(s and s.valor.get("ativa"))


def definir_pausa(db: Session, ativa: bool, user_id, motivo: str | None) -> None:
    db.execute(pg_insert(SystemSetting).values(chave="pausa_geral", valor={"ativa": ativa, "motivo": motivo},
                                               atualizado_por=user_id, atualizado_em=utcnow())
               .on_conflict_do_update(index_elements=["chave"],
                                      set_={"valor": {"ativa": ativa, "motivo": motivo}, "atualizado_por": user_id,
                                            "atualizado_em": utcnow()}))
    audit.registrar(db, "sistema.pausa_geral", user_id=user_id, detalhes={"ativa": ativa, "motivo": motivo})


def xsd_nfe() -> Path:
    return xsd_modelo("55")


def xsd_modelo(modelo: str) -> Path:
    s = get_settings()
    arq = {"57": s.xsd_arquivo_cte, "67": s.xsd_arquivo_cteos, "58": s.xsd_arquivo_mdfe}.get(modelo, s.xsd_arquivo_nfe)
    return Path(s.xsd_dir) / arq


def transporte(modelo: str) -> bool:
    return modelo in tx.MODELOS


def habilitacao(db: Session, issuer: Issuer, modelo: str, ambiente: str) -> IssuerEnablement | None:
    return db.scalar(select(IssuerEnablement).where(IssuerEnablement.issuer_id == issuer.id,
                                                    IssuerEnablement.tenant_id == issuer.tenant_id,
                                                    IssuerEnablement.modelo == modelo,
                                                    IssuerEnablement.ambiente == ambiente))


# =========================================================================== criação / cálculo
def _snap_emitente(i: Issuer) -> dict:
    return {k: getattr(i, k) for k in ("cnpj", "razao_social", "nome_fantasia", "inscricao_estadual", "crt",
                                       "municipio_ibge", "municipio_nome", "uf", "cep", "logradouro", "numero",
                                       "complemento", "bairro", "telefone", "email")}


def _snap_dest(c: Customer) -> dict:
    return {k: getattr(c, k) for k in ("tipo_documento", "documento", "nif", "razao_social", "email", "telefone", "cep",
                                       "logradouro", "numero", "complemento", "bairro", "municipio_ibge",
                                       "municipio_nome", "uf", "inscricao_estadual", "ind_ie_dest")}


def validar_emitente(i: Issuer, modelo: str) -> list[str]:
    e = []
    from .catalogo import dfe_atende_uf
    if not dfe_atende_uf(modelo, i.uf):
        e.append(f"UF do emitente {i.uf}: a Central ainda não tem a ligação com a SEFAZ-{i.uf} para o modelo {modelo}")
    for campo, rot in (("crt", "CRT"), ("inscricao_estadual", "Inscrição estadual"), ("municipio_nome", "Nome do município"),
                       ("logradouro", "Logradouro"), ("bairro", "Bairro"), ("cep", "CEP")):
        if not getattr(i, campo):
            e.append(f"Emitente sem {rot}")
    return e


def criar_documento(db: Session, tenant_id, user_id, dados: dict) -> DfeDocument:
    modelo = dados["modelo"]
    issuer = db.get(Issuer, dados["issuer_id"])
    if not issuer or issuer.tenant_id != tenant_id:
        raise BloqueioFiscal("Emissor inválido")
    cap = capacidade(db, modelo, issuer.uf)
    ad = adaptador(modelo)
    if not cap or not cap.adaptador:
        raise BloqueioFiscal(f"Modelo {modelo}: sem adaptador validado — emissão bloqueada")
    ad.exigir("build")
    erros = validar_emitente(issuer, modelo)
    if erros:
        raise BloqueioFiscal("; ".join(erros))
    dest = None
    if dados.get("customer_id"):
        c = db.get(Customer, dados["customer_id"])
        if not c or c.tenant_id != tenant_id or c.issuer_id != issuer.id:
            raise BloqueioFiscal("Destinatário inválido")
        dest = _snap_dest(c)
    elif modelo == "55":
        raise BloqueioFiscal("NF-e exige destinatário")
    hab = habilitacao(db, issuer, modelo, issuer.ambiente)
    serie = hab.serie if hab else "1"
    if transporte(modelo):
        return _criar_transporte(db, tenant_id, user_id, issuer, modelo, serie, dados, dest)
    doc = DfeDocument(
        tenant_id=tenant_id, issuer_id=issuer.id, customer_id=dados.get("customer_id"), modelo=modelo,
        ambiente=issuer.ambiente, serie=serie, operacao=dados.get("operacao", "venda"),
        natureza_operacao=dados.get("natureza_operacao") or "VENDA DE MERCADORIA",
        finalidade=dados.get("finalidade", "1"), tipo_nf=dados.get("tipo_nf", "1"),
        ind_final="1" if modelo == "65" else dados.get("ind_final", "0"),
        ind_pres=dados.get("ind_pres", "1"), destinatario=dest, emitente=_snap_emitente(issuer),
        info_adicional=dados.get("info_adicional"), criado_por=user_id, status="rascunho")
    db.add(doc)
    db.flush()
    for n, it in enumerate(dados.get("itens", []), start=1):
        p = db.get(Product, it["product_id"])
        if not p or p.tenant_id != tenant_id or p.issuer_id != issuer.id:
            raise BloqueioFiscal(f"Item {n}: produto inválido")
        vu = Decimal(str(it.get("valor_unitario") or p.valor_unitario or 0))
        if vu <= 0:
            raise BloqueioFiscal(f"Item {n}: valor unitário não informado")
        db.add(DocumentItem(tenant_id=tenant_id, document_id=doc.id, n_item=n, product_id=p.id, codigo=p.codigo,
                            descricao=p.descricao, ncm=p.ncm, cest=p.cest, gtin=p.gtin, origem=p.origem, unidade=p.unidade,
                            quantidade=Decimal(str(it["quantidade"])), valor_unitario=vu,
                            desconto=Decimal(str(it.get("desconto") or 0))))
    for pg in dados.get("pagamentos", []):
        db.add(Payment(tenant_id=tenant_id, document_id=doc.id, meio=pg["meio"], valor=Decimal(str(pg["valor"])),
                       descricao=pg.get("descricao")))
    for ch in dados.get("referencias", []):
        if not chv.valida(ch):
            raise BloqueioFiscal(f"Chave referenciada inválida: {ch}")
        db.add(DocumentReference(tenant_id=tenant_id, document_id=doc.id, chave=ch))
    db.flush()
    calcular(db, doc)
    audit.registrar(db, "dfe.criado", tenant_id=tenant_id, user_id=user_id, entidade="dfe", entidade_id=doc.id,
                    detalhes={"modelo": modelo})
    return doc


def _criar_transporte(db: Session, tenant_id, user_id, issuer: Issuer, modelo: str, serie: str, dados: dict,
                      dest: dict | None) -> DfeDocument:
    """CT-e / CT-e OS / MDF-e: sem itens nem motor de ICMS de mercadoria; o conteúdo vem em `transporte`."""
    d = dict(dados.get("transporte") or {})
    erros = tx.validar(modelo, d)
    if erros:
        raise BloqueioFiscal("; ".join(erros))
    if dados.get("info_adicional"):
        d["obs"] = dados["info_adicional"]
    valor = d.get("valor_prestacao") if modelo != "58" else (d.get("carga") or {}).get("valor")
    natureza = {"57": "PRESTACAO DE SERVICO DE TRANSPORTE", "67": "PRESTACAO DE SERVICO DE TRANSPORTE",
                "58": "MANIFESTO DE DOCUMENTOS FISCAIS"}[modelo]
    doc = DfeDocument(
        tenant_id=tenant_id, issuer_id=issuer.id, customer_id=dados.get("customer_id"), modelo=modelo,
        ambiente=issuer.ambiente, serie=serie, operacao="transporte",
        natureza_operacao=(d.get("natureza") or natureza)[:60], finalidade="1", tipo_nf="1", ind_final="0",
        ind_pres="0", destinatario=dest, emitente=_snap_emitente(issuer), info_adicional=dados.get("info_adicional"),
        dados_transporte=d, valor_total=Decimal(str(valor or "0")), totais={}, criado_por=user_id, status="rascunho")
    db.add(doc)
    db.flush()
    audit.registrar(db, "dfe.criado", tenant_id=tenant_id, user_id=user_id, entidade="dfe", entidade_id=doc.id,
                    detalhes={"modelo": modelo})
    return doc


def itens_de(db: Session, doc: DfeDocument) -> list[DocumentItem]:
    return list(db.scalars(select(DocumentItem).where(DocumentItem.document_id == doc.id).order_by(DocumentItem.n_item)))


def calcular(db: Session, doc: DfeDocument, data: dt.date | None = None) -> list[str]:
    """Aplica o motor tributário. Itens de devolução mantêm tributos proporcionais à nota de origem."""
    data = data or utcnow().astimezone(tz()).date()
    erros: list[str] = []
    itens = itens_de(db, doc)
    dest = doc.destinatario or {}
    for it in itens:
        if it.origem_item_recebido_id:
            continue
        ctx = motor.Contexto(modelo=doc.modelo, operacao=doc.operacao, uf_origem=doc.emitente["uf"],
                             uf_destino=dest.get("uf"), crt=doc.emitente.get("crt"), ind_ie_dest=dest.get("ind_ie_dest") or "9",
                             finalidade=doc.finalidade, ncm=it.ncm, product_id=it.product_id, data=data,
                             issuer_id=doc.issuer_id)
        try:
            regra, versao = motor.escolher_regra(db, doc.tenant_id, ctx)
            res = motor.calcular_item(versao, regra, quantidade=it.quantidade, valor_unitario=it.valor_unitario,
                                      desconto=it.desconto, origem=it.origem, crt=doc.emitente.get("crt"), data=data)
            it.cfop, it.tributos, it.trilha, it.regra_versao_id = res.cfop, res.tributos, res.trilha, res.regra_versao_id
            it.valor_bruto = Decimal(res.tributos["v_prod"])
        except BloqueioFiscal as e:
            erros.append(f"Item {it.n_item}: {e}")
            it.tributos, it.trilha = {}, [str(e)]
    if not erros:
        doc.totais = motor.totalizar([it.tributos for it in itens])
        ipi_dev = sum((Decimal(it.tributos.get("ipi_devol", {}).get("v_ipi_devol", "0")) for it in itens), Decimal("0"))
        if ipi_dev:
            doc.totais["v_ipi_devol"] = str(motor.r2(ipi_dev))
            doc.totais["v_nf"] = str(motor.r2(Decimal(doc.totais["v_nf"]) + ipi_dev))
        doc.valor_total = Decimal(doc.totais["v_nf"])
        doc.status_motivo = None
    else:
        doc.totais = {}
        doc.status_motivo = "; ".join(erros)[:800]
    db.flush()
    return erros


def validar_negocio(db: Session, doc: DfeDocument) -> list[str]:
    if transporte(doc.modelo):
        return tx.validar(doc.modelo, doc.dados_transporte or {})
    e: list[str] = []
    itens = itens_de(db, doc)
    if not itens:
        e.append("Sem itens")
    if len(itens) > 990:
        e.append("Máximo de 990 itens")
    if not doc.totais:
        e.append(doc.status_motivo or "Tributos não calculados")
    pags = list(db.scalars(select(Payment).where(Payment.document_id == doc.id)))
    if not pags:
        e.append("Informe ao menos uma forma de pagamento")
    elif doc.totais and pags[0].meio != "90":
        if sum(Decimal(p.valor) for p in pags) < Decimal(doc.totais["v_nf"]):
            e.append("Pagamentos menores que o total da nota")
    if doc.modelo == "65":
        if doc.destinatario and doc.destinatario.get("ind_ie_dest") == "1":
            e.append("NFC-e não admite destinatário contribuinte do ICMS")
        if doc.finalidade != "1":
            e.append("NFC-e: somente finalidade normal")
    if doc.finalidade == "4" and not db.scalar(select(func.count()).where(DocumentReference.document_id == doc.id)):
        e.append("Devolução exige NF-e referenciada")
    if any(not it.cfop for it in itens):
        e.append("Item sem CFOP")
    return e


# =========================================================================== aprovação / ações
def enviar_aprovacao(db: Session, doc: DfeDocument) -> None:
    if doc.status != "rascunho":
        raise BloqueioFiscal("Somente rascunhos")
    itens = itens_de(db, doc)
    erros = calcular(db, doc) if itens and not any(it.origem_item_recebido_id for it in itens) else []
    erros += validar_negocio(db, doc)
    if erros:
        raise BloqueioFiscal("; ".join(erros))
    doc.status = "aguardando_aprovacao"


def revisar(db: Session, doc: DfeDocument, user_id) -> None:
    doc.revisado_por, doc.revisado_em = user_id, utcnow()


def aprovar(db: Session, doc: DfeDocument, user_id, role: str) -> None:
    if doc.status != "aguardando_aprovacao":
        raise BloqueioFiscal("Somente documentos aguardando aprovação")
    if doc.revisao_fiscal_exigida and not doc.revisado_em:
        raise BloqueioFiscal("Este documento exige revisão fiscal registrada antes da aprovação")
    if doc.ambiente == "producao" and role != "admin":
        raise BloqueioFiscal("Aprovação em produção exige administrador")
    erros = validar_negocio(db, doc)
    if erros:
        raise BloqueioFiscal("; ".join(erros))
    doc.status, doc.aprovado_por, doc.aprovado_em = "pendente", user_id, utcnow()
    doc.next_attempt_at = utcnow()


def descartar(db: Session, doc: DfeDocument) -> None:
    if doc.ambiente == "homologacao" and doc.status in ("rejeitado", "bloqueado"):
        # homologação não tem validade jurídica: a rejeição vista e corrigida sai da lista e do alerta
        doc.status, doc.status_motivo = "descartado", f"Descartado (homologação, sem validade jurídica) — {doc.status_motivo or ''}"[:600]
        return
    if doc.transmitido_em:
        raise BloqueioFiscal("Documento já transmitido: use consulta, cancelamento ou inutilização — não descarte local")
    if doc.status in FINAIS or doc.status in ("transmitindo", "aguardando_retorno", "resultado_incerto", "contingencia_offline"):
        raise BloqueioFiscal(f"Não é possível descartar em '{doc.status}'")
    doc.status, doc.status_motivo = "descartado", "Descartado pelo usuário (sem efeito fiscal)"


def solicitar_contingencia(db: Session, doc: DfeDocument, justificativa: str, user_id) -> None:
    """NFC-e offline (tpEmis=9) ou NF-e na SVC da UF: SVC-RS (tpEmis=7) para MS, SVC-AN (tpEmis=6) para SP
    (MOC 7.0, Anexo III).
    Nunca para documento já preparado/transmitido em emissão normal."""
    issuer = db.get(Issuer, doc.issuer_id)
    cap = capacidade(db, doc.modelo, issuer.uf)
    adaptador(doc.modelo).exigir("contingencia")
    if not cap or not cap.contingencia_permitida:
        raise BloqueioFiscal("Contingência não permitida para este modelo/UF")
    if doc.ambiente != "simulado":
        hab = habilitacao(db, issuer, doc.modelo, doc.ambiente)
        if not hab or not hab.contingencia_autorizada:
            raise BloqueioFiscal("Contingência não autorizada para este emissor/ambiente")
    if doc.xml_path or doc.transmitido_em or doc.status not in ("pendente", "aguardando_aprovacao"):
        raise BloqueioFiscal("Documento já preparado ou transmitido em emissão normal: consulte a situação. "
                             "Contingência não pode ser usada para contornar resposta ambígua ou evitar duplicidade.")
    if len((justificativa or "").strip()) < 15:
        raise BloqueioFiscal("Justificativa da contingência deve ter ao menos 15 caracteres")
    from .catalogo import NFE_UFS
    doc.tp_emis = NFE_UFS.get(issuer.uf, NFE_UFS["MS"])[1] if doc.modelo == "55" else "9"
    doc.dh_cont = utcnow().astimezone(tz()).replace(microsecond=0)
    doc.x_just_cont = justificativa.strip()[:256]
    audit.registrar(db, "dfe.contingencia", tenant_id=doc.tenant_id, user_id=user_id, entidade="dfe", entidade_id=doc.id)


# =========================================================================== travas
def travas(db: Session, doc: DfeDocument, issuer: Issuer) -> str | None:
    s = get_settings()
    if pausa_geral(db):
        return "Pausa geral ativa"
    cap = capacidade(db, doc.modelo, issuer.uf)
    if not cap or not cap.adaptador:
        return "Modelo sem adaptador validado"
    if not issuer.ativo:
        return "Emissor inativo"
    if doc.ambiente != issuer.ambiente:
        return f"Ambiente do documento ({doc.ambiente}) difere do ambiente atual do emissor ({issuer.ambiente})"
    if doc.ambiente == "simulado":
        return None
    hab = habilitacao(db, issuer, doc.modelo, doc.ambiente)
    if not hab or not hab.credenciamento_confirmado:
        return f"Credenciamento do emissor para o modelo {doc.modelo} em {doc.ambiente} não confirmado"
    if not xsd_modelo(doc.modelo).is_file():
        return f"XSD oficial ({xsd_modelo(doc.modelo).name}) ausente em XSD_DIR — transmissão bloqueada"
    if doc.modelo in ("55", "65") and nfe_xml.resp_tec(s) is None:
        return "Responsável técnico (RESP_TEC_CNPJ/CONTATO/EMAIL/FONE) não configurado no servidor — obrigatório na SEFAZ-MS"
    if doc.modelo == "65" and (not hab.csc_id or not hab.csc_enc):
        return "CSC da NFC-e não configurado"
    if doc.ambiente == "homologacao":
        return None if s.dfe_homologacao_habilitada else "Homologação DF-e desabilitada no servidor (DFE_HOMOLOGACAO_HABILITADA)"
    if s.app_env != "producao" or not s.dfe_producao_habilitada:
        return "Produção DF-e bloqueada no servidor"
    if not cap.producao_habilitada:
        return f"Produção não habilitada na matriz para o modelo {doc.modelo}/{issuer.uf}"
    if not hab.autorizado or not issuer.producao_autorizada:
        return "Emissor sem autorização administrativa de produção para este modelo"
    return None


# =========================================================================== numeração
def _faixas_inutilizadas(db: Session, issuer_id, modelo, ambiente, serie) -> list[tuple[int, int]]:
    return [(a, b) for a, b in db.execute(select(Inutilizacao.numero_inicial, Inutilizacao.numero_final).where(
        Inutilizacao.issuer_id == issuer_id, Inutilizacao.modelo == modelo, Inutilizacao.ambiente == ambiente,
        Inutilizacao.serie == serie, Inutilizacao.status.in_(("pendente", "registrado", "resultado_incerto")))).all()]


def alocar_numero(db: Session, doc: DfeDocument) -> int:
    db.execute(pg_insert(NumberingSequence).values(id=uuid.uuid4(), tenant_id=doc.tenant_id, issuer_id=doc.issuer_id,
                                                   modelo=doc.modelo, ambiente=doc.ambiente, serie=doc.serie,
                                                   ultimo_numero=0).on_conflict_do_nothing(constraint="uq_numbering"))
    seq = db.scalar(select(NumberingSequence).where(NumberingSequence.issuer_id == doc.issuer_id,
                                                    NumberingSequence.modelo == doc.modelo,
                                                    NumberingSequence.ambiente == doc.ambiente,
                                                    NumberingSequence.serie == doc.serie).with_for_update())
    faixas = _faixas_inutilizadas(db, doc.issuer_id, doc.modelo, doc.ambiente, doc.serie)
    n = seq.ultimo_numero + 1
    while any(a <= n <= b for a, b in faixas):
        n += 1
    if n > 999_999_999:
        raise BloqueioFiscal("Numeração esgotada para a série")
    seq.ultimo_numero = n
    return n


# =========================================================================== preparo / transmissão
def _csc(db: Session, doc: DfeDocument, issuer: Issuer) -> tuple[str, str]:
    hab = habilitacao(db, issuer, doc.modelo, doc.ambiente)
    if hab and hab.csc_id and hab.csc_enc:
        return hab.csc_id, decrypt(hab.csc_enc).decode()
    if doc.ambiente == "simulado":
        return "000001", "CSC-SIMULADO-SEM-VALOR"
    raise BloqueioFiscal("CSC não configurado")


def preparar(db: Session, doc: DfeDocument, issuer: Issuer, mat) -> None:
    numero = alocar_numero(db, doc)
    agora = utcnow().astimezone(tz()).replace(microsecond=0)
    doc.dh_emi = agora
    cnf = chv.gerar_cnf(numero)
    chave = chv.montar(issuer.uf, agora.date(), issuer.cnpj, doc.modelo, doc.serie, numero, doc.tp_emis, cnf)
    if transporte(doc.modelo):
        xml = tx.montar(doc.modelo, copy.deepcopy(doc.dados_transporte or {}), doc.emitente, serie=doc.serie, numero=numero, cnf=cnf,
                        chave=chave, dh=agora, ambiente=doc.ambiente, tp_emis=doc.tp_emis)
        tx.assinar(xml, mat.key_pem, mat.cert_pem)
        doc.qr_code = xml.findtext(".//{*}qrCodCTe") or xml.findtext(".//{*}qrCodMDFe")
        _gravar_preparado(doc, issuer, xml, mat, chave, cnf, numero, agora)
        return
    itens = itens_de(db, doc)
    pags = list(db.scalars(select(Payment).where(Payment.document_id == doc.id)))
    refs = list(db.scalars(select(DocumentReference).where(DocumentReference.document_id == doc.id)))
    xml = nfe_xml.montar(doc, itens, pags, refs, chave=chave, cnf=cnf, numero=numero)
    inf = xml.find(f"{{{nfe_xml.NS}}}infNFe")
    dsig.assinar(inf, mat.key_pem, mat.cert_pem, "sha1")
    if doc.modelo == "65":
        ws = _ws("65", doc.ambiente)
        csc_id, csc = _csc(db, doc, issuer)
        hab = habilitacao(db, issuer, doc.modelo, doc.ambiente)
        versao_qr = hab.qrcode_versao if hab else "2"
        url_qr = ws.get("urlQRCode", "http://simulado.local/nfce/qrcode")
        if doc.tp_emis == "9":
            qr = qrcode_nfce.montar(versao_qr, url_qr, chave, nfe_xml.tp_amb(doc.ambiente), csc_id, csc, offline=True,
                                    dia=f"{agora:%d}", v_nf=nfe_xml.m2(doc.totais["v_nf"]), digest_b64=dsig.digest_value(xml))
        else:
            qr = qrcode_nfce.montar(versao_qr, url_qr, chave, nfe_xml.tp_amb(doc.ambiente), csc_id, csc)
        nfe_xml.adicionar_supl(xml, qr, ws.get("urlChave", "simulado.local/nfce/consulta"))
        doc.qr_code, doc.url_chave = qr, ws.get("urlChave", "simulado.local/nfce/consulta")
    _gravar_preparado(doc, issuer, xml, mat, chave, cnf, numero, agora)


SUFIXO = {"55": "nfe", "65": "nfe", "57": "cte", "67": "cteos", "58": "mdfe"}
SUFIXO_PROC = {"55": "procNFe", "65": "procNFe", "57": "procCTe", "67": "procCTeOS", "58": "procMDFe"}


def _gravar_preparado(doc: DfeDocument, issuer: Issuer, xml, mat, chave: str, cnf: str, numero: int, agora) -> None:
    dsig.verificar(xml, mat.cert_pem)
    obrigatorio = doc.ambiente != "simulado"
    if obrigatorio or xsd_modelo(doc.modelo).is_file():
        erros = validar_xsd(xml, doc.modelo)
        if erros:
            raise BloqueioFiscal("XSD: " + "; ".join(erros[:8]))
    data = serializar(xml)
    rel = f"{doc.tenant_id}/{issuer.id}/dfe{doc.modelo}/{doc.ambiente}/{agora:%Y-%m}/{chave}-{SUFIXO[doc.modelo]}.xml"
    storage.write_once(rel, data)
    doc.numero, doc.cnf, doc.chave = numero, cnf, chave
    doc.xml_path, doc.xml_sha256 = rel, storage.sha256(data)
    doc.status = "contingencia_offline" if doc.tp_emis == "9" else "transmitindo"


_schema = {}


def validar_xsd_nfe(xml) -> list[str]:
    return validar_xsd(xml, "55")


def validar_xsd(xml, modelo: str) -> list[str]:
    p = str(xsd_modelo(modelo).resolve())
    if p not in _schema:
        _schema[p] = carregar_schema(p)[0]
    sch = _schema[p]
    return [] if sch.validate(xml) else [f"linha {e.line}: {e.message}" for e in sch.error_log]


def _uf_do(doc_or_modelo) -> str:
    """UF do emitente: atributo `uf` (inutilização/distribuição) ou o snapshot do emitente do documento."""
    if isinstance(doc_or_modelo, str):
        return "MS"
    emit = getattr(doc_or_modelo, "emitente", None)
    return getattr(doc_or_modelo, "uf", None) or (emit.get("uf") if isinstance(emit, dict) else None) or "MS"


def cliente_padrao(db: Session, doc_or_modelo, ambiente: str, mat):
    from .catalogo import NFE_UFS
    from .sefaz import SefazSoap, SimuladorSefaz
    modelo = doc_or_modelo if isinstance(doc_or_modelo, str) else doc_or_modelo.modelo
    uf = _uf_do(doc_or_modelo)
    if transporte(modelo):
        from .transporte.sefaz import SimuladorTransporte, TransporteSoap
        if ambiente == "simulado":
            return SimuladorTransporte(db, modelo)
        return TransporteSoap(modelo, "MS", ambiente, mat.cert_pem, mat.key_pem, mat.chain_pem)
    if ambiente == "simulado":
        return SimuladorSefaz(db, modelo=modelo)
    svc = None
    if modelo == "55" and getattr(doc_or_modelo, "tp_emis", "1") in ("6", "7"):
        svc = NFE_UFS.get(uf, NFE_UFS["MS"])[0]
    return SefazSoap(modelo, uf, ambiente, mat.cert_pem, mat.key_pem, mat.chain_pem, svc=svc)


def _tentativa(db, doc, operacao, inicio, ret=None, resultado=None):
    db.add(TransmissionAttempt(tenant_id=doc.tenant_id, document_id=doc.id, modelo=doc.modelo, ambiente=doc.ambiente,
                               operacao=operacao, resultado=resultado or (ret.tipo if ret else "erro"),
                               cstat=getattr(ret, "cstat", None), xmotivo=(getattr(ret, "xmotivo", None) or "")[:400] or None,
                               iniciado_em=inicio, finalizado_em=utcnow()))


def _claim(db: Session, status: tuple[str, ...], agora: dt.datetime, worker: str) -> DfeDocument | None:
    s = get_settings()
    sub = (select(DfeDocument.id).where(DfeDocument.status.in_(status),
                                        or_(DfeDocument.next_attempt_at.is_(None), DfeDocument.next_attempt_at <= agora),
                                        or_(DfeDocument.lease_until.is_(None), DfeDocument.lease_until < agora))
           .order_by(DfeDocument.next_attempt_at).limit(1).with_for_update(skip_locked=True)).scalar_subquery()
    did = db.execute(update(DfeDocument).where(DfeDocument.id == sub).values(
        lease_owner=worker, lease_until=agora + dt.timedelta(seconds=s.worker_lease_s), tentativas=DfeDocument.tentativas + 1)
        .returning(DfeDocument.id)).scalar()
    db.commit()
    db.expire_all()
    return db.get(DfeDocument, did) if did else None


def _bloquear(db: Session, doc: DfeDocument, motivo: str) -> DfeDocument:
    doc.status, doc.status_motivo = "bloqueado", motivo[:800]
    doc.lease_owner = doc.lease_until = None
    audit.registrar(db, "dfe.bloqueado", tenant_id=doc.tenant_id, entidade="dfe", entidade_id=doc.id,
                    detalhes={"motivo": motivo})
    db.commit()
    return doc


def _protegido(db: Session, doc: DfeDocument, fn, client_factory, agora: dt.datetime) -> DfeDocument:
    """Executa a etapa de um documento; erro inesperado fica nele e não para a fila dos outros."""
    did = doc.id
    try:
        return fn(db, doc, client_factory, agora)
    except Exception as e:  # noqa: BLE001
        db.rollback()
        db.expire_all()
        log.exception("Erro inesperado no documento %s", did)
        doc = db.get(DfeDocument, did)
        texto = f"Erro inesperado: {type(e).__name__}: {str(e)[:200]}"
        if doc.status in ("pendente", "transmitindo", "contingencia_offline"):
            if doc.transmitido_em:  # pode ter chegado à SEFAZ: só a consulta pela chave esclarece
                _incerto(db, doc, texto, agora)
                return doc
            if doc.tentativas >= 3 and doc.tp_emis != "9":
                return _bloquear(db, doc, texto)
        return _adiar(db, doc, texto, agora + dt.timedelta(minutes=10))


def _adiar(db: Session, doc: DfeDocument, motivo: str, quando: dt.datetime) -> DfeDocument:
    """Mantém a situação e tenta de novo mais tarde."""
    if doc.status == "transmitindo":  # assinado e não enviado: volta para a fila com o mesmo XML
        doc.status = "contingencia_offline" if doc.tp_emis == "9" else "pendente"
    doc.status_motivo, doc.next_attempt_at = motivo[:800], quando
    doc.lease_owner = doc.lease_until = None
    db.commit()
    return doc


def processar_um(db: Session, client_factory=None, worker: str = WORKER_ID, agora: dt.datetime | None = None):
    agora = agora or utcnow()
    if pausa_geral(db):
        return None
    doc = _claim(db, ("pendente", "contingencia_offline"), agora, worker)
    return _protegido(db, doc, _transmitir, client_factory, agora) if doc else None


def _transmitir(db: Session, doc: DfeDocument, client_factory, agora: dt.datetime) -> DfeDocument:
    from .sefaz import FalhaTransitoriaSefaz
    s = get_settings()
    issuer = db.get(Issuer, doc.issuer_id)
    motivo = travas(db, doc, issuer)
    if motivo:
        if doc.status == "contingencia_offline":  # documento já emitido offline: só aguarda
            doc.lease_owner = doc.lease_until = None
            doc.status_motivo, doc.next_attempt_at = motivo, agora + dt.timedelta(minutes=10)
            db.commit()
            return doc
        return _bloquear(db, doc, motivo)
    try:
        mat = material_certificado(db, issuer, doc.ambiente)
    except Exception as e:
        return _bloquear(db, doc, f"Certificado: {e}")
    if not doc.xml_path:
        try:
            preparar(db, doc, issuer, mat)
            db.commit()
        except BloqueioFiscal as e:
            db.rollback()
            return _bloquear(db, db.get(DfeDocument, doc.id), str(e))
    elif storage.sha256(storage.read(doc.xml_path)) != doc.xml_sha256:
        return _bloquear(db, doc, "Hash do XML assinado não confere — arquivo alterado")
    estado_falha = "contingencia_offline" if doc.tp_emis == "9" else "pendente"
    doc.transmitido_em = utcnow()
    db.commit()
    client = (client_factory or cliente_padrao)(db, doc, doc.ambiente, mat)
    inicio = utcnow()
    try:
        ret = client.autorizar(storage.read(doc.xml_path), sincrono=s.dfe_envio_sincrono)
    except FalhaTransitoriaSefaz as e:
        db.rollback()
        _tentativa(db, doc, "autorizacao", inicio, resultado="transitorio")
        doc.transmitido_em = None
        doc.status, doc.status_motivo = estado_falha, f"Autorizador indisponível: {str(e)[:200]}"
        doc.next_attempt_at = agora + _backoff(doc.tentativas)
        doc.lease_owner = doc.lease_until = None
        if doc.tentativas >= s.max_tentativas_transitorias and doc.tp_emis == "1":
            return _bloquear(db, doc, "Falhas transitórias repetidas")
        db.commit()
        return doc
    except Exception as e:
        db.rollback()
        _tentativa(db, doc, "autorizacao", inicio, resultado="excecao")
        _incerto(db, doc, f"Erro após envio: {type(e).__name__}", agora)
        return doc
    _tentativa(db, doc, "autorizacao", inicio, ret)
    aplicar_retorno(db, doc, ret, agora)
    return doc


def _incerto(db, doc, motivo, agora):
    doc.status, doc.status_motivo = "resultado_incerto", motivo[:800]
    doc.next_attempt_at = agora + dt.timedelta(minutes=2)
    doc.lease_owner = doc.lease_until = None
    audit.registrar(db, "dfe.resultado_incerto", tenant_id=doc.tenant_id, entidade="dfe", entidade_id=doc.id,
                    detalhes={"motivo": motivo, "chave": doc.chave})
    db.commit()


def aplicar_retorno(db: Session, doc: DfeDocument, ret, agora: dt.datetime) -> None:
    from .sefaz import montar_proc
    if transporte(doc.modelo):
        from .transporte.sefaz import montar_proc
    doc.cstat, doc.xmotivo = ret.cstat, (ret.xmotivo or "")[:400] or None
    doc.lease_owner = doc.lease_until = None
    if ret.tipo in ("autorizado", "denegado"):
        if ret.xml_ret:
            proc = montar_proc(storage.read(doc.xml_path), ret.xml_ret)
            doc.xml_proc_path = storage.write_new_version(doc.xml_path.replace(f"-{SUFIXO[doc.modelo]}.xml", f"-{SUFIXO_PROC[doc.modelo]}.xml"), proc)
        doc.protocolo = ret.protocolo
        doc.status = "autorizado" if ret.tipo == "autorizado" else "denegado"
        doc.status_motivo = None if ret.tipo == "autorizado" else ret.xmotivo
        doc.autorizado_em = utcnow() if ret.tipo == "autorizado" else None
        audit.registrar(db, f"dfe.{doc.status}", tenant_id=doc.tenant_id, entidade="dfe", entidade_id=doc.id,
                        detalhes={"chave": doc.chave, "cstat": ret.cstat})
        db.commit()
        return
    if ret.tipo == "recebido":
        doc.status, doc.recibo = "aguardando_retorno", ret.recibo or doc.recibo
        doc.status_motivo = f"{ret.cstat} {ret.xmotivo}"
        doc.next_attempt_at = agora + dt.timedelta(seconds=30)
        db.commit()
        return
    if ret.tipo == "incerto":
        _incerto(db, doc, "Resposta ambígua (timeout/erro) após o envio", agora)
        return
    if ret.cstat in ("204", "539"):
        _incerto(db, doc, f"{ret.cstat} {ret.xmotivo} — consultando situação pela chave", agora)
        return
    doc.status, doc.status_motivo = "rejeitado", f"{ret.cstat}: {ret.xmotivo}"[:800]
    audit.registrar(db, "dfe.rejeitado", tenant_id=doc.tenant_id, entidade="dfe", entidade_id=doc.id,
                    detalhes={"cstat": ret.cstat})
    db.commit()


def reconciliar_um(db: Session, client_factory=None, worker: str = WORKER_ID, agora: dt.datetime | None = None):
    """Retorno assíncrono: consulta o recibo (NFeRetAutorizacao)."""
    agora = agora or utcnow()
    doc = _claim(db, ("aguardando_retorno",), agora, worker)
    return _protegido(db, doc, _consultar_recibo, client_factory, agora) if doc else None


def _certificado_ou_espera(db: Session, doc: DfeDocument, agora: dt.datetime):
    """Certificado para consultar um documento já enviado. Sem ele (vencido, retirado) a situação não muda: a
    consulta volta sozinha de hora em hora e se resolve quando o certificado novo for enviado."""
    try:
        return material_certificado(db, db.get(Issuer, doc.issuer_id), doc.ambiente)
    except Exception as e:  # noqa: BLE001
        _adiar(db, doc, f"Consulta à SEFAZ esperando o certificado: {e}", agora + dt.timedelta(hours=1))
        return None


def _consultar_recibo(db: Session, doc: DfeDocument, client_factory, agora: dt.datetime) -> DfeDocument:
    s = get_settings()
    mat = _certificado_ou_espera(db, doc, agora)
    if mat is None:
        return doc
    client = (client_factory or cliente_padrao)(db, doc, doc.ambiente, mat)
    inicio = utcnow()
    ret = client.ret_autorizacao(doc.recibo)
    _tentativa(db, doc, "ret_autorizacao", inicio, ret)
    if ret.tipo == "recebido" or ret.tipo == "erro":
        doc.consultas += 1
        if doc.consultas >= s.max_consultas_incerto * 3:
            _incerto(db, doc, "Recibo sem processamento após várias consultas — consultar pela chave", agora)
            return doc
        doc.next_attempt_at = agora + dt.timedelta(seconds=30 * doc.consultas)
        doc.lease_owner = doc.lease_until = None
        db.commit()
        return doc
    aplicar_retorno(db, doc, ret, agora)
    return doc


def resolver_incerto_um(db: Session, client_factory=None, worker: str = WORKER_ID, agora: dt.datetime | None = None):
    agora = agora or utcnow()
    doc = _claim(db, ("resultado_incerto",), agora, worker)
    return _protegido(db, doc, _consultar_situacao, client_factory, agora) if doc else None


def _consultar_situacao(db: Session, doc: DfeDocument, client_factory, agora: dt.datetime) -> DfeDocument:
    s = get_settings()
    mat = _certificado_ou_espera(db, doc, agora)
    if mat is None:
        return doc
    client = (client_factory or cliente_padrao)(db, doc, doc.ambiente, mat)
    inicio = utcnow()
    ret = client.consultar(doc.chave)
    _tentativa(db, doc, "consulta", inicio, ret)
    doc.consultas += 1
    if ret.tipo in ("autorizado", "denegado"):
        aplicar_retorno(db, doc, ret, agora)
        return doc
    if ret.tipo == "cancelado":
        doc.status, doc.status_motivo = "cancelado", "Consulta: documento cancelado no autorizador"
        doc.lease_owner = doc.lease_until = None
        db.commit()
        return doc
    if doc.consultas >= s.max_consultas_incerto:
        return _bloquear(db, doc, f"Situação sem certeza após {doc.consultas} consultas ({ret.cstat or ''} "
                                  f"{ret.xmotivo or ''}). Revisão manual: confirme no portal antes de reenviar o MESMO XML.")
    doc.next_attempt_at = agora + dt.timedelta(minutes=2 * doc.consultas)
    doc.lease_owner = doc.lease_until = None
    db.commit()
    return doc


def reenviar_mesmo_xml(db: Session, doc: DfeDocument, role: str) -> None:
    if role != "admin":
        raise BloqueioFiscal("Somente administrador")
    if doc.status != "bloqueado" or not doc.xml_path:
        raise BloqueioFiscal("Disponível apenas para documento bloqueado com XML assinado")
    doc.status, doc.status_motivo, doc.next_attempt_at = "pendente", "Reenvio manual do MESMO XML", utcnow()
    doc.tentativas = doc.consultas = 0


def recuperar_leases(db: Session, agora: dt.datetime | None = None) -> int:
    agora = agora or utcnow()
    db.expire_all()
    n = 0
    for doc in db.scalars(select(DfeDocument).where(DfeDocument.status == "transmitindo",
                                                    DfeDocument.lease_until < agora).with_for_update(skip_locked=True)):
        if doc.transmitido_em:
            doc.status, doc.status_motivo = "resultado_incerto", "Worker interrompido após envio — consultar pela chave"
        else:
            doc.status = "contingencia_offline" if doc.tp_emis == "9" else "pendente"
        doc.lease_owner = doc.lease_until = None
        doc.next_attempt_at = agora
        n += 1
    db.commit()
    return n


# =========================================================================== eventos
EVENTO_ENVIOS = 8        # sem resposta: manda o MESMO pedido assinado até 8 vezes (cerca de 2h20 no total)
EVENTO_ESPERA_MIN = 5    # espera 5 min depois do 1º envio, 10 depois do 2º, 15 depois do 3º...


def _na_fila(modelo, agora: dt.datetime):
    """Pendente, ou sem resposta clara e já na hora de mandar de novo."""
    return or_(modelo.status == "pendente",
               and_(modelo.status == "resultado_incerto", modelo.envios < EVENTO_ENVIOS,
                    modelo.updated_at + func.make_interval(0, 0, 0, 0, 0, EVENTO_ESPERA_MIN * modelo.envios) <= agora))


def _reabrir(pedido) -> bool:
    """Pedido que esgotou os envios sem resposta: o usuário pede de novo e o mesmo XML volta para a fila."""
    if pedido is None or pedido.status != "resultado_incerto" or pedido.envios < EVENTO_ENVIOS:
        return False
    pedido.status, pedido.envios = "pendente", 1  # 1 = já foi enviado antes; duplicidade confirma o registro
    return True


def _ja_registrado(modelo: str, tipo: str, cstat: str | None) -> bool:
    """Recusa de um REENVIO que só acontece porque o envio anterior foi registrado."""
    codigos = {"573"}  # duplicidade de evento (mesma chave, tipo e sequência)
    if transporte(modelo):
        codigos.add("631")
    if tipo == "110111":
        codigos |= {"218", "420"}  # documento já cancelado
    elif tipo == "110112":
        codigos.add("609")  # MDF-e já encerrado
    return cstat in codigos


def _gravar_retorno(pedido, ret) -> None:
    pedido.cstat, pedido.xmotivo = (ret.cstat or None) and ret.cstat[:4], (ret.xmotivo or "")[:400] or None
    pedido.protocolo = ret.protocolo or pedido.protocolo


def _pedido_com_erro(db: Session, modelo, pid, erro: Exception):
    """Erro inesperado num pedido: se pode ter saído fica sem resposta (e é reenviado); a fila segue."""
    db.rollback()
    db.expire_all()
    log.error("Erro inesperado no pedido %s", pid, exc_info=erro)
    p = db.get(modelo, pid)
    if p.status in ("pendente", "resultado_incerto"):
        p.status = "resultado_incerto" if p.envios else "rejeitado"
        p.xmotivo = f"Erro inesperado: {type(erro).__name__}: {str(erro)[:200]}"
        p.updated_at = utcnow()
    db.commit()
    return p


def _evento_aberto(db: Session, doc: DfeDocument, tipo: str, user_id) -> DfeEvent | None:
    """Cancelamento e encerramento só têm um pedido por vez. Recusado não conta; sem resposta é reaberto."""
    ev = db.scalar(select(DfeEvent).where(DfeEvent.document_id == doc.id, DfeEvent.tipo_evento == tipo,
                                          DfeEvent.status != "rejeitado").with_for_update())
    if ev is None:
        return None
    if not _reabrir(ev):
        raise BloqueioFiscal("Já existe pedido de " + ("cancelamento" if tipo == "110111" else "encerramento"))
    db.flush()
    audit.registrar(db, "dfe.evento_reenviado", tenant_id=doc.tenant_id, user_id=user_id, entidade="dfe",
                    entidade_id=doc.id, detalhes={"tipo": tipo, "n_seq": ev.n_seq})
    return ev


def _proxima_sequencia(db: Session, doc: DfeDocument, tipo: str) -> int:
    """Evento recusado pela SEFAZ não ocupa a sequência."""
    return (db.scalar(select(func.max(DfeEvent.n_seq)).where(
        DfeEvent.document_id == doc.id, DfeEvent.tipo_evento == tipo, DfeEvent.status != "rejeitado")) or 0) + 1


def solicitar_evento(db: Session, doc: DfeDocument, tipo: str, dados: dict, user_id) -> DfeEvent:
    ad = adaptador(doc.modelo)
    ad.exigir(f"event:{tipo}")
    if doc.status != "autorizado":
        raise BloqueioFiscal("Eventos só para documento autorizado")
    if tipo == "110111":
        j = (dados.get("justificativa") or "").strip()
        if not 15 <= len(j) <= 255:
            raise BloqueioFiscal("Justificativa do cancelamento: 15 a 255 caracteres")
        if aberto := _evento_aberto(db, doc, tipo, user_id):
            return aberto
        n_seq, dados = 1, {"justificativa": j, "protocolo": doc.protocolo}
    elif tipo == "110110":
        c = (dados.get("correcao") or "").strip()
        if not 15 <= len(c) <= 1000:
            raise BloqueioFiscal("Texto da correção: 15 a 1000 caracteres")
        n_seq = _proxima_sequencia(db, doc, tipo)
        if n_seq > 20:
            raise BloqueioFiscal("Limite de 20 cartas de correção")
        dados = {"correcao": c}
    elif tipo == "110112":
        if not (dados.get("uf") in chv.CUF and len(str(dados.get("municipio_ibge") or "")) == 7):
            raise BloqueioFiscal("Encerramento: informe UF e município (IBGE, 7 dígitos) de encerramento")
        data = dados.get("data") or utcnow().astimezone(tz()).date().isoformat()
        try:
            dt.date.fromisoformat(data)
        except ValueError as e:
            raise BloqueioFiscal("Encerramento: data inválida (AAAA-MM-DD)") from e
        if aberto := _evento_aberto(db, doc, tipo, user_id):
            return aberto
        n_seq = 1
        dados = {"protocolo": doc.protocolo, "data": data, "uf": dados["uf"], "municipio_ibge": str(dados["municipio_ibge"])}
    elif tipo == "110114":
        nome, cpf = (dados.get("nome") or "").strip(), "".join(ch for ch in str(dados.get("cpf") or "") if ch.isdigit())
        if not (2 <= len(nome) <= 60) or len(cpf) != 11:
            raise BloqueioFiscal("Inclusão de condutor: nome (2 a 60) e CPF (11 dígitos)")
        n_seq = _proxima_sequencia(db, doc, tipo)
        dados = {"nome": nome, "cpf": cpf}
    else:
        raise BloqueioFiscal(f"Evento {tipo} não implementado")
    ev = DfeEvent(tenant_id=doc.tenant_id, document_id=doc.id, tipo_evento=tipo, n_seq=n_seq, dados=dados,
                  created_by=user_id)
    db.add(ev)
    db.flush()
    audit.registrar(db, "dfe.evento_solicitado", tenant_id=doc.tenant_id, user_id=user_id, entidade="dfe",
                    entidade_id=doc.id, detalhes={"tipo": tipo, "n_seq": n_seq})
    return ev


def processar_evento_um(db: Session, client_factory=None, agora: dt.datetime | None = None) -> DfeEvent | None:
    db.expire_all()
    if pausa_geral(db):
        return None
    ev = db.scalar(select(DfeEvent).where(_na_fila(DfeEvent, agora or utcnow())).order_by(DfeEvent.created_at)
                   .limit(1).with_for_update(skip_locked=True))
    if not ev:
        return None
    eid = ev.id
    try:
        return _enviar_evento(db, ev, client_factory)
    except Exception as e:  # noqa: BLE001
        return _pedido_com_erro(db, DfeEvent, eid, e)


def _enviar_evento(db: Session, ev: DfeEvent, client_factory) -> DfeEvent:
    doc = db.get(DfeDocument, ev.document_id)
    issuer = db.get(Issuer, doc.issuer_id)
    if doc.ambiente != issuer.ambiente:
        ev.status, ev.xmotivo = "rejeitado", "Ambiente do documento difere do emissor"
        db.commit()
        return ev
    base = doc.xml_path.rsplit("/", 1)[0]
    try:
        mat = material_certificado(db, issuer, doc.ambiente)
        if ev.xml_path and storage.exists(ev.xml_path):
            data = storage.read(ev.xml_path)  # reenvio: o mesmo pedido assinado
        else:
            dh = utcnow().astimezone(tz()).replace(microsecond=0)
            if transporte(doc.modelo):
                xml = tx.evento(doc.modelo, ev.tipo_evento, chave=doc.chave, cnpj=issuer.cnpj, ambiente=doc.ambiente,
                                n_seq=ev.n_seq, dh=dh, dados=ev.dados)
            else:
                xml = nfe_xml.evento(ev.tipo_evento, chave=doc.chave, cnpj=issuer.cnpj, ambiente=doc.ambiente,
                                     n_seq=ev.n_seq, dh=dh, dados=ev.dados, c_orgao=doc.chave[:2])
            dsig.assinar(xml.find(f"{{{xml.nsmap[None]}}}infEvento"), mat.key_pem, mat.cert_pem, "sha1")
            data = serializar(xml)
            ev.xml_path = storage.write_new_version(f"{base}/{doc.chave}-ev{ev.tipo_evento}-{ev.n_seq:02d}.xml", data)
    except Exception as e:
        # nunca enviado: recusa local. Já enviado: continua sem resposta, não vira recusa por falta de certificado
        ev.status, ev.xmotivo = "resultado_incerto" if ev.envios else "rejeitado", str(e)[:400]
        ev.updated_at = utcnow()
        db.commit()
        return ev
    reenvio = ev.envios > 0
    ev.envios += 1
    db.commit()
    client = (client_factory or cliente_padrao)(db, doc, doc.ambiente, mat)
    inicio = utcnow()
    ret = client.evento(data)
    _tentativa(db, doc, f"evento_{ev.tipo_evento}", inicio, ret)
    _gravar_retorno(ev, ret)
    if ret.tipo == "registrado" or (reenvio and ret.tipo == "rejeitado"
                                    and _ja_registrado(doc.modelo, ev.tipo_evento, ret.cstat)):
        ev.status = "registrado"
        if ret.xml_ret:
            ev.xml_ret_path = storage.write_new_version(f"{base}/{doc.chave}-ret-ev{ev.tipo_evento}-{ev.n_seq:02d}.xml", ret.xml_ret)
        if ev.tipo_evento == "110111":
            doc.status, doc.cancelado_em = "cancelado", utcnow()
            audit.registrar(db, "dfe.cancelado", tenant_id=doc.tenant_id, entidade="dfe", entidade_id=doc.id)
        elif ev.tipo_evento == "110112":
            doc.status, doc.encerrado_em = "encerrado", utcnow()
            audit.registrar(db, "dfe.encerrado", tenant_id=doc.tenant_id, entidade="dfe", entidade_id=doc.id)
    elif ret.tipo == "incerto":
        ev.status, ev.updated_at = "resultado_incerto", utcnow()
    else:
        ev.status = "rejeitado"
    db.commit()
    return ev


# =========================================================================== inutilização
def solicitar_inutilizacao(db: Session, tenant_id, issuer: Issuer, modelo: str, serie: str, ini: int, fim: int,
                           justificativa: str, user_id) -> Inutilizacao:
    adaptador(modelo).exigir("inutilizar")
    if not 15 <= len((justificativa or "").strip()) <= 255:
        raise BloqueioFiscal("Justificativa: 15 a 255 caracteres")
    if ini < 1 or fim < ini:
        raise BloqueioFiscal("Faixa inválida")
    usados = db.scalar(select(func.count()).select_from(DfeDocument).where(
        DfeDocument.issuer_id == issuer.id, DfeDocument.modelo == modelo, DfeDocument.ambiente == issuer.ambiente,
        DfeDocument.serie == serie, DfeDocument.numero.between(ini, fim), DfeDocument.transmitido_em.is_not(None),
        DfeDocument.status != "rejeitado"))
    if usados:
        raise BloqueioFiscal("A faixa contém número já transmitido (autorizado, denegado, incerto ou em processamento)")
    igual = db.scalar(select(Inutilizacao).where(
        Inutilizacao.issuer_id == issuer.id, Inutilizacao.modelo == modelo, Inutilizacao.ambiente == issuer.ambiente,
        Inutilizacao.serie == serie, Inutilizacao.numero_inicial == ini, Inutilizacao.numero_final == fim,
        Inutilizacao.status == "resultado_incerto").with_for_update())
    if _reabrir(igual):
        db.flush()
        audit.registrar(db, "dfe.inutilizacao_reenviada", tenant_id=tenant_id, user_id=user_id, entidade="inutilizacao",
                        entidade_id=igual.id, detalhes={"faixa": f"{ini}-{fim}", "modelo": modelo})
        return igual
    if any(not (fim < a or ini > b) for a, b in _faixas_inutilizadas(db, issuer.id, modelo, issuer.ambiente, serie)):
        raise BloqueioFiscal("A faixa sobrepõe outra inutilização")
    inut = Inutilizacao(tenant_id=tenant_id, issuer_id=issuer.id, modelo=modelo, ambiente=issuer.ambiente, serie=serie,
                        numero_inicial=ini, numero_final=fim, justificativa=justificativa.strip(), created_by=user_id)
    db.add(inut)
    db.flush()
    audit.registrar(db, "dfe.inutilizacao_solicitada", tenant_id=tenant_id, user_id=user_id, entidade="inutilizacao",
                    entidade_id=inut.id, detalhes={"faixa": f"{ini}-{fim}", "modelo": modelo})
    return inut


def processar_inutilizacao_um(db: Session, client_factory=None, agora: dt.datetime | None = None) -> Inutilizacao | None:
    db.expire_all()
    if pausa_geral(db):
        return None
    inut = db.scalar(select(Inutilizacao).where(_na_fila(Inutilizacao, agora or utcnow()))
                     .order_by(Inutilizacao.created_at).limit(1).with_for_update(skip_locked=True))
    if not inut:
        return None
    iid = inut.id
    try:
        return _enviar_inutilizacao(db, inut, client_factory)
    except Exception as e:  # noqa: BLE001
        return _pedido_com_erro(db, Inutilizacao, iid, e)


def _enviar_inutilizacao(db: Session, inut: Inutilizacao, client_factory) -> Inutilizacao:
    issuer = db.get(Issuer, inut.issuer_id)
    try:
        mat = material_certificado(db, issuer, inut.ambiente)
        if inut.xml_path and storage.exists(inut.xml_path):
            data = storage.read(inut.xml_path)  # reenvio: o mesmo pedido assinado
        else:
            xml = nfe_xml.inutilizacao(uf_cod=chv.CUF[issuer.uf], ano=utcnow().astimezone(tz()).year, cnpj=issuer.cnpj,
                                       modelo=inut.modelo, serie=inut.serie, n_ini=inut.numero_inicial,
                                       n_fim=inut.numero_final, ambiente=inut.ambiente, justificativa=inut.justificativa)
            dsig.assinar(xml.find(f"{{{nfe_xml.NS}}}infInut"), mat.key_pem, mat.cert_pem, "sha1")
            data = serializar(xml)
            inut.xml_path = storage.write_new_version(
                f"{inut.tenant_id}/{issuer.id}/dfe{inut.modelo}/{inut.ambiente}/inut-{inut.id.hex}.xml", data)
    except Exception as e:
        inut.status, inut.xmotivo = "resultado_incerto" if inut.envios else "rejeitado", str(e)[:400]
        inut.updated_at = utcnow()
        db.commit()
        return inut
    reenvio = inut.envios > 0
    inut.envios += 1
    db.commit()
    client = (client_factory or cliente_padrao)(db, SimpleNamespace(modelo=inut.modelo, uf=issuer.uf), inut.ambiente, mat)
    ret = client.inutilizar(data)
    _gravar_retorno(inut, ret)
    # 563 = já existe inutilização com a mesma faixa: num reenvio, é a nossa que foi registrada sem a resposta chegar
    if ret.tipo == "registrado" or (reenvio and ret.cstat == "563"):
        inut.status = "registrado"
    elif ret.tipo == "incerto":
        inut.status, inut.updated_at = "resultado_incerto", utcnow()
    else:
        inut.status = "rejeitado"
    db.commit()
    return inut


# =========================================================================== distribuição DF-e
def distribuir(db: Session, client_factory=None, agora: dt.datetime | None = None) -> int:
    """Busca XML destinados aos emissores (NF-e 55) respeitando o intervalo mínimo entre consultas."""
    from ..models_fiscal import DistributionCursor
    agora = agora or utcnow()
    if pausa_geral(db):
        return 0
    total = 0
    q = select(Issuer.id).join(IssuerEnablement, and_(IssuerEnablement.issuer_id == Issuer.id,
                                                   IssuerEnablement.modelo == "55",
                                                   IssuerEnablement.ambiente == Issuer.ambiente)).where(Issuer.ativo.is_(True))
    for iid in db.scalars(q).all():
        try:
            total += _distribuir_emissor(db, db.get(Issuer, iid), client_factory, agora)
        except Exception:  # noqa: BLE001 — erro num emissor não impede os outros
            db.rollback()
            log.exception("Distribuição de NF-e do emissor %s falhou", iid)
            cur = db.scalar(select(DistributionCursor).where(DistributionCursor.issuer_id == iid))
            if cur is not None:
                cur.proxima_consulta = agora + ESPERA_ERRO
            db.commit()
    return total


ESPERA_SEFAZ = dt.timedelta(hours=1, minutes=1)  # a SEFAZ exige 1 h quando não há mais nada ou no consumo indevido
ESPERA_ERRO = dt.timedelta(minutes=15)


def _espera_distribuicao(ret) -> dt.timedelta:
    """Só volta logo (1 min) quando a SEFAZ entregou documentos e disse que ainda há mais."""
    if ret.cstat == "138":
        ult, mx = str(ret.ult_nsu or ""), str(ret.max_nsu or "")
        tem_mais = ult.isdigit() and mx.isdigit() and int(ult) < int(mx)
        return dt.timedelta(minutes=1) if tem_mais else ESPERA_SEFAZ
    return ESPERA_SEFAZ if ret.cstat in ("137", "656") else ESPERA_ERRO


def _distribuir_emissor(db: Session, issuer: Issuer, client_factory, agora: dt.datetime) -> int:
    from ..models_fiscal import DistributionCursor
    from .devolucao import importar_resumo, importar_xml
    if issuer.ambiente != "simulado" and travas(db, DfeDocument(modelo="55", ambiente=issuer.ambiente), issuer):
        return 0
    cur = db.scalar(select(DistributionCursor).where(DistributionCursor.issuer_id == issuer.id,
                                                     DistributionCursor.ambiente == issuer.ambiente))
    if cur is None:
        cur = DistributionCursor(tenant_id=issuer.tenant_id, issuer_id=issuer.id, ambiente=issuer.ambiente)
        db.add(cur)
        db.commit()
    if cur.proxima_consulta and cur.proxima_consulta > agora:
        return 0
    try:
        mat = material_certificado(db, issuer, issuer.ambiente)
    except Exception:
        return 0
    client = (client_factory or cliente_padrao)(db, SimpleNamespace(modelo="55", uf=issuer.uf), issuer.ambiente, mat)
    ret = client.distribuicao(issuer.cnpj, cur.ult_nsu)
    total = 0
    for d in ret.docs:
        schema = (d.get("schema") or "").lower()
        try:
            with db.begin_nested():
                if schema.startswith("resnfe"):
                    if importar_resumo(db, issuer.tenant_id, issuer, d["xml"], nsu=d["nsu"]):
                        total += 1
                elif schema.startswith("procnfe"):
                    importar_xml(db, issuer.tenant_id, issuer, d["xml"], origem="distribuicao", nsu=d["nsu"])
                    total += 1
        except BloqueioFiscal:
            continue
        except Exception as e:  # noqa: BLE001 — um XML com problema não pode segurar os seguintes para sempre
            log.exception("NSU %s do emissor %s não importado", d.get("nsu"), issuer.id)
            audit.registrar(db, "recebido.falha", tenant_id=issuer.tenant_id, entidade="issuer", entidade_id=issuer.id,
                            detalhes={"nsu": d.get("nsu"), "erro": f"{type(e).__name__}: {str(e)[:200]}"})
    novo = str(ret.ult_nsu or "")
    if novo.isdigit() and int(novo) > int(cur.ult_nsu or 0):  # nunca volta atrás (o retorno 656 pode vir zerado)
        cur.ult_nsu = novo
    if ret.max_nsu:
        cur.max_nsu = ret.max_nsu
    cur.atualizado_em = agora
    cur.proxima_consulta = agora + _espera_distribuicao(ret)
    db.commit()
    return total


# =========================================================================== manifestação do destinatário
MANIFESTACOES = {"210210": "Ciência da Operação", "210200": "Confirmação da Operação",
                 "210220": "Desconhecimento da Operação", "210240": "Operação não Realizada"}
CONCLUSIVAS = ("210200", "210220", "210240")


def solicitar_manifestacao(db: Session, rd, tipo: str, justificativa: str | None, user_id):
    """Fila a manifestação do destinatário (Ambiente Nacional). Regras: uma manifestação conclusiva por nota
    (a SEFAZ aceita trocar a conclusiva, mas não volta para Ciência); 210240 exige justificativa de 15 a 255."""
    from ..models_fiscal import Manifestacao
    if tipo not in MANIFESTACOES:
        raise BloqueioFiscal("Tipo de manifestação inválido")
    adaptador("55").exigir(f"event:{tipo}")
    if rd.modelo != "55":
        raise BloqueioFiscal("Manifestação do destinatário só para NF-e (modelo 55)")
    j = (justificativa or "").strip()
    if tipo == "210240" and not 15 <= len(j) <= 255:
        raise BloqueioFiscal("Operação não Realizada: justificativa de 15 a 255 caracteres")
    parada = db.scalar(select(Manifestacao).where(
        Manifestacao.received_document_id == rd.id, Manifestacao.tipo_evento == tipo,
        Manifestacao.status == "resultado_incerto").with_for_update())
    if _reabrir(parada):
        db.flush()
        audit.registrar(db, "dfe.manifestacao_reenviada", tenant_id=rd.tenant_id, user_id=user_id,
                        entidade="received_document", entidade_id=rd.id, detalhes={"tipo": tipo})
        return parada
    feitas = {m.tipo_evento: m.status for m in db.scalars(select(Manifestacao).where(
        Manifestacao.received_document_id == rd.id, Manifestacao.status.in_(("pendente", "registrado", "resultado_incerto"))))}
    if tipo == "210210" and any(t in feitas for t in CONCLUSIVAS):
        raise BloqueioFiscal("A nota já tem manifestação conclusiva: Ciência não é mais aceita")
    if tipo in feitas:
        raise BloqueioFiscal(f"{MANIFESTACOES[tipo]} já solicitada para esta NF-e")
    issuer = db.get(Issuer, rd.issuer_id)
    if issuer.ambiente != "simulado":
        hab = habilitacao(db, issuer, "55", issuer.ambiente)
        if not hab:
            raise BloqueioFiscal("Emissor sem habilitação de NF-e neste ambiente")
    m = Manifestacao(tenant_id=rd.tenant_id, received_document_id=rd.id, tipo_evento=tipo,
                     justificativa=j or None, created_by=user_id)
    db.add(m)
    db.flush()
    audit.registrar(db, "dfe.manifestacao_solicitada", tenant_id=rd.tenant_id, user_id=user_id,
                    entidade="received_document", entidade_id=rd.id, detalhes={"tipo": tipo})
    return m


def processar_manifestacao_um(db: Session, client_factory=None, agora: dt.datetime | None = None):
    from ..models_fiscal import Manifestacao
    db.expire_all()
    if pausa_geral(db):
        return None
    m = db.scalar(select(Manifestacao).where(_na_fila(Manifestacao, agora or utcnow())).order_by(Manifestacao.created_at)
                  .limit(1).with_for_update(skip_locked=True))
    if not m:
        return None
    mid = m.id
    try:
        return _enviar_manifestacao(db, m, client_factory)
    except Exception as e:  # noqa: BLE001
        return _pedido_com_erro(db, Manifestacao, mid, e)


def _enviar_manifestacao(db: Session, m, client_factory):
    from ..models_fiscal import ReceivedDocument
    rd = db.get(ReceivedDocument, m.received_document_id)
    issuer = db.get(Issuer, rd.issuer_id)
    base = f"{rd.tenant_id}/{issuer.id}/recebidos"
    try:
        if issuer.ambiente != "simulado" and travas(db, DfeDocument(modelo="55", ambiente=issuer.ambiente), issuer):
            raise BloqueioFiscal(travas(db, DfeDocument(modelo="55", ambiente=issuer.ambiente), issuer))
        mat = material_certificado(db, issuer, issuer.ambiente)
        if m.xml_path and storage.exists(m.xml_path):
            data = storage.read(m.xml_path)  # reenvio: o mesmo pedido assinado
        else:
            dh = utcnow().astimezone(tz()).replace(microsecond=0)
            xml = nfe_xml.evento(m.tipo_evento, chave=rd.chave, cnpj=issuer.cnpj, ambiente=issuer.ambiente, n_seq=1, dh=dh,
                                 dados={"justificativa": m.justificativa}, c_orgao="91")
            dsig.assinar(xml.find(f"{{{nfe_xml.NS}}}infEvento"), mat.key_pem, mat.cert_pem, "sha1")
            data = serializar(xml)
            m.xml_path = storage.write_new_version(f"{base}/{rd.chave}-ev{m.tipo_evento}.xml", data)
    except Exception as e:
        m.status, m.xmotivo = "resultado_incerto" if m.envios else "rejeitado", str(e)[:400]
        m.updated_at = utcnow()
        db.commit()
        return m
    reenvio = m.envios > 0
    m.envios += 1
    db.commit()
    client = (client_factory or cliente_padrao)(db, SimpleNamespace(modelo="55", uf=issuer.uf), issuer.ambiente, mat)
    ret = client.evento(data, nacional=True)
    _gravar_retorno(m, ret)
    if ret.tipo == "registrado" or (reenvio and ret.tipo == "rejeitado" and ret.cstat == "573"):
        m.status = "registrado"
        if ret.xml_ret:
            m.xml_ret_path = storage.write_new_version(f"{base}/{rd.chave}-ret-ev{m.tipo_evento}.xml", ret.xml_ret)
        audit.registrar(db, "dfe.manifestacao_registrada", tenant_id=rd.tenant_id, entidade="received_document",
                        entidade_id=rd.id, detalhes={"tipo": m.tipo_evento, "protocolo": m.protocolo})
    else:
        m.status, m.updated_at = "resultado_incerto" if ret.tipo == "incerto" else "rejeitado", utcnow()
    db.commit()
    return m


def parse_xml_armazenado(rel: str):
    return etree.fromstring(storage.read(rel), SAFE_PARSER)
