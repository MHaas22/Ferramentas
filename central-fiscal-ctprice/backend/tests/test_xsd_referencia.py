"""Valida o XML gerado pela Central contra cópias de referência dos XSD oficiais (xsd/referencia).

Não substitui a validação obrigatória contra o pacote oficial em XSD_DIR (feita antes de transmitir);
serve para detectar, já no desenvolvimento, desvios de leiaute (ordem de tags, campos obrigatórios).
"""
from __future__ import annotations

import functools
from pathlib import Path

import pytest
from lxml import etree

from app.fiscal import dfe
from app.fiscal.xsd_carga import carregar_schema
from app.models import EmissionJob, FiscalDocument, FiscalEvent
from app.services import emission, storage

from .fiscal_fixtures import cenario_fiscal, dados_doc
from .test_dfe import emitir, fab
from .test_emissao import AGORA, fabrica

REF = Path(__file__).resolve().parents[2] / "xsd" / "referencia"
pytestmark = pytest.mark.skipif(not REF.is_dir(), reason="xsd/referencia ausente")


@functools.cache
def schema(rel: str) -> etree.XMLSchema:
    return carregar_schema(REF / rel)[0]


def assert_valido(xml: bytes | etree._Element, rel: str) -> None:
    el = etree.fromstring(xml) if isinstance(xml, bytes) else xml
    s = schema(rel)
    if not s.validate(el):
        erros = "\n".join(f"linha {e.line}: {e.message}" for e in s.error_log)
        pytest.fail(f"XML não valida contra {rel}:\n{erros}")


@pytest.fixture
def fx(db):
    return cenario_fiscal(db)


# ---------------------------------------------------------------- NFS-e Nacional
def test_dps_assinada_valida_no_xsd(db, cenario):
    emission.agendar(db, AGORA)
    job = emission.processar_um(db, fabrica(), agora=AGORA)
    assert job.status == "autorizado"
    doc = db.get(FiscalDocument, job.document_id)
    assert_valido(storage.read(doc.xml_dps_path), "nfse/DPS_v1.01.xsd")


def test_dps_com_retencoes_e_ibs_cbs_valida_no_xsd(db, cenario):
    sv = cenario["service"]
    sv.retencoes = {"piscofins": {"CST": "01", "vBCPisCofins": "1500.00", "pAliqPis": "0.65", "pAliqCofins": "3.00",
                                  "vPis": "9.75", "vCofins": "45.00", "tpRetPisCofins": "1"},
                    "vRetIRRF": "22.50", "vRetCSLL": "15.00"}
    sv.ibs_cbs = {"CST": "000", "cClassTrib": "000001", "indFinal": "0", "cIndOp": "100301", "indDest": "0"}
    db.commit()
    emission.agendar(db, AGORA)
    job = emission.processar_um(db, fabrica(), agora=AGORA)
    doc = db.get(FiscalDocument, job.document_id)
    xml = storage.read(doc.xml_dps_path)
    assert b"<tribFed>" in xml and b"<IBSCBS>" in xml
    assert_valido(xml, "nfse/DPS_v1.01.xsd")


def test_pedido_cancelamento_nfse_valida_no_xsd(db, cenario):
    emission.agendar(db, AGORA)
    job = emission.processar_um(db, fabrica(), agora=AGORA)
    doc = db.get(FiscalDocument, job.document_id)
    db.add(FiscalEvent(tenant_id=job.tenant_id, document_id=doc.id, tipo="cancelamento",
                       codigo_motivo="1", motivo="Serviço não prestado por desistência do cliente"))
    db.commit()
    ev = emission.processar_evento(db, fabrica())
    assert ev.xml_pedido_path
    assert_valido(storage.read(ev.xml_pedido_path), "nfse/pedRegEvento_v1.01.xsd")


# ---------------------------------------------------------------- NF-e 55 / NFC-e 65
@pytest.mark.parametrize("modelo", ["55", "65"])
def test_nfe_e_nfce_assinadas_validam_no_xsd(db, fx, modelo):
    doc = emitir(db, fx, modelo)
    assert doc.status == "autorizado"
    assert_valido(storage.read(doc.xml_path), "nfe/nfe_v4.00.xsd")
    assert_valido(storage.read(doc.xml_proc_path), "nfe/procNFe_v4.00.xsd")


def test_nfe_com_responsavel_tecnico_valida_no_xsd(db, fx, monkeypatch):
    from app.config import get_settings
    for k, v in (("RESP_TEC_CNPJ", "12.345.678/0001-95"), ("RESP_TEC_CONTATO", "Suporte CT Price"),
                 ("RESP_TEC_EMAIL", "suporte@exemplo.com.br"), ("RESP_TEC_FONE", "(67) 3333-4444")):
        monkeypatch.setenv(k, v)
    get_settings.cache_clear()
    try:
        doc = emitir(db, fx, "55")
        xml = storage.read(doc.xml_path)
        assert b"<infRespTec><CNPJ>12345678000195</CNPJ>" in xml and b"<fone>6733334444</fone>" in xml
        assert_valido(xml, "nfe/nfe_v4.00.xsd")
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()


def test_nfe_nao_referencia_nfce_em_operacao_normal(db, fx):
    import datetime as dt_
    from app.fiscal import chave as chv
    ref = chv.montar("MS", dt_.date(2026, 12, 1), "12345678000195", "65", 1, 1, "1", chv.gerar_cnf(1))
    doc = emitir(db, fx, "55", referencias=[ref])
    assert doc.status == "bloqueado" and "BA02-35" in doc.status_motivo


def test_nfce_contingencia_offline_valida_no_xsd(db, fx):
    d = dfe.criar_documento(db, fx["tenant"].id, None, dados_doc(fx, "65"))
    dfe.enviar_aprovacao(db, d)
    dfe.aprovar(db, d, None, "fiscal")
    dfe.solicitar_contingencia(db, d, "SEFAZ indisponível no momento da venda", None)
    db.commit()
    d = dfe.processar_um(db, fab("indisponivel"))
    assert_valido(storage.read(d.xml_path), "nfe/nfe_v4.00.xsd")


def test_eventos_nfe_validam_no_xsd(db, fx):
    doc = emitir(db, fx)
    dfe.solicitar_evento(db, doc, "110110", {"correcao": "Correção do endereço de entrega do destinatário"}, None)
    db.commit()
    cce = dfe.processar_evento_um(db, fab())
    dfe.solicitar_evento(db, doc, "110111", {"justificativa": "Erro na emissão: operação não realizada"}, None)
    db.commit()
    canc = dfe.processar_evento_um(db, fab())
    for ev, pasta, raiz in ((cce, "nfe_evento_cce", "CCe"), (canc, "nfe_evento_cancel", "CancNFe")):
        x = etree.fromstring(storage.read(ev.xml_path))
        nome = etree.QName(x).localname
        arquivo = {"envEvento": f"env{raiz if raiz == 'CCe' else 'EventoCancNFe'}_v1.00.xsd",
                   "evento": f"{raiz if raiz == 'CCe' else 'eventoCancNFe'}_v1.00.xsd"}[nome]
        assert_valido(x, f"{pasta}/{arquivo}")


def test_inutilizacao_valida_no_xsd(db, fx):
    doc = emitir(db, fx)
    dfe.solicitar_inutilizacao(db, fx["tenant"].id, fx["issuer"], "55", doc.serie, 2, 4,
                               "Quebra de sequência na numeração", None)
    db.commit()
    inut = dfe.processar_inutilizacao_um(db, fab())
    assert_valido(storage.read(inut.xml_path), "nfe/inutNFe_v4.00.xsd")


def test_dps_assinada_em_sha1_valida_e_verifica(db, cenario, monkeypatch):
    """Alternativa configurável (NFSE_ASSINATURA_ALGORITMO=sha1) para conferência na produção restrita."""
    from app.config import get_settings
    from app.services.certs import material_simulacao, verificar_assinatura
    monkeypatch.setenv("NFSE_ASSINATURA_ALGORITMO", "sha1")
    get_settings.cache_clear()
    try:
        emission.agendar(db, AGORA)
        job = emission.processar_um(db, fabrica(), agora=AGORA)
        doc = db.get(FiscalDocument, job.document_id)
        xml = storage.read(doc.xml_dps_path)
        assert b"rsa-sha1" in xml
        assert_valido(xml, "nfse/DPS_v1.01.xsd")
        verificar_assinatura(etree.fromstring(xml), material_simulacao(storage.root()).cert_pem)
    finally:
        monkeypatch.delenv("NFSE_ASSINATURA_ALGORITMO")
        get_settings.cache_clear()


# ---------------------------------------------------------------- perfil de assinatura e regras da SEFIN
def test_dps_perfil_assinatura_exc_c14n_e_ptottribsn(db, cenario):
    """Perfil aceito pela SEFIN (exc-c14n, RSA-SHA256, só o certificado final, sem prefixo, após infDPS) e
    pTotTribSN no lugar de indTotTrib para ME/EPP (indTotTrib é rejeitado com E0712)."""
    emission.agendar(db, AGORA)
    job = emission.processar_um(db, fabrica(), agora=AGORA)
    doc = db.get(FiscalDocument, job.document_id)
    raw = storage.read(doc.xml_dps_path)
    x = etree.fromstring(raw)
    ds = "{http://www.w3.org/2000/09/xmldsig#}"
    sig = x.find(f"{ds}Signature")
    assert sig is not None and sig.getprevious().tag.endswith("infDPS") and b"<ds:" not in raw
    exc = "http://www.w3.org/2001/10/xml-exc-c14n#"
    assert sig.find(f".//{ds}CanonicalizationMethod").get("Algorithm") == exc
    assert [t.get("Algorithm") for t in sig.iter(f"{ds}Transform")] == [
        "http://www.w3.org/2000/09/xmldsig#enveloped-signature", exc]
    assert sig.find(f".//{ds}SignatureMethod").get("Algorithm").endswith("rsa-sha256")
    assert len(sig.findall(f".//{ds}X509Certificate")) == 1
    ns = "{http://www.sped.fazenda.gov.br/nfse}"
    assert x.findtext(f".//{ns}totTrib/{ns}pTotTribSN") == "6.00" and x.find(f".//{ns}indTotTrib") is None
    assert x.find(f"{ns}infDPS/{ns}indDest").text == "0"


def test_me_epp_sem_ptottribsn_bloqueia_antes_de_numerar(db, cenario):
    # pelo ORM o % é preenchido pela atividade; aqui o campo é apagado direto no banco para testar a trava
    from sqlalchemy import update

    from app.models import Issuer
    db.execute(update(Issuer).where(Issuer.id == cenario["issuer"].id).values(p_tot_trib_sn=None))
    db.commit()
    db.expire_all()
    emission.agendar(db, AGORA)
    assert emission.processar_um(db, fabrica(), agora=AGORA) is None  # nada vai para a fila
    job = db.query(EmissionJob).one()
    assert job.status == "bloqueado" and "pTotTribSN" in job.status_motivo and job.document_id is None


# ---------------------------------------------------------------- leiaute por ambiente (produção x produção restrita)
def _dps_direto(cenario, leiaute_dps: str, ibs_cbs: dict | None = None):
    import datetime as _dt
    from app.services.dps import montar_dps
    from app.services.emission import montar_snapshot
    sv = cenario["service"]
    if ibs_cbs is not None:
        sv.ibs_cbs = ibs_cbs
    snap = montar_snapshot(cenario["issuer"], cenario["customer"], sv, __import__("decimal").Decimal("1500.00"), _dt.date(2026, 11, 1),
                           _dt.date(2026, 11, 28), None)
    el, _ = montar_dps(snap, ambiente="homologacao", serie="900", numero=1,
                       dh_emissao=_dt.datetime(2026, 11, 28, 10, 0, tzinfo=_dt.timezone(_dt.timedelta(hours=-4))),
                       leiaute_dps=leiaute_dps)
    return el


IBS = {"CST": "000", "cClassTrib": "000001", "indFinal": "0", "cIndOp": "100301", "indDest": "0"}


@pytest.mark.parametrize("ibs", [None, IBS])
def test_dps_leiaute_nt009_valida_so_no_pacote_da_producao_restrita(db, cenario, ibs):
    el = _dps_direto(cenario, "nt009", ibs)
    assert_valido(el, "nfse/DPS_v1.01.xsd")
    assert not schema("nfse-producao/DPS_v1.01.xsd").validate(el)


@pytest.mark.parametrize("ibs", [None, IBS])
def test_dps_leiaute_producao_valida_so_no_pacote_de_producao(db, cenario, ibs):
    el = _dps_direto(cenario, "v101", ibs)
    ns = "{http://www.sped.fazenda.gov.br/nfse}"
    inf = el.find(f"{ns}infDPS")
    assert inf.find(f"{ns}finNFSe") is None and inf.find(f"{ns}indDest") is None
    assert el.findtext(f"{ns}infDPS/{ns}serie") == "900"
    assert_valido(el, "nfse-producao/DPS_v1.01.xsd")
    assert not schema("nfse/DPS_v1.01.xsd").validate(el)


def test_leiaute_producao_exige_cindop_no_ibscbs(db, cenario):
    from app.services.dps import DpsInvalida
    with pytest.raises(DpsInvalida, match="cIndOp"):
        _dps_direto(cenario, "v101", {"CST": "000", "cClassTrib": "000001"})


def test_leiaute_e_pasta_xsd_por_ambiente(tmp_path, monkeypatch):
    from app.config import get_settings
    from app.services import dps
    (tmp_path / "nfse-producao").mkdir()
    (tmp_path / "nfse-producao-restrita").mkdir()
    monkeypatch.setenv("XSD_DIR", str(tmp_path))
    get_settings.cache_clear()
    try:
        assert dps.leiaute("producao") == "v101"
        assert dps.leiaute("homologacao") == "nt009" and dps.leiaute("simulado") == "nt009"
        assert dps.xsd_dir_nfse("producao") == tmp_path / "nfse-producao"
        assert dps.xsd_dir_nfse("homologacao") == tmp_path / "nfse-producao-restrita"
    finally:
        get_settings.cache_clear()


def test_padrao_ancorado_do_pacote_de_producao_e_normalizado_na_carga(db, cenario):
    """O pacote oficial 20260209 escreve TSSerieDPS como '^0{0,4}\\d{1,5}$'; em XSD as âncoras são literais e
    nenhuma série validaria. A carga remove só o par ^…$ e registra o ajuste."""
    xsd = (REF / "nfse-producao/tiposSimples_v1.01.xsd").read_text(encoding="utf-8")
    assert "^0{0,4}\\d{1,5}$" in xsd  # igual ao pacote oficial
    el = _dps_direto(cenario, "v101")
    cru = etree.XMLSchema(etree.parse(str(REF / "nfse-producao/DPS_v1.01.xsd")))
    assert not cru.validate(el) and "serie" in str(cru.error_log)  # sem a correção, a série "900" é recusada
    sch, ajustes = carregar_schema(REF / "nfse-producao/DPS_v1.01.xsd")
    assert sch.validate(el)
    assert ajustes == ["tiposSimples_v1.01.xsd: TSSerieDPS pattern '^0{0,4}\\\\d{1,5}$' -> '0{0,4}\\\\d{1,5}'"]
    assert carregar_schema(REF / "nfse/DPS_v1.01.xsd")[1] == []


@pytest.mark.parametrize("lt,ordem", [("v101", ["cTribNac", "cTribMun", "xDescServ", "cNBS"]),
                                      ("nt009", ["cTribNac", "cTribMun", "cNBS", "xDescServ"])])
def test_cserv_com_nbs_e_codigo_municipal_na_ordem_de_cada_leiaute(db, cenario, lt, ordem):
    """Primeira emissão em produção (28/11/2026) foi barrada: cNBS saía antes de xDescServ no leiaute de produção."""
    sv = cenario["service"]
    sv.nbs, sv.codigo_trib_municipal = "113022100", "001"
    db.commit()
    el = _dps_direto(cenario, lt)
    ns = "{http://www.sped.fazenda.gov.br/nfse}"
    cs = el.find(f"{ns}infDPS/{ns}serv/{ns}cServ")
    assert [c.tag.replace(ns, "") for c in cs] == ordem
    assert_valido(el, "nfse-producao/DPS_v1.01.xsd" if lt == "v101" else "nfse/DPS_v1.01.xsd")


def test_ctribmun_com_menos_de_3_digitos_bloqueia_sem_completar_com_zero(db, cenario):
    from app.services.dps import DpsInvalida
    sv = cenario["service"]
    sv.codigo_trib_municipal = "17"
    db.commit()
    with pytest.raises(DpsInvalida, match="cTribMun.*'17'.*3 dígitos"):
        _dps_direto(cenario, "v101")


def test_dps_com_telefone_e_cep_formatados_valida_no_xsd(db, cenario):
    """28/11/2026: fone '(67) 3313-7300' recusado pelo pattern [0-9]{6,20} do XSD."""
    cenario["issuer"].telefone = "(67) 3313-7300"
    cenario["customer"].telefone = "+55 (67) 99999-0000"
    db.commit()
    emission.agendar(db, AGORA)
    job = emission.processar_um(db, fabrica(), agora=AGORA)
    assert job.status == "autorizado", job.status_motivo
    doc = db.get(FiscalDocument, job.document_id)
    xml = storage.read(doc.xml_dps_path)
    assert_valido(xml, "nfse/DPS_v1.01.xsd")
    assert b"<fone>6733137300</fone>" in xml and b"<fone>5567999990000</fone>" in xml


def test_reprocessar_tira_pontuacao_do_cadastro(db, cenario):
    from app.models import Customer, Issuer
    cenario["issuer"].telefone = "(67) 3313-7300"
    cenario["customer"].telefone = "(67) 3313-0000"
    db.commit()
    emission.agendar(db, AGORA)
    job = db.query(EmissionJob).one()
    job.status, job.status_motivo = "bloqueado", "DPS inválida: XSD (antes da assinatura): fone"
    db.commit()
    r = emission.reprocessar(db, job)
    db.commit()
    assert any("Telefone do emissor" in c for c in r["correcoes"])
    assert any("Telefone do tomador" in c for c in r["correcoes"])
    assert db.get(Issuer, cenario["issuer"].id).telefone == "6733137300"
    assert db.get(Customer, cenario["customer"].id).telefone == "6733130000"


def test_lote_e_evento_enviam_nfe_com_xmlns_proprio(monkeypatch):
    """Rejeição 297 em homologação (08/12/2026): o <NFe>/<evento> anexado via lxml perdia o xmlns próprio."""
    import requests
    from app.fiscal import sefaz
    enviados = []

    def falso_post(url, data=None, **kw):
        enviados.append(data)
        raise requests.ConnectionError("sem rede no teste")
    monkeypatch.setattr(requests, "post", falso_post)
    cli = sefaz.SefazSoap("55", "MS", "homologacao", b"", b"")
    nfe = b'<?xml version="1.0"?><NFe xmlns="http://www.portalfiscal.inf.br/nfe"><infNFe Id="NFe1"/></NFe>'
    assert cli.autorizar(nfe).tipo == "incerto"
    ev = b'<evento xmlns="http://www.portalfiscal.inf.br/nfe" versao="1.00"><infEvento Id="ID1"/></evento>'
    assert cli.evento(ev).tipo == "incerto"
    assert b'<indSinc>1</indSinc><NFe xmlns="http://www.portalfiscal.inf.br/nfe"><infNFe' in enviados[0]
    assert b'</idLote><evento xmlns="http://www.portalfiscal.inf.br/nfe" versao="1.00">' in enviados[1]


def test_c14n_inclusiva_de_subarvore_sem_xmlns_vazio():
    """lxml 6.2.1/libxml2 2.11.9 punha xmlns="" nos netos ao canonicalizar subárvore (rejeição 297 na SEFAZ-MS)."""
    from lxml import etree
    from app.fiscal import dsig
    r = etree.fromstring(b'<NFe xmlns="http://www.portalfiscal.inf.br/nfe"><infNFe Id="NFe1"><ide><cUF>50</cUF>'
                         b'</ide></infNFe></NFe>')
    assert dsig._c14n(r[0]) == (b'<infNFe xmlns="http://www.portalfiscal.inf.br/nfe" Id="NFe1"><ide><cUF>50</cUF>'
                                b'</ide></infNFe>')


# ---------------------------------------------------------------- não optante: pTotTrib por esfera (E0713)
def _nao_optante(db, cenario, **pcts):
    i = cenario["issuer"]
    i.op_simples_nacional, i.reg_ap_trib_sn, i.p_tot_trib_sn = "1", None, None
    for k, v in pcts.items():
        setattr(i, k, v)
    db.commit()


def test_nao_optante_envia_ptottrib_por_esfera_e_valida_no_xsd(db, cenario):
    from decimal import Decimal
    _nao_optante(db, cenario, p_tot_trib_fed=Decimal("13.45"), p_tot_trib_est=Decimal("0"),
                 p_tot_trib_mun=Decimal("5"))
    el = _dps_direto(cenario, "v101")
    ns = "{http://www.sped.fazenda.gov.br/nfse}"
    pt = el.find(f".//{ns}totTrib/{ns}pTotTrib")
    assert pt is not None and el.find(f".//{ns}indTotTrib") is None and el.find(f".//{ns}pTotTribSN") is None
    assert [pt.findtext(f"{ns}{t}") for t in ("pTotTribFed", "pTotTribEst", "pTotTribMun")] == ["13.45", "0.00", "5.00"]
    assert el.find(f".//{ns}regApTribSN") is None
    assert_valido(el, "nfse-producao/DPS_v1.01.xsd")
    assert_valido(_dps_direto(cenario, "nt009"), "nfse/DPS_v1.01.xsd")


def test_nao_optante_sem_ptottrib_bloqueia_antes_de_numerar(db, cenario):
    from decimal import Decimal
    _nao_optante(db, cenario, p_tot_trib_fed=Decimal("13.45"))
    emission.agendar(db, AGORA)
    assert emission.processar_um(db, fabrica(), agora=AGORA) is None
    job = db.query(EmissionJob).one()
    assert job.status == "bloqueado" and "E0713" in job.status_motivo and "estadual, municipal" in job.status_motivo


@pytest.mark.parametrize("lt,xsd", [("nt009", "nfse/DPS_v1.01.xsd"), ("v101", "nfse-producao/DPS_v1.01.xsd")])
def test_dps_sem_tomador_valida_no_xsd(db, cenario, lt, xsd):
    el = _dps_direto({**cenario, "customer": None}, lt)
    assert_valido(el, xsd)
    assert el.find(".//{*}toma") is None
