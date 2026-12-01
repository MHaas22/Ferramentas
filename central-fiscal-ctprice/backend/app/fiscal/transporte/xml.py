"""Montagem do XML do CT-e 4.00 (modelo 57, rodoviário), CT-e OS 4.00 (67, rodoviário) e MDF-e 3.00 (58, rodoviário).

Sequência de tags conferida contra os XSD de referência (xsd/referencia/cte e /mdfe — PL_CTe_400_NT2026.004 e
PL_MDFe_300b). Somente os grupos usados por transportador rodoviário comum estão implementados; qualquer outra
situação (outros modais, substituição, complemento, globalizado, IBS/CBS) é BLOQUEADA na validação.
Nenhuma alíquota é inferida: o ICMS vem informado no documento pelo operador/responsável fiscal.
"""
from __future__ import annotations

import datetime as dt
from decimal import ROUND_HALF_UP, Decimal

from lxml import etree

from ..adapters.base import BloqueioFiscal
from .. import chave as chv

NS_CTE = "http://www.portalfiscal.inf.br/cte"
NS_MDFE = "http://www.portalfiscal.inf.br/mdfe"
VERSAO_CTE, VERSAO_MDFE = "4.00", "3.00"
MODELOS = ("57", "67", "58")
NS = {"57": NS_CTE, "67": NS_CTE, "58": NS_MDFE}
QR_BASE = {  # Conferido em 28/11/2026: portal CT-e (autorizador MS) e portal MDF-e SVRS
    "57": "http://www.dfe.ms.gov.br/cte/qrcode",
    "67": "http://www.dfe.ms.gov.br/cte/qrcode",
    "58": "https://dfe-portal.svrs.rs.gov.br/mdfe/qrCode",
}
ICMS_CST = ("00", "40", "41", "51", "SN")


def m2(v) -> str:
    return str(Decimal(str(v)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def m4(v) -> str:
    return str(Decimal(str(v)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))


def tp_amb(ambiente: str) -> str:
    return "1" if ambiente == "producao" else "2"


class _B:
    def __init__(self, ns):
        self.ns = ns

    def e(self, parent, tag, text=None, **attrs):
        el = etree.SubElement(parent, f"{{{self.ns}}}{tag}", **attrs)
        if text is not None:
            el.text = str(text)
        return el

    def o(self, parent, tag, text):
        if text not in (None, ""):
            self.e(parent, tag, text)


# ----------------------------------------------------------------------------------------------- validação
def _doc_ok(d: str | None) -> bool:
    return bool(d) and d.isalnum() and len(d) in (11, 14)


def _end_ok(e: dict | None) -> list[str]:
    if not e:
        return ["endereço ausente"]
    falta = [k for k in ("logradouro", "numero", "bairro", "municipio_ibge", "municipio_nome", "uf") if not e.get(k)]
    return [f"endereço sem {', '.join(falta)}"] if falta else []


def validar(modelo: str, d: dict) -> list[str]:
    """Validação de negócio antes de numerar. Lista vazia = ok."""
    er: list[str] = []
    if modelo not in MODELOS:
        return [f"Modelo {modelo} não é de transporte"]
    if modelo in ("57", "67"):
        if not (d.get("cfop") or "").isdigit() or len(d.get("cfop", "")) != 4:
            er.append("CFOP (4 dígitos) obrigatório")
        for k in ("mun_ini", "mun_fim"):
            m = d.get(k) or {}
            if not (m.get("cod") and len(m["cod"]) == 7 and m.get("nome") and m.get("uf")):
                er.append(f"{k}: município IBGE (7 dígitos), nome e UF obrigatórios")
        try:
            if Decimal(str(d.get("valor_prestacao"))) <= 0:
                er.append("Valor da prestação deve ser maior que zero")
        except Exception:
            er.append("Valor da prestação inválido")
        icms = d.get("icms") or {}
        if icms.get("cst") not in ICMS_CST:
            er.append(f"ICMS: CST deve ser um de {', '.join(ICMS_CST)} (informe conforme orientação fiscal)")
        elif icms["cst"] == "00" and not (icms.get("aliquota") not in (None, "") and icms.get("base") not in (None, "")):
            er.append("ICMS 00 exige base e alíquota informadas")
        if not (d.get("rntrc") or "").isdigit() or len(d.get("rntrc", "")) != 8:
            er.append("RNTRC do transportador (8 dígitos) obrigatório no modal rodoviário")
    if modelo == "57":
        if d.get("toma") not in ("0", "3"):
            er.append("Tomador do serviço: 0 = remetente ou 3 = destinatário")
        for papel in ("remetente", "destinatario"):
            p = d.get(papel) or {}
            if not _doc_ok(p.get("documento")) or not p.get("nome"):
                er.append(f"{papel}: CPF/CNPJ e nome obrigatórios")
            er += [f"{papel}: {x}" for x in _end_ok(p.get("endereco"))]
        c = d.get("carga") or {}
        if not c.get("produto") or not c.get("quantidades"):
            er.append("Carga: produto predominante e ao menos uma quantidade")
        for ch in d.get("nfes") or []:
            if not chv.valida(ch):
                er.append(f"Chave de NF-e inválida: {ch}")
        if not (d.get("nfes") or d.get("outros_docs")):
            er.append("Informe as NF-e transportadas (chaves) ou outro documento")
    if modelo == "67":
        t = d.get("tomador") or {}
        if not _doc_ok(t.get("documento")) or not t.get("nome"):
            er.append("Tomador: CPF/CNPJ e nome obrigatórios")
        er += [f"tomador: {x}" for x in _end_ok(t.get("endereco"))]
        if not d.get("descricao_servico"):
            er.append("Descrição do serviço obrigatória")
        if not d.get("placa"):
            er.append("Placa do veículo obrigatória (CT-e OS rodoviário)")
    if modelo == "58":
        if not d.get("uf_ini") or not d.get("uf_fim"):
            er.append("UF de início e fim do percurso")
        if not d.get("mun_carrega"):
            er.append("Ao menos um município de carregamento")
        desc = d.get("descarga") or []
        if not desc:
            er.append("Ao menos um município de descarregamento com documentos")
        for i, dd in enumerate(desc, 1):
            docs = (dd.get("ctes") or []) + (dd.get("nfes") or [])
            if not docs:
                er.append(f"Descarga {i}: informe chaves de CT-e ou NF-e")
            for ch in docs:
                if not chv.valida(ch):
                    er.append(f"Descarga {i}: chave inválida {ch}")
        v = d.get("veiculo") or {}
        if not v.get("placa") or v.get("tara") in (None, ""):
            er.append("Veículo de tração: placa e tara")
        if not d.get("condutores"):
            er.append("Ao menos um condutor (nome e CPF)")
        c = d.get("carga") or {}
        if c.get("valor") in (None, "") or c.get("qtd") in (None, ""):
            er.append("Totais da carga: valor e quantidade")
        if d.get("tp_emit") not in ("1", "2"):
            er.append("Tipo de emitente: 1 = prestador de serviço de transporte, 2 = carga própria")
    return er


# ----------------------------------------------------------------------------------------------- CT-e / CT-e OS
def _ender(b: _B, parent, tag, e: dict, pais=True):
    en = b.e(parent, tag)
    b.e(en, "xLgr", e["logradouro"])
    b.e(en, "nro", e.get("numero") or "S/N")
    b.o(en, "xCpl", e.get("complemento"))
    b.e(en, "xBairro", e["bairro"])
    b.e(en, "cMun", e["municipio_ibge"])
    b.e(en, "xMun", e["municipio_nome"])
    b.o(en, "CEP", e.get("cep"))
    b.e(en, "UF", e["uf"])
    return en


def _pessoa(b: _B, parent, tag, tag_end, p: dict, homolog: bool):
    el = b.e(parent, tag)
    b.e(el, "CNPJ" if len(p["documento"]) == 14 else "CPF", p["documento"])
    b.o(el, "IE", p.get("ie"))
    nome = "CT-E EMITIDO EM AMBIENTE DE HOMOLOGACAO - SEM VALOR FISCAL" if homolog else p["nome"]
    b.e(el, "xNome", nome)
    b.o(el, "fone", p.get("fone"))
    _ender(b, el, tag_end, p["endereco"])
    b.o(el, "email", p.get("email"))
    return el


def _emit(b: _B, inf, em: dict, com_crt=True):
    emit = b.e(inf, "emit")
    b.e(emit, "CNPJ", em["cnpj"])
    b.o(emit, "IE", em.get("inscricao_estadual"))
    b.e(emit, "xNome", em["razao_social"])
    b.o(emit, "xFant", em.get("nome_fantasia"))
    ee = b.e(emit, "enderEmit")
    b.e(ee, "xLgr", em["logradouro"])
    b.e(ee, "nro", em.get("numero") or "S/N")
    b.o(ee, "xCpl", em.get("complemento"))
    b.e(ee, "xBairro", em["bairro"])
    b.e(ee, "cMun", em["municipio_ibge"])
    b.e(ee, "xMun", em["municipio_nome"])
    b.o(ee, "CEP", em.get("cep"))
    b.e(ee, "UF", em["uf"])
    if com_crt:
        b.e(emit, "CRT", em.get("crt") or "3")
    return emit


def _imp(b: _B, inf, icms: dict, v_prest: Decimal):
    imp = b.e(inf, "imp")
    g = b.e(imp, "ICMS")
    cst = icms["cst"]
    if cst == "00":
        x = b.e(g, "ICMS00")
        b.e(x, "CST", "00")
        base = Decimal(str(icms["base"]))
        aliq = Decimal(str(icms["aliquota"]))
        b.e(x, "vBC", m2(base))
        b.e(x, "pICMS", m2(aliq))
        b.e(x, "vICMS", m2(base * aliq / 100))
    elif cst in ("40", "41", "51"):
        x = b.e(g, "ICMS45")
        b.e(x, "CST", cst)
    elif cst == "SN":
        x = b.e(g, "ICMSSN")
        b.e(x, "CST", "90")
        b.e(x, "indSN", "1")
    return imp


def _ide_cte(b, inf, d, em, *, modelo, serie, numero, cct, chave, dh, ambiente, tp_emis):
    ide = b.e(inf, "ide")
    b.e(ide, "cUF", chave[:2])
    b.e(ide, "cCT", cct)
    b.e(ide, "CFOP", d["cfop"])
    b.e(ide, "natOp", (d.get("natureza") or "PRESTACAO DE SERVICO DE TRANSPORTE")[:60])
    b.e(ide, "mod", modelo)
    b.e(ide, "serie", str(int(serie)))
    b.e(ide, "nCT", str(numero))
    b.e(ide, "dhEmi", dh.isoformat(timespec="seconds"))
    b.e(ide, "tpImp", "1")
    b.e(ide, "tpEmis", tp_emis)
    b.e(ide, "cDV", chave[-1])
    b.e(ide, "tpAmb", tp_amb(ambiente))
    b.e(ide, "tpCTe", "0")
    b.e(ide, "procEmi", "0")
    b.e(ide, "verProc", "CTPRICE-CENTRAL-1.0")
    b.e(ide, "cMunEnv", em["municipio_ibge"])
    b.e(ide, "xMunEnv", em["municipio_nome"])
    b.e(ide, "UFEnv", em["uf"])
    b.e(ide, "modal", "01")
    b.e(ide, "tpServ", d.get("tp_serv") or ("0" if modelo == "57" else "6"))
    return ide


def montar_cte(d: dict, em: dict, *, serie, numero: int, cct: str, chave: str, dh: dt.datetime,
               ambiente: str, tp_emis: str = "1") -> etree._Element:
    b = _B(NS_CTE)
    homolog = ambiente != "producao"
    root = etree.Element(f"{{{NS_CTE}}}CTe", nsmap={None: NS_CTE})
    inf = b.e(root, "infCte", versao=VERSAO_CTE, Id=f"CTe{chave}")
    ide = _ide_cte(b, inf, d, em, modelo="57", serie=serie, numero=numero, cct=cct, chave=chave, dh=dh,
                   ambiente=ambiente, tp_emis=tp_emis)
    for k, tag in (("mun_ini", "Ini"), ("mun_fim", "Fim")):
        b.e(ide, f"cMun{tag}", d[k]["cod"])
        b.e(ide, f"xMun{tag}", d[k]["nome"])
        b.e(ide, f"UF{tag}", d[k]["uf"])
    b.e(ide, "retira", d.get("retira") or "1")
    toma_doc = d["remetente" if d["toma"] == "0" else "destinatario"]
    b.e(ide, "indIEToma", "1" if toma_doc.get("ie") else "9")
    t3 = b.e(ide, "toma3")
    b.e(t3, "toma", d["toma"])
    if d.get("obs"):
        b.e(b.e(inf, "compl"), "xObs", d["obs"][:2000])
    _emit(b, inf, em)
    _pessoa(b, inf, "rem", "enderReme", d["remetente"], homolog)
    _pessoa(b, inf, "dest", "enderDest", d["destinatario"], homolog)
    vp = Decimal(str(d["valor_prestacao"]))
    vprest = b.e(inf, "vPrest")
    b.e(vprest, "vTPrest", m2(vp))
    b.e(vprest, "vRec", m2(d.get("valor_receber") or vp))
    for c in d.get("componentes") or [{"nome": "FRETE", "valor": vp}]:
        comp = b.e(vprest, "Comp")
        b.e(comp, "xNome", c["nome"][:15])
        b.e(comp, "vComp", m2(c["valor"]))
    _imp(b, inf, d["icms"], vp)
    norm = b.e(inf, "infCTeNorm")
    c = d["carga"]
    ic = b.e(norm, "infCarga")
    b.o(ic, "vCarga", m2(c["valor"]) if c.get("valor") not in (None, "") else None)
    b.e(ic, "proPred", c["produto"][:60])
    for q in c["quantidades"]:
        iq = b.e(ic, "infQ")
        b.e(iq, "cUnid", q.get("unid") or "01")
        b.e(iq, "tpMed", (q.get("tipo") or "PESO BRUTO")[:20])
        b.e(iq, "qCarga", m4(q["qtd"]))
    idoc = b.e(norm, "infDoc")
    for ch in d.get("nfes") or []:
        b.e(b.e(idoc, "infNFe"), "chave", ch)
    for o in d.get("outros_docs") or []:
        io = b.e(idoc, "infOutros")
        b.e(io, "tpDoc", o.get("tipo") or "99")
        b.o(io, "descOutros", o.get("descricao"))
        b.o(io, "nDoc", o.get("numero"))
    modal = b.e(norm, "infModal", versaoModal=VERSAO_CTE)
    rodo = b.e(modal, "rodo")
    b.e(rodo, "RNTRC", d["rntrc"])
    supl = b.e(root, "infCTeSupl")
    b.e(supl, "qrCodCTe", f"{QR_BASE['57']}?chCTe={chave}&tpAmb={tp_amb(ambiente)}")
    return root


def montar_cteos(d: dict, em: dict, *, serie, numero: int, cct: str, chave: str, dh: dt.datetime,
                 ambiente: str, tp_emis: str = "1") -> etree._Element:
    b = _B(NS_CTE)
    homolog = ambiente != "producao"
    root = etree.Element(f"{{{NS_CTE}}}CTeOS", nsmap={None: NS_CTE}, versao=VERSAO_CTE)
    inf = b.e(root, "infCte", versao=VERSAO_CTE, Id=f"CTe{chave}")
    ide = _ide_cte(b, inf, d, em, modelo="67", serie=serie, numero=numero, cct=cct, chave=chave, dh=dh,
                   ambiente=ambiente, tp_emis=tp_emis)
    t = d["tomador"]
    b.e(ide, "indIEToma", "1" if t.get("ie") else "9")
    for k, tag in (("mun_ini", "Ini"), ("mun_fim", "Fim")):
        b.e(ide, f"cMun{tag}", d[k]["cod"])
        b.e(ide, f"xMun{tag}", d[k]["nome"])
        b.e(ide, f"UF{tag}", d[k]["uf"])
    if d.get("obs"):
        b.e(b.e(inf, "compl"), "xObs", d["obs"][:2000])
    _emit(b, inf, em)
    _pessoa(b, inf, "toma", "enderToma", t, homolog)
    vp = Decimal(str(d["valor_prestacao"]))
    vprest = b.e(inf, "vPrest")
    b.e(vprest, "vTPrest", m2(vp))
    b.e(vprest, "vRec", m2(d.get("valor_receber") or vp))
    for c in d.get("componentes") or [{"nome": "SERVICO", "valor": vp}]:
        comp = b.e(vprest, "Comp")
        b.e(comp, "xNome", c["nome"][:15])
        b.e(comp, "vComp", m2(c["valor"]))
    _imp(b, inf, d["icms"], vp)
    norm = b.e(inf, "infCTeNorm")
    serv = b.e(norm, "infServico")
    b.e(serv, "xDescServ", d["descricao_servico"][:30])
    if d.get("qtd_passageiros"):
        b.e(b.e(serv, "infQ"), "qCarga", m4(d["qtd_passageiros"]))
    modal = b.e(norm, "infModal", versaoModal=VERSAO_CTE)
    rodo = b.e(modal, "rodoOS")
    b.o(rodo, "TAF", d.get("taf"))
    b.o(rodo, "NroRegEstadual", d.get("registro_estadual"))
    v = b.e(rodo, "veic")
    b.e(v, "placa", d["placa"])
    b.o(v, "RENAVAM", d.get("renavam"))
    b.e(v, "UF", d.get("uf_veiculo") or em["uf"])
    supl = b.e(root, "infCTeSupl")
    b.e(supl, "qrCodCTe", f"{QR_BASE['67']}?chCTe={chave}&tpAmb={tp_amb(ambiente)}")
    return root


# ----------------------------------------------------------------------------------------------- MDF-e
def montar_mdfe(d: dict, em: dict, *, serie, numero: int, cmdf: str, chave: str, dh: dt.datetime,
                ambiente: str, tp_emis: str = "1") -> etree._Element:
    b = _B(NS_MDFE)
    root = etree.Element(f"{{{NS_MDFE}}}MDFe", nsmap={None: NS_MDFE})
    inf = b.e(root, "infMDFe", versao=VERSAO_MDFE, Id=f"MDFe{chave}")
    ide = b.e(inf, "ide")
    b.e(ide, "cUF", chave[:2])
    b.e(ide, "tpAmb", tp_amb(ambiente))
    b.e(ide, "tpEmit", d["tp_emit"])
    b.e(ide, "mod", "58")
    b.e(ide, "serie", str(int(serie)))
    b.e(ide, "nMDF", str(numero))
    b.e(ide, "cMDF", cmdf)
    b.e(ide, "cDV", chave[-1])
    b.e(ide, "modal", "1")
    b.e(ide, "dhEmi", dh.isoformat(timespec="seconds"))
    b.e(ide, "tpEmis", tp_emis)
    b.e(ide, "procEmi", "0")
    b.e(ide, "verProc", "CTPRICE-CENTRAL-1.0")
    b.e(ide, "UFIni", d["uf_ini"])
    b.e(ide, "UFFim", d["uf_fim"])
    for m in d["mun_carrega"]:
        mc = b.e(ide, "infMunCarrega")
        b.e(mc, "cMunCarrega", m["cod"])
        b.e(mc, "xMunCarrega", m["nome"])
    for uf in d.get("percurso") or []:
        b.e(b.e(ide, "infPercurso"), "UFPer", uf)
    emit = b.e(inf, "emit")
    b.e(emit, "CNPJ", em["cnpj"])
    b.o(emit, "IE", em.get("inscricao_estadual"))
    b.e(emit, "xNome", em["razao_social"])
    b.o(emit, "xFant", em.get("nome_fantasia"))
    ee = b.e(emit, "enderEmit")
    b.e(ee, "xLgr", em["logradouro"])
    b.e(ee, "nro", em.get("numero") or "S/N")
    b.o(ee, "xCpl", em.get("complemento"))
    b.e(ee, "xBairro", em["bairro"])
    b.e(ee, "cMun", em["municipio_ibge"])
    b.e(ee, "xMun", em["municipio_nome"])
    b.o(ee, "CEP", em.get("cep"))
    b.e(ee, "UF", em["uf"])
    modal = b.e(inf, "infModal", versaoModal=VERSAO_MDFE)
    rodo = b.e(modal, "rodo")
    if d.get("rntrc"):
        b.e(b.e(rodo, "infANTT"), "RNTRC", d["rntrc"])
    v = d["veiculo"]
    vt = b.e(rodo, "veicTracao")
    b.e(vt, "placa", v["placa"])
    b.o(vt, "RENAVAM", v.get("renavam"))
    b.e(vt, "tara", str(int(v["tara"])))
    b.o(vt, "capKG", str(int(v["cap_kg"])) if v.get("cap_kg") not in (None, "") else None)
    for c in d["condutores"]:
        co = b.e(vt, "condutor")
        b.e(co, "xNome", c["nome"])
        b.e(co, "CPF", c["cpf"])
    b.e(vt, "tpRod", v.get("tp_rod") or "02")
    b.e(vt, "tpCar", v.get("tp_car") or "02")
    b.e(vt, "UF", v.get("uf") or em["uf"])
    idoc = b.e(inf, "infDoc")
    q_cte = q_nfe = 0
    for dd in d["descarga"]:
        md = b.e(idoc, "infMunDescarga")
        b.e(md, "cMunDescarga", dd["cod"])
        b.e(md, "xMunDescarga", dd["nome"])
        for ch in dd.get("ctes") or []:
            b.e(b.e(md, "infCTe"), "chCTe", ch)
            q_cte += 1
        for ch in dd.get("nfes") or []:
            b.e(b.e(md, "infNFe"), "chNFe", ch)
            q_nfe += 1
    for s in d.get("seguros") or []:
        seg = b.e(inf, "seg")
        ir = b.e(seg, "infResp")
        b.e(ir, "respSeg", s.get("responsavel") or "1")
        b.o(ir, "CNPJ", s.get("cnpj_responsavel"))
        if s.get("seguradora"):
            iseg = b.e(seg, "infSeg")
            b.e(iseg, "xSeg", s["seguradora"])
            b.e(iseg, "CNPJ", s.get("cnpj_seguradora") or "")
        b.o(seg, "nApol", s.get("apolice"))
        for av in s.get("averbacoes") or []:
            b.e(seg, "nAver", av)
    if d.get("produto_predominante"):
        pp = d["produto_predominante"]
        p = b.e(inf, "prodPred")
        b.e(p, "tpCarga", pp.get("tipo_carga") or "05")
        b.e(p, "xProd", pp["descricao"])
        b.o(p, "NCM", pp.get("ncm"))
    c = d["carga"]
    tot = b.e(inf, "tot")
    if q_cte:
        b.e(tot, "qCTe", str(q_cte))
    if q_nfe:
        b.e(tot, "qNFe", str(q_nfe))
    b.e(tot, "vCarga", m2(c["valor"]))
    b.e(tot, "cUnid", c.get("unid") or "01")
    b.e(tot, "qCarga", m4(c["qtd"]))
    for lacre in d.get("lacres") or []:
        b.e(b.e(inf, "lacres"), "nLacre", lacre)
    if d.get("obs"):
        b.e(b.e(inf, "infAdic"), "infCpl", d["obs"][:5000])
    supl = b.e(root, "infMDFeSupl")
    b.e(supl, "qrCodMDFe", f"{QR_BASE['58']}?chMDFe={chave}&tpAmb={tp_amb(ambiente)}")
    return root


def montar(modelo: str, d: dict, em: dict, **kw) -> etree._Element:
    erros = validar(modelo, d)
    if erros:
        raise BloqueioFiscal("; ".join(erros))
    if modelo == "57":
        return montar_cte(d, em, cct=kw.pop("cnf"), **kw)
    if modelo == "67":
        return montar_cteos(d, em, cct=kw.pop("cnf"), **kw)
    return montar_mdfe(d, em, cmdf=kw.pop("cnf"), **kw)


def elemento_assinado(root) -> etree._Element:
    ns = root.nsmap[None]
    return root.find(f"{{{ns}}}infCte") if ns == NS_CTE else root.find(f"{{{ns}}}infMDFe")


def assinar(root, key_pem: bytes, cert_pem: bytes) -> None:
    """A assinatura deve ficar ANTES de infCTeSupl/infMDFeSupl? Não: o XSD põe Signature por último."""
    from .. import dsig
    dsig.assinar(elemento_assinado(root), key_pem, cert_pem, "sha1")


# ----------------------------------------------------------------------------------------------- eventos
EVENTOS = {
    "57": {"110111": "Cancelamento"},
    "67": {"110111": "Cancelamento"},
    "58": {"110111": "Cancelamento", "110112": "Encerramento", "110114": "Inclusao Condutor"},
}


def evento(modelo: str, tipo: str, *, chave: str, cnpj: str, ambiente: str, n_seq: int, dh: dt.datetime,
           dados: dict) -> etree._Element:
    if tipo not in EVENTOS.get(modelo, {}):
        raise BloqueioFiscal(f"Evento {tipo} não implementado para o modelo {modelo}")
    mdfe = modelo == "58"
    ns = NS_MDFE if mdfe else NS_CTE
    b = _B(ns)
    root = etree.Element(f"{{{ns}}}{'eventoMDFe' if mdfe else 'eventoCTe'}", nsmap={None: ns},
                         versao=VERSAO_MDFE if mdfe else VERSAO_CTE)
    inf = b.e(root, "infEvento", Id=f"ID{tipo}{chave}{n_seq:03d}")
    b.e(inf, "cOrgao", chave[:2])
    b.e(inf, "tpAmb", tp_amb(ambiente))
    b.e(inf, "CNPJ", cnpj)
    b.e(inf, "chMDFe" if mdfe else "chCTe", chave)
    b.e(inf, "dhEvento", dh.isoformat(timespec="seconds"))
    b.e(inf, "tpEvento", tipo)
    b.e(inf, "nSeqEvento", str(n_seq))
    det = b.e(inf, "detEvento", versaoEvento=VERSAO_MDFE if mdfe else VERSAO_CTE)
    if tipo == "110111":
        g = b.e(det, "evCancMDFe" if mdfe else "evCancCTe")
        b.e(g, "descEvento", "Cancelamento")
        b.e(g, "nProt", dados["protocolo"])
        b.e(g, "xJust", dados["justificativa"])
    elif tipo == "110112":
        g = b.e(det, "evEncMDFe")
        b.e(g, "descEvento", "Encerramento")
        b.e(g, "nProt", dados["protocolo"])
        b.e(g, "dtEnc", dados["data"])
        b.e(g, "cUF", chv.CUF[dados["uf"]])
        b.e(g, "cMun", dados["municipio_ibge"])
    elif tipo == "110114":
        g = b.e(det, "evIncCondutorMDFe")
        b.e(g, "descEvento", "Inclusao Condutor")
        c = b.e(g, "condutor")
        b.e(c, "xNome", dados["nome"])
        b.e(c, "CPF", dados["cpf"])
    return root
