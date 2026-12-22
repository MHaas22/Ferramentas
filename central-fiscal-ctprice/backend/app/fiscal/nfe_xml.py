"""Montagem do XML NF-e (55) / NFC-e (65) — leiaute 4.00.

Sequência de tags validada contra o PL_010i v1.02 (validação XSD obrigatória fora do ambiente simulado).
Grupos: ICMS00/10/20/30/40/51/60/70/90, ICMSSN101/102/201/202/500/900, IPI (Trib/NT), PIS/COFINS
(Aliq/NT/Outr) e IBSCBS (NT 2025.002 v1.60: gIBSCBS com gRed; NT 2026.005 v1.01: tpRegimeIBSCBS, cAtivSN,
gTribSN) com o total IBSCBSTot. vItem/vNFTot não são enviados: regras W60/VB01 só em 2027 e, em 2026,
o IBS/CBS não integra o valor da nota.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal

from lxml import etree

from ..config import get_settings
from .adapters.base import BloqueioFiscal

NS = "http://www.portalfiscal.inf.br/nfe"
VERSAO = "4.00"
HOMOLOG_DEST = "NF-E EMITIDA EM AMBIENTE DE HOMOLOGACAO - SEM VALOR FISCAL"
HOMOLOG_ITEM = "NOTA FISCAL EMITIDA EM AMBIENTE DE HOMOLOGACAO - SEM VALOR FISCAL"


def tp_amb(ambiente: str) -> str:
    return "1" if ambiente == "producao" else "2"


def m2(v) -> str:
    return str(Decimal(str(v)).quantize(Decimal("0.01")))


def q4(v) -> str:
    return str(Decimal(str(v)).quantize(Decimal("0.0001")))


def vun(v) -> str:
    d = Decimal(str(v)).quantize(Decimal("0.0000000001")).normalize()
    s = format(d, "f")
    if "." not in s:
        s += ".00"
    elif len(s.split(".")[1]) < 2:
        s += "0"
    return s


def _e(parent, tag, text=None):
    el = etree.SubElement(parent, f"{{{NS}}}{tag}")
    if text is not None:
        # TString do leiaute: sem espaço no início/fim nem quebras; espaços repetidos viram um só
        el.text = " ".join(str(text).split())
    return el


def _o(parent, tag, text):
    if text not in (None, ""):
        _e(parent, tag, text)


def _endereco(parent, tag, d: dict, exterior: bool = False):
    end = _e(parent, tag)
    _e(end, "xLgr", d.get("logradouro") or "")
    _e(end, "nro", d.get("numero") or "S/N")
    _o(end, "xCpl", d.get("complemento"))
    _e(end, "xBairro", d.get("bairro") or "")
    _e(end, "cMun", "9999999" if exterior else d.get("municipio_ibge"))
    _e(end, "xMun", "EXTERIOR" if exterior else (d.get("municipio_nome") or ""))
    _e(end, "UF", "EX" if exterior else d.get("uf"))
    _o(end, "CEP", None if exterior else d.get("cep"))
    _e(end, "cPais", d.get("cod_pais_bacen") or "1058")
    _e(end, "xPais", "BRASIL" if not exterior else (d.get("pais_nome") or "EXTERIOR"))
    _o(end, "fone", (d.get("telefone") or "").replace(" ", "").replace("-", "") or None)
    return end


def id_dest(emit_uf: str, dest: dict | None) -> str:
    if not dest:
        return "1"
    if dest.get("tipo_documento") == "EXTERIOR":
        return "3"
    return "1" if (dest.get("uf") or emit_uf) == emit_uf else "2"


def _st(x, ic: dict):
    _e(x, "modBCST", ic.get("mod_bc_st", "4"))
    if ic.get("p_mva_st") not in (None, "", "0"):
        _e(x, "pMVAST", vun(ic["p_mva_st"]))
    _o(x, "pRedBCST", vun(ic["p_red_bc_st"]) if ic.get("p_red_bc_st") else None)
    _e(x, "vBCST", m2(ic["v_bc_st"]))
    _e(x, "pICMSST", vun(ic["p_icms_st"]))
    _e(x, "vICMSST", m2(ic["v_icms_st"]))


def _proprio(x, ic: dict, red_obrig: bool = False, fcp: bool = True, dif: bool = False):
    _e(x, "modBC", ic.get("mod_bc", "3"))
    if red_obrig:
        _e(x, "pRedBC", vun(ic.get("p_red_bc", "0")))
        _e(x, "vBC", m2(ic["v_bc"]))
    else:
        _e(x, "vBC", m2(ic["v_bc"]))
        _o(x, "pRedBC", vun(ic["p_red_bc"]) if ic.get("p_red_bc") else None)
    _e(x, "pICMS", vun(ic["p_icms"]))
    if dif and ic.get("v_icms_op"):
        _e(x, "vICMSOp", m2(ic["v_icms_op"]))
        _e(x, "pDif", vun(ic["p_dif"]))
        _e(x, "vICMSDif", m2(ic["v_icms_dif"]))
    _e(x, "vICMS", m2(ic["v_icms"]))
    if fcp and ic.get("p_fcp"):
        _e(x, "vBCFCP", m2(ic["v_bc"]))
        _e(x, "pFCP", vun(ic["p_fcp"]))
        _e(x, "vFCP", m2(ic["v_fcp"]))


def _icms(parent, t: dict):
    ic = t["icms"]
    g = _e(parent, "ICMS")
    if "csosn" in ic:
        cs = ic["csosn"]
        nome = {"101": "ICMSSN101", "201": "ICMSSN201", "202": "ICMSSN202", "203": "ICMSSN202", "500": "ICMSSN500",
                "900": "ICMSSN900"}.get(cs, "ICMSSN102")
        x = _e(g, nome)
        _e(x, "orig", t["origem"])
        _e(x, "CSOSN", cs)
        if cs == "900" and ic.get("v_bc"):
            _e(x, "modBC", ic.get("mod_bc", "3"))
            _e(x, "vBC", m2(ic["v_bc"]))
            _o(x, "pRedBC", vun(ic["p_red_bc"]) if ic.get("p_red_bc") else None)
            _e(x, "pICMS", vun(ic["p_icms"]))
            _e(x, "vICMS", m2(ic["v_icms"]))
        if cs in ("201", "202", "203") or (cs == "900" and ic.get("v_bc_st")):
            _st(x, ic)
        if cs in ("101", "201") or (cs == "900" and ic.get("v_cred")):
            _e(x, "pCredSN", vun(ic["p_cred_sn"]))
            _e(x, "vCredICMSSN", m2(ic["v_cred"]))
        return
    cst = ic["cst"]
    nome = {"00": "ICMS00", "10": "ICMS10", "20": "ICMS20", "30": "ICMS30", "40": "ICMS40", "41": "ICMS40",
            "50": "ICMS40", "51": "ICMS51", "60": "ICMS60", "70": "ICMS70", "90": "ICMS90"}[cst]
    x = _e(g, nome)
    _e(x, "orig", t["origem"])
    _e(x, "CST", cst)
    if cst == "00":
        _e(x, "modBC", ic.get("mod_bc", "3"))
        _e(x, "vBC", m2(ic["v_bc"]))
        _e(x, "pICMS", vun(ic["p_icms"]))
        _e(x, "vICMS", m2(ic["v_icms"]))
        if ic.get("p_fcp"):
            _e(x, "pFCP", vun(ic["p_fcp"]))
            _e(x, "vFCP", m2(ic["v_fcp"]))
    elif cst == "10":
        _proprio(x, ic)
        _st(x, ic)
    elif cst == "20":
        _proprio(x, ic, red_obrig=True)
    elif cst == "30":
        _st(x, ic)
    elif cst == "51":
        if ic.get("v_bc"):
            _e(x, "modBC", ic.get("mod_bc", "3"))
            _o(x, "pRedBC", vun(ic["p_red_bc"]) if ic.get("p_red_bc") else None)
            _e(x, "vBC", m2(ic["v_bc"]))
            # no diferimento todos os campos são opcionais: vai o que a nota (ou a de origem, na devolução) tem
            for tag, k, fmt in (("pICMS", "p_icms", vun), ("vICMSOp", "v_icms_op", m2), ("pDif", "p_dif", vun),
                                ("vICMSDif", "v_icms_dif", m2), ("vICMS", "v_icms", m2)):
                _o(x, tag, fmt(ic[k]) if ic.get(k) is not None else None)
    elif cst == "70":
        _proprio(x, ic, red_obrig=True)
        _st(x, ic)
    elif cst == "90":
        if ic.get("v_bc"):
            _proprio(x, ic)
        if ic.get("v_bc_st"):
            _st(x, ic)


def _ibscbs(imp, g: dict):
    x = _e(imp, "IBSCBS")
    _e(x, "CST", g["cst"])
    _e(x, "cClassTrib", g["cclasstrib"])
    if g.get("grupo"):
        gi = _e(x, "gIBSCBS")
        _e(gi, "vBC", m2(g["v_bc"]))
        red = g.get("p_red_aliq")
        for tag, nome in (("gIBSUF", "ibs_uf"), ("gIBSMun", "ibs_mun")):
            u = _e(gi, tag)
            _e(u, "pIBSUF" if nome == "ibs_uf" else "pIBSMun", q4(g[f"p_{nome}"]))
            if red:
                r = _e(u, "gRed")
                _e(r, "pRedAliq", q4(red))
                _e(r, "pAliqEfet", q4(g[f"p_efet_{nome}"]))
            _e(u, "vIBSUF" if nome == "ibs_uf" else "vIBSMun", m2(g[f"v_{nome}"]))
        _e(gi, "vIBS", m2(g["v_ibs"]))
        c = _e(gi, "gCBS")
        _e(c, "pCBS", q4(g["p_cbs"]))
        if red:
            r = _e(c, "gRed")
            _e(r, "pRedAliq", q4(red))
            _e(r, "pAliqEfet", q4(g["p_efet_cbs"]))
        _e(c, "vCBS", m2(g["v_cbs"]))
    sn = g.get("sn")
    if sn:
        ts = _e(x, "gTribSN")
        if "p_ibs_sn" in sn:
            gi = _e(ts, "gIBSSN")
            _e(gi, "pIBSSN", q4(sn["p_ibs_sn"]))
            _e(gi, "vIBSSN", m2(sn["v_ibs_sn"]))
        gc = _e(ts, "gCBSSN")
        _e(gc, "pCBSSN", q4(sn["p_cbs_sn"]))
        _e(gc, "vCBSSN", m2(sn["v_cbs_sn"]))


def _ibscbs_tot(total, z: dict):
    x = _e(total, "IBSCBSTot")
    _e(x, "vBCIBSCBS", m2(z["v_bc_ibscbs"]))
    if z.get("gibscbs"):
        gi = _e(x, "gIBS")
        for tag, k in (("gIBSUF", "v_ibs_uf"), ("gIBSMun", "v_ibs_mun")):
            u = _e(gi, tag)
            _e(u, "vDif", "0.00")
            _e(u, "vDevTrib", "0.00")
            _e(u, "vIBSUF" if tag == "gIBSUF" else "vIBSMun", m2(z[k]))
        _e(gi, "vIBS", m2(z["v_ibs"]))
        _e(gi, "vCredPres", "0.00")
        _e(gi, "vCredPresCondSus", "0.00")
        c = _e(x, "gCBS")
        _e(c, "vDif", "0.00")
        _e(c, "vDevTrib", "0.00")
        _e(c, "vCBS", m2(z["v_cbs"]))
        _e(c, "vCredPres", "0.00")
        _e(c, "vCredPresCondSus", "0.00")
    if z.get("ibs_sn") or z.get("cbs_sn"):
        ts = _e(x, "gTribSN")
        _e(ts, "vIBSSN", m2(z["v_ibs_sn"]))
        _e(ts, "vCBSSN", m2(z["v_cbs_sn"]))


def _pis_cofins(parent, nome: str, g: dict):
    sfx = "PIS" if nome == "PIS" else "COFINS"
    raiz = _e(parent, nome)
    cst = g["cst"]
    if cst in ("01", "02"):
        x = _e(raiz, f"{sfx}Aliq")
        _e(x, "CST", cst)
        _e(x, "vBC", m2(g["v_bc"]))
        _e(x, f"p{sfx}", vun(g["aliq"]))
        _e(x, f"v{sfx}", m2(g["valor"]))
    elif cst in ("04", "05", "06", "07", "08", "09"):
        x = _e(raiz, f"{sfx}NT")
        _e(x, "CST", cst)
    else:
        x = _e(raiz, f"{sfx}Outr")
        _e(x, "CST", cst)
        _e(x, "vBC", m2(g["v_bc"]))
        _e(x, f"p{sfx}", vun(g["aliq"]))
        _e(x, f"v{sfx}", m2(g["valor"]))


def montar(doc, itens, pagamentos, referencias, *, chave: str, cnf: str, numero: int) -> etree._Element:
    s = get_settings()
    em, de = doc.emitente, doc.destinatario
    amb = tp_amb(doc.ambiente)
    nfce = doc.modelo == "65"
    if not itens:
        raise BloqueioFiscal("Documento sem itens")
    if nfce and doc.tipo_nf != "1":
        raise BloqueioFiscal("NFC-e só admite operação de saída")
    root = etree.Element(f"{{{NS}}}NFe", nsmap={None: NS})
    inf = _e(root, "infNFe")
    inf.set("versao", VERSAO)
    inf.set("Id", "NFe" + chave)

    ide = _e(inf, "ide")
    _e(ide, "cUF", chave[:2])
    _e(ide, "cNF", cnf)
    _e(ide, "natOp", doc.natureza_operacao[:60])
    _e(ide, "mod", doc.modelo)
    _e(ide, "serie", str(int(doc.serie)))
    _e(ide, "nNF", str(numero))
    _e(ide, "dhEmi", doc.dh_emi.isoformat(timespec="seconds"))
    _e(ide, "tpNF", doc.tipo_nf)
    _e(ide, "idDest", id_dest(em["uf"], de))
    _e(ide, "cMunFG", em["municipio_ibge"])
    _e(ide, "tpImp", "4" if nfce else "1")
    _e(ide, "tpEmis", doc.tp_emis)
    _e(ide, "cDV", chave[-1])
    _e(ide, "tpAmb", amb)
    _e(ide, "finNFe", doc.finalidade)
    _e(ide, "indFinal", "1" if nfce else doc.ind_final)
    _e(ide, "indPres", doc.ind_pres)
    _e(ide, "procEmi", "0")
    _e(ide, "verProc", s.ver_aplic[:20])
    if doc.tp_emis != "1":
        _e(ide, "dhCont", doc.dh_cont.isoformat(timespec="seconds"))
        _e(ide, "xJust", doc.x_just_cont[:256])
    for ref in referencias:
        # NT 2026.002 regra BA02-35 (produção 14/12/2026): NF-e de saída não referencia NFC-e (mod 65),
        # salvo complementar (2) ou devolução (4).
        if not nfce and ref.chave[20:22] == "65" and doc.finalidade not in ("2", "4"):
            raise BloqueioFiscal(f"NF-e não pode referenciar NFC-e ({ref.chave}) salvo complementar ou devolução "
                                 "(NT 2026.002, regra BA02-35)")
        nr = _e(ide, "NFref")
        _e(nr, "refNFe", ref.chave)

    emit = _e(inf, "emit")
    _e(emit, "CNPJ", em["cnpj"])
    _e(emit, "xNome", em["razao_social"][:60])
    _o(emit, "xFant", (em.get("nome_fantasia") or "")[:60] or None)
    _endereco(emit, "enderEmit", em)
    _e(emit, "IE", em.get("inscricao_estadual") or "")
    _e(emit, "CRT", em["crt"])
    ibs_itens = [it.tributos.get("ibs_cbs") for it in itens if it.tributos.get("ibs_cbs")]
    regimes = {g.get("tp_regime") for g in ibs_itens}
    if len(regimes) > 1:
        raise BloqueioFiscal("Itens com tpRegimeIBSCBS diferentes: o regime de apuração é do emitente (revise as regras)")
    tp_regime = next(iter(regimes), None)
    _o(emit, "tpRegimeIBSCBS", tp_regime)
    _checar_ibscbs(doc, em, ibs_itens, itens, amb)

    if de:
        dest = _e(inf, "dest")
        if de.get("tipo_documento") == "EXTERIOR":
            _e(dest, "idEstrangeiro", de.get("nif") or "")
        else:
            _e(dest, de["tipo_documento"], de["documento"])
        _e(dest, "xNome", HOMOLOG_DEST if amb == "2" else de["razao_social"][:60])
        if de.get("logradouro"):
            _endereco(dest, "enderDest", de, exterior=de.get("tipo_documento") == "EXTERIOR")
        _e(dest, "indIEDest", de.get("ind_ie_dest") or "9")
        if de.get("ind_ie_dest") == "1":
            _e(dest, "IE", de.get("inscricao_estadual") or "")
        _o(dest, "email", de.get("email"))
    elif not nfce:
        raise BloqueioFiscal("NF-e exige destinatário")

    for it in itens:
        det = _e(inf, "det")
        det.set("nItem", str(it.n_item))
        prod = _e(det, "prod")
        _e(prod, "cProd", it.codigo)
        _e(prod, "cEAN", it.gtin or "SEM GTIN")
        xprod = HOMOLOG_ITEM if (nfce and amb == "2" and it.n_item == 1) else it.descricao
        _e(prod, "xProd", xprod[:120])
        _e(prod, "NCM", it.ncm)
        _o(prod, "CEST", it.cest)
        _o(prod, "cBenef", it.tributos.get("cbenef"))
        _e(prod, "CFOP", it.cfop)
        _e(prod, "uCom", it.unidade)
        _e(prod, "qCom", q4(it.quantidade))
        _e(prod, "vUnCom", vun(it.valor_unitario))
        _e(prod, "vProd", m2(it.valor_bruto))
        _e(prod, "cEANTrib", it.gtin or "SEM GTIN")
        _e(prod, "uTrib", it.unidade)
        _e(prod, "qTrib", q4(it.quantidade))
        _e(prod, "vUnTrib", vun(it.valor_unitario))
        if it.desconto and Decimal(it.desconto) > 0:
            _e(prod, "vDesc", m2(it.desconto))
        _e(prod, "indTot", "1")
        _o(prod, "cAtivSN", (it.tributos.get("ibs_cbs") or {}).get("c_ativ_sn"))
        imp = _e(det, "imposto")
        t = it.tributos
        _icms(imp, t)
        if "ipi" in t and not nfce:
            ipi = _e(imp, "IPI")
            _e(ipi, "cEnq", t["ipi"]["cenq"])
            if "v_ipi" in t["ipi"]:
                x = _e(ipi, "IPITrib")
                _e(x, "CST", t["ipi"]["cst"])
                _e(x, "vBC", m2(t["ipi"]["v_bc"]))
                _e(x, "pIPI", vun(t["ipi"]["p_ipi"]))
                _e(x, "vIPI", m2(t["ipi"]["v_ipi"]))
            else:
                x = _e(ipi, "IPINT")
                _e(x, "CST", t["ipi"]["cst"])
        _pis_cofins(imp, "PIS", t["pis"])
        _pis_cofins(imp, "COFINS", t["cofins"])
        if t.get("ibs_cbs"):
            _ibscbs(imp, t["ibs_cbs"])
        if t.get("ipi_devol"):
            dv = _e(det, "impostoDevol")
            _e(dv, "pDevol", m2(t["ipi_devol"]["p_devol"]))
            _e(_e(dv, "IPI"), "vIPIDevol", m2(t["ipi_devol"]["v_ipi_devol"]))

    tot = doc.totais
    total = _e(inf, "total")
    icmstot = _e(total, "ICMSTot")
    for tag, k in (("vBC", "v_bc"), ("vICMS", "v_icms"), ("vICMSDeson", None), ("vFCP", "v_fcp"), ("vBCST", "v_bc_st"),
                   ("vST", "v_st"), ("vFCPST", None), ("vFCPSTRet", None), ("vProd", "v_prod"), ("vFrete", None),
                   ("vSeg", None), ("vDesc", "v_desc"), ("vII", None), ("vIPI", "v_ipi"), ("vIPIDevol", "v_ipi_devol"),
                   ("vPIS", "v_pis"), ("vCOFINS", "v_cofins"), ("vOutro", None), ("vNF", "v_nf")):
        _e(icmstot, tag, m2(tot.get(k, "0") if k else "0"))
    if tot.get("ibs_cbs"):
        _ibscbs_tot(total, tot["ibs_cbs"])

    transp = _e(inf, "transp")
    _e(transp, "modFrete", "9")
    pag = _e(inf, "pag")
    if not pagamentos:
        raise BloqueioFiscal("Informe a forma de pagamento (use 90 – sem pagamento quando aplicável)")
    soma = Decimal("0")
    for p in pagamentos:
        dp = _e(pag, "detPag")
        _e(dp, "tPag", p.meio)
        if p.meio == "99":
            _e(dp, "xPag", (p.descricao or "OUTROS")[:60])
        _e(dp, "vPag", m2(p.valor))
        soma += Decimal(p.valor)
    v_nf = Decimal(tot.get("v_nf", "0"))
    if pagamentos[0].meio != "90" and soma < v_nf:
        raise BloqueioFiscal(f"Pagamentos ({soma}) menores que o total da nota ({v_nf})")
    if soma > v_nf and pagamentos[0].meio != "90":
        _e(pag, "vTroco", m2(soma - v_nf))
    if doc.info_adicional:
        _e(_e(inf, "infAdic"), "infCpl", doc.info_adicional[:5000])
    rt = resp_tec(s)
    if rt:
        g = _e(inf, "infRespTec")
        for tag in ("CNPJ", "xContato", "email", "fone"):
            _e(g, tag, rt[tag])
    return root


INICIO_LEI_IBSCBS_NORMAL = dt.date(2026, 8, 3)     # UB12-10 (NT 2025.002 v1.51): regime normal
INICIO_SN_OBRIGATORIO = dt.date(2027, 3, 1)        # Simples Nacional: obrigatoriedade do IBSCBS
INICIO_PROD_NT_2026_005 = dt.date(2026, 12, 14)    # campos do Simples aceitos em produção


def _checar_ibscbs(doc, em, ibs_itens, itens, amb):
    data = doc.dh_emi.date() if doc.dh_emi else dt.date.today()
    crt = em.get("crt")
    if ibs_itens and len(ibs_itens) != len(itens):
        raise BloqueioFiscal("IBS/CBS configurado só em parte dos itens: todas as regras usadas na nota precisam do grupo")
    if ibs_itens and doc.finalidade == "3":
        raise BloqueioFiscal("NF-e de ajuste (finNFe=3) não admite o grupo IBSCBS (rejeição 1307)")
    usa_sn = any(g.get("c_ativ_sn") or g.get("sn") or g.get("tp_regime") for g in ibs_itens)
    if usa_sn and amb == "1" and data < INICIO_PROD_NT_2026_005:
        raise BloqueioFiscal("Campos do Simples Nacional da NT 2026.005 (cAtivSN/gTribSN/tpRegimeIBSCBS) só são aceitos "
                             f"em produção a partir de {INICIO_PROD_NT_2026_005:%d/%m/%Y}")
    if ibs_itens or doc.modelo != "55" or doc.ambiente == "simulado":
        return
    if doc.finalidade in ("2", "4"):
        return  # exceção 1 da UB12-10 (complementar/devolução de nota anterior a 2027)
    if crt == "3" and data >= INICIO_LEI_IBSCBS_NORMAL:
        raise BloqueioFiscal("Regime normal: o grupo IBS/CBS é obrigatório desde 03/08/2026 (LC 214/2025; rejeição 1115). "
                             "Configure CST e cClassTrib do IBS/CBS (ibs_cbs) na regra fiscal.")
    if crt in ("1", "2") and data >= INICIO_SN_OBRIGATORIO:
        raise BloqueioFiscal("Simples Nacional: o grupo IBS/CBS é obrigatório a partir de 01/03/2027. "
                             "Configure CST, cClassTrib, cAtivSN e alíquotas efetivas (ibs_cbs) na regra fiscal.")


def resp_tec(s=None) -> dict | None:
    """Grupo infRespTec (NT 2018.005): obrigatório na SEFAZ-MS desde 03/06/2019 (rejeição 972 sem ele).
    Devolve None se a configuração RESP_TEC_* estiver incompleta. CSRT não é enviado (dispensado em MS)."""
    s = s or get_settings()
    d = {"CNPJ": "".join(c for c in s.resp_tec_cnpj if c.isalnum()).upper(),
         "xContato": s.resp_tec_contato.strip()[:60], "email": s.resp_tec_email.strip()[:60],
         "fone": "".join(c for c in s.resp_tec_fone if c.isdigit())}
    if len(d["CNPJ"]) != 14 or len(d["xContato"]) < 2 or "@" not in d["email"] or not 6 <= len(d["fone"]) <= 14:
        return None
    return d


def adicionar_supl(root: etree._Element, qr: str, url_chave: str) -> None:
    """infNFeSupl (NFC-e) fica entre infNFe e Signature."""
    sup = etree.Element(f"{{{NS}}}infNFeSupl")
    q = etree.SubElement(sup, f"{{{NS}}}qrCode")
    q.text = etree.CDATA(qr)
    etree.SubElement(sup, f"{{{NS}}}urlChave").text = url_chave
    root.find(f"{{{NS}}}infNFe").addnext(sup)


def evento(tipo: str, *, chave: str, cnpj: str, ambiente: str, n_seq: int, dh: dt.datetime, dados: dict,
           c_orgao: str) -> etree._Element:
    """Pedido de evento (envEvento/evento versão 1.00). tipo: 110111 cancelamento, 110110 CC-e,
    210200/210210/210220/210240 manifestação (cOrgao 91)."""
    root = etree.Element(f"{{{NS}}}evento", nsmap={None: NS})
    root.set("versao", "1.00")
    inf = _e(root, "infEvento")
    inf.set("Id", f"ID{tipo}{chave}{n_seq:02d}")
    _e(inf, "cOrgao", c_orgao)
    _e(inf, "tpAmb", tp_amb(ambiente))
    _e(inf, "CNPJ", cnpj)
    _e(inf, "chNFe", chave)
    _e(inf, "dhEvento", dh.isoformat(timespec="seconds"))
    _e(inf, "tpEvento", tipo)
    _e(inf, "nSeqEvento", str(n_seq))
    _e(inf, "verEvento", "1.00")
    det = _e(inf, "detEvento")
    det.set("versao", "1.00")
    if tipo == "110111":
        _e(det, "descEvento", "Cancelamento")
        _e(det, "nProt", dados["protocolo"])
        _e(det, "xJust", dados["justificativa"])
    elif tipo == "110110":
        _e(det, "descEvento", "Carta de Correcao")
        _e(det, "xCorrecao", dados["correcao"])
        _e(det, "xCondUso", CONDICAO_USO_CCE)
    elif tipo in MANIFESTACOES:
        _e(det, "descEvento", MANIFESTACOES[tipo])
        if tipo == "210240":
            _e(det, "xJust", dados["justificativa"])
    else:
        raise BloqueioFiscal(f"Evento {tipo} não implementado")
    return root


CONDICAO_USO_CCE = (
    "A Carta de Correcao e disciplinada pelo paragrafo 1o-A do art. 7o do Convenio S/N, de 15 de dezembro de 1970 "
    "e pode ser utilizada para regularizacao de erro ocorrido na emissao de documento fiscal, desde que o erro nao "
    "esteja relacionado com: I - as variaveis que determinam o valor do imposto tais como: base de calculo, "
    "aliquota, diferenca de preco, quantidade, valor da operacao ou da prestacao; II - a correcao de dados "
    "cadastrais que implique mudanca do remetente ou do destinatario; III - a data de emissao ou de saida.")
MANIFESTACOES = {"210200": "Confirmacao da Operacao", "210210": "Ciencia da Operacao",
                 "210220": "Desconhecimento da Operacao", "210240": "Operacao nao Realizada"}


def inutilizacao(*, uf_cod: str, ano: int, cnpj: str, modelo: str, serie: str, n_ini: int, n_fim: int,
                 ambiente: str, justificativa: str) -> etree._Element:
    root = etree.Element(f"{{{NS}}}inutNFe", nsmap={None: NS})
    root.set("versao", VERSAO)
    inf = _e(root, "infInut")
    inf.set("Id", f"ID{uf_cod}{ano % 100:02d}{cnpj}{int(modelo):02d}{int(serie):03d}{n_ini:09d}{n_fim:09d}")
    _e(inf, "tpAmb", tp_amb(ambiente))
    _e(inf, "xServ", "INUTILIZAR")
    _e(inf, "cUF", uf_cod)
    _e(inf, "ano", f"{ano % 100:02d}")
    _e(inf, "CNPJ", cnpj)
    _e(inf, "mod", modelo)
    _e(inf, "serie", str(int(serie)))
    _e(inf, "nNFIni", str(n_ini))
    _e(inf, "nNFFin", str(n_fim))
    _e(inf, "xJust", justificativa)
    return root
