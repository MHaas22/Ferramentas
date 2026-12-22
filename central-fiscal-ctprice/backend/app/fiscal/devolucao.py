"""Importação de XML autorizado de compras e espelho de devolução.

Validação de origem do XML importado:
- estrutura nfeProc (NFe + protNFe), modelo 55, parser seguro;
- DV da chave e coerência com Id do infNFe e chNFe do protocolo; cStat 100/150;
- assinatura íntegra (digest + valor) com o certificado embutido — a cadeia ICP-Brasil NÃO é verificada
  aqui (registrado em `validacao`); a consulta à SEFAZ é recomendada antes de escriturar;
- destinatário = CNPJ do emissor que importa; ambiente coerente (tpAmb).

Devolução: quantidades ≤ saldo devolvível por item (quantidade original − devoluções não
canceladas/rejeitadas), valores e impostos proporcionais, referência à chave, revisão fiscal obrigatória.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Issuer
from ..models_fiscal import DfeDocument, DocumentItem, DocumentReference, Payment, ReceivedDocument, ReceivedItem
from ..services import audit, storage
from ..services.dps import parse_seguro
from . import chave as chv
from .adapters.base import BloqueioFiscal
from .dsig import AssinaturaInvalida, verificar
from .motor import r2
from .nfe_xml import NS

N = f"{{{NS}}}"


def _icms_de(det) -> tuple[dict, list[str]]:
    g = det.find(f"{N}imposto/{N}ICMS")
    if g is None or not len(g):
        return {}, ["ICMS ausente no item de origem"]
    x = g[0]
    d = {etree_local(c.tag): c.text for c in x}
    out = {}
    if "CSOSN" in d:
        out["csosn"] = d["CSOSN"]
        if d["CSOSN"] in ("101", "201") or (d["CSOSN"] == "900" and "pCredSN" in d):
            out.update(p_cred_sn=d.get("pCredSN", "0"), v_cred=d.get("vCredICMSSN", "0"))
    else:
        out["cst"] = d.get("CST")
    if out.get("cst") or out["csosn"] in ("201", "202", "203", "900"):
        for k_xml, k in (("modBC", "mod_bc"), ("vBC", "v_bc"), ("pICMS", "p_icms"), ("vICMS", "v_icms"),
                         ("pRedBC", "p_red_bc"), ("pFCP", "p_fcp"), ("vFCP", "v_fcp"), ("modBCST", "mod_bc_st"),
                         ("vICMSOp", "v_icms_op"), ("pDif", "p_dif"), ("vICMSDif", "v_icms_dif"),
                         ("pRedBCST", "p_red_bc_st"), ("pMVAST", "p_mva_st"), ("vBCST", "v_bc_st"), ("pICMSST", "p_icms_st"), ("vICMSST", "v_icms_st")):
            if k_xml in d:
                out[k] = d[k_xml]
    return out, []


def etree_local(tag: str) -> str:
    return tag.split("}", 1)[-1]


def _pc(det, nome) -> dict:
    g = det.find(f"{N}imposto/{N}{nome}")
    if g is None or not len(g):
        return {"cst": "49", "v_bc": "0", "aliq": "0", "valor": "0"} if nome == "PIS" or nome == "COFINS" else {}
    x = g[0]
    d = {etree_local(c.tag): c.text for c in x}
    return {"cst": d.get("CST"), "v_bc": d.get("vBC", "0"), "aliq": d.get(f"p{nome}", "0"), "valor": d.get(f"v{nome}", "0")}


def importar_xml(db: Session, tenant_id, issuer: Issuer, data: bytes, *, origem: str = "importacao",
                 nsu: str | None = None) -> ReceivedDocument:
    try:
        raiz = parse_seguro(data)
    except Exception as e:
        raise BloqueioFiscal("XML inválido ou malformado") from e
    if raiz.tag != f"{N}nfeProc":
        raise BloqueioFiscal("Envie o XML de distribuição autorizado (nfeProc com protocolo)")
    nfe, prot = raiz.find(f"{N}NFe"), raiz.find(f"{N}protNFe")
    if nfe is None or prot is None:
        raise BloqueioFiscal("nfeProc sem NFe ou sem protNFe")
    inf = nfe.find(f"{N}infNFe")
    chave = (inf.get("Id") or "")[3:]
    validacao = {"cadeia_icp": "não verificada (somente integridade da assinatura)"}
    if not chv.valida(chave):
        raise BloqueioFiscal("Chave de acesso com DV inválido")
    if prot.findtext(f"{N}infProt/{N}chNFe") != chave:
        raise BloqueioFiscal("Protocolo não corresponde à chave da NF-e")
    if prot.findtext(f"{N}infProt/{N}cStat") not in ("100", "150"):
        raise BloqueioFiscal("Protocolo não é de autorização de uso (cStat 100/150)")
    if inf.findtext(f"{N}ide/{N}mod") != "55":
        raise BloqueioFiscal("Somente NF-e modelo 55")
    try:
        cert = verificar(nfe)
        validacao["assinatura"] = "íntegra"
        validacao["certificado"] = cert.subject.rfc4514_string()[:200]
    except AssinaturaInvalida as e:
        raise BloqueioFiscal(f"Assinatura do XML inválida: {e}") from None
    dest = inf.findtext(f"{N}dest/{N}CNPJ") or inf.findtext(f"{N}dest/{N}CPF")
    if dest != issuer.cnpj:
        raise BloqueioFiscal("XML não é destinado a este emitente (CNPJ do destinatário diferente)")
    tp = inf.findtext(f"{N}ide/{N}tpAmb")
    if (issuer.ambiente == "producao") != (tp == "1"):
        raise BloqueioFiscal("Ambiente do XML (tpAmb) incompatível com o ambiente do emitente")
    existente = db.scalar(select(ReceivedDocument).where(ReceivedDocument.issuer_id == issuer.id,
                                                         ReceivedDocument.chave == chave))
    if existente is not None and existente.tipo != "resumo":
        raise BloqueioFiscal("XML já importado para este emitente")
    emit = inf.find(f"{N}emit")
    rel = storage.write_once(f"{tenant_id}/{issuer.id}/recebidos/{chave}-procNFe.xml", data)
    dh = inf.findtext(f"{N}ide/{N}dhEmi")
    campos = dict(
        tenant_id=tenant_id, issuer_id=issuer.id, chave=chave, modelo="55", origem=origem, nsu=nsu, tipo="completo",
        emitente_documento=emit.findtext(f"{N}CNPJ") or emit.findtext(f"{N}CPF"),
        emitente_nome=emit.findtext(f"{N}xNome")[:120],
        emitente={"uf": emit.findtext(f"{N}enderEmit/{N}UF"), "ie": emit.findtext(f"{N}IE"),
                  "municipio_ibge": emit.findtext(f"{N}enderEmit/{N}cMun"),
                  "municipio_nome": emit.findtext(f"{N}enderEmit/{N}xMun"),
                  "logradouro": emit.findtext(f"{N}enderEmit/{N}xLgr"), "numero": emit.findtext(f"{N}enderEmit/{N}nro"),
                  "bairro": emit.findtext(f"{N}enderEmit/{N}xBairro"), "cep": emit.findtext(f"{N}enderEmit/{N}CEP")},
        dh_emi=dt.datetime.fromisoformat(dh) if dh else None,
        valor_total=Decimal(inf.findtext(f"{N}total/{N}ICMSTot/{N}vNF") or "0"),
        protocolo=prot.findtext(f"{N}infProt/{N}nProt"), xml_path=rel, xml_sha256=storage.sha256(data),
        validacao=validacao)
    if existente is not None:  # o resumo (resNFe) vira o XML completo, mantendo as manifestações já feitas
        rd = existente
        for k, v in campos.items():
            setattr(rd, k, v)
        rd.nsu = nsu or existente.nsu
    else:
        rd = ReceivedDocument(**campos)
        db.add(rd)
    db.flush()
    for det in inf.findall(f"{N}det"):
        p = det.find(f"{N}prod")
        icms, _ = _icms_de(det)
        ipi = det.find(f"{N}imposto/{N}IPI/{N}IPITrib")
        db.add(ReceivedItem(
            tenant_id=tenant_id, received_document_id=rd.id, n_item=int(det.get("nItem")),
            codigo=p.findtext(f"{N}cProd"), descricao=p.findtext(f"{N}xProd")[:120], ncm=p.findtext(f"{N}NCM"),
            cest=p.findtext(f"{N}CEST"), cfop=p.findtext(f"{N}CFOP"), unidade=p.findtext(f"{N}uCom"),
            quantidade=Decimal(p.findtext(f"{N}qCom")), valor_unitario=Decimal(p.findtext(f"{N}vUnCom")),
            valor_bruto=Decimal(p.findtext(f"{N}vProd")), desconto=Decimal(p.findtext(f"{N}vDesc") or "0"),
            origem=(det.find(f"{N}imposto/{N}ICMS")[0].findtext(f"{N}orig") or "0"),
            impostos={"icms": icms, "pis": _pc(det, "PIS"), "cofins": _pc(det, "COFINS"),
                      "v_ipi": ipi.findtext(f"{N}vIPI") if ipi is not None else "0"}))
    audit.registrar(db, "recebido.importado", tenant_id=tenant_id, entidade="received", entidade_id=rd.id,
                    detalhes={"origem": origem})
    db.flush()
    return rd


def _icms_dos_itens(recebido: ReceivedDocument) -> dict[int, dict]:
    """ICMS de cada item lido de novo do XML guardado: nota importada antes de um campo ser lido também sai completa."""
    if not storage.exists(recebido.xml_path):
        return {}
    raiz = parse_seguro(storage.read(recebido.xml_path))
    return {int(det.get("nItem")): _icms_de(det)[0] for det in raiz.iter(f"{N}det")}


def saldo(db: Session, item: ReceivedItem) -> Decimal:
    usado = db.scalar(select(func.coalesce(func.sum(DocumentItem.quantidade), 0))
                      .join(DfeDocument, DfeDocument.id == DocumentItem.document_id)
                      .where(DocumentItem.origem_item_recebido_id == item.id,
                             DfeDocument.status.notin_(("rejeitado", "cancelado", "descartado", "denegado"))))
    return Decimal(item.quantidade) - Decimal(usado or 0)


def gerar_devolucao(db: Session, tenant_id, user_id, recebido: ReceivedDocument, itens: list[dict], cfop: str,
                    natureza: str = "DEVOLUCAO DE COMPRA", customer_id=None) -> DfeDocument:
    from .dfe import _snap_emitente, validar_emitente
    issuer = db.get(Issuer, recebido.issuer_id)
    if recebido.tipo != "completo":
        raise BloqueioFiscal("Somente XML completo permite devolução")
    erros = validar_emitente(issuer, "55")
    if erros:
        raise BloqueioFiscal("; ".join(erros))
    if not (cfop and len(cfop) == 4 and cfop[0] in "567"):
        raise BloqueioFiscal("Informe o CFOP de saída da devolução (definido pelo responsável fiscal)")
    if not itens:
        raise BloqueioFiscal("Selecione ao menos um item")
    e = recebido.emitente
    dest = {"tipo_documento": "CNPJ" if len(recebido.emitente_documento) == 14 else "CPF",
            "documento": recebido.emitente_documento, "razao_social": recebido.emitente_nome,
            "inscricao_estadual": e.get("ie"), "ind_ie_dest": "1" if e.get("ie") and e.get("ie") != "ISENTO" else "9",
            "uf": e.get("uf"), "municipio_ibge": e.get("municipio_ibge"), "municipio_nome": e.get("municipio_nome"),
            "logradouro": e.get("logradouro"), "numero": e.get("numero"), "bairro": e.get("bairro"), "cep": e.get("cep")}
    doc = DfeDocument(tenant_id=tenant_id, issuer_id=issuer.id, customer_id=customer_id, modelo="55",
                      ambiente=issuer.ambiente, serie="1", operacao="devolucao", natureza_operacao=natureza[:60],
                      finalidade="4", tipo_nf="1", ind_final="0", ind_pres="9", destinatario=dest,
                      emitente=_snap_emitente(issuer), criado_por=user_id, status="rascunho",
                      revisao_fiscal_exigida=True,
                      info_adicional=f"Devolucao referente a NF-e {recebido.chave}")
    from .dfe import habilitacao
    hab = habilitacao(db, issuer, "55", issuer.ambiente)
    doc.serie = hab.serie if hab else "1"
    db.add(doc)
    db.flush()
    db.add(DocumentReference(tenant_id=tenant_id, document_id=doc.id, chave=recebido.chave, received_document_id=recebido.id))
    icms_xml = _icms_dos_itens(recebido)
    for n, sel in enumerate(itens, start=1):
        ri = db.scalar(select(ReceivedItem).where(ReceivedItem.id == sel["received_item_id"],
                                                  ReceivedItem.received_document_id == recebido.id).with_for_update())
        if not ri:
            raise BloqueioFiscal(f"Item {n}: não pertence à NF-e de origem")
        q = Decimal(str(sel["quantidade"]))
        disp = saldo(db, ri)
        if q <= 0 or q > disp:
            raise BloqueioFiscal(f"Item {ri.n_item} ({ri.descricao}): quantidade {q} excede o saldo devolvível {disp}")
        f = q / Decimal(ri.quantidade)
        v_prod = r2(q * Decimal(ri.valor_unitario))
        desc = r2(Decimal(ri.desconto) * f)
        trib = {"origem": ri.origem, "v_prod": str(v_prod), "v_desc": str(desc)}
        ic = dict(icms_xml.get(ri.n_item) or ri.impostos.get("icms") or {})
        for k in ("v_bc", "v_icms", "v_icms_op", "v_icms_dif", "v_fcp", "v_bc_st", "v_icms_st", "v_cred"):
            if k in ic:
                ic[k] = str(r2(Decimal(ic[k]) * f))
        trib["icms"] = ic
        for k in ("pis", "cofins"):
            g = dict(ri.impostos.get(k) or {})
            for kk in ("v_bc", "valor"):
                if kk in g and g[kk] is not None:
                    g[kk] = str(r2(Decimal(g[kk]) * f))
            trib[k] = g
        v_ipi = Decimal(ri.impostos.get("v_ipi") or "0")
        if v_ipi:
            trib["ipi_devol"] = {"p_devol": str(r2(f * 100)), "v_ipi_devol": str(r2(v_ipi * f))}
        trilha = [f"Devolução proporcional: {q}/{ri.quantidade} do item {ri.n_item} da NF-e {recebido.chave}",
                  "Tributos copiados proporcionalmente da nota de origem — REVISÃO FISCAL OBRIGATÓRIA"]
        db.add(DocumentItem(tenant_id=tenant_id, document_id=doc.id, n_item=n, codigo=ri.codigo, descricao=ri.descricao,
                            ncm=ri.ncm, cest=ri.cest, origem=ri.origem, cfop=cfop, unidade=ri.unidade, quantidade=q,
                            valor_unitario=ri.valor_unitario, valor_bruto=v_prod, desconto=desc, tributos=trib,
                            trilha=trilha, origem_item_recebido_id=ri.id))
        db.flush()  # o mesmo item escolhido duas vezes já conta no saldo da segunda
    from .dfe import itens_de
    from .motor import totalizar
    its = itens_de(db, doc)
    doc.totais = totalizar([i.tributos for i in its])
    ipi_dev = sum((Decimal(i.tributos.get("ipi_devol", {}).get("v_ipi_devol", "0")) for i in its), Decimal("0"))
    if ipi_dev:
        doc.totais["v_ipi_devol"] = str(r2(ipi_dev))
        doc.totais["v_nf"] = str(r2(Decimal(doc.totais["v_nf"]) + ipi_dev))
    doc.valor_total = Decimal(doc.totais["v_nf"])
    db.add(Payment(tenant_id=tenant_id, document_id=doc.id, meio="90", valor=Decimal("0")))
    audit.registrar(db, "dfe.devolucao_gerada", tenant_id=tenant_id, user_id=user_id, entidade="dfe", entidade_id=doc.id,
                    detalhes={"origem": recebido.chave})
    db.flush()
    return doc


def importar_resumo(db: Session, tenant_id, issuer: Issuer, data: bytes, *, nsu: str | None = None) -> ReceivedDocument | None:
    """resNFe da distribuição DF-e: NF-e emitida contra o CNPJ ainda sem XML completo. O XML completo só é
    entregue depois da manifestação (Ciência ou Confirmação). Devolve None se a chave já existe."""
    try:
        raiz = parse_seguro(data)
    except Exception as e:
        raise BloqueioFiscal("Resumo de NF-e inválido") from e
    if raiz.tag != f"{N}resNFe":
        raise BloqueioFiscal("Esperado resNFe")
    chave = raiz.findtext(f"{N}chNFe") or ""
    if not chv.valida(chave) or chave[20:22] != "55":
        raise BloqueioFiscal("Resumo com chave inválida ou de outro modelo")
    if db.scalar(select(ReceivedDocument.id).where(ReceivedDocument.issuer_id == issuer.id, ReceivedDocument.chave == chave)):
        return None
    rel = storage.write_once(f"{tenant_id}/{issuer.id}/recebidos/{chave}-resNFe.xml", data)
    dh = raiz.findtext(f"{N}dhEmi")
    rd = ReceivedDocument(
        tenant_id=tenant_id, issuer_id=issuer.id, chave=chave, modelo="55", origem="distribuicao", tipo="resumo",
        nsu=nsu, emitente_documento=raiz.findtext(f"{N}CNPJ") or raiz.findtext(f"{N}CPF") or "",
        emitente_nome=(raiz.findtext(f"{N}xNome") or "")[:120], emitente={"ie": raiz.findtext(f"{N}IE")},
        dh_emi=dt.datetime.fromisoformat(dh) if dh else None, valor_total=Decimal(raiz.findtext(f"{N}vNF") or "0"),
        protocolo=raiz.findtext(f"{N}nProt"), xml_path=rel, xml_sha256=storage.sha256(data),
        validacao={"resumo": f"cSitNFe={raiz.findtext(f'{N}cSitNFe')}; XML completo após Ciência/Confirmação",
                   "tp_nf": raiz.findtext(f"{N}tpNF")})
    db.add(rd)
    db.flush()
    return rd

