"""Montagem e validação da DPS (Declaração de Prestação de Serviço) — leiaute nacional.

IMPORTANTE
----------
Sequência de tags conferida em 28/11/2026 contra os esquemas DPS v1.01 (pacote
"NFSe-ESQUEMAS_XSD", cópia de referência em xsd/referencia/nfse — ver
docs/REFERENCIAS_OFICIAIS.md). O teste tests/test_xsd_referencia.py valida a DPS gerada
contra esse XSD. Em homologação/produção, a transmissão continua BLOQUEADA se o XSD
oficial não estiver em XSD_DIR ou se a DPS não validar contra ele.

Grupos opcionais serializados somente quando preenchidos no perfil de serviço:
- tribFed (retenções federais): chaves do JSON = nomes das tags do XSD
  (piscofins{CST, vBCPisCofins, pAliqPis, pAliqCofins, vPis, vCofins, tpRetPisCofins},
  vRetCP, vRetIRRF, vRetCSLL).
- IBSCBS (Reforma Tributária): exige CST (3 dígitos) e cClassTrib (6 dígitos);
  indDest padrão 0; indFinal, cIndOp e gIBSCBS opcionais.
Nenhuma alíquota ou classificação é inferida: o que não estiver cadastrado não é enviado.
"""
from __future__ import annotations

import datetime as dt
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path

from lxml import etree

from ..config import get_settings

NS = "http://www.sped.fazenda.gov.br/nfse"
DSIG = "http://www.w3.org/2000/09/xmldsig#"
VERSAO = "1.01"  # atributo versao da DPS (TVerNFSe aceita 1.00|1.01)

SAFE_PARSER = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False)


class DpsInvalida(ValueError):
    def __init__(self, erros: list[str]):
        super().__init__("; ".join(erros))
        self.erros = erros


def tp_amb(ambiente: str) -> str:
    # 1 = Produção, 2 = Homologação (produção restrita). Simulado usa 2.
    return "1" if ambiente == "producao" else "2"


def id_dps(c_loc_emi: str, tipo_insc: str, inscricao: str, serie: str, numero: int) -> str:
    """Id = "DPS" + cMun(7) + tpInsc(1: CPF, 2: CNPJ) + inscrição(14) + série(5) + nDPS(15)."""
    t = "1" if tipo_insc == "CPF" else "2"
    return f"DPS{c_loc_emi:0>7}{t}{inscricao:0>14}{serie:0>5}{int(numero):015d}"


def _money(v) -> str:
    return str(Decimal(v).quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN))


def _sub(parent, tag: str, text: str | None = None):
    el = etree.SubElement(parent, f"{{{NS}}}{tag}")
    if text is not None:
        el.text = str(text)
    return el


def _opt(parent, tag: str, text):
    if text not in (None, ""):
        _sub(parent, tag, text)


def _endereco(parent, c: dict):
    if c.get("tipo_documento") == "EXTERIOR":
        if not c.get("logradouro"):
            return
        end = _sub(parent, "end")
        ext = _sub(end, "endExt")
        _sub(ext, "cPais", c.get("cod_pais") or "")
        _sub(ext, "cEndPost", c.get("cep") or "0")
        _sub(ext, "xCidade", c.get("cidade_exterior") or "")
        _sub(ext, "xEstProvReg", c.get("uf") or "")
    else:
        if not (c.get("municipio_ibge") and c.get("cep") and c.get("logradouro")):
            return
        end = _sub(parent, "end")
        nac = _sub(end, "endNac")
        _sub(nac, "cMun", c["municipio_ibge"])
        _sub(nac, "CEP", c["cep"])
    _sub(end, "xLgr", c.get("logradouro"))
    _sub(end, "nro", c.get("numero") or "S/N")
    _opt(end, "xCpl", c.get("complemento"))
    _sub(end, "xBairro", c.get("bairro") or "")


def montar_dps(snapshot: dict, *, ambiente: str, serie: str, numero: int, dh_emissao: dt.datetime) -> tuple[etree._Element, str]:
    """Gera o XML (não assinado) da DPS a partir do snapshot fiscal do job."""
    erros = validar_snapshot(snapshot)
    if erros:
        raise DpsInvalida(erros)
    s = get_settings()
    em, to, sv = snapshot["issuer"], snapshot["customer"], snapshot["service"]
    ident = id_dps(em["municipio_ibge"], "CNPJ", em["cnpj"], serie, numero)

    root = etree.Element(f"{{{NS}}}DPS", nsmap={None: NS})
    root.set("versao", VERSAO)
    inf = _sub(root, "infDPS")
    inf.set("Id", ident)
    _sub(inf, "tpAmb", tp_amb(ambiente))
    _sub(inf, "dhEmi", dh_emissao.isoformat(timespec="seconds"))
    _sub(inf, "verAplic", s.ver_aplic)
    _sub(inf, "serie", serie)
    _sub(inf, "nDPS", str(int(numero)))
    _sub(inf, "dCompet", snapshot["dcompet"])
    _sub(inf, "tpEmit", "1")  # 1 = prestador
    _sub(inf, "finNFSe", "0")  # 0 = NFS-e regular (único valor admitido no leiaute 1.01)
    _sub(inf, "cLocEmi", em["municipio_ibge"])

    prest = _sub(inf, "prest")
    _sub(prest, "CNPJ", em["cnpj"])
    _opt(prest, "IM", em.get("inscricao_municipal"))
    _opt(prest, "fone", em.get("telefone"))
    _opt(prest, "email", em.get("email"))
    reg = _sub(prest, "regTrib")
    _sub(reg, "opSimpNac", em["op_simples_nacional"])
    _opt(reg, "regApTribSN", em.get("reg_ap_trib_sn"))
    _sub(reg, "regEspTrib", em.get("reg_especial_trib") or "0")

    toma = _sub(inf, "toma")
    if to["tipo_documento"] == "EXTERIOR":
        _sub(toma, "NIF", to.get("nif"))
    else:
        _sub(toma, to["tipo_documento"], to["documento"])
    _sub(toma, "xNome", to["razao_social"])
    _endereco(toma, to)
    _opt(toma, "fone", to.get("telefone"))
    _opt(toma, "email", to.get("email"))

    # Leiaute NT 009 (produção restrita, XSD 24/11/2026): indDest sai do grupo IBSCBS e passa a ser filho
    # obrigatório de infDPS, logo após toma. 0 = destinatário é o próprio tomador.
    _sub(inf, "indDest", str((sv.get("ibs_cbs") or {}).get("indDest", "0")))
    serv = _sub(inf, "serv")
    loc = _sub(serv, "locPrest")
    _sub(loc, "cLocPrestacao", sv.get("municipio_incidencia_ibge") or em["municipio_ibge"])
    cs = _sub(serv, "cServ")
    _sub(cs, "cTribNac", sv["codigo_trib_nacional"])
    _opt(cs, "cTribMun", sv.get("codigo_trib_municipal"))
    _opt(cs, "cNBS", sv.get("nbs"))
    _sub(cs, "xDescServ", snapshot["descricao"][:2000])

    val = _sub(inf, "valores")
    vsp = _sub(val, "vServPrest")
    _sub(vsp, "vServ", _money(snapshot["valor"]))
    trib = _sub(val, "trib")
    tm = _sub(trib, "tribMun")
    _sub(tm, "tribISSQN", sv.get("trib_issqn") or "1")
    _sub(tm, "tpRetISSQN", "2" if sv.get("iss_retido") else "1")
    if sv.get("aliquota_iss") not in (None, ""):
        _sub(tm, "pAliq", str(Decimal(sv["aliquota_iss"]).quantize(Decimal("0.01"))))
    _trib_federal(trib, sv.get("retencoes") or {})
    tot = _sub(trib, "totTrib")
    if em["op_simples_nacional"] == "3":  # ME/EPP: percentual do Simples (indTotTrib é rejeitado, E0712)
        _sub(tot, "pTotTribSN", str(Decimal(em["p_tot_trib_sn"]).quantize(Decimal("0.01"))))
    else:
        _sub(tot, "indTotTrib", "0")
    _ibs_cbs(inf, sv.get("ibs_cbs") or {})
    return root, ident


_PISCOFINS = ("CST", "vBCPisCofins", "pAliqPis", "pAliqCofins", "vPis", "vCofins", "tpRetPisCofins")


def _trib_federal(trib, ret: dict) -> None:
    pc = ret.get("piscofins") or {}
    outros = [k for k in ("vRetCP", "vRetIRRF", "vRetCSLL") if ret.get(k) not in (None, "")]
    if not (pc.get("CST") or outros):
        return
    tf = _sub(trib, "tribFed")
    if pc.get("CST"):
        g = _sub(tf, "piscofins")
        for k in _PISCOFINS:
            v = pc.get(k)
            if v not in (None, ""):
                _sub(g, k, _money(v) if k.startswith("v") else str(v))
    for k in outros:
        _sub(tf, k, _money(ret[k]))


def _ibs_cbs(inf, d: dict) -> None:
    if not (d.get("CST") and d.get("cClassTrib")):
        return
    g = _sub(inf, "IBSCBS")
    _opt(g, "indFinal", d.get("indFinal"))
    _opt(g, "cIndOp", d.get("cIndOp"))
    trib = _sub(_sub(g, "valores"), "trib")
    _sub(trib, "CST", d["CST"])
    _sub(trib, "cClassTrib", d["cClassTrib"])



def validar_snapshot(sn: dict) -> list[str]:
    e: list[str] = []
    em, to, sv = sn.get("issuer", {}), sn.get("customer", {}), sn.get("service", {})
    if not em.get("cnpj"):
        e.append("Emissor sem CNPJ")
    if not (em.get("municipio_ibge") or "").isdigit() or len(em.get("municipio_ibge") or "") != 7:
        e.append("Município IBGE do emissor inválido (7 dígitos)")
    if em.get("op_simples_nacional") not in ("1", "2", "3"):
        e.append("Opção pelo Simples Nacional não informada no emissor")
    if em.get("op_simples_nacional") == "3":
        if not em.get("reg_ap_trib_sn"):
            e.append("ME/EPP do Simples Nacional: informe o regime de apuração (regApTribSN) no emissor")
        if em.get("p_tot_trib_sn") in (None, ""):
            e.append("ME/EPP do Simples Nacional: informe o % aproximado dos tributos do Simples (pTotTribSN) no emissor")
    if not to.get("razao_social"):
        e.append("Tomador sem nome/razão social")
    if to.get("tipo_documento") == "EXTERIOR":
        if not to.get("nif"):
            e.append("Tomador no exterior sem NIF")
    elif not to.get("documento"):
        e.append("Tomador sem CPF/CNPJ")
    cod = sv.get("codigo_trib_nacional") or ""
    if not (cod.isdigit() and len(cod) == 6):
        e.append("Código de tributação nacional (cTribNac) deve ter 6 dígitos — preencha no perfil de serviço")
    try:
        if Decimal(str(sn.get("valor"))) <= 0:
            e.append("Valor do serviço deve ser maior que zero")
    except Exception:
        e.append("Valor do serviço inválido")
    if not sn.get("descricao"):
        e.append("Descrição do serviço vazia")
    return e


# ------------------------------------------------------------------------- XSD
def xsd_path() -> Path:
    s = get_settings()
    return Path(s.xsd_dir) / s.xsd_arquivo_dps


def xsd_disponivel() -> bool:
    return xsd_path().is_file()


_schema_cache: dict[str, etree.XMLSchema] = {}


def _schema() -> etree.XMLSchema:
    p = str(xsd_path().resolve())
    if p not in _schema_cache:
        doc = etree.parse(p, etree.XMLParser(resolve_entities=False, no_network=True))
        _schema_cache[p] = etree.XMLSchema(doc)
    return _schema_cache[p]


def validar_xsd(xml: etree._Element, *, assinado: bool) -> list[str]:
    """Valida contra o XSD oficial. Antes da assinatura, ignora apenas a falta de Signature."""
    if not xsd_disponivel():
        return ["XSD oficial não encontrado em XSD_DIR"]
    sch = _schema()
    if sch.validate(xml):
        return []
    erros = [f"linha {er.line}: {er.message}" for er in sch.error_log]
    if not assinado:
        erros = [x for x in erros if "Signature" not in x]
    return erros


def serializar(xml: etree._Element) -> bytes:
    return etree.tostring(xml, encoding="UTF-8", xml_declaration=True)


def parse_seguro(data: bytes) -> etree._Element:
    if len(data) > 5_000_000:
        raise ValueError("XML excede o limite de tamanho")
    return etree.fromstring(data, SAFE_PARSER)
