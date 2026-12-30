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
import re
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path

from lxml import etree

from ..config import get_settings
from ..fiscal.xsd_carga import carregar_schema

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


def _pct(v) -> str:
    """Percentual TSDec3V2 (0 a 999 com 2 casas)."""
    return str(Decimal(str(v)).quantize(Decimal("0.01")))


def _sub(parent, tag: str, text: str | None = None):
    el = etree.SubElement(parent, f"{{{NS}}}{tag}")
    if text is not None:
        el.text = str(text)
    return el


def _opt(parent, tag: str, text):
    if text not in (None, ""):
        _sub(parent, tag, text)


def _fone(v) -> str | None:
    """XSD: fone = [0-9]{6,20}. Cadastro antigo pode ter máscara; fora do tamanho, não vai (campo opcional)."""
    d = re.sub(r"\D", "", str(v or ""))
    return d if 6 <= len(d) <= 20 else None


def _doc(v) -> str:
    return re.sub(r"[^0-9A-Za-z]", "", str(v or "")).upper()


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
        _sub(nac, "CEP", re.sub(r"\D", "", str(c["cep"])))
    _sub(end, "xLgr", c.get("logradouro"))
    _sub(end, "nro", c.get("numero") or "S/N")
    _opt(end, "xCpl", c.get("complemento"))
    _sub(end, "xBairro", c.get("bairro") or "")


SEM_TOMADOR = "NAO_INFORMADO"  # tipo_documento da nota sem tomador: a DPS sai sem o grupo toma (opcional no XSD)


def sem_tomador(to: dict) -> bool:
    return to.get("tipo_documento") == SEM_TOMADOR


CAMPO_GRANDE, GUARULHOS = "5002704", "3518800"


def pela_prefeitura(em: dict, ambiente: str) -> bool:
    """A nota deste emissor vai para o emissor da prefeitura (services/prefeitura_cg.py), e não para a SEFIN Nacional?"""
    s = get_settings()
    ligado = {"producao": s.prefeitura_cg_producao_habilitada, "homologacao": s.prefeitura_cg_homologacao_habilitada}
    if not ligado.get(ambiente) or em.get("municipio_ibge") != CAMPO_GRANDE or em.get("op_simples_nacional") != "1":
        return False
    so = {_doc(c) for c in s.prefeitura_cg_somente_cnpjs.split(",") if c.strip()}
    return not so or _doc(em.get("cnpj")) in so


def por_guarulhos(em: dict, ambiente: str) -> bool:
    """A nota deste emissor vai para o web service da prefeitura de Guarulhos (services/guarulhos.py)?"""
    s = get_settings()
    ligado = {"producao": s.guarulhos_producao_habilitada, "homologacao": s.guarulhos_homologacao_habilitada}
    so = {_doc(c) for c in s.guarulhos_somente_cnpjs.split(",") if c.strip()}
    return bool(ligado.get(ambiente)) and em.get("municipio_ibge") == GUARULHOS and (not so or _doc(em.get("cnpj")) in so)


LEIAUTES = ("nt009", "v101")


def leiaute(ambiente: str) -> str:
    """Leiaute da DPS por ambiente. Simulado segue o da homologação (produção restrita)."""
    s = get_settings()
    return s.nfse_leiaute_producao if ambiente == "producao" else s.nfse_leiaute_homologacao


def montar_dps(snapshot: dict, *, ambiente: str, serie: str, numero: int, dh_emissao: dt.datetime,
               leiaute_dps: str | None = None, prefeitura: bool | None = None) -> tuple[etree._Element, str]:
    """Gera o XML (não assinado) da DPS a partir do snapshot fiscal do job.

    leiaute_dps: "nt009" (produção restrita desde 24/11/2026) ou "v101" (produção, pacote 20260209).
    Omitido, vem da configuração do ambiente. prefeitura: DPS para o emissor de Campo Grande (omitido, decide pelo
    emissor); ele usa o leiaute v101 nos dois ambientes."""
    pref = pela_prefeitura(snapshot.get("issuer") or {}, ambiente) if prefeitura is None else prefeitura
    lt = "v101" if pref else leiaute_dps or leiaute(ambiente)
    if lt not in LEIAUTES:
        raise DpsInvalida([f"Leiaute de DPS desconhecido: {lt}"])
    erros = validar_snapshot(snapshot, leiaute_dps=lt, prefeitura=pref)
    if erros:
        raise DpsInvalida(erros)
    s = get_settings()
    em, to, sv = snapshot["issuer"], snapshot["customer"], snapshot["service"]
    ident = id_dps(em["municipio_ibge"], "CNPJ", _doc(em["cnpj"]), serie, numero)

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
    if lt == "nt009":
        _sub(inf, "finNFSe", "0")  # 0 = NFS-e regular; no leiaute de produção fica dentro de IBSCBS
    _sub(inf, "cLocEmi", em["municipio_ibge"])

    prest = _sub(inf, "prest")
    _sub(prest, "CNPJ", _doc(em["cnpj"]))
    if em.get("enviar_im_prestador") or pref:  # E0120: IM só quando há informações complementares no CNC NFS-e
        _opt(prest, "IM", em.get("inscricao_municipal"))
    _opt(prest, "fone", _fone(em.get("telefone")))
    _opt(prest, "email", em.get("email"))
    reg = _sub(prest, "regTrib")
    _sub(reg, "opSimpNac", em["op_simples_nacional"])
    if em["op_simples_nacional"] == "3":  # regApTribSN só existe para ME/EPP (documentação do tipo no XSD)
        _opt(reg, "regApTribSN", em.get("reg_ap_trib_sn"))
    _sub(reg, "regEspTrib", em.get("reg_especial_trib") or "0")

    if not sem_tomador(to):
        toma = _sub(inf, "toma")
        if to["tipo_documento"] == "EXTERIOR":
            _sub(toma, "NIF", to.get("nif"))
        else:
            _sub(toma, to["tipo_documento"], _doc(to["documento"]))
        _sub(toma, "xNome", to["razao_social"])
        _endereco(toma, to)
        _opt(toma, "fone", _fone(to.get("telefone")))
        _opt(toma, "email", to.get("email"))

    # Leiaute NT 009 (produção restrita, XSD 24/11/2026): indDest sai do grupo IBSCBS e passa a ser filho
    # obrigatório de infDPS, logo após toma. 0 = destinatário é o próprio tomador.
    if lt == "nt009":
        _sub(inf, "indDest", str((sv.get("ibs_cbs") or {}).get("indDest", "0")))
    serv = _sub(inf, "serv")
    loc = _sub(serv, "locPrest")
    _sub(loc, "cLocPrestacao", sv.get("municipio_incidencia_ibge") or em["municipio_ibge"])
    cs = _sub(serv, "cServ")
    _sub(cs, "cTribNac", sv["codigo_trib_nacional"])
    if em["op_simples_nacional"] != MEI:  # E0313: MEI não pode informar o código de tributação municipal
        _opt(cs, "cTribMun", sv.get("codigo_trib_municipal"))
    # Ordem difere entre os pacotes: produção (20260209) = cTribNac, cTribMun, xDescServ, cNBS;
    # produção restrita (NT 009) = cTribNac, cTribMun, cNBS, cIntContrib, xDescServ.
    if lt == "v101":
        _sub(cs, "xDescServ", snapshot["descricao"][:2000])
        _opt(cs, "cNBS", sv.get("nbs"))
    else:
        _opt(cs, "cNBS", sv.get("nbs"))
        _sub(cs, "xDescServ", snapshot["descricao"][:2000])
    ob = sv.get("obra") or {}
    if ob:  # TCInfoObra: inscImobFisc opcional e depois uma única identificação da obra
        g = _sub(serv, "obra")
        _opt(g, "inscImobFisc", ob.get("inscImobFisc"))
        if ob.get("cObra"):
            _sub(g, "cObra", ob["cObra"])
        else:
            _opt(g, "cCIB", ob.get("cCIB"))

    val = _sub(inf, "valores")
    vsp = _sub(val, "vServPrest")
    _sub(vsp, "vServ", _money(snapshot["valor"]))
    trib = _sub(val, "trib")
    tm = _sub(trib, "tribMun")
    _sub(tm, "tribISSQN", sv.get("trib_issqn") or "1")
    _sub(tm, "tpRetISSQN", "2" if sv.get("iss_retido") else "1")
    from ..fiscal.regras_dps import aliquota_permitida
    if sv.get("aliquota_iss") not in (None, "") and aliquota_permitida(em, sv, _convenio(pref)):
        _sub(tm, "pAliq", str(Decimal(sv["aliquota_iss"]).quantize(Decimal("0.01"))))
    _trib_federal(trib, sv.get("retencoes") or {})
    tot = _sub(trib, "totTrib")
    if em["op_simples_nacional"] == "3":  # ME/EPP: percentual do Simples (indTotTrib é rejeitado, E0712)
        _sub(tot, "pTotTribSN", str(Decimal(em["p_tot_trib_sn"]).quantize(Decimal("0.01"))))
    elif em["op_simples_nacional"] == "1" and not (pref and _sem_tot_trib(em)):  # não optante: % por esfera (indTotTrib é rejeitado, E0713)
        pt = _sub(tot, "pTotTrib")
        for tag, k in (("pTotTribFed", "p_tot_trib_fed"), ("pTotTribEst", "p_tot_trib_est"),
                       ("pTotTribMun", "p_tot_trib_mun")):
            _sub(pt, tag, _pct(em.get(k)))
    else:
        _sub(tot, "indTotTrib", "0")
    _ibs_cbs(inf, sv.get("ibs_cbs") or {}, lt)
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


def _ibs_cbs(inf, d: dict, lt: str) -> None:
    if not (d.get("CST") and d.get("cClassTrib")):
        return
    g = _sub(inf, "IBSCBS")
    if lt == "v101":  # produção (20260209): finNFSe, cIndOp (obrigatório) e indDest ficam no grupo
        _sub(g, "finNFSe", "0")
        _opt(g, "indFinal", d.get("indFinal"))
        _sub(g, "cIndOp", d["cIndOp"])
        _sub(g, "indDest", str(d.get("indDest", "0")))
        trib = _sub(_sub(g, "valores"), "trib")
        gi = _sub(trib, "gIBSCBS")
        _sub(gi, "CST", d["CST"])
        _sub(gi, "cClassTrib", d["cClassTrib"])
        return
    _opt(g, "indFinal", d.get("indFinal"))
    _opt(g, "cIndOp", d.get("cIndOp"))
    trib = _sub(_sub(g, "valores"), "trib")
    _sub(trib, "CST", d["CST"])
    _sub(trib, "cClassTrib", d["cClassTrib"])



_TOT_TRIB = (("federal", "p_tot_trib_fed"), ("estadual", "p_tot_trib_est"), ("municipal", "p_tot_trib_mun"))


def _sem_tot_trib(em: dict) -> bool:
    return any(em.get(k) in (None, "") for _, k in _TOT_TRIB)


def _convenio(prefeitura: bool) -> bool:
    """No emissor próprio do município a alíquota do ISS vai na DPS, como no município sem convênio ativo."""
    return False if prefeitura else get_settings().nfse_convenio_municipal_ativo


MEI = "2"  # opSimpNac: 1 não optante, 2 MEI, 3 ME/EPP


def validar_para(sn: dict, ambiente: str) -> list[str]:
    """Pendências do snapshot no canal e no leiaute em que a nota deste emissor sai."""
    em = sn.get("issuer") or {}
    pref = pela_prefeitura(em, ambiente)
    gru = por_guarulhos(em, ambiente)
    return validar_snapshot(sn, leiaute_dps="v101" if pref or gru else leiaute(ambiente), prefeitura=pref, guarulhos=gru)


def _pendencias_prefeitura(em: dict, sv: dict) -> list[str]:
    """O que o emissor de Campo Grande exige do não optante, além do que a SEFIN pede."""
    e = []
    if not em.get("inscricao_municipal"):
        e.append("Prefeitura de Campo Grande: informe a inscrição municipal no emissor")
    if not sv.get("nbs"):
        e.append("Prefeitura de Campo Grande: informe a NBS no perfil de serviço")
    ib = sv.get("ibs_cbs") or {}
    if not (ib.get("CST") and ib.get("cClassTrib")):
        e.append("Prefeitura de Campo Grande: empresa fora do Simples precisa de IBS/CBS (CST, cClassTrib e cIndOp) "
                 "no perfil de serviço")
    return e


def validar_snapshot(sn: dict, *, leiaute_dps: str = "nt009", prefeitura: bool = False,
                     guarulhos: bool = False) -> list[str]:
    e: list[str] = []
    em, to, sv = sn.get("issuer", {}), sn.get("customer", {}), sn.get("service", {})
    ib = sv.get("ibs_cbs") or {}
    if leiaute_dps == "v101" and ib.get("CST") and ib.get("cClassTrib") and not ib.get("cIndOp"):
        e.append("IBS/CBS: o leiaute de produção exige o código do indicador da operação (cIndOp) no perfil de serviço")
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
    if guarulhos:
        from .guarulhos import pendencias
        e += pendencias(em, sv)
    elif prefeitura:
        e += _pendencias_prefeitura(em, sv)
    elif em.get("op_simples_nacional") == "1":
        faltam = [n for n, k in _TOT_TRIB if em.get(k) in (None, "")]
        if faltam:
            e.append("E0713: emissor não optante do Simples: informe no emissor o % aproximado dos tributos "
                     f"(pTotTrib) {', '.join(faltam)}")
    if sem_tomador(to):
        if prefeitura or guarulhos:
            e.append("Nota sem tomador informado só sai pelo Emissor Nacional: neste canal da prefeitura, informe o tomador")
    elif not to.get("razao_social"):
        e.append("Tomador sem nome/razão social")
    if sem_tomador(to):
        pass
    elif to.get("tipo_documento") == "EXTERIOR":
        if not to.get("nif"):
            e.append("Tomador no exterior sem NIF")
    elif not to.get("documento"):
        e.append("Tomador sem CPF/CNPJ")
    ctm = sv.get("codigo_trib_municipal")
    if em.get("op_simples_nacional") == MEI:
        ctm = None  # MEI: cTribMun não vai na DPS (E0313); só NBS fica amarrada ao cTribNac
        sv = {**sv, "codigos_municipais": None}
    if ctm not in (None, "") and not (str(ctm).isdigit() and len(str(ctm)) == 3):
        e.append(f"Código de tributação municipal (cTribMun) '{ctm}' deve ter exatamente 3 dígitos — corrija no "
                 "perfil de serviço ou deixe em branco se a prefeitura não exigir")
    elif sv.get("codigo_trib_nacional"):
        from ..fiscal import amarracao  # cTribNac é a base: NBS e cTribMun têm de bater com ele
        e += amarracao.verificar(sv.get("codigo_trib_nacional"), ctm or None, sv.get("nbs") or None,
                                 sv.get("codigos_municipais"))
    from ..fiscal import regras_dps  # regras de negócio do Anexo I que dependem do regime e das partes
    e += regras_dps.verificar(sn, convenio_ativo=_convenio(prefeitura or guarulhos))
    if not guarulhos:  # o web service de Guarulhos tem leiaute próprio, sem este grupo
        e += regras_dps.verificar_obra(sv)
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
def xsd_dir_nfse(ambiente: str = "homologacao") -> Path:
    """Pasta do pacote XSD da NFS-e do ambiente. Produção e produção restrita usam pacotes diferentes
    com os mesmos nomes de arquivo, por isso cada um tem a sua subpasta."""
    s = get_settings()
    if ambiente == "producao":
        cfg, sub = s.xsd_dir_nfse_producao, "nfse-producao"
    else:
        cfg, sub = s.xsd_dir_nfse_homologacao, "nfse-producao-restrita"
    if cfg:
        return Path(cfg)
    d = Path(s.xsd_dir) / sub
    return d if d.is_dir() else Path(s.xsd_dir)


def xsd_path(ambiente: str = "homologacao") -> Path:
    return xsd_dir_nfse(ambiente) / get_settings().xsd_arquivo_dps


def xsd_disponivel(ambiente: str = "homologacao") -> bool:
    return xsd_path(ambiente).is_file()


_schema_cache: dict[str, etree.XMLSchema] = {}
ajustes_xsd: dict[str, list[str]] = {}  # padrões ^…$ corrigidos na carga, por arquivo (ver fiscal/xsd_carga.py)


def _schema(ambiente: str) -> etree.XMLSchema:
    p = str(xsd_path(ambiente).resolve())
    if p not in _schema_cache:
        _schema_cache[p], ajustes_xsd[p] = carregar_schema(p)
    return _schema_cache[p]


def validar_xsd(xml: etree._Element, *, assinado: bool, ambiente: str = "homologacao") -> list[str]:
    """Valida contra o XSD oficial do ambiente. Antes da assinatura, ignora apenas a falta de Signature."""
    if not xsd_disponivel(ambiente):
        return [f"XSD oficial não encontrado em {xsd_dir_nfse(ambiente)}"]
    sch = _schema(ambiente)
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
